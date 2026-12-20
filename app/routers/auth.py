from __future__ import annotations

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.routers.common import enforce_rate_limit, get_deps, optional_user_id, require_user
from app.services.auth_service import SESSION_COOKIE_NAME

router = APIRouter(prefix="/api/auth")


class RegisterRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)
    display_name: str | None = Field(default=None, max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    settings = get_deps(request).settings
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


@router.post("/register")
async def register(request: Request, response: Response, payload: RegisterRequest) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.auth_limiter, request)
    user = await deps.auth.register(payload.email, payload.password, payload.display_name)
    token = deps.auth.create_session_token(user["id"])
    _set_session_cookie(response, request, token)
    return {"authenticated": True, "user": user}


@router.post("/login")
async def login(request: Request, response: Response, payload: LoginRequest) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.auth_limiter, request)
    user = await deps.auth.login(payload.email, payload.password)
    token = deps.auth.create_session_token(user["id"])
    _set_session_cookie(response, request, token)
    return {"authenticated": True, "user": user}


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict:
    settings = get_deps(request).settings
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return {"ok": True}


@router.get("/me")
async def me(request: Request) -> dict:
    deps = get_deps(request)
    if not deps.persistence.enabled:
        return {"authenticated": False, "user": None, "database_configured": False}
    user_id = optional_user_id(request)
    if user_id is None:
        return {"authenticated": False, "user": None, "database_configured": True}
    user = await deps.auth.get_user(user_id)
    if user is None:
        return {"authenticated": False, "user": None, "database_configured": True}
    return {"authenticated": True, "user": user, "database_configured": True}


@router.patch("/profile")
async def update_profile(request: Request, payload: ProfileUpdateRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    updated = await deps.auth.update_profile(user["id"], payload.display_name)
    return {"authenticated": True, "user": updated or user}