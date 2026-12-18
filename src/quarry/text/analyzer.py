"""Unicode-aware analysis: folding, tokenisation, positions, stop words.

The analyser is the contract between indexing and querying: whatever transformation is
applied to a document must be applied identically to a query, otherwise recall breaks in
ways that are invisible until users complain. Everything here is therefore used by both
sides of the engine.

Design notes
------------
* **Folding** removes accents via NFKD + combining-mark removal, then casefolds. This is
  what makes ``Café`` match ``cafe`` without a per-language table.
* **Positions** count *all* tokens, including stop words that were dropped, so phrase
  queries and proximity scoring still see the real gaps between surviving terms.
* **CJK** has no spaces, so a run of ideographs is indexed as unigrams *and* bigrams:
  unigrams give recall, bigrams give precision.
* Offsets always refer to the original string, which is what highlighting needs.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from quarry.text.stemmer import fold_suffixes

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_CJK_RE = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")

ENGLISH_STOP_WORDS: frozenset[str] = frozenset(
    """a about above after again against all am an and any are as at be because been
    before being below between both but by can could did do does doing down during each
    few for from further had has have having he her here hers herself him himself his how
    i if in into is it its itself just me more most my myself no nor not of off on once
    only or other our ours ourselves out over own same she should so some such than that
    the their theirs them themselves then there these they this those through to too
    under until up very was we were what when where which while who whom why will with
    would you your yours yourself yourselves""".split()
)


def fold(text: str) -> str:
    """Casefold and strip diacritics: ``Résumé`` -> ``resume``."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold()


@dataclass(frozen=True, slots=True)
class Token:
    """An indexed term plus everything needed to locate it in the source text."""

    term: str
    position: int
    start: int
    end: int
    raw: str


class Analyzer:
    """Turns text into index terms. Shared by the indexer and the query parser."""

    def __init__(
        self,
        *,
        stop_words: frozenset[str] | None = ENGLISH_STOP_WORDS,
        stemming: bool = True,
        min_length: int = 1,
    ) -> None:
        self.stop_words = frozenset(stop_words or ())
        self.stemming = stemming
        self.min_length = min_length

    # -- public API ---------------------------------------------------------
    def analyze(self, text: str, *, drop_stop_words: bool = True) -> list[Token]:
        """Tokenise ``text`` into positions terms. Offsets refer to ``text``."""
        if not text:
            return []
        out: list[Token] = []
        position = 0
        for match in _TOKEN_RE.finditer(text):
            raw = match.group(0)
            piece = fold(raw)
            if not piece:
                continue
            if _CJK_RE.search(piece):
                for _start, _end, term in self._cjk_terms(piece):
                    pos = position
                    position += 1
                    out.append(
                        Token(
                            term=term, position=pos, start=match.start(), end=match.end(), raw=raw
                        )
                    )
                continue
            term = fold_suffixes(piece) if self.stemming else piece
            if len(term) < self.min_length:
                position += 1
                continue
            is_stop = piece in self.stop_words
            pos = position
            position += 1
            if is_stop and drop_stop_words:
                continue
            out.append(
                Token(term=term, position=pos, start=match.start(), end=match.end(), raw=raw)
            )
        return out

    def terms(self, text: str, *, drop_stop_words: bool = True) -> list[str]:
        return [t.term for t in self.analyze(text, drop_stop_words=drop_stop_words)]

    def is_stop_word(self, token: str) -> bool:
        return fold(token) in self.stop_words

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _cjk_terms(piece: str) -> list[tuple[int, int, str]]:
        chars = [ch for ch in piece if _CJK_RE.match(ch)]
        terms: list[tuple[int, int, str]] = []
        for index, ch in enumerate(chars):
            terms.append((index, index + 1, ch))
            if index + 1 < len(chars):
                terms.append((index, index + 2, ch + chars[index + 1]))
        return terms
