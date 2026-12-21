from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.errors import FileTokenError, PaperFindError
from app.routers.common import enforce_rate_limit, get_deps, request_meta, require_permission
from app.routers.files import pdf_file_response

router = APIRouter(prefix="/api/admin")


class UserStatusRequest(BaseModel):
    is_active: bool


class UserRoleRequest(BaseModel):
    role: str = Field(max_length=32)


class AdminUserCreateRequest(BaseModel):
    email: str = Field(max_length=254)
    username: str = Field(max_length=40)
    password: str = Field(max_length=256)
    display_name: str | None = Field(default=None, max_length=80)


class SystemSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_notice: str | None = Field(default=None, max_length=500)
    shared_library_enabled: bool | None = None
    shared_upload_enabled: bool | None = None
    shared_download_enabled: bool | None = None


class ReportResolveRequest(BaseModel):
    status: str = Field(max_length=16)
    resolution_note: str | None = Field(default=None, max_length=500)
    disable_paper: bool = False


def _system_snapshot(request: Request) -> dict[str, Any]:
    deps = get_deps(request)
    cache = deps.cache.status()
    return {
        "app_env": deps.settings.app_env,
        "database": {
            "configured": deps.database.configured,
            "connected": deps.database.check_connection() if deps.database.configured else False,
            "dialect": deps.database.dialect_name(),
            "migration_revision": deps.database.migration_revision(),
        },
        "redis": {
            "configured": cache.get("configured"),
            "connected": cache.get("connected"),
            "backend": cache.get("backend"),
            "fallback": cache.get("fallback"),
            "hits": cache.get("hits"),
            "misses": cache.get("misses"),
            "errors": cache.get("errors"),
        },
        "fulltext_worker": deps.fulltext_queue.status(),
        "ai": {"configured": deps.settings.ai_configured, "mode": "llm" if deps.settings.ai_configured else "extractive_fallback"},
    }


@router.get("/overview")
async def admin_overview(request: Request) -> dict:
    actor = await require_permission(request, "admin:stats:view")
    deps = get_deps(request)
    overview = await run_in_threadpool(deps.collaboration.admin_overview_sync, actor=actor)
    overview["permissions"] = sorted(actor.get("permissions") or [])
    overview["actor"] = {
        "id": actor.get("id"),
        "username": actor.get("username"),
        "role": actor.get("role"),
        "role_label": actor.get("role_label"),
    }
    if "admin:system:status" in set(actor.get("permissions") or []):
        overview["system"] = await run_in_threadpool(_system_snapshot, request)
    return overview


@router.get("/system-status")
async def admin_system_status(request: Request) -> dict:
    await require_permission(request, "admin:system:status")
    return await run_in_threadpool(_system_snapshot, request)


@router.get("/settings")
async def get_system_settings(request: Request) -> dict:
    await require_permission(request, "admin:access")
    deps = get_deps(request)
    settings = await run_in_threadpool(deps.collaboration.get_settings_sync)
    return {"settings": settings}


@router.patch("/settings")
async def update_system_settings(request: Request, payload: SystemSettingsRequest) -> dict:
    actor = await require_permission(request, "admin:system:settings")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    updates = {key: getattr(payload, key) for key in payload.model_fields_set}
    settings = await run_in_threadpool(
        deps.collaboration.update_settings_sync,
        actor=actor,
        updates=updates,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"settings": settings}


@router.get("/users")
async def list_users(
    request: Request,
    q: str | None = Query(default=None, max_length=120),
    role: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    await require_permission(request, "admin:users:view")
    deps = get_deps(request)
    return await run_in_threadpool(
        deps.collaboration.list_users_sync,
        q=q,
        role=role,
        status=status,
        page=page,
        page_size=page_size,
    )


@router.post("/users")
async def create_user(request: Request, payload: AdminUserCreateRequest) -> dict:
    actor = await require_permission(request, "admin:users:create")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    normalized_email = deps.auth._normalize_email(payload.email)
    clean_password = deps.auth._validate_password(payload.password)
    password_hash = await run_in_threadpool(deps.auth.hash_password, clean_password)
    user = await run_in_threadpool(
        deps.collaboration.create_user_direct_sync,
        actor=actor,
        email=normalized_email,
        username=payload.username,
        password_hash=password_hash,
        display_name=payload.display_name,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"user": user}


@router.patch("/users/{user_id}/status")
async def update_user_status(request: Request, user_id: int, payload: UserStatusRequest) -> dict:
    actor = await require_permission(request, "admin:users:disable")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    try:
        user = await run_in_threadpool(
            deps.collaboration.update_user_status_sync,
            actor=actor,
            target_id=user_id,
            is_active=payload.is_active,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except PaperFindError as exc:
        await run_in_threadpool(
            deps.collaboration.record_audit_sync,
            actor=actor,
            action="user.enable" if payload.is_active else "user.disable",
            target_type="user",
            target_id=str(user_id),
            result="denied",
            detail={"error": exc.code},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        raise
    return {"user": user}


@router.patch("/users/{user_id}/role")
async def update_user_role(request: Request, user_id: int, payload: UserRoleRequest) -> dict:
    actor = await require_permission(request, "admin:users:role")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    try:
        user = await run_in_threadpool(
            deps.collaboration.update_user_role_sync,
            actor=actor,
            target_id=user_id,
            new_role=payload.role,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except PaperFindError as exc:
        await run_in_threadpool(
            deps.collaboration.record_audit_sync,
            actor=actor,
            action="user.role_change",
            target_type="user",
            target_id=str(user_id),
            result="denied",
            detail={"error": exc.code, "requested_role": payload.role},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        raise
    return {"user": user}


@router.delete("/users/{user_id}")
async def delete_user(request: Request, user_id: int) -> dict:
    actor = await require_permission(request, "admin:users:delete")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    try:
        result = await run_in_threadpool(
            deps.collaboration.delete_user_sync,
            actor=actor,
            target_id=user_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except PaperFindError as exc:
        await run_in_threadpool(
            deps.collaboration.record_audit_sync,
            actor=actor,
            action="user.delete",
            target_type="user",
            target_id=str(user_id),
            result="denied",
            detail={"error": exc.code},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        raise
    return result


@router.get("/sharing/requests")
async def admin_sharing_requests(
    request: Request,
    status: str | None = Query(default=None),
) -> dict:
    actor = await require_permission(request, "admin:sharing:review")
    deps = get_deps(request)
    return await run_in_threadpool(
        deps.shared_library.list_sharing_requests_sync,
        requester=actor,
        scope="all",
        status=status,
    )


@router.get("/sharing/requests/{request_id}/preview")
async def admin_preview_sharing_request(
    request: Request,
    request_id: int,
    token: str | None = Query(default=None, max_length=2000),
) -> Response:
    actor = await require_permission(request, "admin:sharing:review")
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)
    if token:
        data = deps.file_signer.verify(token)
        if (
            data["file_type"] != "sharing_request"
            or data["file_id"] != request_id
            or data["user_id"] != actor["id"]
            or data["action"] != "preview"
        ):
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


@router.get("/sharing/papers")
async def admin_shared_papers(
    request: Request,
    status: str | None = Query(default=None),
) -> dict:
    actor = await require_permission(request, "admin:shared:manage")
    deps = get_deps(request)
    return await run_in_threadpool(deps.shared_library.list_admin_shared_sync, actor=actor, status=status)


@router.get("/reports")
async def admin_reports(
    request: Request,
    status: str | None = Query(default=None),
) -> dict:
    actor = await require_permission(request, "admin:reports:manage")
    deps = get_deps(request)
    return await run_in_threadpool(deps.shared_library.list_reports_sync, actor=actor, status=status)


@router.post("/reports/{report_id}/resolve")
async def admin_resolve_report(request: Request, report_id: int, payload: ReportResolveRequest) -> dict:
    actor = await require_permission(request, "admin:reports:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    report = await run_in_threadpool(
        deps.shared_library.resolve_report_sync,
        actor=actor,
        report_id=report_id,
        status=payload.status,
        resolution_note=payload.resolution_note,
        disable_paper=payload.disable_paper,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"report": report, **report}


@router.get("/file-access-logs")
async def admin_file_access_logs(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    action: str | None = Query(default=None, max_length=64),
    file_type: str | None = Query(default=None, max_length=32),
) -> dict:
    actor = await require_permission(request, "admin:audit:view")
    deps = get_deps(request)
    return await run_in_threadpool(
        deps.shared_library.list_file_access_logs_sync,
        actor=actor,
        page=page,
        page_size=page_size,
        action=action,
        file_type=file_type,
    )


@router.get("/audit-logs")
async def list_audit_logs(
    request: Request,
    action: str | None = Query(default=None, max_length=80),
    actor_user_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict:
    await require_permission(request, "admin:audit:view")
    deps = get_deps(request)
    return await run_in_threadpool(
        deps.collaboration.list_audit_logs_sync,
        action=action,
        actor_user_id=actor_user_id,
        page=page,
        page_size=page_size,
    )