"""Turning one query word into the indexed terms it should match.

Three expansions, in decreasing priority:

1. **exact** - the word is in the dictionary;
2. **prefix** - the word is the beginning of an indexed term (only for the token being
   typed, which is why search feels instant while you type);
3. **typo** - Damerau-Levenshtein within the length-dependent budget, using a sorted
   dictionary plus length bucketing so we touch a few hundred candidates, not the whole
   vocabulary.

Every expansion carries a weight so ranking can prefer the term the user probably meant;
the first-character penalty from :mod:`quarry.text.typo` is already part of its distance.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

from quarry.index.engine import Index
from quarry.text.typo import distance, edit_weight, prefix_distance

MAX_EXPANSIONS = 24
SYNONYM_WEIGHT = 0.9


@dataclass(frozen=True, slots=True)
class TermExpansion:
    term: str
    distance: int
    prefix: bool
    weight: float
    document_frequency: int

    def to_dict(self) -> dict[str, object]:
        return {
            "term": self.term,
            "distance": self.distance,
            "prefix": self.prefix,
            "documentFrequency": self.document_frequency,
        }


class Expander:
    def __init__(self, index: Index, max_expansions: int = MAX_EXPANSIONS) -> None:
        self.index = index
        self.max_expansions = max_expansions

    def expand(
        self,
        term: str,
        *,
        surface: str | None = None,
        prefix: bool = False,
        typo: bool = True,
        synonyms: bool = True,
    ) -> list[TermExpansion]:
        """Expand ``term`` (the stemmed form) using ``surface`` for fuzzy matching.

        ``surface`` is what the user typed before stemming. Exact lookups use the stem
        because that is what is indexed; prefix and typo matching use the surface because
        that is what was actually typed.
        """
        term = term.casefold()
        if not term:
            return []
        probe = (surface or term).casefold()

        found: dict[str, TermExpansion] = {}

        def add(expansion: TermExpansion) -> None:
            existing = found.get(expansion.term)
            if (
                existing is None
                or expansion.distance < existing.distance
                or (expansion.distance == existing.distance and not expansion.prefix)
            ):
                found[expansion.term] = expansion

        df = self.index.doc_frequency(term)
        if df:
            add(TermExpansion(term, 0, False, 1.0, df))

        if prefix:
            for candidate in self._prefix_candidates(probe):
                if candidate == term:
                    continue
                add(TermExpansion(candidate, 0, True, 0.95, self.index.doc_frequency(candidate)))

        if typo:
            for candidate, cost in self._typo_candidates(probe, allow_prefix=prefix):
                add(
                    TermExpansion(
                        candidate,
                        cost,
                        False,
                        edit_weight(cost) * (0.9 if prefix else 1.0),
                        self.index.doc_frequency(candidate),
                    )
                )

        if synonyms:
            for synonym in self.index.settings.synonyms.get(term, ()):
                # Synonyms are written the way a human writes them; they must be analysed
                # (stemmed) exactly like document text before looking them up.
                for synonym_term in self._synonym_terms(synonym):
                    synonym_df = self.index.doc_frequency(synonym_term)
                    if synonym_df:
                        add(
                            TermExpansion(
                                synonym_term, 0, False, SYNONYM_WEIGHT, synonym_df
                            )
                        )

        expansions = sorted(
            found.values(),
            key=lambda e: (e.distance, e.prefix, -e.document_frequency, e.term),
        )
        return expansions[: self.max_expansions]

    def _synonym_terms(self, synonym: str) -> list[str]:
        analyzer = self.index.settings.analyzer()
        return analyzer.terms(synonym) or [synonym.casefold()]

    # -- candidate generation ----------------------------------------------
    def _prefix_candidates(self, probe: str) -> list[str]:
        """Indexed terms whose *surface* word starts with what is being typed."""
        lexicon = self.index.surface_lexicon()
        start = bisect_left(lexicon, probe)
        out: list[str] = []
        for position in range(start, len(lexicon)):
            surface = lexicon[position]
            if not surface.startswith(probe):
                break
            term = self.index.term_for_surface(surface)
            if term and term not in out:
                out.append(term)
            if len(out) >= self.max_expansions:
                break
        return out

    def _typo_candidates(self, term: str, *, allow_prefix: bool) -> list[tuple[str, int]]:
        budget = self.index.settings.typo.budget(term)
        if budget <= 0:
            return []
        buckets = self.index.surfaces_by_length()
        out: list[tuple[str, int]] = []
        best: dict[str, int] = {}
        first = term[0]
        seen: set[str] = set()
        for length in range(max(1, len(term) - budget), len(term) + budget + 1):
            for candidate in buckets.get(length, ()):
                if candidate == term or candidate in seen:
                    continue
                # A different first character already costs 2 edits, so it can only
                # match when the budget allows it.
                if budget < 2 and candidate[0] != first:
                    continue
                # Prefix matching only applies when the candidate actually extends what
                # is being typed. For a candidate of the same length the query is not a
                # prefix of it, and matching "only the beginning" would accept words that
                # differ later on (``dream`` would match ``drama``), so use the whole-word
                # distance there.
                cost = distance(term, candidate, budget)
                if allow_prefix and len(candidate) > len(term):
                    # The last word may still be mid-typing, so a fuzzy match against the
                    # start of a longer term is allowed; take whichever is closer.
                    cost = min(prefix_distance(term, candidate, budget), cost)
                indexed = self.index.term_for_surface(candidate)
                if indexed is None or not self.index.doc_frequency(indexed):
                    continue
                if cost <= budget:
                    seen.add(candidate)
                    previous = best.get(indexed)
                    if previous is None or cost < previous:
                        best[indexed] = cost
                        out.append((indexed, cost))
        unique: dict[str, int] = {}
        for indexed, cost in out:
            if indexed not in unique or cost < unique[indexed]:
                unique[indexed] = cost
        pairs = sorted(
            unique.items(), key=lambda pair: (pair[1], -self.index.doc_frequency(pair[0]), pair[0])
        )
        return pairs[: self.max_expansions * 2]
