"""SQLite-backed API keys and audit log.

Search data lives in its own on-disk format (snapshot + journal); keys and the audit log
are operational metadata and are a much better fit for SQLite, which gives us atomic
transactions, WAL concurrency and free tooling. Two different jobs, two different stores.

Key handling: keys are 32 bytes of entropy rendered by ``secrets.token_urlsafe``, stored
only as ``sha256(pepper + key)``. Because the key itself is high-entropy random (not a
human password), a fast hash is the right choice - there is nothing to brute force.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    scope TEXT NOT NULL CHECK (scope IN ('admin', 'search')),
    index_uid TEXT,
    created_at REAL NOT NULL,
    last_used_at REAL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT,
    status INTEGER NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log (ts DESC);
"""


@dataclass(frozen=True, slots=True)
class KeyRecord:
    id: int
    name: str
    scope: str
    index_uid: str | None

    def allows_index(self, uid: str) -> bool:
        return self.index_uid is None or self.index_uid == uid


class Database:
    def __init__(self, path: Path | str, pepper: str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.pepper = pepper
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA foreign_keys=ON")
        self._connection.executescript(SCHEMA)
        self._connection.commit()

    # -- keys ---------------------------------------------------------------
    def _hash(self, raw_key: str) -> str:
        return hashlib.sha256(f"{self.pepper}:{raw_key}".encode()).hexdigest()

    def create_key(
        self, name: str, scope: str = "search", index_uid: str | None = None
    ) -> tuple[KeyRecord, str]:
        if scope not in {"admin", "search"}:
            raise ValueError("scope must be 'admin' or 'search'")
        raw_key = f"qk_{secrets.token_urlsafe(32)}"
        cursor = self._connection.execute(
            "INSERT INTO api_keys "
            "(name, key_hash, scope, index_uid, created_at) VALUES (?,?,?,?,?)",
            (name, self._hash(raw_key), scope, index_uid, time.time()),
        )
        self._connection.commit()
        return (
            KeyRecord(int(cursor.lastrowid), name, scope, index_uid),
            raw_key,
        )

    def verify_key(self, raw_key: str) -> KeyRecord | None:
        row = self._connection.execute(
            "SELECT id, name, scope, index_uid FROM api_keys WHERE key_hash = ? AND revoked = 0",
            (self._hash(raw_key),),
        ).fetchone()
        if row is None:
            return None
        self._connection.execute(
            "UPDATE api_keys SET last_used_at = ? WHERE id = ?", (time.time(), row["id"])
        )
        self._connection.commit()
        return KeyRecord(int(row["id"]), row["name"], row["scope"], row["index_uid"])

    def list_keys(self) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            "SELECT id, name, scope, index_uid, created_at, last_used_at, revoked "
            "FROM api_keys ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]

    def revoke_key(self, key_id: int) -> bool:
        cursor = self._connection.execute(
            "UPDATE api_keys SET revoked = 1 WHERE id = ? AND revoked = 0", (key_id,)
        )
        self._connection.commit()
        return cursor.rowcount > 0

    # -- audit --------------------------------------------------------------
    def audit(
        self,
        *,
        actor: str,
        action: str,
        target: str | None,
        status: int,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self._connection.execute(
            "INSERT INTO audit_log "
            "(ts, actor, action, target, status, detail) VALUES (?,?,?,?,?,?)",
            (
                time.time(),
                actor,
                action,
                target,
                status,
                json.dumps(detail, separators=(",", ":"), ensure_ascii=False) if detail else None,
            ),
        )
        self._connection.commit()

    def list_audit(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            "SELECT id, ts, actor, action, target, status, detail FROM audit_log "
            "ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        entries: list[dict[str, Any]] = []
        for row in rows:
            entry = dict(row)
            if entry["detail"]:
                try:
                    entry["detail"] = json.loads(entry["detail"])
                except json.JSONDecodeError:
                    pass
            entries.append(entry)
        return entries

    def prune_audit(self, keep: int = 5000) -> int:
        cursor = self._connection.execute(
            "DELETE FROM audit_log WHERE id <= "
            "(SELECT id FROM audit_log ORDER BY id DESC LIMIT 1 OFFSET ?)",
            (keep,),
        )
        self._connection.commit()
        return cursor.rowcount

    def close(self) -> None:
        self._connection.close()
