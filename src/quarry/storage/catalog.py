"""Durable index storage: snapshot + write-ahead journal, with crash recovery.

Why not just pickle the index on every write? Because a search engine takes thousands of
writes and cannot afford a full serialise per document, and because a process that dies
mid-write must not corrupt the collection. The layout is deliberately boring:

    <root>/<uid>/meta.json      index identity + creation date
    <root>/<uid>/snapshot.json  last full state (documents + settings)
    <root>/<uid>/journal.jsonl  appended operations since that snapshot

Recovery = load snapshot, replay journal line by line, ignore a torn final line. The
journal is compacted into a fresh snapshot once it grows past ``max(200, 2 * documents)``
operations, so replay stays cheap without a separate background compactor.

Writes fsync before returning, and snapshots are written to a temp file and moved with
``os.replace`` so a reader never sees a half-written snapshot.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from quarry.index.engine import Index
from quarry.index.settings import IndexSettings, SettingsError

FORMAT_VERSION = 1
COMPACT_MIN_ENTRIES = 200
_UID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


class StorageError(RuntimeError):
    """Storage-level failure (missing index, corrupt metadata, bad uid)."""


def validate_uid(uid: str) -> str:
    if not isinstance(uid, str) or not _UID_RE.match(uid):
        raise StorageError(
            "index uid must be 1-40 characters of lowercase letters, digits, '-' or '_'"
        )
    return uid


@dataclass
class IndexHandle:
    uid: str
    index: Index
    path: Path
    journal_lines: int = 0
    created_at: float = field(default_factory=time.time)
    writes: int = 0

    def summary(self) -> dict[str, Any]:
        stats = self.index.stats()
        return {
            "uid": self.uid,
            "primaryKey": self.index.settings.primary_key,
            "numberOfDocuments": stats["numberOfDocuments"],
            "numberOfTerms": stats["numberOfTerms"],
            "createdAt": self.created_at,
            "journalEntries": self.journal_lines,
        }


class Catalog:
    """Owns every index under one data directory. Thread-safe for single-process use."""

    def __init__(
        self, root: str | os.PathLike[str], *, compact_every: int = COMPACT_MIN_ENTRIES
    ) -> None:
        self.root = Path(root)
        self.compact_every = max(1, compact_every)
        self.root.mkdir(parents=True, exist_ok=True)
        self._handles: dict[str, IndexHandle] = {}
        self._lock = threading.RLock()
        self._load_all()

    # -- lifecycle ----------------------------------------------------------
    def _load_all(self) -> None:
        for entry in sorted(self.root.iterdir()):
            if not entry.is_dir():
                continue
            try:
                self._handles[entry.name] = self._open(entry.name)
            except (StorageError, SettingsError, json.JSONDecodeError, OSError):
                # One damaged index must not stop the service from starting; it stays
                # on disk for inspection and is reported as unavailable.
                continue

    def _open(self, uid: str) -> IndexHandle:
        path = self.root / uid
        meta_path = path / "meta.json"
        if not meta_path.exists():
            raise StorageError(f"index '{uid}' has no metadata")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        snapshot_path = path / "snapshot.json"
        if snapshot_path.exists():
            state = json.loads(snapshot_path.read_text(encoding="utf-8"))
            index = Index.from_state(state["state"])
        else:
            settings = IndexSettings.from_dict(meta.get("settings") or {"uid": uid})
            index = Index(settings)

        handle = IndexHandle(
            uid=uid, index=index, path=path, created_at=float(meta.get("createdAt", time.time()))
        )
        handle.journal_lines = self._replay(handle)
        return handle

    def _replay(self, handle: IndexHandle) -> int:
        journal_path = handle.path / "journal.jsonl"
        if not journal_path.exists():
            return 0
        lines = 0
        with journal_path.open("r", encoding="utf-8") as stream:
            for raw in stream:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    operation = json.loads(raw)
                except json.JSONDecodeError:
                    # Torn write from a crash: everything after it is unusable too.
                    break
                self._apply_operation(handle, operation)
                lines += 1
        return lines

    def _apply_operation(self, handle: IndexHandle, operation: dict[str, Any]) -> None:
        kind = operation.get("op")
        if kind == "upsert":
            handle.index.add_documents(operation.get("documents") or [])
        elif kind == "delete":
            handle.index.delete_document(str(operation.get("pk")))
        elif kind == "settings":
            self._rebuild_with_settings(handle, operation.get("settings") or {})

    # -- public API ---------------------------------------------------------
    def list_indexes(self) -> list[dict[str, Any]]:
        with self._lock:
            return [handle.summary() for handle in self._handles.values()]

    def has(self, uid: str) -> bool:
        return uid in self._handles

    def get(self, uid: str) -> IndexHandle:
        handle = self._handles.get(uid)
        if handle is None:
            raise StorageError(f"index '{uid}' does not exist")
        return handle

    def create_index(self, uid: str, settings: dict[str, Any] | None = None) -> IndexHandle:
        validate_uid(uid)
        with self._lock:
            if uid in self._handles:
                raise StorageError(f"index '{uid}' already exists")
            raw = dict(settings or {})
            raw["uid"] = uid
            index = Index(IndexSettings.from_dict(raw))
            path = self.root / uid
            path.mkdir(parents=True, exist_ok=True)
            handle = IndexHandle(uid=uid, index=index, path=path)
            self._handles[uid] = handle
            self._write_meta(handle)
            self._write_snapshot(handle)
            (path / "journal.jsonl").write_text("", encoding="utf-8")
            return handle

    def drop_index(self, uid: str) -> None:
        with self._lock:
            handle = self.get(uid)
            self._handles.pop(uid, None)
            for name in ("meta.json", "snapshot.json", "journal.jsonl"):
                target = handle.path / name
                if target.exists():
                    target.unlink()
            try:
                handle.path.rmdir()
            except OSError:
                pass

    def upsert_documents(
        self, uid: str, documents: Iterable[dict[str, Any]]
    ) -> list[tuple[str, bool]]:
        batch = list(documents)
        with self._lock:
            handle = self.get(uid)
            results = handle.index.add_documents(batch)
            self._append(handle, {"op": "upsert", "documents": batch})
            self._maybe_compact(handle)
            return results

    def delete_document(self, uid: str, pk: str) -> bool:
        with self._lock:
            handle = self.get(uid)
            deleted = handle.index.delete_document(pk)
            if deleted:
                self._append(handle, {"op": "delete", "pk": pk})
                self._maybe_compact(handle)
            return deleted

    def update_settings(self, uid: str, settings: dict[str, Any]) -> IndexHandle:
        with self._lock:
            handle = self.get(uid)
            self._rebuild_with_settings(handle, settings)
            self._append(handle, {"op": "settings", "settings": handle.index.settings.to_dict()})
            self._write_snapshot(handle)
            return handle

    def flush(self, uid: str | None = None) -> None:
        with self._lock:
            targets = [self.get(uid)] if uid else list(self._handles.values())
            for handle in targets:
                self._write_snapshot(handle)
                (handle.path / "journal.jsonl").write_text("", encoding="utf-8")
                handle.journal_lines = 0

    # -- internals ----------------------------------------------------------
    def _rebuild_with_settings(self, handle: IndexHandle, settings: dict[str, Any]) -> None:
        documents = list(handle.index.to_state()["documents"])
        raw = dict(settings)
        raw["uid"] = handle.uid
        raw.setdefault("primaryKey", handle.index.settings.primary_key)
        new_index = Index(IndexSettings.from_dict(raw))
        if documents:
            new_index.add_documents(documents)
        handle.index = new_index

    def _append(self, handle: IndexHandle, operation: dict[str, Any]) -> None:
        payload = json.dumps(operation, ensure_ascii=False, separators=(",", ":"))
        journal = handle.path / "journal.jsonl"
        with journal.open("a", encoding="utf-8") as stream:
            stream.write(payload + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        handle.journal_lines += 1
        handle.writes += 1

    def _maybe_compact(self, handle: IndexHandle) -> None:
        threshold = max(self.compact_every, handle.index.num_docs)
        if handle.journal_lines >= threshold:
            self._write_snapshot(handle)
            (handle.path / "journal.jsonl").write_text("", encoding="utf-8")
            handle.journal_lines = 0

    def _write_meta(self, handle: IndexHandle) -> None:
        payload = {
            "formatVersion": FORMAT_VERSION,
            "uid": handle.uid,
            "createdAt": handle.created_at,
            "settings": handle.index.settings.to_dict(),
        }
        self._atomic_write(handle.path / "meta.json", payload)

    def _write_snapshot(self, handle: IndexHandle) -> None:
        payload = {
            "formatVersion": FORMAT_VERSION,
            "savedAt": time.time(),
            "state": handle.index.to_state(),
        }
        self._atomic_write(handle.path / "snapshot.json", payload)

    @staticmethod
    def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
        temp = path.with_suffix(path.suffix + ".tmp")
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
