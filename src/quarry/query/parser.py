"""Parsing the user-facing search box into clauses.

Supported syntax (all optional, all combinable):

``solar``                  a term
``"solar wind"``           a phrase - terms must be adjacent
``title:battery``          restrict a clause to one field
``-draft``                 exclude documents containing the term
``status:active``          filters are separate; a colon is a search-time field scope
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_CLAUSES = 16
_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


class QueryError(ValueError):
    """The search query could not be parsed."""


@dataclass(frozen=True, slots=True)
class Clause:
    text: str
    phrase: bool = False
    field: str | None = None
    negated: bool = False


def _split_field(token: str) -> tuple[str | None, str]:
    if ":" not in token:
        return None, token
    candidate, rest = token.split(":", 1)
    if candidate and _FIELD_RE.match(candidate) and rest:
        return candidate, rest
    return None, token


def parse_query(raw: str) -> list[Clause]:
    if not raw:
        return []
    clauses: list[Clause] = []
    buffer: list[str] = []
    in_quotes = False
    index = 0
    text = raw.strip()

    def flush() -> None:
        if buffer:
            token = "".join(buffer).strip()
            buffer.clear()
            if token:
                _add_token(clauses, token, phrase=False)

    while index < len(text):
        ch = text[index]
        if ch == '"':
            if in_quotes:
                phrase = "".join(buffer).strip()
                buffer.clear()
                in_quotes = False
                if phrase:
                    _add_token(clauses, phrase, phrase=True)
            else:
                flush()
                in_quotes = True
            index += 1
            continue
        if ch.isspace() and not in_quotes:
            flush()
            index += 1
            continue
        buffer.append(ch)
        index += 1
    flush()

    if len(clauses) > MAX_CLAUSES:
        raise QueryError(f"query has too many clauses (max {MAX_CLAUSES})")
    return [c for c in clauses if c.text]


def _add_token(clauses: list[Clause], token: str, *, phrase: bool) -> None:
    negated = token.startswith("-") and len(token) > 1
    if negated:
        token = token[1:]
    field_name, rest = _split_field(token)
    if not rest and not phrase:
        return
    clauses.append(Clause(text=rest, phrase=phrase, field=field_name, negated=negated))
