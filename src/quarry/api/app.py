"""Application factory: wiring, middleware, error shape, static dashboard.

Middleware order matters and is explicit: request id, body-size guard, rate limit,
security headers, structured access log. Errors are always shaped
``{"error": {"code", "message"}}`` so clients can branch on ``code`` instead of parsing
prose.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from quarry import __version__
from quarry.api.routes import router
from quarry.api.security import RateLimiter
from quarry.config import Config
from quarry.db import Database
from quarry.seed import seed_demo
from quarry.storage.catalog import Catalog

logger = logging.getLogger("quarry")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def create_app(config: Config | None = None) -> FastAPI:
    settings = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        app.state.config = settings
        app.state.catalog = Catalog(settings.data_dir / "indexes")
        app.state.db = Database(settings.data_dir / "quarry.db", settings.pepper)
        app.state.limiter = RateLimiter(settings.rate_limit_per_minute)

        if settings.open_mode:
            logger.warning(
                "no API keys configured: running in open development mode. "
                "Set QUARRY_ADMIN_KEY and QUARRY_SEARCH_KEY before exposing this service."
            )
        if settings.seed_demo:
            seeded = seed_demo(app.state.catalog)
            if seeded:
                logger.info("seeded demo index '%s'", seeded)
        app.state.db.prune_audit()
        logger.info(
            "quarry %s ready - data=%s indexes=%d auth=%s",
            __version__,
            settings.data_dir,
            len(app.state.catalog.list_indexes()),
            "open-dev" if settings.open_mode else "api-key",
        )
        yield
        app.state.catalog.flush()
        app.state.db.close()

    app = FastAPI(
        title="Quarry Search",
        description="Typo-tolerant, faceted search with a SQL-style filter language.",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
    )
    app.include_router(router)

    if settings.cors_origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Quarry-Key"],
            max_age=600,
        )

    @app.middleware("http")
    async def instrument(request: Request, call_next):
        config: Config = request.app.state.config
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        started = time.perf_counter()

        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > config.max_body_bytes:
            return _error(
                413,
                "payload_too_large",
                f"request body exceeds {config.max_body_bytes} bytes",
                request_id,
            )

        if request.url.path.startswith("/api/"):
            allowed, remaining, retry_after = request.app.state.limiter.consume(
                request.app.state.limiter.identity(request)
            )
            if not allowed:
                response = _error(
                    429,
                    "rate_limited",
                    "too many requests, slow down",
                    request_id,
                )
                response.headers["Retry-After"] = f"{retry_after:.1f}"
                response.headers["X-RateLimit-Remaining"] = "0"
                return response
        else:
            remaining = -1

        response = await call_next(request)
        duration_ms = (time.perf_counter() - started) * 1000

        response.headers["X-Request-Id"] = request_id
        response.headers["X-Response-Time"] = f"{duration_ms:.2f}ms"
        if remaining >= 0:
            response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )

        logger.info(
            json.dumps(
                {
                    "ts": round(time.time(), 3),
                    "rid": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round(duration_ms, 2),
                },
                separators=(",", ":"),
            )
        )
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict) and "code" in detail:
            payload = {"error": detail}
        else:
            payload = {"error": {"code": "http_error", "message": str(detail)}}
        return JSONResponse(status_code=exc.status_code, content=payload, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "request body or parameters are invalid",
                    "details": exc.errors(),
                }
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return _error(500, "internal_error", "unexpected server error", None)

    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="dashboard")
    else:  # pragma: no cover - only when the package is installed without static files

        @app.get("/")
        def placeholder() -> dict[str, str]:
            return {"service": "quarry", "docs": "/docs"}

    return app


def _error(status_code: int, code: str, message: str, request_id: str | None) -> JSONResponse:
    headers = {"X-Request-Id": request_id} if request_id else None
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


app = create_app()


def main(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":  # pragma: no cover
    main()


def describe(app_instance: FastAPI) -> dict[str, Any]:
    """Small helper used by the CLI, not by the API."""
    return {"title": app_instance.title, "version": app_instance.version}
