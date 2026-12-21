from __future__ import annotations

import logging
from typing import Any

from app.schemas import FulltextCheckResponse, SearchResponse
from app.services.clock import utc_now_iso
from app.services.doi import normalize_doi
from app.services.search_service import SearchService

logger = logging.getLogger(__name__)

FULLTEXT_STATUS_LABELS = {
    "A": "A · 已确认论文身份并找到合法免费 PDF",
    "B": "B · 找到 PDF 文件，论文身份待确认",
    "C": "C · 已找到论文来源页面或暂未找到可验证 PDF",
    "D": "D · 仅找到失效、受限或付费版本",
    "E": "E · 来源暂时无法访问",
}

_FAILED_CHECK_STATUSES = {"not_pdf", "blocked", "unreachable", "timeout"}


class FulltextCheckService:
    """On-demand full-text check with Redis-backed DOI/PDF verification caches."""

    def __init__(self, search: SearchService, cache: Any | None = None) -> None:
        self.search = search
        self.cache = cache

    @staticmethod
    def classify(response: SearchResponse) -> tuple[str, str, str]:
        verified = response.verified_pdf_count > 0
        if verified:
            return (
                "A",
                "已找到通过 PDF 结构与论文身份核验的合法开放获取全文，可在线预览或下载。",
                "free_pdf",
            )
        candidates = response.pdf_sources or []
        unverified_pdf = [
            c
            for c in candidates
            if (c.check_status or "") == "unverified_pdf"
            or (bool(getattr(c, "is_pdf", False)) and (getattr(c, "verification_status", "") or "") == "unverified")
        ]
        if unverified_pdf:
            return (
                "B",
                "找到有效 PDF 文件，但正文中没有足够证据确认其属于目标论文（论文身份待确认），因此未计为已验证全文；请打开原始来源页面核对。",
                "pdf_unverified",
            )
        legacy_unverified = [c for c in candidates if (getattr(c, "check_status", "") or "") == "unverified"]
        if legacy_unverified:
            return (
                "B",
                "发现了公开全文候选，但尚未完成 PDF 身份与内容核验；可稍后点击“检查全文”重新验证。",
                "landing_only",
            )
        active_statuses = [s for s in (response.source_statuses or []) if s.status != "skipped"]
        all_sources_down = bool(active_statuses) and all(
            s.status in {"error", "timeout"} for s in active_statuses
        )
        if not candidates:
            if all_sources_down:
                return (
                    "E",
                    "所有已启用的全文来源暂时无法访问，当前无法判断是否存在合法免费全文；请稍后重试。",
                    "source_error",
                )
            return (
                "C",
                "公开全文来源未发现可用的开放获取全文记录；这不代表全球不存在免费版本，可通过出版社页面、科研通或机构图书馆等正规渠道获取。",
                "no_free_fulltext",
            )
        failed_candidates = [
            c for c in candidates if (c.check_status or "") in _FAILED_CHECK_STATUSES
        ]
        if len(failed_candidates) == len(candidates):
            only_timeouts = all((c.check_status or "") == "timeout" for c in candidates)
            if only_timeouts or all_sources_down:
                return (
                    "E",
                    "发现了全文候选地址，但来源站点暂时无法访问或检查超时；这不代表论文没有免费版本，请稍后重试。",
                    "source_error",
                )
            return (
                "D",
                "发现了公开全文地址，但链接失效、返回网页/登录页或未通过 PDF 文件头检查。",
                "no_free_fulltext",
            )
        return (
                "C",
                "已找到论文公开来源页面，暂未找到可通过身份核验的 PDF；这不代表全球不存在免费版本，可通过出版社页面、科研通或机构图书馆等正规渠道获取。",
                "landing_only",
            )

    async def check(self, raw_doi: str, *, force_refresh: bool = False) -> FulltextCheckResponse:
        doi = normalize_doi(raw_doi)
        cached_response: SearchResponse | None = None
        if not force_refresh and self.cache is not None:
            cached_data = await self.cache.get_json(SearchService._doi_cache_key(doi))
            if isinstance(cached_data, dict):
                try:
                    cached_response = SearchResponse.model_validate(cached_data)
                except Exception:
                    cached_response = None
        if cached_response is not None:
            SearchService._refresh_pdf_tokens(cached_response, self.search.signer)
            response = cached_response
            from_cache = True
        else:
            response = await self.search.search(doi, use_cache=not force_refresh)
            from_cache = False

        status, reason, mapped_state = self.classify(response)
        return FulltextCheckResponse(
            doi=doi,
            title=response.metadata.title if response.metadata else None,
            status=status,
            status_label=FULLTEXT_STATUS_LABELS.get(status, status),
            reason=reason,
            result_state=mapped_state,
            result_state_label=response.result_state_label,
            checked_at=utc_now_iso(),
            cached=from_cache,
            verified_pdf_count=response.verified_pdf_count,
            candidate_count=len(response.pdf_sources),
            pdf_sources=response.pdf_sources,
            warnings=response.warnings,
            source_statuses=response.source_statuses,
        )