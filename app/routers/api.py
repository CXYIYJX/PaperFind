from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from app.dependencies import AppDependencies
from app.errors import PDFUnavailableError, RateLimitExceededError
from app.schemas import (
    AdvancedSearchRequest,
    AdvancedSearchResponse,
    AuthorDetailResponse,
    AuthorSearchResponse,
    CitationGraphResponse,
    MultiSearchResponse,
    SearchResponse,
)
from app.services.labels import provider_label
from app.services.rate_limit import SlidingWindowRateLimiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")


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


@router.get("/search", response_model=SearchResponse)
async def search_paper(
    request: Request,
    doi: str = Query(..., description="DOI，例如 10.1016/j.ins.2021.06.071"),
) -> SearchResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    return await deps.search.search(doi)


@router.post("/search/advanced", response_model=AdvancedSearchResponse)
async def search_advanced(
    request: Request,
    payload: AdvancedSearchRequest,
) -> AdvancedSearchResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    return await deps.advanced_search.search(payload)


@router.get("/sources/status")
async def sources_status(request: Request) -> dict:
    deps = get_deps(request)
    return await deps.advanced_search.source_status()


@router.get("/authors/search", response_model=AuthorSearchResponse)
async def search_authors(
    request: Request,
    q: str | None = Query(None, max_length=200),
    orcid: str | None = Query(None, max_length=80),
    affiliation: str | None = Query(None, max_length=200),
    field: str | None = Query(None, max_length=120),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=25),
) -> AuthorSearchResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    return await deps.author_service.search(
        q=q,
        orcid=orcid,
        affiliation=affiliation,
        field=field,
        page=page,
        page_size=page_size,
    )


@router.get("/authors/{author_id:path}", response_model=AuthorDetailResponse)
async def author_detail(request: Request, author_id: str) -> AuthorDetailResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    return await deps.author_service.get_author(author_id)


@router.get("/citations/paper", response_model=CitationGraphResponse)
async def citation_paper(
    request: Request,
    doi: str = Query(..., description="论文 DOI"),
    year_from: int | None = Query(None, ge=1400, le=2200),
    year_to: int | None = Query(None, ge=1400, le=2200),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=25),
) -> CitationGraphResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    return await deps.citation_service.get_citation_graph(
        doi,
        year_from=year_from,
        year_to=year_to,
        page=page,
        page_size=page_size,
    )


@router.get("/search/multi", response_model=MultiSearchResponse)
async def search_multi(
    request: Request,
    q: str = Query(..., description="标题、关键词、作者姓名或 PMID"),
    mode: str = Query("title", description="title | keywords | author | pmid"),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=20),
) -> MultiSearchResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    return await deps.multi_search.search(mode=mode, query=q, page=page, page_size=page_size)


def _safe_filename(doi: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", doi).strip("._")
    if not cleaned:
        cleaned = "paper"
    return f"paperfind-{cleaned[:80]}.pdf"


async def _serve_pdf(request: Request, token: str, *, attachment: bool) -> StreamingResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)

    original_url = deps.signer.verify(token)
    context = deps.pdf.stream_verified(original_url)
    try:
        upstream = await context.__aenter__()
    except PDFUnavailableError:
        raise
    except Exception as exc:
        logger.warning("Failed to open PDF stream: %s", exc)
        raise PDFUnavailableError("该 PDF 链接当前无法访问，请重新检索或稍后重试。") from exc

    async def body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes(64 * 1024):
                if chunk:
                    yield chunk
        except Exception as exc:
            logger.warning("PDF stream interrupted: %s", exc)
        finally:
            await context.__aexit__(None, None, None)

    doi = getattr(request.state, "doi", None) or "preview"
    filename = _safe_filename(doi) if attachment else "paperfind-preview.pdf"
    disposition = "attachment" if attachment else "inline"
    headers = {
        "Content-Disposition": f'{disposition}; filename="{filename}"',
        "Cache-Control": "private, no-store, max-age=0",
        "X-Content-Type-Options": "nosniff",
    }
    return StreamingResponse(body(), media_type="application/pdf", headers=headers)


@router.get("/pdf/view")
async def view_pdf(request: Request, token: str = Query(...)) -> StreamingResponse:
    return await _serve_pdf(request, token, attachment=False)


@router.get("/pdf/download")
async def download_pdf(
    request: Request,
    token: str = Query(...),
    name: str | None = Query(default=None, max_length=120),
) -> StreamingResponse:
    if name:
        request.state.doi = name
    return await _serve_pdf(request, token, attachment=True)


@router.get("/stats")
async def stats_summary(request: Request) -> dict:
    deps = get_deps(request)
    summary = await deps.stats.summary()
    providers = set(summary.get("source_hits", {}).keys()) | set(
        summary.get("source_hit_searches", {}).keys()
    )
    summary["source_labels"] = {name: provider_label(name) for name in providers}
    return summary