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


async def _render(request: Request, name: str, *, title: str | None = None, **extra: object) -> HTMLResponse:
    current_user = await _page_user(request)
    context: dict[str, object] = {
        "app_version": "1.0.0",
        "current_user": current_user,
        "page_title": title,
        **extra,
    }
    return templates.TemplateResponse(request=request, name=name, context=context)


async def _admin_page(request: Request, section: str, title: str) -> HTMLResponse:
    user = await _page_user(request)
    if user is None:
        return RedirectResponse(url=f"/login?next={quote(request.url.path)}", status_code=302)
    if "admin:access" not in set(user.get("permissions") or []):
        return templates.TemplateResponse(
            request=request,
            name="forbidden.html",
            context={"app_version": "1.0.0", "title": "无访问权限", "current_user": user},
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
    return await _render(
        request,
        "index.html",
        sample_doi="10.1016/j.ins.2021.06.071",
        oa_sample_doi="10.1371/journal.pone.0261234",
        unpaywall_configured=bool(deps.settings.unpaywall_email),
    )


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page(request: Request) -> HTMLResponse:
    return await _render(
        request,
        "login.html",
        title="登录",
        next=request.query_params.get("next", ""),
    )


@router.get("/register", response_class=HTMLResponse, include_in_schema=False)
async def register_page(request: Request) -> HTMLResponse:
    return await _render(
        request,
        "register.html",
        title="邀请码注册",
        next=request.query_params.get("next", ""),
    )


@router.get("/profile", response_class=HTMLResponse, include_in_schema=False)
async def profile_page(request: Request) -> HTMLResponse:
    user = await _page_user(request)
    if user is None:
        return RedirectResponse(url=f"/login?next={quote(request.url.path)}", status_code=302)
    return await _render(request, "profile.html", title="个人中心")


@router.get("/advanced", response_class=HTMLResponse, include_in_schema=False)
async def advanced(request: Request) -> HTMLResponse:
    deps = request.app.state.deps
    return await _render(
        request,
        "advanced.html",
        unpaywall_configured=bool(deps.settings.unpaywall_email),
    )


@router.get("/authors", response_class=HTMLResponse, include_in_schema=False)
async def authors_page(request: Request) -> HTMLResponse:
    return await _render(request, "authors.html")


@router.get("/authors/{author_id:path}", response_class=HTMLResponse, include_in_schema=False)
async def author_detail_page(request: Request, author_id: str) -> HTMLResponse:
    return await _render(request, "author_detail.html", author_id=author_id)


@router.get("/citations", response_class=HTMLResponse, include_in_schema=False)
async def citations_page(request: Request) -> HTMLResponse:
    return await _render(request, "citations.html")


@router.get("/library", response_class=HTMLResponse, include_in_schema=False)
async def library_page(request: Request) -> HTMLResponse:
    return await _render(request, "library.html", title="我的文献")


@router.get("/shared-library", response_class=HTMLResponse, include_in_schema=False)
async def shared_library_page(request: Request) -> HTMLResponse:
    user = await _page_user(request)
    if user is None:
        return RedirectResponse(url=f"/login?next={quote(request.url.path)}", status_code=302)
    return await _render(request, "shared_library.html", title="共享文献库")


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
    return await _render(request, "reader.html", paper_id=None, doi=doi)


@router.get("/reader/{paper_id}", response_class=HTMLResponse, include_in_schema=False)
async def reader_page(request: Request, paper_id: str) -> HTMLResponse:
    return await _render(request, "reader.html", paper_id=paper_id, doi=None)


@router.get("/fulltext", response_class=HTMLResponse, include_in_schema=False)
async def fulltext_page(request: Request) -> HTMLResponse:
    return await _render(request, "fulltext.html")


@router.get("/paper/{paper_id}/analysis", response_class=HTMLResponse, include_in_schema=False)
async def paper_analysis_page(request: Request, paper_id: str) -> HTMLResponse:
    return await _render(request, "analysis.html", paper_id=paper_id)


@router.get("/ai", response_class=HTMLResponse, include_in_schema=False)
async def ai_assistant_page(request: Request) -> HTMLResponse:
    return await _render(request, "ai.html")


@router.get("/sources", response_class=HTMLResponse, include_in_schema=False)
async def sources_diagnostics_page(request: Request) -> HTMLResponse:
    return await _render(request, "sources.html", title="数据源诊断")