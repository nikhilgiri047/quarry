"""The inverted index: documents in, postings out.

Architecture in one paragraph: a document is analysed per searchable field and stored as
``term -> doc_id -> field_id -> [positions]``. Storing *positions* (not just frequencies)
is what makes phrase queries and proximity ranking possible; storing them keyed by field
is what makes BM25F and attribute ranking possible. Deleting a document is O(its terms)
because each document remembers which terms it contributed, and updates re-index in
place. The index is a pure function of (documents, settings), so it can always be rebuilt
from the durable store - which is exactly what recovery does.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from quarry.index.settings import FieldSpec, IndexSettings, SettingsError
from quarry.text.analyzer import Analyzer, fold


class Index:
    """In-memory inverted index for one collection of documents."""

    def __init__(self, settings: IndexSettings) -> None:
        if not settings.uid:
            raise SettingsError("index uid is required")
        self.settings = settings
        self._analyzer: Analyzer = settings.analyzer()

        self._docs: dict[int, dict[str, Any]] = {}
        self._pk_to_id: dict[str, int] = {}
        self._id_to_pk: dict[int, str] = {}
        self._next_id = 1

        # term -> doc_id -> field_id -> positions
        self._terms: dict[str, dict[int, dict[int, list[int]]]] = {}
        # doc_id -> term -> field ids (kept so deletion is cheap)
        self._doc_terms: dict[int, dict[str, set[int]]] = {}
        # doc_id -> field_id -> token count
        self._field_lengths: dict[int, dict[int, int]] = {}
        self._field_total: dict[int, int] = {}
        self._field_docs: Counter[int] = Counter()

        # Surface form -> indexed (stemmed) term. Prefix and typo matching must see the
        # words a user actually types: stemming "stauts" to "staut" would otherwise make
        # the typo unmatchable against the indexed term "status".
        self._surface_to_term: dict[str, str] = {}

        self._lexicon: list[str] | None = None
        self._by_length: dict[int, list[str]] | None = None
        self._surface_lexicon: list[str] | None = None
        self._surface_by_length: dict[int, list[str]] | None = None

    # -- lifecycle ----------------------------------------------------------
    @classmethod
    def create(cls, uid: str, **settings_kwargs: Any) -> Index:
        return cls(IndexSettings(uid=uid, **settings_kwargs))

    def rebuild_analyzer(self) -> None:
        self._analyzer = self.settings.analyzer()

    def clear(self) -> None:
        self._docs.clear()
        self._pk_to_id.clear()
        self._id_to_pk.clear()
        self._terms.clear()
        self._doc_terms.clear()
        self._field_lengths.clear()
        self._field_total.clear()
        self._field_docs.clear()
        self._next_id = 1
        self._invalidate_lexicon()

    # -- documents ----------------------------------------------------------
    def add_documents(self, documents: Iterable[dict[str, Any]]) -> list[tuple[str, bool]]:
        """Upsert documents. Returns ``(primary_key, created)`` per document."""
        batch = list(documents)
        if not batch:
            return []
        if not self.settings.fields:
            self.settings.infer_fields(batch)
        self.rebuild_analyzer()

        results: list[tuple[str, bool]] = []
        for doc in batch:
            if not isinstance(doc, dict):
                raise SettingsError("each document must be a JSON object")
            pk = self._primary_key(doc)
            existing = self._pk_to_id.get(pk)
            if existing is not None:
                self._unindex(existing)
                self._docs[existing] = doc
                self._index(existing, doc)
                results.append((pk, False))
            else:
                doc_id = self._next_id
                self._next_id += 1
                self._docs[doc_id] = doc
                self._pk_to_id[pk] = doc_id
                self._id_to_pk[doc_id] = pk
                self._index(doc_id, doc)
                results.append((pk, True))
        self._invalidate_lexicon()
        return results

    def delete_document(self, pk: str) -> bool:
        doc_id = self._pk_to_id.pop(pk, None)
        if doc_id is None:
            return False
        self._id_to_pk.pop(doc_id, None)
        self._docs.pop(doc_id, None)
        self._unindex(doc_id)
        self._invalidate_lexicon()
        return True

    def doc_ids(self) -> set[int]:
        return set(self._docs)

    def document_by_id(self, doc_id: int) -> dict[str, Any] | None:
        return self._docs.get(doc_id)

    def document_pk(self, doc_id: int) -> str | None:
        return self._id_to_pk.get(doc_id)

    def get_document(self, pk: str) -> dict[str, Any] | None:
        doc_id = self._pk_to_id.get(pk)
        if doc_id is None:
            return None
        return self._docs.get(doc_id)

    def iter_documents(self, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        pks = list(self._id_to_pk.values())[offset : offset + limit]
        return [self._docs[self._pk_to_id[pk]] for pk in pks]

    # -- stats --------------------------------------------------------------
    @property
    def num_docs(self) -> int:
        return len(self._docs)

    @property
    def num_terms(self) -> int:
        return len(self._terms)

    def doc_frequency(self, term: str) -> int:
        return len(self._terms.get(term, ()))

    def avg_field_length(self, field_id: int) -> float:
        count = self._field_docs.get(field_id, 0)
        if not count:
            return 0.0
        return self._field_total.get(field_id, 0) / count

    def field_length(self, doc_id: int, field_id: int) -> int:
        return self._field_lengths.get(doc_id, {}).get(field_id, 0)

    def postings_for(self, term: str) -> dict[int, dict[int, list[int]]]:
        return self._terms.get(term, {})

    def stats(self) -> dict[str, Any]:
        return {
            "numberOfDocuments": self.num_docs,
            "numberOfTerms": self.num_terms,
            "fields": {
                name: {
                    "searchable": spec.searchable,
                    "weight": spec.weight,
                    "averageLength": round(self.avg_field_length(fid), 2),
                }
                for name, spec in self.settings.fields.items()
                for fid in [self.settings.field_id(name)]
            },
            "postings": sum(len(p) for p in self._terms.values()),
        }

    # -- lexicon ------------------------------------------------------------
    def lexicon(self) -> list[str]:
        """All indexed terms, sorted. Sorted order is what makes prefix search a bisect."""
        if self._lexicon is None:
            self._lexicon = sorted(self._terms)
        return self._lexicon

    def terms_by_length(self) -> dict[int, list[str]]:
        """Terms bucketed by length, for typo candidate generation."""
        if self._by_length is None:
            buckets: dict[int, list[str]] = {}
            for term in self.lexicon():
                buckets.setdefault(len(term), []).append(term)
            self._by_length = buckets
        return self._by_length

    def surface_lexicon(self) -> list[str]:
        """Every surface word seen at index time, sorted (prefix search source)."""
        if self._surface_lexicon is None:
            self._surface_lexicon = sorted(self._surface_to_term)
        return self._surface_lexicon

    def surfaces_by_length(self) -> dict[int, list[str]]:
        """Surface words bucketed by length (typo candidate source)."""
        if self._surface_by_length is None:
            buckets: dict[int, list[str]] = {}
            for surface in self.surface_lexicon():
                buckets.setdefault(len(surface), []).append(surface)
            self._surface_by_length = buckets
        return self._surface_by_length

    def term_for_surface(self, surface: str) -> str | None:
        return self._surface_to_term.get(surface)

    def _invalidate_lexicon(self) -> None:
        self._lexicon = None
        self._by_length = None
        self._surface_lexicon = None
        self._surface_by_length = None

    # -- serialisation ------------------------------------------------------
    def to_state(self) -> dict[str, Any]:
        """Documents + settings. The postings are derived data; recovery re-indexes."""
        return {
            "settings": self.settings.to_dict(),
            "documents": list(self._docs.values()),
        }

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> Index:
        settings = IndexSettings.from_dict(state.get("settings") or {})
        index = cls(settings)
        documents = state.get("documents") or []
        if documents:
            index.add_documents(documents)
        return index

    # -- internals ----------------------------------------------------------
    def _primary_key(self, doc: dict[str, Any]) -> str:
        key = doc.get(self.settings.primary_key)
        if key is None:
            raise SettingsError(f"document is missing primary key '{self.settings.primary_key}'")
        return str(key)

    def _index(self, doc_id: int, doc: dict[str, Any]) -> None:
        doc_terms: dict[str, set[int]] = {}
        field_lengths: dict[int, int] = {}
        for spec in self.settings.searchable():
            text = self._text_of(self._field_value(doc, spec.name))
            if not text:
                continue
            tokens = self._analyzer.analyze(text)
            if not tokens:
                continue
            field_id = self.settings.field_id(spec.name)
            length = tokens[-1].position + 1
            field_lengths[field_id] = length
            self._field_total[field_id] = self._field_total.get(field_id, 0) + length
            self._field_docs[field_id] += 1
            for token in tokens:
                fields = self._terms.setdefault(token.term, {}).setdefault(doc_id, {})
                fields.setdefault(field_id, []).append(token.position)
                doc_terms.setdefault(token.term, set()).add(field_id)
                surface = fold(token.raw)
                if surface and surface not in self._surface_to_term:
                    self._surface_to_term[surface] = token.term

        if field_lengths:
            self._field_lengths[doc_id] = field_lengths
        if doc_terms:
            self._doc_terms[doc_id] = doc_terms

    def _unindex(self, doc_id: int) -> None:
        for term in self._doc_terms.pop(doc_id, {}):
            postings = self._terms.get(term)
            if postings is None:
                continue
            postings.pop(doc_id, None)
            if not postings:
                self._terms.pop(term, None)
        for field_id, length in self._field_lengths.pop(doc_id, {}).items():
            self._field_total[field_id] = self._field_total.get(field_id, 0) - length
            self._field_docs[field_id] -= 1
            if self._field_docs[field_id] <= 0:
                self._field_docs.pop(field_id, None)

    @staticmethod
    def _field_value(doc: dict[str, Any], name: str) -> Any:
        if name in doc:
            return doc[name]
        current: Any = doc
        for part in name.split("."):
            if not isinstance(current, dict) or part not in current:
                return None
            current = current[part]
        return current

    @staticmethod
    def _text_of(value: Any) -> str:
        if value is None or isinstance(value, bool):
            return ""
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float)):
            return str(value)
        if isinstance(value, (list, tuple)):
            return " ".join(Index._text_of(item) for item in value if item is not None)
        return ""

    def field_specs_in_rank_order(self) -> list[FieldSpec]:
        return sorted(self.settings.fields.values(), key=lambda f: (-f.weight, f.name))
