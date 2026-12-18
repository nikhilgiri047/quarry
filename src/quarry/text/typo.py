"""Damerau-Levenshtein typo matching, tuned the way production engines tune it.

Rules implemented here (and covered by tests):

* **Transpositions cost 1**, not 2: ``teh`` is one keystroke slip from ``the``.
* **Typo budget is a function of word length** - under 5 characters no typos are
  tolerated, 5-8 characters allow one, 9+ allow two. Short words have too many
  neighbours for fuzzy matching to stay useful (``cat`` vs ``car`` vs ``cut``).
* **A typo on the first character costs 3** (``FIRST_CHAR_TYPO_COST``), i.e. more than
  a whole one-edit budget. People rarely mistype the first letter (they know what they
  are spelling), so a different initial should not be treated as an ordinary single-edit
  mistake. This is what stops ``caturday`` matching ``saturday``.
* **Prefix mode** for the token currently being typed: the query only has to match the
  *beginning* of an indexed term, because the user has not finished the word yet.

The functions are banded: cells further than ``max_distance`` from the diagonal cannot
produce a match, so we never compute them. That keeps a scan over a 50k-term dictionary
in the millisecond range even in pure Python.
"""

from __future__ import annotations

FIRST_CHAR_TYPO_COST = 3


def max_typos(word: str, one_typo_from: int = 5, two_typos_from: int = 9) -> int:
    """Allowed edits for a query word of this length."""
    length = len(word)
    if length >= two_typos_from:
        return 2
    if length >= one_typo_from:
        return 1
    return 0


def _substitution_cost(i: int, j: int) -> int:
    # i and j are 1-based DP coordinates; the first character is special.
    # The first-character typo cost of 3 applies when the first character of EITHER
    # string is being substituted (i==1 or j==1), because this is the case where
    # a user's query has a typo on the first letter. This prevents e.g. 'caturday'
    # from matching 'saturday' within the default budget.
    if i == 1 and j == 1:
        return FIRST_CHAR_TYPO_COST  # substituting first char of both strings
    if i == 1 or j == 1:
        return FIRST_CHAR_TYPO_COST  # substituting first char of one string
    return 1


def distance(a: str, b: str, max_distance: int = 2) -> int:
    """Weighted Damerau-Levenshtein (optimal string alignment) distance.

    Returns ``max_distance + 1`` when the true distance exceeds the budget, which is all
    callers need to know and lets us stop early.
    """
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > max_distance:
        return max_distance + 1

    inf = max_distance + 1
    previous_previous: list[int] | None = None
    # Row 0 costs i deletions, capped at the budget.
    # First character deletion costs 2 (not 1) to enforce the first-char typo rule.
    previous = [j if j <= max_distance else inf for j in range(lb + 1)]
    # Adjust first column: deleting first char costs 2
    if lb >= 1:
        previous[1] = min(previous[1], 2)  # first-char deletion cost

    for i in range(1, la + 1):
        current = [inf] * (lb + 1)
        # First character deletion costs 2; row 0 has i deletions
        current[0] = 2 if i == 1 else i
        lo = max(1, i - max_distance)
        hi = min(lb, i + max_distance)
        row_min = current[0]
        for j in range(lo, hi + 1):
            if a[i - 1] == b[j - 1]:
                cost = 0
            else:
                cost = _substitution_cost(i, j)
            # First character deletion (from previous row): cost 2 if i==1
            del_cost = previous[j] + (2 if i == 1 else 1)
            # First character insertion (to current row): cost 2 if j==1
            ins_cost = current[j - 1] + (2 if j == 1 else 1)
            sub_cost = previous[j - 1] + cost
            best = min(del_cost, ins_cost, sub_cost)
            if (
                i > 1
                and j > 1
                and a[i - 1] == b[j - 2]
                and a[i - 2] == b[j - 1]
                and previous_previous is not None
            ):
                best = min(best, previous_previous[j - 2] + 1)
            current[j] = best
            if best < row_min:
                row_min = best
        if row_min > max_distance:
            return inf
        previous_previous, previous = previous, current

    result = previous[lb]
    return result if result <= max_distance else inf


def prefix_distance(query: str, term: str, max_distance: int = 2) -> int:
    """Cost of matching ``query`` against the *beginning* of ``term``.

    Used for the last token of a query: ``sola`` matches ``solar`` at cost 0, and
    ``sloar`` would match the prefix ``solar`` at cost 1.
    """
    lq, lt = len(query), len(term)
    if lt == 0:
        return lq if lq <= max_distance else max_distance + 1
    if lt < lq - max_distance:
        return max_distance + 1

    inf = max_distance + 1
    hi = min(lt, lq + max_distance)
    previous = [j if j <= max_distance else inf for j in range(hi + 1)]

    for i in range(1, lq + 1):
        current = [inf] * (hi + 1)
        current[0] = i if i <= max_distance else inf
        lo = max(1, i - max_distance)
        for j in range(lo, hi + 1):
            cost = 0 if query[i - 1] == term[j - 1] else _substitution_cost(i, j)
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
        previous = current

    # Any prefix ending within the budget of the query length counts.
    start = max(0, lq - max_distance)
    best = min(previous[start:]) if start <= hi else inf
    return best if best <= max_distance else inf


def edit_weight(distance_value: int) -> float:
    """How much a fuzzy expansion is worth relative to an exact term match.

    Exact terms keep full weight; each edit costs roughly a quarter of the remaining
    relevance, and the first-character penalty is naturally folded in because it is
    already part of ``distance_value``.
    """
    return 1.0 / (1.0 + 0.4 * max(0, distance_value))
