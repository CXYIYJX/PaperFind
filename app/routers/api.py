from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import AsyncIterator

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.dependencies import AppDependencies
from app.errors import PDFUnavailableError, RateLimitExceededError
from app.routers.common import optional_user_id
from app.schemas import (
    AdvancedSearchRequest,
    AdvancedSearchResponse,
    AuthorDetailResponse,
    AuthorSearchResponse,
    CitationGraphResponse,
    FulltextCheckRequest,
    FulltextCheckResponse,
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
    user_id = optional_user_id(request)
    response = await deps.search.search(doi)
    warning = await deps.persistence.save_search_response(response, user_id)
    if warning:
        response.warnings = [*response.warnings, warning]
    return response


@router.post("/fulltext/check", response_model=FulltextCheckResponse)
async def check_fulltext(request: Request, payload: FulltextCheckRequest) -> FulltextCheckResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)
    response = await deps.fulltext_check.check(payload.doi, force_refresh=payload.force_refresh)
    user_id = optional_user_id(request)
    if user_id is not None:
        await deps.persistence.record_history(
            user_id, "fulltext_check", response.doi, response.verified_pdf_count
        )
    return response


@router.post("/search/advanced", response_model=AdvancedSearchResponse)
async def search_advanced(
    request: Request,
    payload: AdvancedSearchRequest,
) -> AdvancedSearchResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    user_id = optional_user_id(request)
    response = await deps.advanced_search.search(payload)
    query_bits = [condition.value for condition in payload.conditions if condition.value]
    if payload.secondary_query:
        query_bits.append(payload.secondary_query)
    query_text = " | ".join(query_bits) or "筛选条件检索"
    warning = await deps.persistence.save_paper_items(response.results, "advanced", query_text, user_id)
    if warning:
        response.warnings = [*response.warnings, warning]
    return response


@router.get("/sources/status")
async def sources_status(request: Request) -> dict:
    deps = get_deps(request)
    cache_key = "sources:status:v4"
    if deps.cache is not None:
        cached = await deps.cache.get_json(cache_key)
        if isinstance(cached, dict):
            return cached
    data = await deps.advanced_search.source_status()
    try:
        from app.services.repository_discovery import build_fulltext_source_diagnostics, build_repository_registry

        registry = build_repository_registry(deps.settings)
        try:
            await run_in_threadpool(deps.discovery_store.seed_repository_sources_sync, registry)
            rows = await run_in_threadpool(deps.discovery_store.list_repository_sources_sync)
        except Exception:
            rows = []
        summary = await deps.stats.summary()
        data["fulltext_diagnostics"] = build_fulltext_source_diagnostics(
            deps.settings,
            summary.get("source_metrics") or {},
            rows,
        )
        data["repository_sources"] = registry
        try:
            data["discovery_store"] = await run_in_threadpool(deps.discovery_store.stats_sync)
        except Exception:
            data["discovery_store"] = {}
    except Exception:
        data.setdefault("fulltext_diagnostics", [])
        data.setdefault("repository_sources", [])
    if deps.cache is not None:
        await deps.cache.set_json(cache_key, data, deps.settings.cache_ttl_source_status_seconds)
    return data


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
    response = await deps.author_service.search(
        q=q,
        orcid=orcid,
        affiliation=affiliation,
        field=field,
        page=page,
        page_size=page_size,
    )
    warning = await deps.persistence.save_author_search(response)
    if warning:
        response.warnings = [*response.warnings, warning]
    user_id = optional_user_id(request)
    if user_id is not None:
        query_text = q or orcid or affiliation or field or ""
        await deps.persistence.record_history(user_id, "author_search", query_text, response.total)
    return response


@router.get("/authors/{author_id:path}", response_model=AuthorDetailResponse)
async def author_detail(request: Request, author_id: str) -> AuthorDetailResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    response = await deps.author_service.get_author(author_id)
    warning = await deps.persistence.save_author_detail(response)
    if warning:
        response.warnings = [*response.warnings, warning]
    user_id = optional_user_id(request)
    if user_id is not None:
        await deps.persistence.record_history(user_id, "author_detail", author_id, response.works_total)
    return response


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
    response = await deps.citation_service.get_citation_graph(
        doi,
        year_from=year_from,
        year_to=year_to,
        page=page,
        page_size=page_size,
    )
    warning = await deps.persistence.save_citation_graph(response)
    if warning:
        response.warnings = [*response.warnings, warning]
    user_id = optional_user_id(request)
    if user_id is not None:
        await deps.persistence.record_history(user_id, "citation", response.doi, response.cited_by_total)
    return response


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
    cache_key = "search:multi:v2:" + hashlib.sha256(
        f"{mode.strip().lower()}|{' '.join(q.split()).lower()}|{page}|{page_size}".encode("utf-8")
    ).hexdigest()
    cached_data = await deps.cache.get_json(cache_key) if deps.cache is not None else None
    from_cache = False
    if isinstance(cached_data, dict):
        try:
            response = MultiSearchResponse.model_validate(cached_data)
            from_cache = True
        except Exception:
            from_cache = False
    if not from_cache:
        response = await deps.multi_search.search(mode=mode, query=q, page=page, page_size=page_size)
        if deps.cache is not None and response.result_state != "source_error":
            ttl = deps.settings.cache_ttl_title_search_seconds
            await deps.cache.set_json(cache_key, response.model_dump(mode="json"), ttl)
    if isinstance(cached_data, dict) and from_cache:
        pass
    user_id = optional_user_id(request)
    warning = await deps.persistence.save_paper_items(
        response.results, mode.strip().lower() or "title", q, user_id
    )
    if warning:
        response.warnings = [*response.warnings, warning]
    return response


def _safe_filename(doi: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", doi).strip("._")
    if not cleaned:
        cleaned = "paper"
    return f"paperfind-{cleaned[:80]}.pdf"


async def _serve_pdf(request: Request, token: str, *, attachment: bool) -> StreamingResponse:
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)

    original_url = deps.signer.verify(token)
    range_header = request.headers.get("range") if not attachment else None
    if range_header and not range_header.startswith("bytes="):
        range_header = None
    context = deps.pdf.stream_verified(original_url, range_header=range_header)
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
        "Accept-Ranges": "bytes",
    }
    for header_name in ("content-range", "content-length"):
        value = upstream.headers.get(header_name)
        if value:
            headers[header_name] = value
    status_code = 206 if (not attachment and upstream.status_code == 206) else 200
    return StreamingResponse(body(), status_code=status_code, media_type="application/pdf", headers=headers)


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


# ===== Phase 7: global full-text discovery endpoints =====


class PdfVerifyRequest(BaseModel):
    url: str = Field(max_length=2000)
    expected_doi: str | None = Field(default=None, max_length=300)
    expected_title: str | None = Field(default=None, max_length=1000)
    license_info: str | None = Field(default=None, max_length=500)


@router.post("/pdf/verify")
async def verify_pdf_deep(request: Request, payload: PdfVerifyRequest) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.pdf_limiter, request)
    result = await deps.pdf.check_pdf(
        payload.url,
        expected_doi=payload.expected_doi,
        expected_title=payload.expected_title,
        license_info=payload.license_info,
    )
    try:
        await run_in_threadpool(deps.discovery_store.record_verification_sync, url=payload.url, result=result)
    except Exception:
        logger.warning("Failed to persist verification record", exc_info=True)
    return {
        "url": payload.url,
        "status": result.status,
        "verification_status": result.verification_status,
        "verified": result.verified,
        "is_pdf": result.is_pdf,
        "direct_access": result.direct_access,
        "identity_status": result.identity_status,
        "identity_reason": result.identity_reason,
        "http_status": result.http_status,
        "content_type": result.content_type,
        "file_size": result.file_size,
        "structure_checked": result.structure_checked,
        "has_eof": result.has_eof,
        "access_restriction": result.access_restriction,
        "message": result.message,
        "final_url": result.final_url,
        "checked_at": result.checked_at,
        "cached": result.cached,
    }


@router.get("/fulltext/stored/{doi:path}")
async def stored_fulltext_discovery(request: Request, doi: str) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    stored = await run_in_threadpool(deps.discovery_store.get_paper_discovery_sync, doi)
    return {"doi": doi, "stored": stored}


@router.get("/fulltext/discovery/{doi:path}")
async def fulltext_discovery(request: Request, doi: str) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.search_limiter, request)
    response = await deps.search.search(doi)
    try:
        stored = await run_in_threadpool(deps.discovery_store.get_paper_discovery_sync, doi)
    except Exception:
        stored = {}
    return {
        "query_doi": response.query_doi,
        "title": response.metadata.title,
        "result_state": response.result_state,
        "result_state_label": response.result_state_label,
        "fulltext_discovery": response.fulltext_discovery.model_dump() if response.fulltext_discovery else None,
        "versions": [v.model_dump() for v in response.versions],
        "author_profiles": [p.model_dump() for p in response.author_profiles],
        "repository_records": [r.model_dump() for r in response.repository_records],
        "pdf_sources": [p.model_dump() for p in response.pdf_sources],
        "source_statuses": [s.model_dump() for s in response.source_statuses],
        "access_options": response.access_options.model_dump() if response.access_options else None,
        "stored": stored,
    }


@router.get("/repository/sources")
async def repository_sources(request: Request) -> dict:
    deps = get_deps(request)
    from app.services.repository_discovery import build_repository_registry

    registry = build_repository_registry(deps.settings)
    rows: list[dict] = []
    try:
        await run_in_threadpool(deps.discovery_store.seed_repository_sources_sync, registry)
        rows = await run_in_threadpool(deps.discovery_store.list_repository_sources_sync)
    except Exception:
        logger.warning("Repository registry database access failed", exc_info=True)
    return {"registry": registry, "database": rows}