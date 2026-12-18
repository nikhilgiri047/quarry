"""Search execution: matching, BM25F scoring, ranking rules, facets, highlighting.

The pipeline, in order:

1. parse the box text into clauses (terms, phrases, field scopes, negations)
2. expand each term (exact / prefix / typo / synonym) and collect candidate documents
3. intersect clauses (falling back to union when nothing matches everything)
4. apply the typed filter AST and explicit exclusions
5. score with BM25F, then rank with the configured rule pipeline
6. compute facets over the *whole* match set, paginate, highlight, explain

Ranking is a tuple comparison rather than a single number: that is how typo-free results
stay above typo matches no matter how strong the BM25F score of the typo match is. A
single float would silently mix two different questions ("is this the word the user
meant?" and "how well does this document discuss it?").
"""

from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

from quarry.index.engine import Index
from quarry.query.filters import Node, field_value
from quarry.query.parser import Clause, parse_query
from quarry.search.expander import Expander, TermExpansion
from quarry.search.highlight import highlight
from quarry.text.analyzer import fold

K1 = 1.2
MAX_LIMIT = 100
MAX_FACET_VALUES = 20
DEFAULT_HIGHLIGHT_FIELDS = 3


@dataclass(slots=True)
class PreparedClause:
    clause: Clause
    terms: list[str]
    expansions: list[list[TermExpansion]]
    doc_ids: set[int]


@dataclass(slots=True)
class ClauseMatch:
    query_term: str
    expansion: TermExpansion
    field_id: int
    positions: list[int]
    score: float


@dataclass(slots=True)
class Hit:
    doc_id: int
    score: float
    typo: int
    words: int
    proximity: int
    attribute: int
    exactness: int
    matches: list[ClauseMatch]


@dataclass(slots=True)
class SearchResult:
    hits: list[dict[str, Any]]
    total: int
    offset: int
    limit: int
    facets: dict[str, dict[str, int]]
    facet_stats: dict[str, dict[str, float]]
    processing_ms: float
    query: str
    expansions: dict[str, list[dict[str, Any]]]
    fallback: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "hits": self.hits,
            "total": self.total,
            "offset": self.offset,
            "limit": self.limit,
            "facets": self.facets,
            "facetStats": self.facet_stats,
            "processingTimeMs": round(self.processing_ms, 3),
            "expansions": self.expansions,
            "fallback": self.fallback,
        }


class Searcher:
    def __init__(self, index: Index) -> None:
        self.index = index
        self.settings = index.settings
        self.analyzer = index.settings.analyzer()
        self.expander = Expander(index)

    # -- entry point --------------------------------------------------------
    def search(
        self,
        query: str = "",
        *,
        filter_node: Node | None = None,
        facets: list[str] | None = None,
        sort: list[tuple[str, bool]] | None = None,
        limit: int = 20,
        offset: int = 0,
        attributes_to_retrieve: list[str] | None = None,
        attributes_to_highlight: list[str] | None = None,
        typo_tolerance: bool = True,
        prefix: bool = True,
        explain: bool = False,
        max_facet_values: int = MAX_FACET_VALUES,
    ) -> SearchResult:
        started = time.perf_counter()
        limit = max(1, min(limit, MAX_LIMIT))
        offset = max(0, offset)

        clauses = parse_query(query)
        prepared = self._prepare(clauses, prefix=prefix, typo=typo_tolerance)
        negatives = self._negative_docs(clauses)

        candidates = self._candidates(prepared, negatives, filter_node)
        fallback = bool(prepared) and len(prepared) > 1 and not self._intersects(prepared)

        if prepared:
            hits = [hit for doc_id in candidates if (hit := self._score(doc_id, prepared))]
        else:
            # Browsing: no query text, so every (filtered) document matches with a
            # neutral score. Facets and sorting still apply - that is what makes an
            # empty search box a usable catalog browser.
            hits = [Hit(doc_id, 0.0, 0, 0, 0, 0, 0, []) for doc_id in candidates]
        hits.sort(key=self._ranking_key)

        total = len(hits)
        if sort:
            hits = self._apply_sort(hits, sort)

        matched_ids = {hit.doc_id for hit in hits}
        # When no facets parameter is given, default to all facetable fields
        if facets is None:
            facet_fields = list(self.settings.facet_names())
        else:
            facet_fields = [f for f in facets if f in self.settings.facet_names()]
        facet_values, facet_stats = self._facets(matched_ids, facet_fields, max_facet_values)

        highlight_fields = attributes_to_highlight
        if highlight_fields is None:
            highlight_fields = self._default_highlight_fields()

        page = hits[offset : offset + limit]
        formatted = [
            self._hit_to_dict(hit, attributes_to_retrieve, highlight_fields, explain)
            for hit in page
        ]

        return SearchResult(
            hits=formatted,
            total=total,
            offset=offset,
            limit=limit,
            facets=facet_values,
            facet_stats=facet_stats,
            processing_ms=(time.perf_counter() - started) * 1000,
            query=query,
            expansions=self._expand_summary(prepared),
            fallback=fallback,
        )

    def suggest(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        """Autocomplete for the word being typed, plus typo corrections.

        Returns full suggestions (the earlier words of the query preserved) so the UI can
        replace the whole box, not just append a word.
        """
        from bisect import bisect_left

        text = (query or "").strip()
        limit = max(1, min(limit, 20))
        if not text:
            popular = sorted(self.index.lexicon(), key=lambda term: -self.index.doc_frequency(term))
            return [
                {"value": term, "term": term, "distance": 0, "type": "popular"}
                for term in popular[:limit]
            ]

        parts = text.split()
        head = " ".join(parts[:-1])
        last = fold(parts[-1]) if parts else ""
        prefix_text = f"{head} " if head else ""

        lexicon = self.index.surface_lexicon()
        start = bisect_left(lexicon, last)
        completions: list[dict[str, Any]] = []
        for position in range(start, len(lexicon)):
            surface = lexicon[position]
            if not surface.startswith(last):
                break
            if surface == last:
                continue
            completions.append(
                {
                    "value": f"{prefix_text}{surface}",
                    "term": self.index.term_for_surface(surface),
                    "distance": 0,
                    "type": "prefix",
                }
            )
            if len(completions) >= limit:
                break
        if completions:
            return completions

        corrections: list[dict[str, Any]] = []
        for expansion in self.expander.expand(last, typo=True)[:limit]:
            if expansion.term == last:
                continue
            surface = expansion.term
            corrections.append(
                {
                    "value": f"{prefix_text}{surface}",
                    "term": expansion.term,
                    "distance": expansion.distance,
                    "type": "correction",
                }
            )
        return corrections

    # -- preparation --------------------------------------------------------
    def _field_ids(self, name: str | None) -> set[int] | None:
        if not name:
            return None
        if name not in self.settings.fields:
            return set()
        return {self.settings.field_id(name)}

    def _prepare(self, clauses: list[Clause], *, prefix: bool, typo: bool) -> list[PreparedClause]:
        positive = [c for c in clauses if not c.negated]
        prepared: list[PreparedClause] = []
        for index, clause in enumerate(positive):
            is_last_clause = index == len(positive) - 1
            tokens = self.analyzer.analyze(clause.text)
            terms = [token.term for token in tokens]
            surfaces = [fold(token.raw) for token in tokens]
            if not terms:
                continue
            field_ids = self._field_ids(clause.field)
            expansions: list[list[TermExpansion]] = []
            term_docs: list[set[int]] = []
            for term_index, term in enumerate(terms):
                is_last_term = term_index == len(terms) - 1
                expanded = self.expander.expand(
                    term,
                    surface=surfaces[term_index],
                    prefix=prefix and is_last_clause and is_last_term and not clause.phrase,
                    typo=typo and not clause.phrase,
                )
                expansions.append(expanded)
                docs: set[int] = set()
                for expansion in expanded:
                    for doc_id, fields in self.index.postings_for(expansion.term).items():
                        if field_ids is not None and not (field_ids & set(fields)):
                            continue
                        docs.add(doc_id)
                term_docs.append(docs)

            if clause.phrase:
                doc_ids = self._phrase_docs(terms, field_ids)
            elif term_docs:
                doc_ids = set.intersection(*term_docs) if len(term_docs) > 1 else term_docs[0]
            else:
                doc_ids = set()

            prepared.append(
                PreparedClause(clause=clause, terms=terms, expansions=expansions, doc_ids=doc_ids)
            )
        return prepared

    def _negative_docs(self, clauses: list[Clause]) -> set[int]:
        excluded: set[int] = set()
        for clause in clauses:
            if not clause.negated:
                continue
            for term in self.analyzer.terms(clause.text):
                for expansion in self.expander.expand(term, prefix=False, typo=True):
                    excluded |= set(self.index.postings_for(expansion.term))
        return excluded

    def _candidates(
        self, prepared: list[PreparedClause], negatives: set[int], filter_node: Node | None
    ) -> set[int]:
        if prepared:
            docs = prepared[0].doc_ids
            for item in prepared[1:]:
                docs = docs & item.doc_ids
            if not docs and len(prepared) > 1:
                docs = set().union(*(item.doc_ids for item in prepared))
        else:
            docs = self.index.doc_ids()

        if not negatives and filter_node is None:
            return docs

        kept: set[int] = set()
        for doc_id in docs:
            if doc_id in negatives:
                continue
            document = self.index.document_by_id(doc_id)
            if document is None:
                continue
            if filter_node is not None and not filter_node.matches(document):
                continue
            kept.add(doc_id)
        return kept

    def _intersects(self, prepared: list[PreparedClause]) -> bool:
        docs = prepared[0].doc_ids
        for item in prepared[1:]:
            docs = docs & item.doc_ids
            if not docs:
                return False
        return bool(docs)

    def _phrase_docs(self, terms: list[str], field_ids: set[int] | None) -> set[int]:
        if not terms:
            return set()
        if len(terms) == 1:
            return set(self.index.postings_for(terms[0]))
        first, rest = terms[0], terms[1:]
        found: set[int] = set()
        for doc_id, fields in self.index.postings_for(first).items():
            for field_id, positions in fields.items():
                if field_ids is not None and field_id not in field_ids:
                    continue
                for position in positions:
                    if self._sequence_present(rest, doc_id, field_id, position + 1):
                        found.add(doc_id)
                        break
        return found

    def _sequence_present(self, terms: list[str], doc_id: int, field_id: int, start: int) -> bool:
        for offset, term in enumerate(terms):
            fields = self.index.postings_for(term).get(doc_id)
            if not fields:
                return False
            positions = fields.get(field_id)
            if not positions or (start + offset) not in positions:
                return False
        return True

    # -- scoring ------------------------------------------------------------
    def _score(self, doc_id: int, prepared: list[PreparedClause]) -> Hit | None:
        total = 0.0
        typo = 0
        words = 0
        exactness = 0
        attribute = 10**6
        position_lists: list[list[int]] = []
        matches: list[ClauseMatch] = []

        for item in prepared:
            if item.clause.phrase and item.doc_ids and doc_id not in item.doc_ids:
                continue
            field_ids = self._field_ids(item.clause.field)
            best: tuple[float, TermExpansion, str, int, list[int]] | None = None
            for term, expansions in zip(item.terms, item.expansions, strict=True):
                for expansion in expansions:
                    scored = self._bm25f(doc_id, expansion, field_ids)
                    if scored is None:
                        continue
                    score, field_id, positions = scored
                    if best is None or score > best[0]:
                        best = (score, expansion, term, field_id, positions)
            if best is None:
                continue

            score, expansion, term, field_id, positions = best
            total += score
            words += 1
            typo += expansion.distance
            if expansion.distance == 0 and not expansion.prefix:
                exactness += 1
            spec = self.settings.field_by_id(field_id)
            if spec is not None:
                attribute = min(attribute, self.settings.attribute_rank(spec.name))
            position_lists.append(positions)
            matches.append(
                ClauseMatch(
                    query_term=term,
                    expansion=expansion,
                    field_id=field_id,
                    positions=positions,
                    score=score,
                )
            )

        if not matches:
            return None
        proximity = self._proximity(position_lists) if len(position_lists) > 1 else 0
        return Hit(
            doc_id=doc_id,
            score=total,
            typo=typo,
            words=words,
            proximity=proximity,
            attribute=attribute if attribute != 10**6 else 0,
            exactness=exactness,
            matches=matches,
        )

    def _bm25f(
        self, doc_id: int, expansion: TermExpansion, field_ids: set[int] | None
    ) -> tuple[float, int, list[int]] | None:
        """BM25F: normalise tf per *its own* field, weight, sum, saturate once."""
        fields = self.index.postings_for(expansion.term).get(doc_id)
        if not fields:
            return None

        tf_sum = 0.0
        best_field: int | None = None
        best_contribution = -1.0
        best_positions: list[int] = []
        for field_id, positions in fields.items():
            if field_ids is not None and field_id not in field_ids:
                continue
            spec = self.settings.field_by_id(field_id)
            if spec is None or spec.weight <= 0:
                continue
            average = self.index.avg_field_length(field_id)
            length = self.index.field_length(doc_id, field_id)
            normaliser = (1.0 - spec.b) + spec.b * (length / average if average > 0 else 1.0)
            if normaliser <= 0:
                normaliser = 1.0
            contribution = spec.weight * len(positions) / normaliser
            tf_sum += contribution
            if contribution > best_contribution:
                best_contribution = contribution
                best_field = field_id
                best_positions = positions

        if best_field is None or tf_sum <= 0:
            return None

        docs = self.index.num_docs
        df = expansion.document_frequency or 1
        idf = math.log(1.0 + (docs - df + 0.5) / (df + 0.5))
        saturation = tf_sum * (K1 + 1.0) / (K1 + tf_sum)
        return idf * saturation * expansion.weight, best_field, best_positions

    @staticmethod
    def _proximity(position_lists: list[list[int]]) -> int:
        """Smallest window containing a hit for every clause; 1 means adjacent words."""
        entries = sorted(
            (pos, idx) for idx, positions in enumerate(position_lists) for pos in positions
        )
        if not entries or len(position_lists) < 2:
            return 0
        window: Counter[int] = Counter()
        have = 0
        best = 10**9
        left = 0
        for position, clause_index in entries:
            window[clause_index] += 1
            if window[clause_index] == 1:
                have += 1
            while have == len(position_lists):
                span = position - entries[left][0]
                if span < best:
                    best = span
                left_index = entries[left][1]
                window[left_index] -= 1
                if window[left_index] == 0:
                    have -= 1
                left += 1
        return best if best != 10**9 else 10**6

    def _ranking_key(self, hit: Hit) -> tuple:
        key: list[float] = []
        for rule in self.settings.ranking_rules:
            if rule == "typo":
                key.append(hit.typo)
            elif rule == "words":
                key.append(-hit.words)
            elif rule == "proximity":
                key.append(hit.proximity)
            elif rule == "attribute":
                key.append(hit.attribute)
            elif rule == "exactness":
                key.append(-hit.exactness)
            elif rule == "score":
                key.append(-round(hit.score, 9))
        return (*key, -round(hit.score, 9), hit.doc_id)

    # -- sorting ------------------------------------------------------------
    def _apply_sort(self, hits: list[Hit], specs: list[tuple[str, bool]]) -> list[Hit]:
        ordered = hits
        for field_name, descending in reversed(specs):

            def value(hit: Hit, field: str = field_name) -> Any:
                document = self.index.document_by_id(hit.doc_id) or {}
                return field_value(document, field)

            present = [hit for hit in ordered if value(hit) is not None]
            missing = [hit for hit in ordered if value(hit) is None]
            present.sort(key=lambda hit: _sortable(value(hit)), reverse=descending)
            ordered = present + missing
        return ordered

    # -- facets -------------------------------------------------------------
    def _facets(
        self, doc_ids: set[int], fields: list[str], max_values: int
    ) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, float]]]:
        values: dict[str, dict[str, int]] = {}
        stats: dict[str, dict[str, float]] = {}
        for name in fields:
            counter: Counter[str] = Counter()
            numbers: list[float] = []
            for doc_id in doc_ids:
                document = self.index.document_by_id(doc_id) or {}
                raw = field_value(document, name)
                items = raw if isinstance(raw, (list, tuple)) else [raw]
                for item in items:
                    if item is None or isinstance(item, (dict,)):
                        continue
                    if isinstance(item, bool):
                        key = "true" if item else "false"
                    elif isinstance(item, float):
                        key = f"{item:g}"
                        numbers.append(item)
                    elif isinstance(item, int):
                        key = str(item)
                        numbers.append(float(item))
                    else:
                        key = str(item)
                    counter[key] += 1
            ordered = dict(
                sorted(counter.items(), key=lambda pair: (-pair[1], pair[0]))[:max_values]
            )
            values[name] = ordered
            if numbers:
                stats[name] = {
                    "min": round(min(numbers), 4),
                    "max": round(max(numbers), 4),
                    "avg": round(sum(numbers) / len(numbers), 4),
                }
        return values, stats

    # -- output -------------------------------------------------------------
    def _default_highlight_fields(self) -> list[str]:
        fields = [spec for spec in self.settings.searchable() if spec.weight > 0]
        fields.sort(key=lambda spec: -spec.weight)
        return [spec.name for spec in fields[:DEFAULT_HIGHLIGHT_FIELDS]]

    def _hit_to_dict(
        self,
        hit: Hit,
        attributes_to_retrieve: list[str] | None,
        highlight_fields: list[str],
        explain: bool,
    ) -> dict[str, Any]:
        document = self.index.document_by_id(hit.doc_id) or {}
        primary_key = self.index.document_pk(hit.doc_id)

        if attributes_to_retrieve is None:
            payload = dict(document)
        else:
            payload = {key: document[key] for key in attributes_to_retrieve if key in document}
            if self.settings.primary_key in document:
                payload.setdefault(self.settings.primary_key, document[self.settings.primary_key])

        matched_terms = {match.expansion.term for match in hit.matches}
        formatted: dict[str, str] = {}
        for name in highlight_fields:
            value = document.get(name)
            if isinstance(value, str) and value:
                formatted[name] = highlight(value, self.analyzer, matched_terms).html

        result: dict[str, Any] = {
            "primaryKey": primary_key,
            "document": payload,
            "rankingScore": round(hit.score, 6),
            "matches": self._match_descriptions(hit),
        }
        if formatted:
            result["formatted"] = formatted
        if explain:
            result["explain"] = {
                "score": round(hit.score, 6),
                "typos": hit.typo,
                "matchedWords": hit.words,
                "proximity": hit.proximity,
                "attributeRank": hit.attribute,
                "exactMatches": hit.exactness,
                "contributions": [
                    {
                        "queryTerm": match.query_term,
                        "matchedTerm": match.expansion.term,
                        "distance": match.expansion.distance,
                        "score": round(match.score, 6),
                    }
                    for match in hit.matches
                ],
            }
        return result

    def _match_descriptions(self, hit: Hit) -> list[dict[str, Any]]:
        described: list[dict[str, Any]] = []
        for match in hit.matches:
            spec = self.settings.field_by_id(match.field_id)
            described.append(
                {
                    "term": match.query_term,
                    "matchedTerm": match.expansion.term,
                    "distance": match.expansion.distance,
                    "prefix": match.expansion.prefix,
                    "field": spec.name if spec else None,
                    "typos": match.expansion.distance,
                }
            )
        return described

    def _expand_summary(self, prepared: list[PreparedClause]) -> dict[str, list[dict[str, Any]]]:
        summary: dict[str, list[dict[str, Any]]] = {}
        for item in prepared:
            for term, expansions in zip(item.terms, item.expansions, strict=True):
                notable = [e for e in expansions if e.term != term or e.distance > 0 or e.prefix]
                if notable:
                    summary[term] = [e.to_dict() for e in expansions[:8]]
        return summary


def _sortable(value: Any) -> tuple[int, Any]:
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (0, float(value))
    return (1, str(value).casefold())
