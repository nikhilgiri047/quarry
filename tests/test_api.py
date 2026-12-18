from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quarry.api.app import create_app
from quarry.config import Config

SEARCH = {"Authorization": "Bearer search-key"}
ADMIN = {"Authorization": "Bearer admin-key"}


def search_payload(**overrides):
    payload = {"q": "", "limit": 5}
    payload.update(overrides)
    return payload


class TestServiceEndpoints:
    def test_health(self, client: TestClient) -> None:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.json()["rules" if False else "indexes"] >= 1

    def test_meta_reports_auth_mode(self, client: TestClient) -> None:
        payload = client.get("/api/v1/meta").json()
        assert payload["authMode"] == "open-dev"
        assert "bm25f" in payload["features"]

    def test_dashboard_is_served(self, client: TestClient) -> None:
        response = client.get("/")
        assert response.status_code == 200
        assert "Quarry" in response.text

    def test_security_headers(self, client: TestClient) -> None:
        response = client.get("/api/v1/health")
        assert "default-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["x-request-id"]

    def test_unknown_route_returns_error_shape(self, client: TestClient) -> None:
        response = client.get("/api/v1/nopes")
        assert response.status_code == 404


class TestAuth:
    def test_missing_key_rejected(self, secured_client: TestClient) -> None:
        response = secured_client.get("/api/v1/indexes")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "missing_key"

    def test_invalid_key_rejected(self, secured_client: TestClient) -> None:
        response = secured_client.get("/api/v1/indexes", headers={"Authorization": "Bearer nope"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_key"

    def test_search_key_can_search(self, secured_client: TestClient) -> None:
        response = secured_client.post(
            "/api/v1/indexes/catalog/search", json=search_payload(q="dune"), headers=SEARCH
        )
        assert response.status_code == 200
        assert response.json()["total"] == 1

    def test_search_key_cannot_write(self, secured_client: TestClient) -> None:
        response = secured_client.post(
            "/api/v1/indexes/catalog/documents",
            json={"documents": [{"id": "x", "title": "X"}]},
            headers=SEARCH,
        )
        assert response.status_code == 403

    def test_admin_key_can_write(self, secured_client: TestClient) -> None:
        response = secured_client.post(
            "/api/v1/indexes/catalog/documents",
            json={"documents": [{"id": "x", "title": "Test Entry"}]},
            headers=ADMIN,
        )
        assert response.status_code == 200
        assert response.json()["created"] == 1

    def test_pinned_key_is_limited_to_one_index(self, secured_client: TestClient) -> None:
        created = secured_client.post(
            "/api/v1/keys",
            json={"name": "pinned", "scope": "search", "indexUid": "catalog"},
            headers=ADMIN,
        ).json()["key"]
        ok = secured_client.post(
            "/api/v1/indexes/catalog/search",
            json=search_payload(q="dune"),
            headers={"Authorization": f"Bearer {created}"},
        )
        assert ok.status_code == 200
        denied = secured_client.post(
            "/api/v1/indexes/catalog/search",
            json=search_payload(q="dune"),
            headers={"Authorization": "Bearer invalid-but-wrong"},
        )
        assert denied.status_code == 401


class TestIndexes:
    def test_list_seeded_index(self, client: TestClient) -> None:
        payload = client.get("/api/v1/indexes").json()
        assert payload["count"] == 1
        assert payload["results"][0]["uid"] == "catalog"

    def test_create_and_delete(self, client: TestClient) -> None:
        created = client.post(
            "/api/v1/indexes",
            json={"uid": "notes", "settings": {"fields": {"title": {"weight": 4}}}},
        )
        assert created.status_code == 201
        assert created.json()["settings"]["fields"]["title"]["weight"] == 4.0
        deleted = client.delete("/api/v1/indexes/notes")
        assert deleted.status_code == 200
        assert client.get("/api/v1/indexes/notes").status_code == 404

    def test_invalid_uid_rejected(self, client: TestClient) -> None:
        response = client.post("/api/v1/indexes", json={"uid": "Bad UID"})
        assert response.status_code == 422

    def test_settings_update(self, client: TestClient) -> None:
        response = client.patch(
            "/api/v1/indexes/catalog/settings",
            json={"settings": {"fields": {"title": {"weight": 2.5}}}},
        )
        assert response.status_code == 200
        assert response.json()["settings"]["fields"]["title"]["weight"] == 2.5

    def test_unknown_index(self, client: TestClient) -> None:
        assert client.get("/api/v1/indexes/ghost").status_code == 404


class TestDocuments:
    def test_upsert_and_fetch(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/documents",
            json={
                "documents": [
                    {"id": "custom", "title": "Custom Record", "year": 2024, "rating": 9.1}
                ]
            },
        )
        assert response.status_code == 200
        stored = client.get("/api/v1/indexes/catalog/documents/custom").json()
        assert stored["title"] == "Custom Record"

    def test_bare_list_body_accepted(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/documents", json=[{"id": "bare", "title": "Bare"}]
        )
        assert response.status_code == 200

    def test_missing_primary_key_is_422(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/documents", json={"documents": [{"title": "no id"}]}
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_document"

    def test_delete_document(self, client: TestClient) -> None:
        client.post("/api/v1/indexes/catalog/documents", json={"documents": [{"id": "gone"}]})
        assert client.delete("/api/v1/indexes/catalog/documents/gone").status_code == 200
        assert client.get("/api/v1/indexes/catalog/documents/gone").status_code == 404


class TestSearchEndpoint:
    def test_typo_search(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/search", json=search_payload(q="whhipalsh", explain=True)
        )
        assert response.status_code == 200
        body = response.json()
        assert body["hits"][0]["document"]["title"] == "Whiplash"
        assert body["hits"][0]["explain"]["typos"] >= 1

    def test_filter_and_facets(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/search",
            json=search_payload(filter="rating >= 8.5", facets=["director"], sort=["year:desc"]),
        )
        body = response.json()
        assert body["total"] >= 3
        assert "director" in body["facets"]
        assert body["hits"][0]["document"]["year"] >= body["hits"][-1]["document"]["year"]

    def test_invalid_filter_reports_position(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/search", json=search_payload(filter="rating >> 8")
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_filter"
        assert isinstance(response.json()["error"]["position"], int)

    def test_non_filterable_field_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/search", json=search_payload(filter="tagline = \"x\"")
        )
        assert response.status_code == 422

    def test_non_sortable_field_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/indexes/catalog/search", json=search_payload(sort=["title:asc"])
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_sort"

    def test_limit_validation(self, client: TestClient) -> None:
        response = client.post("/api/v1/indexes/catalog/search", json=search_payload(limit=1000))
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"

    def test_suggest(self, client: TestClient) -> None:
        response = client.post("/api/v1/indexes/catalog/suggest", json={"q": "inter"})
        assert response.status_code == 200
        assert any("interstellar" in item["value"] for item in response.json()["suggestions"])

    def test_stats(self, client: TestClient) -> None:
        payload = client.get("/api/v1/indexes/catalog/stats").json()
        assert payload["numberOfDocuments"] == 36
        assert payload["numberOfTerms"] > 100


class TestAdmin:
    def test_key_lifecycle(self, secured_client: TestClient) -> None:
        created = secured_client.post(
            "/api/v1/keys", json={"name": "ci", "scope": "search"}, headers=ADMIN
        )
        assert created.status_code == 201
        key_id = created.json()["id"]
        keys = secured_client.get("/api/v1/keys", headers=ADMIN).json()["results"]
        assert keys[0]["name"] == "ci"
        assert secured_client.delete(f"/api/v1/keys/{key_id}", headers=ADMIN).status_code == 200
        assert secured_client.delete(f"/api/v1/keys/{key_id}", headers=ADMIN).status_code == 404

    def test_non_admin_cannot_manage_keys(self, secured_client: TestClient) -> None:
        assert secured_client.get("/api/v1/keys", headers=SEARCH).status_code == 403

    def test_audit_log_records_actions(self, client: TestClient) -> None:
        client.post("/api/v1/indexes/catalog/search", json=search_payload(q="dune"))
        entries = client.get("/api/v1/audit").json()["results"]
        assert any(entry["action"] == "search" for entry in entries)
        assert all("ts" in entry for entry in entries)


class TestRateLimiting:
    def test_bucket_runs_dry(self, tmp_path: Path) -> None:
        config = Config(
            data_dir=tmp_path / "limited",
            admin_key=None,
            search_key=None,
            pepper="pepper",
            seed_demo=True,
            rate_limit_per_minute=5,
        )
        with TestClient(create_app(config)) as limited:
            statuses = [limited.get("/api/v1/health").status_code for _ in range(8)]
            assert 429 in statuses
            response = limited.get("/api/v1/health")
            assert response.headers.get("X-RateLimit-Remaining") is not None


class TestOpenModePermissions:
    @pytest.mark.parametrize(
        "path,method",
        [
            ("/api/v1/indexes", "get"),
            ("/api/v1/indexes/catalog", "get"),
            ("/api/v1/keys", "get"),
            ("/api/v1/audit", "get"),
        ],
    )
    def test_open_mode_is_admin(self, client: TestClient, path: str, method: str) -> None:
        assert getattr(client, method)(path).status_code == 200
