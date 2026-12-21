from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.errors import InvalidSearchQueryError
from app.routers.common import enforce_rate_limit, get_deps, request_meta, require_permission
from app.services.access_control import normalize_role

router = APIRouter(prefix="/api/invitations")


class InvitationCreateRequest(BaseModel):
    count: int = Field(default=1, ge=1, le=50)
    max_uses: int = Field(default=1, ge=1, le=1000)
    expires_at: datetime | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    note: str | None = Field(default=None, max_length=500)


class InvitationStatusRequest(BaseModel):
    status: str = Field(max_length=16)


@router.get("")
async def list_invitations(
    request: Request,
    status: str | None = Query(default=None),
) -> dict:
    await require_permission(request, "admin:invitations:manage")
    deps = get_deps(request)
    items = await run_in_threadpool(deps.collaboration.list_invitations_sync, status=status)
    return {"items": items, "total": len(items)}


@router.post("")
async def create_invitations(request: Request, payload: InvitationCreateRequest) -> dict:
    actor = await require_permission(request, "admin:invitations:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    expires_at = payload.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        expires_at = expires_at.astimezone(timezone.utc)
    elif payload.expires_in_days is not None:
        expires_at = datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)
    ip_address, user_agent = request_meta(request)
    items = await run_in_threadpool(
        deps.collaboration.create_invitations_sync,
        actor=actor,
        count=payload.count,
        max_uses=payload.max_uses,
        expires_at=expires_at,
        note=payload.note,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"items": items, "total": len(items), "invitation": items[0] if items else None}


@router.get("/{invitation_id}")
async def invitation_detail(request: Request, invitation_id: int) -> dict:
    await require_permission(request, "admin:invitations:manage")
    deps = get_deps(request)
    return await run_in_threadpool(deps.collaboration.list_invitation_usages_sync, invitation_id)


@router.get("/{invitation_id}/usages")
async def invitation_usages(request: Request, invitation_id: int) -> dict:
    await require_permission(request, "admin:invitations:manage")
    deps = get_deps(request)
    return await run_in_threadpool(deps.collaboration.list_invitation_usages_sync, invitation_id)


@router.patch("/{invitation_id}")
async def update_invitation(request: Request, invitation_id: int, payload: InvitationStatusRequest) -> dict:
    actor = await require_permission(request, "admin:invitations:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    return await run_in_threadpool(
        deps.collaboration.update_invitation_status_sync,
        actor=actor,
        invitation_id=invitation_id,
        status=payload.status.strip().lower(),
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.delete("/{invitation_id}")
async def revoke_invitation(request: Request, invitation_id: int) -> dict:
    actor = await require_permission(request, "admin:invitations:manage")
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    ip_address, user_agent = request_meta(request)
    revoked = await run_in_threadpool(
        deps.collaboration.revoke_invitation_sync,
        actor=actor,
        invitation_id=invitation_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return {"ok": True, "invitation": revoked, "id": revoked.get("id"), "status": revoked.get("status")}