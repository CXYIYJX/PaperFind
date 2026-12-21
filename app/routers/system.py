from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from app.routers.common import get_deps
from app.services.clock import utc_now_iso

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/system")


@router.get("/status")
async def system_status(request: Request) -> dict:
    deps = get_deps(request)
    settings = deps.settings
    db_connected = False
    db_error = None
    if deps.database.configured:
        try:
            db_connected = await run_in_threadpool(deps.database.check_connection)
        except Exception as exc:  # noqa: BLE001
            logger.warning("System status database check failed: %s", type(exc).__name__)
            db_error = "数据库连接检查失败"
    migration = await run_in_threadpool(deps.database.migration_revision) if deps.database.configured else None
    cache_status = deps.cache.status()
    return {
        "service": "paperfind",
        "version": "1.0.0",
        "environment": settings.app_env,
        "database": {
            "configured": deps.database.configured,
            "connected": bool(db_connected),
            "dialect": deps.database.dialect_name(),
            "migration_revision": migration,
            "persistence_enabled": bool(deps.database.configured and db_connected),
            "error": db_error,
        },
        "redis": cache_status,
        "cache_ttls": {
            "doi_seconds": settings.cache_ttl_doi_seconds,
            "title_search_seconds": settings.cache_ttl_title_search_seconds,
            "author_search_seconds": settings.cache_ttl_author_search_seconds,
            "author_detail_seconds": settings.cache_ttl_author_detail_seconds,
            "citation_seconds": settings.cache_ttl_citation_seconds,
            "pdf_verified_seconds": settings.cache_ttl_pdf_result_seconds,
            "pdf_invalid_seconds": settings.cache_ttl_pdf_invalid_seconds,
            "source_status_seconds": settings.cache_ttl_source_status_seconds,
        },
        "fulltext": {
            "worker": deps.fulltext_queue.status(),
            "max_pdf_bytes": settings.fulltext_max_pdf_bytes,
            "max_pages": settings.fulltext_max_pages,
        },
        "ai": {
            "configured": bool(settings.ai_configured),
            "mode": "llm" if settings.ai_configured else "extractive_fallback",
            "model": settings.ai_model if settings.ai_configured else None,
        },
        "timestamp": utc_now_iso(),
    }