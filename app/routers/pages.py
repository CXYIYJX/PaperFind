from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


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