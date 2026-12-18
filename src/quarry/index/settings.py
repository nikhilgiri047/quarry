"""Index settings: fields, weights, typo budget, ranking rules.

Settings are the difference between a demo and an engine. Every knob here is something
a real deployment needs to tune per index, and the defaults are the ones that hold up on
catalog-ish data (short titles + longer descriptions + a handful of facets).
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from quarry.text.analyzer import ENGLISH_STOP_WORDS, Analyzer

RANKING_RULES = ("typo", "words", "proximity", "attribute", "exactness", "score")
DEFAULT_RANKING = list(RANKING_RULES)


class SettingsError(ValueError):
    """Raised when settings are structurally invalid."""


@dataclass(slots=True)
class FieldSpec:
    """One document field and how it participates in search."""

    name: str
    weight: float = 1.0
    b: float = 0.75
    searchable: bool = True
    filterable: bool = False
    sortable: bool = False
    facet: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "weight": self.weight,
            "b": self.b,
            "searchable": self.searchable,
            "filterable": self.filterable,
            "sortable": self.sortable,
            "facet": self.facet,
        }

    @classmethod
    def from_dict(cls, name: str, raw: dict[str, Any]) -> FieldSpec:
        if not isinstance(raw, dict):
            raise SettingsError(f"field '{name}' settings must be an object")
        weight = float(raw.get("weight", 1.0))
        b = float(raw.get("b", 0.75))
        if weight < 0:
            raise SettingsError(f"field '{name}' weight must be >= 0")
        if not 0.0 <= b <= 1.0:
            raise SettingsError(f"field '{name}' b must be between 0 and 1")
        return cls(
            name=name,
            weight=weight,
            b=b,
            searchable=bool(raw.get("searchable", True)),
            filterable=bool(raw.get("filterable", False)),
            sortable=bool(raw.get("sortable", False)),
            facet=bool(raw.get("facet", False)),
        )


@dataclass(slots=True)
class TypoSettings:
    enabled: bool = True
    one_typo_from: int = 5
    two_typos_from: int = 9
    max_distance: int = 2

    def budget(self, word: str) -> int:
        if not self.enabled:
            return 0
        length = len(word)
        if length >= self.two_typos_from:
            return min(2, self.max_distance)
        if length >= self.one_typo_from:
            return min(1, self.max_distance)
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "oneTypoFrom": self.one_typo_from,
            "twoTyposFrom": self.two_typos_from,
            "maxDistance": self.max_distance,
        }


@dataclass
class IndexSettings:
    uid: str
    primary_key: str = "id"
    fields: dict[str, FieldSpec] = dataclass_field(default_factory=dict)
    stop_words: str = "english"
    stemming: bool = True
    typo: TypoSettings = dataclass_field(default_factory=TypoSettings)
    ranking_rules: list[str] = dataclass_field(default_factory=lambda: list(DEFAULT_RANKING))
    synonyms: dict[str, list[str]] = dataclass_field(default_factory=dict)
    min_word_length: int = 1

    # Runtime field-id assignment, not part of the serialised settings.
    _field_ids: dict[str, int] = dataclass_field(default_factory=dict, repr=False)
    _field_order: list[str] = dataclass_field(default_factory=list, repr=False)

    # -- analyzers ----------------------------------------------------------
    def analyzer(self) -> Analyzer:
        stop = ENGLISH_STOP_WORDS if self.stop_words == "english" else frozenset()
        return Analyzer(stop_words=stop, stemming=self.stemming, min_length=self.min_word_length)

    # -- fields -------------------------------------------------------------
    def field_id(self, name: str) -> int:
        if name not in self._field_ids:
            self._field_ids[name] = len(self._field_ids)
            self._field_order.append(name)
        return self._field_ids[name]

    def field_by_id(self, field_id: int) -> FieldSpec | None:
        if 0 <= field_id < len(self._field_order):
            return self.fields.get(self._field_order[field_id])
        return None

    def searchable(self) -> list[FieldSpec]:
        return [f for f in self.fields.values() if f.searchable and f.weight > 0]

    def filterable_names(self) -> set[str]:
        return {f.name for f in self.fields.values() if f.filterable}

    def facet_names(self) -> set[str]:
        return {f.name for f in self.fields.values() if f.facet or f.filterable}

    def sortable_names(self) -> set[str]:
        return {f.name for f in self.fields.values() if f.sortable}

    def attribute_rank(self, field_name: str) -> int:
        """Position of a field in weight order - lower is a better match location."""
        ordered = sorted(self.fields.values(), key=lambda f: (-f.weight, f.name))
        for index, spec in enumerate(ordered):
            if spec.name == field_name:
                return index
        return len(ordered)

    # -- inference ----------------------------------------------------------
    def infer_fields(self, documents: list[dict[str, Any]]) -> None:
        """Derive a sane schema from sample documents when none was provided.

        Strings become searchable; numbers, booleans and short enumerable strings also
        become filterable + sortable + facetable, because that is what a user would do
        five minutes later anyway. Explicit settings always win.
        """
        if self.fields:
            return
        for doc in documents[:200]:
            for key, value in doc.items():
                if key == self.primary_key or key.startswith("_"):
                    continue
                spec = self.fields.get(key)
                if spec is None:
                    if isinstance(value, (dict,)):
                        continue
                    spec = FieldSpec(name=key)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        spec.weight = 0.5
                        spec.filterable = spec.sortable = spec.facet = True
                    elif isinstance(value, bool):
                        spec.weight = 0.0
                        spec.filterable = spec.sortable = spec.facet = True
                    elif isinstance(value, str):
                        lowered = value.lower()
                        if len(value) <= 24 and lowered in {"true", "false"}:
                            spec.weight = 0.0
                        spec.filterable = spec.sortable = spec.facet = len(value) <= 40
                    elif isinstance(value, list):
                        spec.weight = 0.6
                        spec.filterable = spec.facet = True
                    self.fields[key] = spec
                self.field_id(key)

    # -- serialisation ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "primaryKey": self.primary_key,
            "fields": {name: spec.to_dict() for name, spec in self.fields.items()},
            "stopWords": self.stop_words,
            "stemming": self.stemming,
            "typo": self.typo.to_dict(),
            "rankingRules": list(self.ranking_rules),
            "synonyms": {k: list(v) for k, v in self.synonyms.items()},
            "minWordLength": self.min_word_length,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> IndexSettings:
        if not isinstance(raw, dict):
            raise SettingsError("settings must be an object")
        uid = raw.get("uid") or "default"
        fields: dict[str, FieldSpec] = {}
        for name, value in (raw.get("fields") or {}).items():
            fields[name] = FieldSpec.from_dict(name, value)

        typo_raw = raw.get("typo") or {}
        typo = TypoSettings(
            enabled=bool(typo_raw.get("enabled", True)),
            one_typo_from=int(typo_raw.get("oneTypoFrom", 5)),
            two_typos_from=int(typo_raw.get("twoTyposFrom", 9)),
            max_distance=int(typo_raw.get("maxDistance", 2)),
        )
        if typo.one_typo_from < 1 or typo.two_typos_from < typo.one_typo_from:
            raise SettingsError("typo word-size thresholds are inconsistent")

        ranking = list(raw.get("rankingRules") or DEFAULT_RANKING)
        for rule in ranking:
            if rule not in RANKING_RULES:
                raise SettingsError(f"unknown ranking rule '{rule}'")

        synonyms: dict[str, list[str]] = {}
        for key, values in (raw.get("synonyms") or {}).items():
            if isinstance(values, str):
                values = [values]
            synonyms[str(key).lower()] = [str(v).lower() for v in values]

        settings = cls(
            uid=str(uid),
            primary_key=str(raw.get("primaryKey", "id")),
            fields=fields,
            stop_words=str(raw.get("stopWords", "english")),
            stemming=bool(raw.get("stemming", True)),
            typo=typo,
            ranking_rules=ranking,
            synonyms=synonyms,
            min_word_length=int(raw.get("minWordLength", 1)),
        )
        for name in fields:
            settings.field_id(name)
        return settings
