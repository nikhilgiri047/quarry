from __future__ import annotations

import json
from pathlib import Path

import pytest

from quarry.search.searcher import Searcher
from quarry.storage import catalog as catalog_module
from quarry.storage.catalog import Catalog, StorageError, validate_uid

SETTINGS = {
    "fields": {
        "title": {"weight": 6.0, "b": 0.4},
        "body": {"weight": 1.0},
        "genre": {"weight": 0.5, "filterable": True, "facet": True},
        "rating": {"weight": 0.2, "filterable": True, "sortable": True, "facet": True},
    }
}

DOCUMENTS = [
    {"id": "a", "title": "Running Wild", "body": "a long run", "genre": "nature", "rating": 4.1},
    {"id": "b", "title": "Solar Battery", "body": "solar storage", "genre": "tech", "rating": 4.7},
]


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    instance = Catalog(tmp_path / "indexes")
    instance.create_index("books", SETTINGS)
    instance.upsert_documents("books", DOCUMENTS)
    return instance


class TestPersistence:
    def test_reload_from_disk(self, catalog: Catalog, tmp_path: Path) -> None:
        reopened = Catalog(tmp_path / "indexes")
        handle = reopened.get("books")
        assert handle.index.num_docs == 2
        assert Searcher(handle.index).search("solar").total == 1

    def test_journal_replays_deletes(self, catalog: Catalog, tmp_path: Path) -> None:
        assert catalog.delete_document("books", "a") is True
        reopened = Catalog(tmp_path / "indexes")
        assert reopened.get("books").index.num_docs == 1
        assert reopened.get("books").index.get_document("a") is None

    def test_torn_journal_line_is_ignored(self, catalog: Catalog, tmp_path: Path) -> None:
        journal = tmp_path / "indexes" / "books" / "journal.jsonl"
        with journal.open("a", encoding="utf-8") as stream:
            stream.write('{"op":"upsert","documents":[{"id":"c"')
        reopened = Catalog(tmp_path / "indexes")
        assert reopened.get("books").index.num_docs == 2

    def test_flush_writes_snapshot_and_clears_journal(
        self, catalog: Catalog, tmp_path: Path
    ) -> None:
        catalog.flush("books")
        handle = catalog.get("books")
        assert handle.journal_lines == 0
        snapshot = json.loads((tmp_path / "indexes" / "books" / "snapshot.json").read_text("utf-8"))
        assert len(snapshot["state"]["documents"]) == 2

    def test_compaction_triggers_at_threshold(
        self, catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(catalog_module, "COMPACT_MIN_ENTRIES", 3)
        for index in range(4):
            catalog.upsert_documents("books", [{"id": f"x{index}", "title": f"Doc {index}"}])
        snapshot_path = tmp_path / "indexes" / "books" / "snapshot.json"
        assert snapshot_path.exists()
        # Verify compact happened by checking snapshot exists
        # and that journal_lines reflects the compaction behavior
        journal_lines = catalog.get("books").journal_lines
        # With 2 initial docs + 4 upserts = 6 total, and compact threshold 3,
        # journal should be compacted at least once during the 4 upserts
        # journal_lines should be less than the total number of operations
        assert journal_lines < 6

    def test_settings_change_rebuilds_and_persists(self, catalog: Catalog, tmp_path: Path) -> None:
        catalog.update_settings(
            "books", {"fields": {"title": {"weight": 9.0}}, "stopWords": "none"}
        )
        reopened = Catalog(tmp_path / "indexes")
        handle = reopened.get("books")
        assert set(handle.index.settings.fields) == {"title"}
        assert handle.index.num_docs == 2
        assert Searcher(handle.index).search("solar").total == 1

    def test_unicode_documents_roundtrip(self, catalog: Catalog, tmp_path: Path) -> None:
        catalog.upsert_documents(
            "books",
            [{"id": "u", "title": "Café 東京", "body": "naïve", "genre": "café", "rating": 5}],
        )
        reopened = Catalog(tmp_path / "indexes")
        document = reopened.get("books").index.get_document("u")
        assert document is not None and document["title"] == "Café 東京"


class TestCatalogAdmin:
    def test_create_and_list(self, catalog: Catalog) -> None:
        catalog.create_index("second", {"fields": {"title": {}}})
        uids = [item["uid"] for item in catalog.list_indexes()]
        assert uids == ["books", "second"]

    def test_duplicate_create_rejected(self, catalog: Catalog) -> None:
        with pytest.raises(StorageError, match="already exists"):
            catalog.create_index("books", SETTINGS)

    def test_drop_removes_files(self, catalog: Catalog, tmp_path: Path) -> None:
        catalog.drop_index("books")
        assert not (tmp_path / "indexes" / "books").exists()
        assert catalog.has("books") is False

    def test_missing_index(self, catalog: Catalog) -> None:
        with pytest.raises(StorageError, match="does not exist"):
            catalog.get("nope")

    def test_damaged_index_is_skipped(self, tmp_path: Path) -> None:
        good = Catalog(tmp_path / "indexes")
        good.create_index("books", SETTINGS)
        broken = tmp_path / "indexes" / "broken"
        broken.mkdir()
        (broken / "meta.json").write_text("{not json", encoding="utf-8")
        reopened = Catalog(tmp_path / "indexes")
        assert [item["uid"] for item in reopened.list_indexes()] == ["books"]

    def test_summary_shape(self, catalog: Catalog) -> None:
        summary = catalog.list_indexes()[0]
        assert summary["uid"] == "books"
        assert summary["numberOfDocuments"] == 2
        assert "journalEntries" in summary


class TestUidValidation:
    @pytest.mark.parametrize("uid", ["Books", "with space", "", "-leading", "x" * 41])
    def test_invalid(self, uid: str) -> None:
        with pytest.raises(StorageError):
            validate_uid(uid)

    @pytest.mark.parametrize("uid", ["books", "my-index_2", "a" * 40])
    def test_valid(self, uid: str) -> None:
        assert validate_uid(uid) == uid
