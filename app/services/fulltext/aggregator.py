from __future__ import annotations

import asyncio
import copy
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.errors import PaperFindError, UpstreamTimeoutError
from app.schemas import PdfSource, SourceStatus
from app.services.cache import TTLCache
from app.services.clock import utc_now_iso
from app.services.fulltext.base import FullTextSource, RawLocation
from app.services.labels import host_type_label, oa_status_label, version_group_label, version_label
from app.services.pdf_service import PdfCheckResult, PdfService
from app.services.urls import canonicalize_url

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AggregationResult:
    candidates: list[PdfSource] = field(default_factory=list)
    verified_count: int = 0
    candidate_count: int = 0
    broken_links: int = 0
    source_verified_hits: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    source_statuses: list[SourceStatus] = field(default_factory=list)


@dataclass(slots=True)
class _CandidateState:
    raw: RawLocation
    pdf_url: str | None = None
    landing_page_url: str | None = None
    final_url: str | None = None
    check_status: str = "unchecked"
    check_message: str = "尚未检查"
    last_checked_at: str = field(default_factory=utc_now_iso)
    http_status: int | None = None
    content_type: str | None = None
    direct_access: bool = False
    resolved_from_landing: bool = False
    score: int = 0


def _raw_score(raw: RawLocation) -> int:
    score = 0
    if raw.is_best:
        score += 20
    if raw.provider == "unpaywall":
        score += 8
    elif raw.provider == "openalex":
        score += 6
    elif raw.provider == "openalex_content":
        score += 7
    elif raw.provider == "europepmc":
        score += 5
    elif raw.provider == "pmc":
        score += 4
    elif raw.provider in {"arxiv", "biorxiv", "medrxiv"}:
        score += 4
    elif raw.provider == "doaj":
        score += 3
    elif raw.provider == "core":
        score += 2
    if raw.host_type == "publisher":
        score += 6
    if raw.version == "publishedVersion":
        score += 6
    elif raw.version == "acceptedVersion":
        score += 3
    elif raw.version == "submittedVersion":
        score += 2
    if raw.pdf_url:
        score += 5
    if raw.host_name:
        score += 1
    if raw.published_date:
        score += 1
    return score


def _location_keys(raw: RawLocation) -> set[str]:
    keys: set[str] = set()
    if raw.pdf_url:
        keys.add("pdf:" + canonicalize_url(raw.pdf_url))
    if raw.landing_page_url:
        keys.add("landing:" + canonicalize_url(raw.landing_page_url))
    return keys


def _merge_raw(target: RawLocation, incoming: RawLocation) -> None:
    if not target.pdf_url and incoming.pdf_url:
        target.pdf_url = incoming.pdf_url
        if target.host_name == "OpenAlex" and incoming.provider != "openalex_content":
            target.is_cached = False
    if not target.landing_page_url and incoming.landing_page_url:
        target.landing_page_url = incoming.landing_page_url
    if not target.host_name and incoming.host_name:
        target.host_name = incoming.host_name
    if target.host_type == "unknown" and incoming.host_type != "unknown":
        target.host_type = incoming.host_type
    if not target.version and incoming.version:
        target.version = incoming.version
    if not target.license and incoming.license:
        target.license = incoming.license
    if not target.published_date and incoming.published_date:
        target.published_date = incoming.published_date
    if incoming.has_tei:
        target.has_tei = True
    if incoming.is_best:
        target.is_best = True


class FullTextAggregator:
    """Collects OA locations from every source, verifies PDFs, deduplicates and ranks them."""

    def __init__(
        self,
        pdf_service: PdfService,
        *,
        max_candidates: int = 10,
        check_concurrency: int = 6,
        source_cache_ttl_seconds: int = 300,
        candidate_timeout_seconds: float = 6.0,
    ) -> None:
        self.pdf_service = pdf_service
        self.max_candidates = max(1, int(max_candidates))
        self._check_semaphore = asyncio.Semaphore(max(1, int(check_concurrency)))
        self._source_cache = TTLCache(ttl_seconds=source_cache_ttl_seconds, max_items=256)
        self.candidate_timeout_seconds = max(1.0, float(candidate_timeout_seconds))

    async def _collect_one(self, source: FullTextSource, doi: str) -> tuple[list[RawLocation], SourceStatus, str | None]:
        label = getattr(source, "provider_label", source.name)
        if not getattr(source, "configured", True):
            message = getattr(source, "skip_message", "当前来源未配置，已跳过。")
            return [], SourceStatus(
                provider=source.name,
                provider_label=label,
                status="skipped",
                message=message,
            ), None

        cache_key = f"source:{source.name}:{doi.lower()}"
        cached = self._source_cache.get(cache_key)
        if isinstance(cached, tuple) and len(cached) == 2:
            locations, status = copy.deepcopy(cached)
            status.cached = True
            status.duration_ms = 0
            return locations, status, None

        started = time.perf_counter()
        try:
            locations = await source.collect(doi)
        except Exception as exc:  # one broken source must never break the whole search
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("Full-text source %s failed: %s", source.name, exc)
            timeout = isinstance(exc, UpstreamTimeoutError)
            if timeout:
                message = f"{label} 响应超时。"
            elif isinstance(exc, PaperFindError):
                message = f"{label} 暂时不可用：{exc.message}"
            else:
                message = f"{label} 全文来源暂时不可用。"
            status = SourceStatus(
                provider=source.name,
                provider_label=label,
                status="timeout" if timeout else "error",
                message=message,
                duration_ms=elapsed_ms,
            )
            return [], status, message

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        locations = [item for item in locations if isinstance(item, RawLocation)]
        status = SourceStatus(
            provider=source.name,
            provider_label=label,
            status="ok" if locations else "empty",
            message="返回公开全文候选位置。" if locations else "未发现公开全文记录。",
            candidates=len(locations),
            duration_ms=elapsed_ms,
        )
        if locations:
            self._source_cache.set(cache_key, (copy.deepcopy(locations), status.model_copy(deep=True)))
        return locations, status, None

    def _deduplicate(self, locations: list[RawLocation]) -> list[RawLocation]:
        ordered = sorted(locations, key=_raw_score, reverse=True)
        kept: list[RawLocation] = []
        kept_keys: list[set[str]] = []
        for raw in ordered:
            keys = _location_keys(raw)
            if not keys:
                continue
            match_index: int | None = None
            for index, existing_keys in enumerate(kept_keys):
                if keys & existing_keys:
                    match_index = index
                    break
            if match_index is None:
                kept.append(raw)
                kept_keys.append(set(keys))
            else:
                _merge_raw(kept[match_index], raw)
                kept_keys[match_index] |= keys
        return kept

    @staticmethod
    def _apply_check(state: _CandidateState, result: PdfCheckResult) -> None:
        state.final_url = result.final_url
        state.check_status = result.status
        state.check_message = result.message
        state.last_checked_at = result.checked_at
        state.http_status = result.http_status
        state.content_type = result.content_type
        state.direct_access = result.verified

    async def _safe_resolve_candidates(self, landing_url: str | None) -> list[str]:
        if not landing_url:
            return []
        try:
            return await self.pdf_service.resolve_pdf_candidates(landing_url)
        except Exception:
            logger.exception("Landing-page PDF discovery failed for %s", landing_url)
            return []

    async def _prepare(self, state: _CandidateState) -> None:
        async with self._check_semaphore:
            try:
                await asyncio.wait_for(
                    self._prepare_impl(state),
                    timeout=self.candidate_timeout_seconds,
                )
            except asyncio.TimeoutError:
                state.check_status = "timeout"
                state.check_message = "检查该来源超时，已跳过此候选，未计入可用全文。"
                state.last_checked_at = utc_now_iso()
                state.direct_access = False
            except Exception as exc:
                logger.exception("Unexpected PDF check failure")
                state.check_status = "unreachable"
                state.check_message = "检查该来源时出现异常，暂时无法确认是否可直接访问。"
                state.last_checked_at = utc_now_iso()
                state.direct_access = False
                _ = exc

    async def _prepare_impl(self, state: _CandidateState) -> None:
        if state.pdf_url:
            result = await self.pdf_service.check_pdf(state.pdf_url)
            if (
                not result.verified
                and state.landing_page_url
                and canonicalize_url(state.landing_page_url) != canonicalize_url(state.pdf_url)
            ):
                resolved = await self._safe_resolve_candidates(state.landing_page_url)
                for candidate_url in resolved:
                    if canonicalize_url(candidate_url) == canonicalize_url(state.pdf_url):
                        continue
                    alternative = await self.pdf_service.check_pdf(candidate_url)
                    if alternative.verified:
                        state.pdf_url = candidate_url
                        state.resolved_from_landing = True
                        self._apply_check(state, alternative)
                        state.check_message = (
                            "原 PDF 直链未通过检查，已从来源页面重新定位到可访问的 PDF 并通过校验。"
                        )
                        return
            self._apply_check(state, result)
            return

        if state.landing_page_url:
            resolved = await self._safe_resolve_candidates(state.landing_page_url)
            last_result: PdfCheckResult | None = None
            for candidate_url in resolved:
                result = await self.pdf_service.check_pdf(candidate_url)
                if result.verified:
                    state.pdf_url = candidate_url
                    state.resolved_from_landing = True
                    self._apply_check(state, result)
                    state.check_message = "已从来源页面定位到 PDF 并通过可靠性检查。"
                    return
                last_result = result

            if resolved and last_result is not None:
                state.pdf_url = resolved[0]
                self._apply_check(state, last_result)
                state.check_message = f"来源页面提供的 PDF 链接未通过检查：{last_result.message}"
            else:
                state.check_status = "landing_page_only"
                state.check_message = "该记录只提供来源页面，未自动发现可直接访问的 PDF 直链。"
                state.last_checked_at = utc_now_iso()
            return

        state.check_status = "unchecked"
        state.check_message = "缺少可检查的 PDF 地址或来源页面。"
        state.last_checked_at = utc_now_iso()

    async def search(
        self,
        doi: str,
        sources: list[FullTextSource],
        *,
        oa_status: str | None,
    ) -> AggregationResult:
        collected = await asyncio.gather(*(self._collect_one(source, doi) for source in sources))
        raw_locations: list[RawLocation] = []
        errors: list[str] = []
        source_statuses: list[SourceStatus] = []
        for locations, status, error in collected:
            raw_locations.extend(locations)
            source_statuses.append(status)
            if error:
                errors.append(error)

        deduplicated = self._deduplicate(raw_locations)[: self.max_candidates]
        states = [
            _CandidateState(
                raw=raw,
                pdf_url=raw.pdf_url,
                landing_page_url=raw.landing_page_url,
                score=_raw_score(raw),
            )
            for raw in deduplicated
        ]

        await asyncio.gather(*(self._prepare(state) for state in states))

        def sort_key(state: _CandidateState) -> tuple[int, int, str]:
            if state.check_status == "verified_pdf" and state.direct_access:
                group = 0
            elif state.check_status in {"landing_page_only", "unchecked"}:
                group = 1
            else:
                group = 2
            return (group, -state.score, (state.pdf_url or state.landing_page_url or "").lower())

        states.sort(key=sort_key)

        candidates: list[PdfSource] = []
        recommended_assigned = False
        verified_count = 0
        broken_links = 0
        source_verified_hits: dict[str, int] = {}

        for state in states:
            raw = state.raw
            verified = state.check_status == "verified_pdf" and state.direct_access
            if verified:
                verified_count += 1
                source_verified_hits[raw.provider] = source_verified_hits.get(raw.provider, 0) + 1
            if state.pdf_url and state.check_status not in {"verified_pdf", "landing_page_only", "unchecked"}:
                broken_links += 1

            is_recommended = verified and not recommended_assigned
            if is_recommended:
                recommended_assigned = True

            candidates.append(
                PdfSource(
                    provider=raw.provider,
                    provider_label=raw.provider_label,
                    host_name=raw.host_name,
                    host_type=raw.host_type,
                    host_type_label=host_type_label(raw.host_type),
                    version=raw.version or "unknown",
                    version_label=version_label(raw.version),
                    oa_status=oa_status,
                    oa_status_label=oa_status_label(oa_status),
                    license=raw.license,
                    published_date=raw.published_date,
                    is_cached=raw.is_cached,
                    has_tei=raw.has_tei,
                    pdf_url=state.pdf_url,
                    landing_page_url=state.landing_page_url or raw.landing_page_url,
                    final_url=state.final_url,
                    direct_access=verified,
                    check_status=state.check_status,
                    check_message=state.check_message,
                    last_checked_at=state.last_checked_at,
                    http_status=state.http_status,
                    content_type=state.content_type,
                    is_recommended=is_recommended,
                )
            )

        verified_by_provider: dict[str, int] = {}
        for candidate in candidates:
            if candidate.direct_access:
                verified_by_provider[candidate.provider] = verified_by_provider.get(candidate.provider, 0) + 1
        for status in source_statuses:
            status.verified = sum(
                count
                for provider, count in verified_by_provider.items()
                if provider == status.provider or provider.startswith(status.provider + "_")
            )

        return AggregationResult(
            candidates=candidates,
            verified_count=verified_count,
            candidate_count=len(deduplicated),
            broken_links=broken_links,
            source_verified_hits=source_verified_hits,
            errors=errors,
            source_statuses=source_statuses,
        )