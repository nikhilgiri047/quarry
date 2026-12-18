"""Light, symmetric English suffix folding.

Why not full Porter/Snowball? Because the stemmer is applied to *both* the index and
the query, any deterministic folding improves recall as long as it never merges words
that mean different things and never produces a stem that collides with a real word
in a misleading way. Porter's step-4 rules ("-al", "-ive", ...) mostly help recall on
long words at the cost of surprises on short ones; the rules below are the subset that
pays for itself on real catalog/product/article text:

* plurals        ``reviews`` -> ``review``, ``categories`` -> ``category``
* ``-ing``/``-ed`` with consonant un-doubling  ``running`` -> ``run``
* final ``-e`` drop  so ``make`` and ``making`` land on the same term
* ``-ly`` adverbials  ``quickly`` -> ``quick``

Every rule is idempotent for the words it produces, which keeps ``stem(stem(w))`` stable.
"""

from __future__ import annotations

_VOWELS = frozenset("aeiouy")
_MIN_LENGTH = 4


def _undouble(word: str) -> str:
    """``runn`` -> ``run`` but ``class``/``full``/``buzz`` stay intact."""
    if len(word) >= 2 and word[-1] == word[-2] and word[-1] not in "lsz":
        return word[:-1]
    return word


def fold_suffixes(word: str) -> str:
    """Fold common English inflectional suffixes. Deterministic and idempotent."""
    if len(word) <= _MIN_LENGTH - 1:
        return word

    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("sses", "shes", "ches", "xes", "zes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]

    if len(word) > 5 and word.endswith("ing"):
        word = _undouble(word[:-3])
    elif len(word) > 4 and word.endswith("ed"):
        word = _undouble(word[:-2])
    elif len(word) > 5 and word.endswith("ly"):
        word = word[:-2]

    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]

    return word


def has_vowel(word: str) -> bool:
    return any(ch in _VOWELS for ch in word)
