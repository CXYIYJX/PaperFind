from __future__ import annotations

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.errors import InvalidSearchQueryError, ResourceNotFoundError
from app.routers.common import enforce_rate_limit, get_deps, optional_user_id, require_user

router = APIRouter(prefix="/api")


class FulltextProcessRequest(BaseModel):
    token: str | None = Field(default=None, max_length=4000)
    force: bool = False


class ReadingProgressRequest(BaseModel):
    current_page: int = Field(ge=1)
    total_pages: int = Field(ge=1)
    progress_percent: float = Field(ge=0, le=100)
    reading_status: str | None = None


class SummaryRequest(BaseModel):
    analysis_type: str = "summary"
    force: bool = False


class CompareRequest(BaseModel):
    paper_ids: list[int] = Field(min_length=2, max_length=6)
    focus: str | None = Field(default=None, max_length=300)


class QARequest(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    paper_ids: list[int] | None = None
    collection_id: int | None = None
    top_k: int = Field(default=4, ge=1, le=8)


class ReviewRequest(BaseModel):
    paper_ids: list[int] | None = None
    collection_id: int | None = None
    topic: str | None = Field(default=None, max_length=300)


# ---------------------------------------------------------------------------
# Reader bootstrap + reading progress
# ---------------------------------------------------------------------------


@router.get("/reader/bootstrap")
async def reader_bootstrap(
    request: Request,
    paper_id: int | None = Query(default=None, ge=1),
    doi: str | None = Query(default=None, max_length=300),
    token: str | None = Query(default=None, max_length=4000),
    page: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None, max_length=120),
) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    user_id = optional_user_id(request)
    return await deps.reader_service.build_bootstrap(
        paper_id=paper_id,
        doi=doi,
        token=token,
        user_id=user_id,
        requested_page=page,
        query=q,
    )


@router.get("/reader/{paper_id}/progress")
async def get_reading_progress(request: Request, paper_id: int) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    paper = await run_in_threadpool(deps.phase5_store.get_paper_sync, paper_id)
    if paper is None:
        raise ResourceNotFoundError("论文不存在。")
    progress = await run_in_threadpool(deps.phase5_store.get_progress_sync, user["id"], paper_id)
    return {"paper_id": paper_id, "progress": progress}


@router.post("/reader/{paper_id}/progress")
async def save_reading_progress(request: Request, paper_id: int, payload: ReadingProgressRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    try:
        progress = await run_in_threadpool(
            deps.phase5_store.upsert_progress_sync,
            user["id"],
            paper_id,
            current_page=payload.current_page,
            total_pages=payload.total_pages,
            progress_percent=payload.progress_percent,
            reading_status=payload.reading_status,
        )
    except ValueError as exc:
        raise InvalidSearchQueryError(str(exc)) from exc
    return {"paper_id": paper_id, "progress": progress}


# ---------------------------------------------------------------------------
# Full-text extraction jobs / structured parse
# ---------------------------------------------------------------------------


@router.post("/papers/{paper_id}/fulltext/process")
async def enqueue_fulltext(request: Request, paper_id: int, payload: FulltextProcessRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    source_url = None
    if payload.token:
        source_url = deps.signer.verify(payload.token)
    paper = await run_in_threadpool(deps.phase5_store.get_paper_sync, paper_id)
    if paper is None:
        raise ResourceNotFoundError("论文不存在。")
    result = await deps.fulltext_queue.enqueue(
        paper_id,
        source_url=source_url,
        force=bool(payload.force),
    )
    await deps.persistence.record_history(user["id"], "fulltext_process", paper.get("doi") or str(paper_id), 1)
    return result


@router.get("/papers/{paper_id}/fulltext/status")
async def fulltext_status(request: Request, paper_id: int) -> dict:
    deps = get_deps(request)
    paper = await run_in_threadpool(deps.phase5_store.get_paper_sync, paper_id)
    if paper is None:
        raise ResourceNotFoundError("论文不存在。")
    latest_ft = await run_in_threadpool(deps.phase5_store.latest_fulltext_sync, paper_id, ready_only=False)
    latest_job = await run_in_threadpool(deps.phase5_store.latest_job_for_paper_sync, paper_id)
    return {
        "paper_id": paper_id,
        "ready": bool(latest_ft and latest_ft.get("status") == "ready"),
        "fulltext": latest_ft,
        "latest_job": latest_job,
    }


@router.get("/papers/{paper_id}/fulltext")
async def paper_fulltext(request: Request, paper_id: int) -> dict:
    await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    bundle = await run_in_threadpool(deps.phase5_store.get_fulltext_bundle_sync, paper_id, ready_only=False, include_chunks=False)
    if not bundle.get("exists"):
        raise ResourceNotFoundError("论文不存在。")
    fulltext = bundle.get("fulltext")
    if not fulltext or fulltext.get("status") != "ready":
        bundle["sections"] = []
        bundle["chunks_count"] = 0
    bundle["latest_job"] = await run_in_threadpool(deps.phase5_store.latest_job_for_paper_sync, paper_id)
    return bundle


@router.get("/fulltext/jobs/{job_id}")
async def get_fulltext_job(request: Request, job_id: int) -> dict:
    deps = get_deps(request)
    job = await run_in_threadpool(deps.phase5_store.get_job_sync, job_id)
    if job is None:
        raise ResourceNotFoundError("全文提取任务不存在。")
    return job


@router.get("/fulltext/status")
async def fulltext_index_status(request: Request) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    stats = await run_in_threadpool(deps.phase5_store.fulltext_index_stats_sync)
    return {"index": stats, "worker": deps.fulltext_queue.status()}


@router.get("/fulltext/search")
async def fulltext_search(
    request: Request,
    q: str = Query(default="", max_length=200),
    doi: str | None = Query(default=None, max_length=300),
    title: str | None = Query(default=None, max_length=300),
    author: str | None = Query(default=None, max_length=200),
    section: str | None = Query(default=None, max_length=120),
    year_from: int | None = Query(default=None, ge=1400, le=2200),
    year_to: int | None = Query(default=None, ge=1400, le=2200),
    doc_type: str | None = Query(default=None, max_length=80),
    favorites_only: bool = Query(default=False),
    scope: str = Query(default="fulltext", max_length=20),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
) -> dict:
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    user_id = optional_user_id(request)
    return await deps.fulltext_search.search(
        q=q,
        doi=doi,
        title=title,
        author=author,
        section=section,
        year_from=year_from,
        year_to=year_to,
        doc_type=doc_type,
        favorites_only=favorites_only,
        user_id=user_id,
        scope=scope,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------------------
# AI research assistant
# ---------------------------------------------------------------------------


@router.get("/papers/{paper_id}/analysis")
async def get_paper_analysis(request: Request, paper_id: int, analysis_type: str = Query(default="summary")) -> dict:
    await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.library_limiter, request)
    if analysis_type != "summary":
        raise InvalidSearchQueryError("当前仅支持 summary 单篇论文总结。")
    paper = await run_in_threadpool(deps.phase5_store.get_paper_sync, paper_id)
    if paper is None:
        raise ResourceNotFoundError("论文不存在。")
    cached = await deps.ai_service.get_cached_summary(paper_id)
    return {"exists": cached is not None, "paper": paper, "analysis": cached}


@router.post("/papers/{paper_id}/analysis")
async def generate_paper_analysis(request: Request, paper_id: int, payload: SummaryRequest) -> dict:
    await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.ai_limiter, request)
    if payload.analysis_type != "summary":
        raise InvalidSearchQueryError("当前仅支持 summary 单篇论文总结。")
    return await deps.ai_service.summarize_paper(paper_id, force=bool(payload.force))


@router.post("/ai/compare")
async def ai_compare(request: Request, payload: CompareRequest) -> dict:
    await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.ai_limiter, request)
    return await deps.ai_service.compare_papers(payload.paper_ids, focus=payload.focus)


@router.post("/ai/qa")
async def ai_qa(request: Request, payload: QARequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.ai_limiter, request)
    return await deps.ai_service.answer_question(
        user["id"],
        payload.question,
        paper_ids=payload.paper_ids,
        collection_id=payload.collection_id,
        top_k=payload.top_k,
    )


@router.post("/ai/review")
async def ai_review(request: Request, payload: ReviewRequest) -> dict:
    user = await require_user(request)
    deps = get_deps(request)
    await enforce_rate_limit(deps.ai_limiter, request)
    return await deps.ai_service.build_review(
        user["id"],
        paper_ids=payload.paper_ids,
        collection_id=payload.collection_id,
        topic=payload.topic,
    )