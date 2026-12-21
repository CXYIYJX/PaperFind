from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.errors import InvalidSearchQueryError, ResourceNotFoundError
from app.routers.common import enforce_rate_limit, get_deps, require_permission, require_user

router = APIRouter(prefix="/api/library")


class FavoriteCreateRequest(BaseModel):
    doi: str = Field(max_length=300)
    collection_id: int | None = None
    reading_status: str = "unread"


class FavoriteUpdateRequest(BaseModel):
    collection_id: int | None = None
    reading_status: str | None = None


class CollectionCreateRequest(BaseModel):
    name: str = Field(max_length=80)
    description: str | None = Field(default=None, max_length=500)


class CollectionUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=500)


class NoteCreateRequest(BaseModel):
    doi: str = Field(max_length=300)
    content: str = Field(max_length=10000)


class NoteUpdateRequest(BaseModel):
    content: str = Field(max_length=10000)


class ImportRequest(BaseModel):
    text: str | None = Field(default=None, max_length=10000)
    dois: list[str] | None = None
    collection_id: int | None = None


def _value_error_message(exc: ValueError) -> str:
    return str(exc) or "参数格式不正确。"


@router.get("/overview")
async def overview(request: Request) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    data = await run_in_threadpool(deps.persistence.library_overview_sync, user["id"])
    shared_favorites = await run_in_threadpool(deps.shared_library.list_shared_favorites_sync, user_id=user["id"])
    data["shared_favorites"] = shared_favorites["total"]
    return {"overview": data, "user": user}


@router.get("/shared-favorites")
async def list_shared_favorites(request: Request) -> dict:
    user = await require_permission(request, "shared:view")
    deps = get_deps(request)
    return await run_in_threadpool(deps.shared_library.list_shared_favorites_sync, user_id=user["id"])


@router.get("/favorites")
async def list_favorites(
    request: Request,
    collection_id: int | None = Query(None),
    reading_status: str | None = Query(None),
) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    if reading_status and reading_status not in {"unread", "reading", "read", "key"}:
        raise InvalidSearchQueryError("阅读状态仅支持 unread / reading / read / key。")
    items = await run_in_threadpool(
        deps.persistence.list_favorites_sync,
        user["id"],
        collection_id=collection_id,
        reading_status=reading_status or None,
    )
    return {"items": items, "total": len(items)}


@router.get("/favorite-dois")
async def favorite_dois(request: Request) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    dois = await run_in_threadpool(deps.persistence.favorite_dois_sync, user["id"])
    return {"dois": dois}


@router.post("/favorites")
async def add_favorite(request: Request, payload: FavoriteCreateRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    try:
        favorite = await deps.library.add_favorite(
            user["id"],
            payload.doi,
            collection_id=payload.collection_id,
            reading_status=payload.reading_status,
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc
    return favorite


@router.patch("/favorites/{favorite_id}")
async def update_favorite(request: Request, favorite_id: int, payload: FavoriteUpdateRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    fields = payload.model_fields_set
    collection_id: Any = payload.collection_id if "collection_id" in fields else "__unset__"
    try:
        return await deps.library.update_favorite(
            user["id"],
            favorite_id,
            collection_id=collection_id,
            reading_status=payload.reading_status,
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc


@router.delete("/favorites/{favorite_id}")
async def delete_favorite(request: Request, favorite_id: int) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ok = await run_in_threadpool(deps.persistence.delete_favorite_sync, user["id"], favorite_id)
    if not ok:
        raise ResourceNotFoundError("收藏不存在，或无权删除该收藏。")
    return {"ok": True, "favorite_id": favorite_id}


@router.get("/collections")
async def list_collections(request: Request) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    items = await run_in_threadpool(deps.persistence.list_collections_sync, user["id"])
    return {"items": items, "total": len(items)}


@router.post("/collections")
async def create_collection(request: Request, payload: CollectionCreateRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    try:
        collection = await run_in_threadpool(
            deps.persistence.create_collection_sync, user["id"], payload.name, payload.description
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc
    if collection is None:
        raise InvalidSearchQueryError("分类名称已存在，请换一个名称。")
    return collection


@router.patch("/collections/{collection_id}")
async def update_collection(request: Request, collection_id: int, payload: CollectionUpdateRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    fields = payload.model_fields_set
    name = payload.name if "name" in fields else None
    description = payload.description if "description" in fields else None
    try:
        collection = await run_in_threadpool(
            deps.persistence.update_collection_sync, user["id"], collection_id, name, description
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc
    if collection is None:
        raise ResourceNotFoundError("分类不存在、无权修改，或名称与已有分类重复。")
    return collection


@router.delete("/collections/{collection_id}")
async def delete_collection(request: Request, collection_id: int) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ok = await run_in_threadpool(deps.persistence.delete_collection_sync, user["id"], collection_id)
    if not ok:
        raise ResourceNotFoundError("分类不存在，或无权删除该分类。")
    return {"ok": True, "collection_id": collection_id}


@router.get("/notes")
async def list_notes(request: Request) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    items = await run_in_threadpool(deps.persistence.list_notes_sync, user["id"])
    return {"items": items, "total": len(items)}


@router.post("/notes")
async def save_note(request: Request, payload: NoteCreateRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    try:
        return await deps.library.upsert_note(user["id"], payload.doi, payload.content)
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc


@router.patch("/notes/{note_id}")
async def update_note(request: Request, note_id: int, payload: NoteUpdateRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    try:
        note = await run_in_threadpool(deps.persistence.update_note_sync, user["id"], note_id, payload.content)
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc
    if note is None:
        raise ResourceNotFoundError("笔记不存在，或无权修改该笔记。")
    return note


@router.delete("/notes/{note_id}")
async def delete_note(request: Request, note_id: int) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ok = await run_in_threadpool(deps.persistence.delete_note_sync, user["id"], note_id)
    if not ok:
        raise ResourceNotFoundError("笔记不存在，或无权删除该笔记。")
    return {"ok": True, "note_id": note_id}


@router.get("/history")
async def list_history(request: Request, limit: int = Query(50, ge=1, le=200)) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    items = await run_in_threadpool(deps.persistence.list_history_sync, user["id"], limit)
    return {"items": items, "total": len(items)}


@router.delete("/history")
async def clear_history(request: Request) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    deleted = await run_in_threadpool(deps.persistence.clear_history_sync, user["id"])
    return {"ok": True, "deleted": deleted}


@router.delete("/history/{history_id}")
async def delete_history_item(request: Request, history_id: int) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    ok = await run_in_threadpool(deps.persistence.delete_history_sync, user["id"], history_id)
    if not ok:
        raise ResourceNotFoundError("检索历史不存在，或无权删除。")
    return {"ok": True, "history_id": history_id}


@router.post("/import")
async def import_dois(request: Request, payload: ImportRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    try:
        results = await deps.library.import_dois(
            user["id"],
            payload.text,
            dois=payload.dois,
            collection_id=payload.collection_id,
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc
    ok_count = sum(1 for r in results if r.get("status") == "ok")
    return {"results": results, "total": len(results), "succeeded": ok_count, "failed": len(results) - ok_count}


@router.get("/export")
async def export_favorites(
    request: Request,
    format: str = Query("bibtex"),
    collection_id: int | None = Query(None),
) -> Response:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    try:
        text, media_type, filename = await deps.library.export_favorites(
            user["id"], fmt=format, collection_id=collection_id
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(_value_error_message(exc)) from exc
    return Response(
        content=text,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )