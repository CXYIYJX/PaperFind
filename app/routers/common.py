from __future__ import annotations

import logging

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.dependencies import AppDependencies
from app.errors import AuthenticationError, DatabaseUnavailableError, PermissionDeniedError, RateLimitExceededError
from app.services.auth_service import SESSION_COOKIE_NAME
from app.services.rate_limit import SlidingWindowRateLimiter

logger = logging.getLogger(__name__)


def get_deps(request: Request) -> AppDependencies:
    return request.app.state.deps


def client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def enforce_rate_limit(limiter: SlidingWindowRateLimiter, request: Request) -> None:
    allowed, retry_after = await limiter.check(client_key(request))
    if not allowed:
        raise RateLimitExceededError(
            f"请求过于频繁，请在约 {retry_after} 秒后重试。",
            retry_after=retry_after,
        )


def optional_user_id(request: Request) -> int | None:
    deps = get_deps(request)
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return deps.auth.verify_session_token(token)


async def require_user(request: Request) -> dict:
    deps = get_deps(request)
    if not deps.persistence.enabled:
        raise DatabaseUnavailableError(
            "数据库尚未配置（缺少 DATABASE_URL），个人文献管理功能暂不可用。"
        )
    user_id = optional_user_id(request)
    if user_id is None:
        raise AuthenticationError("请先登录后再访问个人文献数据。")
    user = await deps.auth.get_user(user_id)
    if user is None:
        raise AuthenticationError("登录状态已失效，请重新登录。")
    if not user.get("is_active", True):
        raise AuthenticationError("该账户已被禁用，请联系管理员。")
    return user


async def require_permission(request: Request, permission: str) -> dict:
    user = await require_user(request)
    permissions = set(user.get("permissions") or [])
    if permission not in permissions:
        deps = get_deps(request)
        ip_address, user_agent = request_meta(request)
        try:
            await run_in_threadpool(
                deps.collaboration.record_audit_sync,
                actor=user,
                action="permission.denied",
                target_type="permission",
                target_id=permission,
                result="denied",
                detail={"method": request.method, "path": request.url.path},
                ip_address=ip_address,
                user_agent=user_agent,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Failed to persist permission denial audit log")
        raise PermissionDeniedError(f"当前账户角色（{user.get('role_label', user.get('role', '用户'))}）没有执行该操作的权限。")
    return user


def request_meta(request: Request) -> tuple[str, str]:
    return client_key(request), (request.headers.get("user-agent") or "")[:500]