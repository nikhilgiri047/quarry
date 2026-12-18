from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quarry.api.app import create_app
from quarry.config import Config
from quarry.index.engine import Index
from quarry.index.settings import FieldSpec, IndexSettings
from quarry.search.searcher import Searcher

DOCUMENTS = [
    {
        "id": "interstellar",
        "title": "Interstellar",
        "tagline": "Mankind was born on Earth",
        "description": (
            "A pilot flies through a wormhole looking for a new home while his daughter ages."
        ),
        "director": "Christopher Nolan",
        "genre": ["science fiction", "drama"],
        "year": 2014,
        "rating": 8.7,
        "streaming": False,
    },
    {
        "id": "inception",
        "title": "Inception",
        "tagline": "Your mind is the scene of the crime",
        "description": "A thief who steals secrets from dreams is hired to plant an idea.",
        "director": "Christopher Nolan",
        "genre": ["science fiction", "action"],
        "year": 2010,
        "rating": 8.8,
        "streaming": True,
    },
    {
        "id": "prestige",
        "title": "The Prestige",
        "tagline": "Are you watching closely",
        "description": "Two rival magicians escalate a war of sabotage over one impossible trick.",
        "director": "Christopher Nolan",
        "genre": ["drama", "mystery"],
        "year": 2006,
        "rating": 8.5,
        "streaming": True,
    },
    {
        "id": "arrival",
        "title": "Arrival",
        "tagline": "Why are they here",
        "description": (
            "A linguist learns an alien language that rewrites how she experiences time."
        ),
        "director": "Denis Villeneuve",
        "genre": ["science fiction", "drama"],
        "year": 2016,
        "rating": 7.9,
        "streaming": True,
    },
    {
        "id": "dune",
        "title": "Dune",
        "tagline": "Beyond fear, destiny awaits",
        "description": (
            "An heir survives betrayal on a desert planet where spice and prophecy collide."
        ),
        "director": "Denis Villeneuve",
        "genre": ["science fiction", "adventure"],
        "year": 2021,
        "rating": 8.0,
        "streaming": True,
    },
    {
        "id": "status",
        "title": "Status Report",
        "tagline": "Quarterly program notes",
        "description": "An internal document about the status of the space program.",
        "director": "Unknown",
        "genre": ["documentary"],
        "year": 2020,
        "rating": 3.1,
        "streaming": False,
    },
]


@pytest.fixture
def settings() -> IndexSettings:
    return IndexSettings(
        uid="test",
        fields={
            "title": FieldSpec("title", weight=8.0, b=0.35),
            "tagline": FieldSpec("tagline", weight=4.0, b=0.6),
            "description": FieldSpec("description", weight=1.2, b=0.8),
            "director": FieldSpec("director", weight=4.0, b=0.5, filterable=True, facet=True),
            "genre": FieldSpec("genre", weight=2.0, b=0.5, filterable=True, facet=True),
            "year": FieldSpec("year", weight=0.4, filterable=True, sortable=True, facet=True),
            "rating": FieldSpec("rating", weight=0.4, filterable=True, sortable=True, facet=True),
            "streaming": FieldSpec("streaming", weight=0.0, filterable=True, facet=True),
        },
    )


@pytest.fixture
def index(settings: IndexSettings) -> Index:
    instance = Index(settings)
    instance.add_documents([dict(document) for document in DOCUMENTS])
    return instance


@pytest.fixture
def searcher(index: Index) -> Searcher:
    return Searcher(index)


@pytest.fixture
def open_app(tmp_path: Path):
    config = Config(
        data_dir=tmp_path / "open",
        admin_key=None,
        search_key=None,
        pepper="test-pepper",
        seed_demo=True,
    )
    return create_app(config)


@pytest.fixture
def client(open_app):
    with TestClient(open_app) as test_client:
        yield test_client


@pytest.fixture
def secured_app(tmp_path: Path):
    config = Config(
        data_dir=tmp_path / "secured",
        admin_key="admin-key",
        search_key="search-key",
        pepper="test-pepper",
        seed_demo=True,
    )
    return create_app(config)


@pytest.fixture
def secured_client(secured_app):
    with TestClient(secured_app) as test_client:
        yield test_client
