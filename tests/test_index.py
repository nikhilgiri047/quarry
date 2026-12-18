from __future__ import annotations

import pytest

from quarry.index.engine import Index
from quarry.index.settings import FieldSpec, IndexSettings, SettingsError


class TestDocuments:
    def test_counts(self, index: Index) -> None:
        assert index.num_docs == 6
        assert index.num_terms > 20

    def test_get_by_primary_key(self, index: Index) -> None:
        document = index.get_document("dune")
        assert document is not None and document["title"] == "Dune"

    def test_missing_document(self, index: Index) -> None:
        assert index.get_document("nope") is None

    def test_delete(self, index: Index) -> None:
        assert index.delete_document("dune") is True
        assert index.num_docs == 5
        assert index.get_document("dune") is None
        assert index.delete_document("dune") is False

    def test_delete_removes_postings(self, index: Index) -> None:
        # "Dune" is stemmed to "dun" by the English stemmer
        assert index.doc_frequency("dun") == 1
        index.delete_document("dune")
        assert index.doc_frequency("dun") == 0

    def test_upsert_replaces_instead_of_duplicating(self, index: Index) -> None:
        results = index.add_documents([{"id": "dune", "title": "Dune Messiah"}])
        assert results == [("dune", False)]
        assert index.num_docs == 6
        document = index.get_document("dune")
        assert document is not None and document["title"] == "Dune Messiah"

    def test_create_reports_new(self, index: Index) -> None:
        results = index.add_documents([{"id": "new", "title": "New Film"}])
        assert results == [("new", True)]

    def test_missing_primary_key_rejected(self, index: Index) -> None:
        with pytest.raises(SettingsError, match="primary key"):
            index.add_documents([{"title": "No id"}])

    def test_iter_documents_pagination(self, index: Index) -> None:
        first_page = index.iter_documents(limit=2, offset=0)
        second_page = index.iter_documents(limit=2, offset=2)
        assert len(first_page) == 2 and len(second_page) == 2
        assert first_page != second_page

    def test_clear(self, index: Index) -> None:
        index.clear()
        assert index.num_docs == 0
        assert index.num_terms == 0


class TestStatistics:
    def test_field_length_and_average(self, index: Index) -> None:
        field_id = index.settings.field_id("title")
        doc_id = index._pk_to_id["dune"]  # noqa: SLF001 - white-box check of the statistic
        assert index.field_length(doc_id, field_id) == 1
        assert index.avg_field_length(field_id) > 0

    def test_document_frequency(self, index: Index) -> None:
        assert index.doc_frequency("nolan") == 3
        assert index.doc_frequency("nonexistentterm") == 0

    def test_stats_shape(self, index: Index) -> None:
        stats = index.stats()
        assert stats["numberOfDocuments"] == 6
        assert "title" in stats["fields"]
        assert stats["postings"] > 0


class TestLexicon:
    def test_sorted_lexicon(self, index: Index) -> None:
        lexicon = index.lexicon()
        assert lexicon == sorted(lexicon)

    def test_surface_terms_map_to_stems(self, index: Index) -> None:
        # "running" is not in this corpus, but "steals"/"steal" demonstrates the mapping:
        assert index.term_for_surface("dreams") == "dream"
        assert index.term_for_surface("nothing-here") is None

    def test_surfaces_by_length_cover_lexicon(self, index: Index) -> None:
        buckets = index.surfaces_by_length()
        total = sum(len(values) for values in buckets.values())
        assert total == len(index.surface_lexicon())

    def test_lexicon_invalidated_on_write(self, index: Index) -> None:
        before = index.lexicon()
        index.add_documents([{"id": "zzz", "title": "Quantumquil"}])
        after = index.lexicon()
        assert "quantumquil" in after and "quantumquil" not in before


class TestSchema:
    def test_infers_fields_when_none_configured(self) -> None:
        index = Index(IndexSettings(uid="infer"))
        index.add_documents(
            [{"id": "1", "title": "Hello", "views": 10, "tags": ["a", "b"], "live": True}]
        )
        fields = index.settings.fields
        assert fields["title"].searchable
        assert fields["views"].filterable and fields["views"].sortable
        assert fields["tags"].facet
        assert fields["live"].weight == 0.0

    def test_numbers_and_lists_are_indexed(self, index: Index) -> None:
        assert index.doc_frequency("2014") >= 1
        assert index.doc_frequency("fiction") >= 1

    def test_nested_field_indexing(self) -> None:
        settings = IndexSettings(uid="nested", fields={"author.name": FieldSpec("author.name")})
        index = Index(settings)
        index.add_documents([{"id": "1", "author": {"name": "Ursula Le Guin"}}])
        assert index.doc_frequency("ursula") == 1

    def test_state_roundtrip(self, index: Index) -> None:
        state = index.to_state()
        restored = Index.from_state(state)
        assert restored.num_docs == index.num_docs
        assert restored.settings.fields["title"].weight == 8.0
        assert restored.get_document("dune") == index.get_document("dune")

    def test_duplicate_uid_guard(self) -> None:
        with pytest.raises(SettingsError):
            Index(IndexSettings(uid=""))
