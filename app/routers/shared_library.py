from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.errors import FileTokenError
from app.routers.common import enforce_rate_limit, get_deps, request_meta, require_permission, require_user
from app.routers.files import pdf_file_response

router = APIRouter(prefix="/api/shared-library")


class SharingRequestCreate(BaseModel):
    user_pdf_id: int = Field(ge=1)
    source_info: str = Field(max_length=1000)
    license_info: str = Field(max_length=500)
    version_type: str = Field(default="other", max_length=40)
    copyright_confirmed: bool = False
    note: str | None = Field(default=None, max_length=1000)


class ReviewDecisionRequest(BaseModel):
    review_note: str | None = Field(default=None, max_length=500)
    download_allowed: bool = True


class SharedStatusRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class ReportCreateRequest(BaseModel):
    reason: str = Field(max_length=64)
    details: str | None = Field(default=None, max_length=2000)


@router.get("")
async def list_shared_library(
    request: Request,
    q: str | None = Query(default=None, max_length=120),
    year: int | None = Query(default=None, ge=1000, le=2100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    user = await require_permission(request, "shared:view")
    deps = get_deps(request)
    return await run_in_threadpool(
        deps.shared_library.list_shared_library_sync,
        viewer_id=user["id"],
        q=q,
        year=year,
        page=page,
        page_size=page_size,
    )


@router.post("/requests")
async def create_sharing_request(request: Request, payload: SharingRequestCreate) -> dict:
    user = await require_permission(request, "shared:upload_request")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.create_sharing_request_sync,
        owner_user_id=user["id"],
        user_pdf_id=payload.user_pdf_id,
        source_info=payload.source_info,
        license_info=payload.license_info,
        version_type=payload.version_type,
        copyright_confirmed=payload.copyright_confirmed,
        note=payload.note,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"request": item, **item}


@router.get("/requests")
async def list_sharing_requests(
    request: Request,
    scope: str = Query(default="mine"),
    status: str | None = Query(default=None),
) -> dict:
    user = await require_permission(request, "shared:view")
    deps = get_deps(request)
    return await run_in_threadpool(
        deps.shared_library.list_sharing_requests_sync,
        requester=user,
        scope=scope,
        status=status,
    )


@router.post("/requests/{request_id}/withdraw")
async def withdraw_sharing_request(request: Request, request_id: int) -> dict:
    user = await require_permission(request, "shared:upload_request")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.withdraw_request_sync,
        owner_user_id=user["id"],
        request_id=request_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"request": item, **item}


@router.post("/requests/{request_id}/approve")
async def approve_sharing_request(request: Request, request_id: int, payload: ReviewDecisionRequest) -> dict:
    actor = await require_permission(request, "admin:sharing:review")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.approve_request_sync,
        actor=actor,
        request_id=request_id,
        download_allowed=payload.download_allowed,
        review_note=payload.review_note,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"shared_paper": item, **item}


@router.post("/requests/{request_id}/reject")
async def reject_sharing_request(request: Request, request_id: int, payload: ReviewDecisionRequest) -> dict:
    actor = await require_permission(request, "admin:sharing:review")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.reject_request_sync,
        actor=actor,
        request_id=request_id,
        review_note=payload.review_note or "",
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"request": item, **item}


@router.get("/requests/{request_id}/preview")
async def preview_sharing_request_file(
    request: Request,
    request_id: int,
    token: str | None = Query(default=None, max_length=2000),
) -> Response:
    actor = await require_permission(request, "admin:sharing:review")
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)
    if token:
        data = deps.file_signer.verify(token)
        if data["file_type"] != "sharing_request" or data["file_id"] != request_id or data["user_id"] != actor["id"] or data["action"] != "preview":
            raise FileTokenError("审核预览链接与当前管理员或申请不匹配，请重新获取。")
    ip_address, user_agent = request_meta(request)
    content, filename, _mime = await run_in_threadpool(
        deps.shared_library.read_request_preview_content_sync,
        actor=actor,
        request_id=request_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return pdf_file_response(content, filename, disposition="inline")


@router.post("/{shared_paper_id}/withdraw")
async def withdraw_shared_paper(request: Request, shared_paper_id: int) -> dict:
    user = await require_permission(request, "shared:upload_request")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.withdraw_shared_sync,
        owner_user_id=user["id"],
        shared_paper_id=shared_paper_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"shared_paper": item, **item}


@router.post("/{shared_paper_id}/disable")
async def disable_shared_paper(request: Request, shared_paper_id: int, payload: SharedStatusRequest) -> dict:
    actor = await require_permission(request, "admin:shared:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.set_shared_status_sync,
        actor=actor,
        shared_paper_id=shared_paper_id,
        status="disabled",
        note=payload.note,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"shared_paper": item, **item}


@router.post("/{shared_paper_id}/enable")
async def enable_shared_paper(request: Request, shared_paper_id: int, payload: SharedStatusRequest) -> dict:
    actor = await require_permission(request, "admin:shared:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.set_shared_status_sync,
        actor=actor,
        shared_paper_id=shared_paper_id,
        status="approved",
        note=payload.note,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"shared_paper": item, **item}


@router.post("/{shared_paper_id}/favorite")
async def favorite_shared_paper(request: Request, shared_paper_id: int) -> dict:
    user = await require_permission(request, "shared:favorite")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    return await run_in_threadpool(deps.shared_library.add_shared_favorite_sync, user_id=user["id"], shared_paper_id=shared_paper_id)


@router.delete("/{shared_paper_id}/favorite")
async def unfavorite_shared_paper(request: Request, shared_paper_id: int) -> dict:
    user = await require_permission(request, "shared:favorite")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    return await run_in_threadpool(deps.shared_library.remove_shared_favorite_sync, user_id=user["id"], shared_paper_id=shared_paper_id)


@router.post("/{shared_paper_id}/report")
async def report_shared_paper(request: Request, shared_paper_id: int, payload: ReportCreateRequest) -> dict:
    user = await require_permission(request, "shared:report")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    item = await run_in_threadpool(
        deps.shared_library.create_report_sync,
        reporter_user_id=user["id"],
        shared_paper_id=shared_paper_id,
        reason=payload.reason,
        details=payload.details,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"report": item, **item}


async def _serve_shared_pdf(request: Request, shared_paper_id: int, action: str, token: str | None) -> Response:
    user = await require_permission(request, "shared:view")
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)
    if token:
        data = deps.file_signer.verify(token)
        if data["file_type"] != "shared_pdf" or data["file_id"] != shared_paper_id or data["user_id"] != user["id"] or data["action"] != action:
            raise FileTokenError("共享文件访问链接与当前用户或文件不匹配，请重新获取。")
    ip_address, user_agent = request_meta(request)
    content, filename, _mime = await run_in_threadpool(
        deps.shared_library.read_shared_content_sync,
        viewer_id=user["id"],
        shared_paper_id=shared_paper_id,
        action=action,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return pdf_file_response(content, filename, disposition="inline" if action == "preview" else "attachment")


@router.get("/{shared_paper_id}/preview")
async def preview_shared_paper(request: Request, shared_paper_id: int, token: str | None = Query(default=None, max_length=2000)) -> Response:
    return await _serve_shared_pdf(request, shared_paper_id, "preview", token)


@router.get("/{shared_paper_id}/download")
async def download_shared_paper(request: Request, shared_paper_id: int, token: str | None = Query(default=None, max_length=2000)) -> Response:
    return await _serve_shared_pdf(request, shared_paper_id, "download", token)