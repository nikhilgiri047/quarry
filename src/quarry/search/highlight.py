"""Highlighting and snippet extraction.

We mark tokens whose *indexed term* was part of the match, which means a query for
``sola`` highlights ``solar`` (prefix match) and ``stauts`` highlights ``status`` (typo
match) - the behaviour users expect from a search box. Output is HTML-escaped before the
``<mark>`` tags are inserted, so a document can never inject markup.
"""

from __future__ import annotations

import html
from dataclasses import dataclass

from quarry.text.analyzer import Analyzer

DEFAULT_MAX_CHARS = 300
LEAD_IN = 60


@dataclass(slots=True)
class Fragment:
    html: str
    truncated: bool


def highlight(
    text: str,
    analyzer: Analyzer,
    terms: set[str],
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    tag: str = "mark",
) -> Fragment:
    if not text:
        return Fragment("", False)
    if not terms:
        return Fragment(html.escape(text), False)

    tokens = analyzer.analyze(text)
    matched = [i for i, token in enumerate(tokens) if token.term in terms]

    window_start = 0
    window_end = len(text)
    truncated_start = False
    truncated_end = False
    if matched and len(text) > max_chars:
        first = tokens[matched[0]]
        window_start = max(0, first.start - LEAD_IN)
        if window_start > 0:
            truncated_start = True
        window_end = min(len(text), window_start + max_chars)
        window_start = max(0, window_end - max_chars)
        if window_end < len(text):
            truncated_end = True

    slice_text = text[window_start:window_end]
    slice_tokens = analyzer.analyze(slice_text) if window_start or truncated_end else tokens

    parts: list[str] = []
    cursor = 0
    for token in slice_tokens:
        if token.term not in terms:
            continue
        if token.start < cursor:
            continue
        parts.append(html.escape(slice_text[cursor : token.start]))
        parts.append(f"<{tag}>")
        parts.append(html.escape(slice_text[token.start : token.end]))
        parts.append(f"</{tag}>")
        cursor = token.end
    parts.append(html.escape(slice_text[cursor:]))

    prefix = "…" if truncated_start else ""
    suffix = "…" if truncated_end else ""
    return Fragment(prefix + "".join(parts) + suffix, truncated_start or truncated_end)


def snippet_words(text: str, limit: int = 40) -> str:
    words = text.split()
    if len(words) <= limit:
        return text
    return " ".join(words[:limit]) + "…"
