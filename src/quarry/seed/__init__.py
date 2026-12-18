"""Demo data so a fresh install has something worth searching."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from quarry.storage.catalog import Catalog

DEMO_UID = "catalog"
DATA_FILE = Path(__file__).with_name("catalog.json")


def load_demo() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return payload.get("settings", {}), payload.get("documents", [])


def seed_demo(catalog: Catalog, uid: str = DEMO_UID) -> str | None:
    """Create + populate the demo index if it does not exist yet."""
    if catalog.has(uid):
        return None
    settings, documents = load_demo()
    settings = dict(settings)
    settings["uid"] = uid
    catalog.create_index(uid, settings)
    catalog.upsert_documents(uid, documents)
    return uid
