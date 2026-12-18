"""HTTP API.

Shape follows the conventions people already know from hosted search engines
(``/indexes/{uid}/documents``, ``/indexes/{uid}/search``) so migrating is mechanical, but
the payloads are ours: filters are a compiled language, results carry a ranking
explanation, and every response includes the measured processing time.
"""

from __future__ import annotations

import logging
from typing import Any, Union

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status

from quarry import __version__
from quarry.api.schemas import (
    DocumentsPayload,
    IndexCreateRequest,
    KeyCreateRequest,
    SearchRequest,
    SettingsUpdateRequest,
    SuggestRequest,
)
from quarry.api.security import AuthContext, require_admin, require_index_access, resolve_context
from quarry.index.engine import Index
from quarry.index.settings import IndexSettings, SettingsError
from quarry.query.filters import FilterError, parse_filter
from quarry.query.parser import QueryError
from quarry.search.searcher import Searcher
from quarry.storage.catalog import IndexHandle, StorageError

logger = logging.getLogger("quarry.api")
router = APIRouter(prefix="/api/v1")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _auth_context(request: Request) -> AuthContext:
    return resolve_context(request)


def _handle(request: Request, uid: str) -> IndexHandle:
    try:
        return request.app.state.catalog.get(uid)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "index_not_found", "message": str(exc)},
        ) from exc


def _index(request: Request, uid: str) -> Index:
    return _handle(request, uid).index


def _audit(
    request: Request,
    context: AuthContext,
    action: str,
    target: str | None,
    status_code: int,
    detail: dict[str, Any] | None = None,
) -> None:
    try:
        request.app.state.db.audit(
            actor=context.actor,
            action=action,
            target=target,
            status=status_code,
            detail=detail,
        )
    except Exception:  # pragma: no cover - audit must never break a request
        logger.exception("failed to write audit entry")


def _parse_sort(spec: str, sortable: set[str]) -> tuple[str, bool]:
    field_name, _, direction = spec.partition(":")
    field_name = field_name.strip()
    descending = direction.strip().lower() == "desc"
    if field_name not in sortable:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "invalid_sort",
                "message": f"field '{field_name}' is not sortable",
            },
        )
    return field_name, descending


def _settings_payload(body: SettingsUpdateRequest, uid: str) -> IndexSettings:
    raw = dict(body.settings)
    raw["uid"] = uid
    try:
        return IndexSettings.from_dict(raw)
    except SettingsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_settings", "message": str(exc)},
        ) from exc


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------


@router.get("/health", tags=["service"])
def health(request: Request) -> dict[str, Any]:
    catalog = request.app.state.catalog
    return {
        "status": "ok",
        "version": __version__,
        "indexes": len(catalog.list_indexes()),
    }


@router.get("/meta", tags=["service"])
def meta(request: Request) -> dict[str, Any]:
    config = request.app.state.config
    catalog = request.app.state.catalog
    return {
        "version": __version__,
        "authMode": "open-dev" if config.open_mode else "api-key",
        "rateLimitPerMinute": config.rate_limit_per_minute,
        "maxBodyBytes": config.max_body_bytes,
        "indexes": [handle.summary() for handle in catalog._handles.values()],
        "features": [
            "bm25f",
            "typo-tolerance",
            "prefix-search",
            "phrases",
            "facets",
            "filter-language",
            "ranking-explanations",
            "durable-journal",
        ],
    }


# ---------------------------------------------------------------------------
# indexes
# ---------------------------------------------------------------------------


@router.get("/indexes", tags=["indexes"])
def list_indexes(request: Request, context: AuthContext = Depends(_auth_context)) -> dict[str, Any]:
    catalog = request.app.state.catalog
    visible = [
        handle.summary()
        for handle in catalog._handles.values()
        # Environment keys are global; database-issued keys can be pinned to one index.
        if context.open_mode
        or context.is_admin
        or context.key is None
        or context.key.allows_index(handle.uid)
    ]
    return {"results": visible, "count": len(visible)}


@router.post("/indexes", status_code=status.HTTP_201_CREATED, tags=["indexes"])
def create_index(
    payload: IndexCreateRequest,
    request: Request,
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_admin(context)
    settings = dict(payload.settings or {})
    if payload.primaryKey:
        settings["primaryKey"] = payload.primaryKey
    settings["uid"] = payload.uid
    try:
        handle = request.app.state.catalog.create_index(payload.uid, settings)
    except (StorageError, SettingsError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_index", "message": str(exc)},
        ) from exc
    _audit(
        request,
        context,
        "index.create",
        payload.uid,
        201,
        {"fields": list(handle.index.settings.fields)},
    )
    return {"uid": handle.uid, "settings": handle.index.settings.to_dict()}


@router.get("/indexes/{uid}", tags=["indexes"])
def get_index(
    uid: str, request: Request, context: AuthContext = Depends(_auth_context)
) -> dict[str, Any]:
    require_index_access(context, uid)
    handle = _handle(request, uid)
    return {
        "uid": uid,
        "settings": handle.index.settings.to_dict(),
        "stats": handle.index.stats(),
    }


@router.delete("/indexes/{uid}", tags=["indexes"])
def delete_index(
    uid: str, request: Request, context: AuthContext = Depends(_auth_context)
) -> dict[str, Any]:
    require_admin(context)
    try:
        request.app.state.catalog.drop_index(uid)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "index_not_found", "message": str(exc)},
        ) from exc
    _audit(request, context, "index.delete", uid, 200)
    return {"uid": uid, "deleted": True}


@router.patch("/indexes/{uid}/settings", tags=["indexes"])
def update_settings(
    uid: str,
    payload: SettingsUpdateRequest,
    request: Request,
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_admin(context)
    _handle(request, uid)
    _settings_payload(payload, uid)  # validate before touching storage
    try:
        handle = request.app.state.catalog.update_settings(uid, payload.settings)
    except SettingsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_settings", "message": str(exc)},
        ) from exc
    _audit(request, context, "settings.update", uid, 200)
    return {"uid": uid, "settings": handle.index.settings.to_dict()}


# ---------------------------------------------------------------------------
# documents
# ---------------------------------------------------------------------------


@router.post("/indexes/{uid}/documents", tags=["documents"])
def add_documents(
    uid: str,
    request: Request,
    payload: Union[DocumentsPayload, list[dict[str, Any]]] = Body(...),
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_admin(context)
    handle = _handle(request, uid)
    documents = payload.documents if isinstance(payload, DocumentsPayload) else payload
    if not documents:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "empty_batch", "message": "no documents supplied"},
        )
    try:
        results = request.app.state.catalog.upsert_documents(uid, documents)
    except SettingsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_document", "message": str(exc)},
        ) from exc
    created = sum(1 for _, is_new in results if is_new)
    _audit(
        request,
        context,
        "documents.upsert",
        uid,
        200,
        {"count": len(results), "created": created, "updated": len(results) - created},
    )
    return {
        "uid": uid,
        "received": len(results),
        "created": created,
        "updated": len(results) - created,
        "primaryKeys": [pk for pk, _ in results],
        "stats": handle.index.stats(),
    }


@router.get("/indexes/{uid}/documents", tags=["documents"])
def list_documents(
    uid: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_index_access(context, uid)
    index = _index(request, uid)
    documents = index.iter_documents(limit=limit, offset=offset)
    return {
        "uid": uid,
        "results": documents,
        "offset": offset,
        "limit": limit,
        "total": index.num_docs,
    }


@router.get("/indexes/{uid}/documents/{pk}", tags=["documents"])
def get_document(
    uid: str, pk: str, request: Request, context: AuthContext = Depends(_auth_context)
) -> dict[str, Any]:
    require_index_access(context, uid)
    document = _index(request, uid).get_document(pk)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "document_not_found", "message": f"no document '{pk}'"},
        )
    return document


@router.delete("/indexes/{uid}/documents/{pk}", tags=["documents"])
def delete_document(
    uid: str, pk: str, request: Request, context: AuthContext = Depends(_auth_context)
) -> dict[str, Any]:
    require_admin(context)
    deleted = request.app.state.catalog.delete_document(uid, pk)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "document_not_found", "message": f"no document '{pk}'"},
        )
    _audit(request, context, "documents.delete", uid, 200, {"pk": pk})
    return {"uid": uid, "primaryKey": pk, "deleted": True}


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


@router.post("/indexes/{uid}/search", tags=["search"])
def search(
    uid: str,
    payload: SearchRequest,
    request: Request,
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_index_access(context, uid)
    index = _index(request, uid)

    filter_node = None
    if payload.filter:
        try:
            filter_node = parse_filter(payload.filter, index.settings.filterable_names())
        except FilterError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "invalid_filter",
                    "message": str(exc),
                    "position": exc.position,
                },
            ) from exc

    sort_specs = [_parse_sort(spec, index.settings.sortable_names()) for spec in payload.sort]

    try:
        result = Searcher(index).search(
            payload.q,
            filter_node=filter_node,
            facets=payload.facets,
            sort=sort_specs or None,
            limit=payload.limit,
            offset=payload.offset,
            attributes_to_retrieve=payload.attributesToRetrieve,
            attributes_to_highlight=payload.attributesToHighlight,
            typo_tolerance=payload.typoTolerance,
            prefix=payload.prefix,
            explain=payload.explain,
            max_facet_values=payload.maxFacetValues,
        )
    except QueryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_query", "message": str(exc)},
        ) from exc

    _audit(
        request,
        context,
        "search",
        uid,
        200,
        {
            "q": payload.q[:200],
            "filter": (payload.filter or "")[:200],
            "hits": result.total,
            "ms": round(result.processing_ms, 3),
        },
    )
    return result.to_dict()


@router.post("/indexes/{uid}/suggest", tags=["search"])
def suggest(
    uid: str,
    payload: SuggestRequest,
    request: Request,
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_index_access(context, uid)
    index = _index(request, uid)
    return {"uid": uid, "suggestions": Searcher(index).suggest(payload.q, limit=payload.limit)}


@router.get("/indexes/{uid}/stats", tags=["search"])
def index_stats(
    uid: str, request: Request, context: AuthContext = Depends(_auth_context)
) -> dict[str, Any]:
    require_index_access(context, uid)
    handle = _handle(request, uid)
    return {"uid": uid, **handle.index.stats(), "journalEntries": handle.journal_lines}


# ---------------------------------------------------------------------------
# keys and audit (admin)
# ---------------------------------------------------------------------------


@router.get("/keys", tags=["admin"])
def list_keys(request: Request, context: AuthContext = Depends(_auth_context)) -> dict[str, Any]:
    require_admin(context)
    keys = request.app.state.db.list_keys()
    return {
        "results": keys,
        "count": len(keys),
        "environmentKeys": {
            "admin": bool(request.app.state.config.admin_key),
            "search": bool(request.app.state.config.search_key),
        },
    }


@router.post("/keys", status_code=status.HTTP_201_CREATED, tags=["admin"])
def create_key(
    payload: KeyCreateRequest,
    request: Request,
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_admin(context)
    record, raw_key = request.app.state.db.create_key(
        name=payload.name, scope=payload.scope, index_uid=payload.indexUid
    )
    _audit(
        request,
        context,
        "key.create",
        payload.name,
        201,
        {"scope": payload.scope, "indexUid": payload.indexUid},
    )
    return {
        "id": record.id,
        "name": record.name,
        "scope": record.scope,
        "indexUid": record.index_uid,
        "key": raw_key,
        "note": "Store this key now; it is not retrievable again.",
    }


@router.delete("/keys/{key_id}", tags=["admin"])
def revoke_key(
    key_id: int, request: Request, context: AuthContext = Depends(_auth_context)
) -> dict[str, Any]:
    require_admin(context)
    if not request.app.state.db.revoke_key(key_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "key_not_found", "message": f"no active key {key_id}"},
        )
    _audit(request, context, "key.revoke", str(key_id), 200)
    return {"id": key_id, "revoked": True}


@router.get("/audit", tags=["admin"])
def audit_log(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    context: AuthContext = Depends(_auth_context),
) -> dict[str, Any]:
    require_admin(context)
    return {"results": request.app.state.db.list_audit(limit=limit, offset=offset)}
