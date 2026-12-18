"""Request/response models.

Envelopes are validated here; the engine's own settings parser validates field
definitions so there is exactly one source of truth for what a valid index looks like.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str = ""
    filter: str | None = None
    facets: list[str] = Field(default_factory=list)
    sort: list[str] = Field(default_factory=list)
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100_000)
    attributesToRetrieve: list[str] | None = None
    attributesToHighlight: list[str] | None = None
    typoTolerance: bool = True
    prefix: bool = True
    explain: bool = False
    maxFacetValues: int = Field(default=20, ge=1, le=100)


class IndexCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uid: str = Field(min_length=1, max_length=40)
    primaryKey: str | None = None
    settings: dict[str, Any] | None = None


class DocumentsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    documents: list[dict[str, Any]] = Field(min_length=1, max_length=5000)


class SettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: dict[str, Any]


class KeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=60)
    scope: Literal["admin", "search"] = "search"
    indexUid: str | None = Field(default=None, max_length=40)


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=200)
    limit: int = Field(default=8, ge=1, le=20)
