"""Authentication, authorisation and rate limiting.

Two scopes, deliberately coarse:

* ``admin``  - create/drop indexes, change settings, write documents, manage keys
* ``search`` - read documents and search; optionally pinned to a single index uid

Keys can come from the environment (bootstrap) or from the database (issued at runtime by
an admin). When *no* key is configured the service runs in open development mode, which
is logged loudly at startup and surfaced in ``/api/v1/meta`` so a deployment cannot
mistake it for a secured one.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from quarry.config import Config
from quarry.db import Database, KeyRecord


@dataclass(slots=True)
class AuthContext:
    actor: str
    scope: str  # "admin" | "search" | "anonymous"
    key: KeyRecord | None = None
    open_mode: bool = False

    @property
    def is_admin(self) -> bool:
        return self.scope == "admin" or self.open_mode


def extract_key(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header.split(" ", 1)[1].strip() or None
    return request.headers.get("x-quarry-key") or None


def resolve_context(request: Request) -> AuthContext:
    config: Config = request.app.state.config
    database: Database = request.app.state.db
    raw_key = extract_key(request)

    if raw_key:
        if config.admin_key and raw_key == config.admin_key:
            return AuthContext(actor="env-admin", scope="admin")
        if config.search_key and raw_key == config.search_key:
            return AuthContext(actor="env-search", scope="search")
        record = database.verify_key(raw_key)
        if record is not None:
            return AuthContext(actor=record.name, scope=record.scope, key=record)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "invalid_key", "message": "API key is not valid"},
        )

    if config.open_mode:
        return AuthContext(actor="anonymous", scope="admin", open_mode=True)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={
            "code": "missing_key",
            "message": "Provide an API key via Authorization: Bearer <key>",
        },
    )


def require_admin(context: AuthContext) -> None:
    if not context.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "forbidden", "message": "This endpoint requires an admin key"},
        )


def require_index_access(context: AuthContext, uid: str) -> None:
    if context.open_mode or context.is_admin:
        return
    if context.key is not None and not context.key.allows_index(uid):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "forbidden_index", "message": f"This key cannot access index '{uid}'"},
        )


class RateLimiter:
    """Token bucket per identity (API key or client IP).

    A bucket is the honest model for bursty clients: an interface that fires five
    keystroke searches at once should not be throttled as if it averaged them over a
    minute, but sustained abuse still runs dry.
    """

    def __init__(self, per_minute: int) -> None:
        self.per_minute = max(1, per_minute)
        self.capacity = float(self.per_minute)
        self.refill_per_second = self.per_minute / 60.0
        self._buckets: dict[str, tuple[float, float]] = {}

    def consume(self, identity: str, amount: float = 1.0) -> tuple[bool, int, float]:
        now = time.monotonic()
        tokens, last = self._buckets.get(identity, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_second)
        if tokens >= amount:
            tokens -= amount
            self._buckets[identity] = (tokens, now)
            return True, int(tokens), 0.0
        self._buckets[identity] = (tokens, now)
        wait = (amount - tokens) / self.refill_per_second
        return False, 0, max(0.001, wait)

    def identity(self, request: Request) -> str:
        key = extract_key(request)
        if key:
            # Do not keep raw keys in memory any longer than needed.
            return f"key:{key[-8:]}"
        client = request.client.host if request.client else "unknown"
        return f"ip:{client}"
