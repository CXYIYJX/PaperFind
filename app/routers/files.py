from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.errors import FileTokenError, InvalidSearchQueryError, PayloadTooLargeError
from app.routers.common import enforce_rate_limit, get_deps, request_meta, require_permission, require_user

router = APIRouter(prefix="/api/files")


class UserPdfUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    doi: str | None = Field(default=None, max_length=300)
    authors: list[str] | str | None = None
    year: int | None = Field(default=None, ge=1000, le=2100)
    source_info: str | None = Field(default=None, max_length=1000)
    license_info: str | None = Field(default=None, max_length=500)
    version_type: str | None = Field(default=None, max_length=40)
    reading_status: str | None = Field(default=None, max_length=32)
    private_note: str | None = Field(default=None, max_length=10000)


def pdf_file_response(data: bytes, filename: str, *, disposition: str = "inline") -> Response:
    safe = (filename or "paperfind.pdf").replace("\r", "").replace("\n", "").replace('"', "")
    encoded = quote(safe, safe="")
    disp = "inline" if disposition == "inline" else "attachment"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"{disp}; filename=\"paperfind.pdf\"; filename*=UTF-8''{encoded}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(data)),
        },
    )


async def _read_upload_limited(file: UploadFile, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise PayloadTooLargeError(f"PDF 文件超过大小限制（最大 {limit // (1024 * 1024)} MB）。")
        chunks.append(chunk)
    return b"".join(chunks)


def _verify_token_if_present(request: Request, token: str | None, *, file_id: int, user_id: int, action: str) -> None:
    if not token:
        return
    deps = get_deps(request)
    data = deps.file_signer.verify(token)
    if data["file_type"] != "user_pdf" or data["file_id"] != file_id or data["user_id"] != user_id or data["action"] != action:
        raise FileTokenError("文件访问链接与当前用户或文件不匹配，请重新获取。")
    if action == "download" and data["action"] != "download":
        raise FileTokenError("文件访问链接无效，请重新获取。")


@router.get("")
async def list_my_pdfs(request: Request) -> dict:
    user = await require_permission(request, "library:manage")
    deps = get_deps(request)
    items = await run_in_threadpool(deps.private_files.list_user_pdfs_sync, user["id"])
    return {"items": items, "total": len(items)}


@router.post("/upload")
async def upload_pdf(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(default=""),
    doi: str = Form(default=""),
    authors: str = Form(default=""),
    year: str | None = Form(default=None),
    source_info: str = Form(default=""),
    license_info: str = Form(default=""),
    version_type: str = Form(default="other"),
    reading_status: str = Form(default="unread"),
    private_note: str = Form(default=""),
) -> dict:
    user = await require_permission(request, "library:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    limit = deps.settings.private_pdf_max_bytes
    try:
        data = await _read_upload_limited(file, limit)
    finally:
        await file.close()
    parsed_year: int | None = None
    if year not in (None, ""):
        try:
            parsed_year = int(year)
        except (TypeError, ValueError):
            raise InvalidSearchQueryError("发表年份格式不正确。")
    try:
        item = await run_in_threadpool(
            deps.private_files.create_user_pdf_sync,
            user["id"],
            title=title,
            filename=file.filename or "upload.pdf",
            data=data,
            content_type=file.content_type,
            doi=doi or None,
            authors=authors,
            year=parsed_year,
            source_info=source_info or None,
            license_info=license_info or None,
            version_type=version_type,
            reading_status=reading_status,
            private_note=private_note,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(str(exc) or "上传参数不正确。") from exc
    return {"pdf": item, **item}


@router.get("/{pdf_id}")
async def get_my_pdf(request: Request, pdf_id: int) -> dict:
    user = await require_permission(request, "library:manage")
    deps = get_deps(request)
    item = await run_in_threadpool(deps.private_files.get_user_pdf_sync, user["id"], pdf_id)
    return {"pdf": item, **item}


@router.get("/{pdf_id}/link")
async def regenerate_my_pdf_link(request: Request, pdf_id: int) -> dict:
    user = await require_permission(request, "library:manage")
    deps = get_deps(request)
    item = await run_in_threadpool(deps.private_files.get_user_pdf_sync, user["id"], pdf_id)
    return {"pdf_id": pdf_id, "preview_path": item["preview_path"], "download_path": item["download_path"]}


@router.patch("/{pdf_id}")
async def update_my_pdf(request: Request, pdf_id: int, payload: UserPdfUpdateRequest) -> dict:
    user = await require_permission(request, "library:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    fields = payload.model_fields_set
    kwargs: dict[str, Any] = {}
    for name in ("title", "doi", "authors", "year", "source_info", "license_info", "version_type", "reading_status", "private_note"):
        if name in fields:
            kwargs[name] = getattr(payload, name)
        elif name in {"doi", "year", "source_info", "license_info"}:
            kwargs[name] = "__unset__"
    try:
        item = await run_in_threadpool(deps.private_files.update_user_pdf_sync, user["id"], pdf_id, **kwargs)
    except ValueError as exc:
        raise InvalidSearchQueryError(str(exc) or "参数不正确。") from exc
    return {"pdf": item, **item}


@router.delete("/{pdf_id}")
async def delete_my_pdf(request: Request, pdf_id: int) -> dict:
    user = await require_permission(request, "library:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    return await run_in_threadpool(
        deps.private_files.delete_user_pdf_sync,
        user["id"],
        pdf_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


async def _serve_private_pdf(request: Request, pdf_id: int, action: str, token: str | None) -> Response:
    user = await require_permission(request, "library:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)
    _verify_token_if_present(request, token, file_id=pdf_id, user_id=user["id"], action=action)
    ip_address, user_agent = request_meta(request)
    data, filename, mime = await run_in_threadpool(
        deps.private_files.read_user_pdf_content_sync,
        user["id"],
        pdf_id,
        action,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return pdf_file_response(data, filename, disposition="inline" if action == "preview" else "attachment")


@router.get("/{pdf_id}/preview")
async def preview_my_pdf(request: Request, pdf_id: int, token: str | None = Query(default=None, max_length=2000)) -> Response:
    return await _serve_private_pdf(request, pdf_id, "preview", token)


@router.get("/{pdf_id}/download")
async def download_my_pdf(request: Request, pdf_id: int, token: str | None = Query(default=None, max_length=2000)) -> Response:
    return await _serve_private_pdf(request, pdf_id, "download", token)