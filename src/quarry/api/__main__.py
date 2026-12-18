"""``python -m quarry.api`` runs the server with environment configuration."""

from __future__ import annotations

import os

import uvicorn

from quarry.api.app import create_app

if __name__ == "__main__":
    uvicorn.run(
        create_app(),
        host=os.getenv("QUARRY_HOST", "127.0.0.1"),
        port=int(os.getenv("QUARRY_PORT", "8000")),
        log_level="info",
    )
