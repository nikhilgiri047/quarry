"""Runtime configuration, entirely from environment variables.

Defaults are chosen so ``python -m quarry.api`` (or docker compose) works with no setup,
while every production-relevant knob is overridable. Nothing here reaches the network.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_RATE_LIMIT = 1200  # requests per minute per key/IP
DEFAULT_MAX_BODY_BYTES = 8 * 1024 * 1024


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class Config:
    data_dir: Path
    admin_key: str | None
    search_key: str | None
    pepper: str
    rate_limit_per_minute: int = DEFAULT_RATE_LIMIT
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    seed_demo: bool = True
    cors_origins: list[str] = field(default_factory=list)
    version: str = "1.0.0"

    @property
    def open_mode(self) -> bool:
        """No keys configured means local development; every request is an admin."""
        return not (self.admin_key or self.search_key)

    @classmethod
    def from_env(cls) -> Config:
        origins = [
            origin.strip()
            for origin in os.getenv("QUARRY_CORS_ORIGINS", "").split(",")
            if origin.strip()
        ]
        pepper = os.getenv("QUARRY_PEPPER") or ""
        if not pepper:
            # A stable-per-process pepper is fine for development; production must set
            # it or keys stop working after a restart (which the docs call out).
            pepper = secrets.token_hex(16)
        return cls(
            data_dir=Path(os.getenv("QUARRY_DATA_DIR", "data")),
            admin_key=os.getenv("QUARRY_ADMIN_KEY") or None,
            search_key=os.getenv("QUARRY_SEARCH_KEY") or None,
            pepper=pepper,
            rate_limit_per_minute=int(os.getenv("QUARRY_RATE_LIMIT", str(DEFAULT_RATE_LIMIT))),
            max_body_bytes=int(os.getenv("QUARRY_MAX_BODY_BYTES", str(DEFAULT_MAX_BODY_BYTES))),
            seed_demo=_bool_env("QUARRY_SEED_DEMO", True),
            cors_origins=origins,
        )
