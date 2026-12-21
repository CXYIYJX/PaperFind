from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.routers.common import optional_user_id

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


async def _page_user(request: Request) -> dict | None:
    deps = request.app.state.deps
    if not deps.persistence.enabled:
        return None
    user_id = optional_user_id(request)
    if user_id is None:
        return None
    user = await deps.auth.get_user(user_id)
    if user is None or not user.get("is_active", True):
        return None
    return user


async def _admin_page(request: Request, section: str, title: str) -> HTMLResponse:
    user = await _page_user(request)
    if user is None:
        return RedirectResponse(url=f"/login?next={quote(request.url.path)}", status_code=302)
    if "admin:access" not in set(user.get("permissions") or []):
        return templates.TemplateResponse(
            request=request,
            name="forbidden.html",
            context={"app_version": "1.0.0", "title": "无访问权限"},
            status_code=403,
        )
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "app_version": "1.0.0",
            "section": section,
            "page_title": title,
            "current_user": user,
        },
    )


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def home(request: Request) -> HTMLResponse:
    deps = request.app.state.deps
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "sample_doi": "10.1016/j.ins.2021.06.071",
            "oa_sample_doi": "10.1371/journal.pone.0261234",
            "unpaywall_configured": bool(deps.settings.unpaywall_email),
            "app_version": "1.0.0",
        },
    )


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"next": request.query_params.get("next", ""), "app_version": "1.0.0"},
    )


@router.get("/register", response_class=HTMLResponse, include_in_schema=False)
async def register_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="register.html",
        context={"next": request.query_params.get("next", ""), "app_version": "1.0.0"},
    )


@router.get("/advanced", response_class=HTMLResponse, include_in_schema=False)
async def advanced(request: Request) -> HTMLResponse:
    deps = request.app.state.deps
    return templates.TemplateResponse(
        request=request,
        name="advanced.html",
        context={
            "unpaywall_configured": bool(deps.settings.unpaywall_email),
            "app_version": "1.0.0",
        },
    )


@router.get("/authors", response_class=HTMLResponse, include_in_schema=False)
async def authors_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="authors.html",
        context={"app_version": "1.0.0"},
    )


@router.get("/authors/{author_id:path}", response_class=HTMLResponse, include_in_schema=False)
async def author_detail_page(request: Request, author_id: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="author_detail.html",
        context={"author_id": author_id, "app_version": "1.0.0"},
    )


@router.get("/citations", response_class=HTMLResponse, include_in_schema=False)
async def citations_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="citations.html",
        context={"app_version": "1.0.0"},
    )


@router.get("/library", response_class=HTMLResponse, include_in_schema=False)
async def library_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="library.html",
        context={"app_version": "1.0.0"},
    )


@router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def admin_home_page(request: Request) -> HTMLResponse:
    return await _admin_page(request, "overview", "管理后台")


@router.get("/admin/users", response_class=HTMLResponse, include_in_schema=False)
async def admin_users_page(request: Request) -> HTMLResponse:
    return await _admin_page(request, "users", "用户管理")


@router.get("/admin/invitations", response_class=HTMLResponse, include_in_schema=False)
async def admin_invitations_page(request: Request) -> HTMLResponse:
    return await _admin_page(request, "invitations", "邀请码管理")


@router.get("/admin/sharing", response_class=HTMLResponse, include_in_schema=False)
async def admin_sharing_page(request: Request) -> HTMLResponse:
    return await _admin_page(request, "sharing", "共享文献审核")


@router.get("/admin/audit-logs", response_class=HTMLResponse, include_in_schema=False)
async def admin_audit_logs_page(request: Request) -> HTMLResponse:
    return await _admin_page(request, "audit-logs", "操作日志")


@router.get("/reader/doi/{doi:path}", response_class=HTMLResponse, include_in_schema=False)
async def reader_doi_page(request: Request, doi: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="reader.html",
        context={"paper_id": None, "doi": doi, "app_version": "1.0.0"},
    )


@router.get("/reader/{paper_id}", response_class=HTMLResponse, include_in_schema=False)
async def reader_page(request: Request, paper_id: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="reader.html",
        context={"paper_id": paper_id, "doi": None, "app_version": "1.0.0"},
    )


@router.get("/fulltext", response_class=HTMLResponse, include_in_schema=False)
async def fulltext_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="fulltext.html",
        context={"app_version": "1.0.0"},
    )


@router.get("/paper/{paper_id}/analysis", response_class=HTMLResponse, include_in_schema=False)
async def paper_analysis_page(request: Request, paper_id: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="analysis.html",
        context={"paper_id": paper_id, "app_version": "1.0.0"},
    )


@router.get("/ai", response_class=HTMLResponse, include_in_schema=False)
async def ai_assistant_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="ai.html",
        context={"app_version": "1.0.0"},
    )