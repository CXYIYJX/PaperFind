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
from app.services.labels import (
    classify_pdf_document_type,
    host_type_label,
    license_status_for,
    license_status_label,
    normalize_license_category,
    oa_status_label,
    pdf_document_type_label,
    verification_status_from_check,
    verification_status_label,
    version_group_label,
    version_label,
    version_type_key,
    version_type_label,
)
from app.services.fulltext.matching import normalize_doi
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
    pending_verification_count: int = 0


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
    version_type: str = "unknown"
    version_evidence: str | None = None
    verification_status: str = "unverified"
    identity_status: str = "source_unverified"
    identity_basis: str | None = None
    identity_confidence: str = "none"
    identity_score: float = 0.0
    identity_evidence: list[str] = field(default_factory=list)
    extracted_doi: str | None = None
    extracted_title: str | None = None
    extracted_authors: list[str] = field(default_factory=list)
    extracted_year: int | None = None
    extracted_journal: str | None = None
    pdf_text_extracted: bool = False
    text_extraction_status: str | None = None
    doi_match: bool = False
    title_match: bool = False
    author_match: bool = False
    year_match: bool = False
    source_metadata_match: bool = False
    verification_evidence: list[str] = field(default_factory=list)
    file_size: int | None = None
    access_restriction: str | None = None
    page_count: int | None = None
    document_type: str = "unknown"
    is_full_paper: bool = False
    is_conference_abstract: bool = False


def _raw_score(raw: RawLocation) -> int:
    """Phase 7 scoring: verification is applied later; here favor better versions/licenses."""

    version_type = version_type_key(raw.version, host_type=raw.host_type, pdf_url=raw.pdf_url)
    version_score = {
        "published_pdf": 30,
        "version_of_record": 26,
        "accepted_manuscript": 18,
        "preprint": 12,
        "unknown": 5,
    }.get(version_type, 5)
    score = version_score
    if raw.license:
        score += 4
    if raw.pdf_url:
        score += 4
    if raw.is_best:
        score += 3
    if raw.host_type == "publisher":
        score += 2
    if raw.host_type == "repository":
        score += 2
    if raw.host_name:
        score += 1
    if raw.published_date:
        score += 1
    if raw.source_url or raw.landing_page_url:
        score += 1
    # Provider name is only a tiny tie-breaker; never let it outweigh verification/version.
    provider_tie = {
        "unpaywall": 2,
        "openalex": 2,
        "openaire": 2,
        "semantic_scholar": 2,
        "openalex_content": 1,
        "europepmc": 1,
        "pmc": 1,
        "arxiv": 1,
        "biorxiv": 1,
        "medrxiv": 1,
        "doaj": 1,
        "hal": 1,
        "zenodo": 1,
        "figshare": 1,
        "core": 1,
        "osf_preprints": 1,
    }.get(raw.provider, 0)
    return score + provider_tie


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
    if not target.source_url and incoming.source_url:
        target.source_url = incoming.source_url
    if not target.version_evidence and incoming.version_evidence:
        target.version_evidence = incoming.version_evidence
    if not target.embargo and incoming.embargo:
        target.embargo = incoming.embargo
    if not target.repository_name and incoming.repository_name:
        target.repository_name = incoming.repository_name
    if not target.institution_name and incoming.institution_name:
        target.institution_name = incoming.institution_name
    if not target.match_basis and incoming.match_basis:
        target.match_basis = incoming.match_basis


def build_versions(candidates: list[PdfSource]) -> list[dict[str, Any]]:
    """Group all version files for one paper; never drops distinct versions."""

    grouped: dict[str, dict[str, Any]] = {}
    ordered_types = ("published_pdf", "version_of_record", "accepted_manuscript", "preprint", "unknown")
    for candidate in candidates:
        vtype = candidate.version_type or "unknown"
        bucket = grouped.get(vtype)
        if bucket is None:
            bucket = {
                "version": candidate.version or "unknown",
                "version_label": candidate.version_label,
                "version_type": vtype,
                "version_type_label": candidate.version_type_label,
                "files": [],
                "verified_pdf_count": 0,
                "sources": [],
            }
            grouped[vtype] = bucket
        bucket["files"].append(
            {
                "source_name": candidate.source_name or candidate.provider_label,
                "provider": candidate.provider,
                "source_url": candidate.source_url or candidate.landing_page_url,
                "pdf_url": candidate.pdf_url,
                "license": candidate.license,
                "version": candidate.version or "unknown",
                "version_label": candidate.version_label,
                "version_type": vtype,
                "version_type_label": candidate.version_type_label,
                "version_evidence": candidate.version_evidence,
                "verification_status": candidate.verification_status,
                "verification_status_label": candidate.verification_status_label,
                "check_status": candidate.check_status,
                "check_message": candidate.check_message,
                "is_verified_pdf": candidate.is_verified_pdf,
                "is_downloadable": candidate.is_downloadable,
                "direct_access": candidate.direct_access,
                "identity_status": candidate.identity_status,
                "identity_match_basis": candidate.identity_match_basis,
                "identity_confidence": candidate.identity_confidence,
                "identity_score": candidate.identity_score,
                "identity_evidence": candidate.identity_evidence,
                "extracted_doi": candidate.extracted_doi,
                "extracted_title": candidate.extracted_title,
                "extracted_authors": candidate.extracted_authors,
                "extracted_year": candidate.extracted_year,
                "extracted_journal": candidate.extracted_journal,
                "pdf_text_extracted": candidate.pdf_text_extracted,
                "text_extraction_status": candidate.text_extraction_status,
                "doi_match": candidate.doi_match,
                "title_match": candidate.title_match,
                "author_match": candidate.author_match,
                "year_match": candidate.year_match,
                "source_metadata_match": candidate.source_metadata_match,
                "verification_evidence": list(candidate.verification_evidence or candidate.identity_evidence),
                "published_date": candidate.published_date,
                "embargo": candidate.embargo,
                "license_note": candidate.access_restriction,
                "access_restriction": candidate.access_restriction,
                "license_category": candidate.license_category,
                "license_category_label": candidate.license_category_label,
                "license_status": candidate.license_status,
                "license_status_label": candidate.license_status_label,
                "license_evidence": candidate.license or candidate.source_url or candidate.landing_page_url,
                "is_redistributable": candidate.is_redistributable,
                "page_count": candidate.page_count,
                "document_type": candidate.document_type,
                "document_type_label": candidate.document_type_label,
                "is_full_paper": candidate.is_full_paper,
                "is_conference_abstract": candidate.is_conference_abstract,
                "doi_relation": candidate.doi_relation,
                "version_relation": candidate.version_relation,
                "preview_path": candidate.preview_path,
                "download_path": candidate.download_path,
                "last_checked_at": candidate.last_checked_at,
            }
        )
        if candidate.is_verified_pdf:
            bucket["verified_pdf_count"] += 1
        source_name = candidate.source_name or candidate.provider_label
        if source_name not in bucket["sources"]:
            bucket["sources"].append(source_name)
    ordered = [grouped[key] for key in ordered_types if key in grouped]
    extra = [grouped[key] for key in grouped if key not in ordered_types]
    return ordered + extra


def build_discovery_summary(
    *,
    paper_id: str | None,
    candidates: list[PdfSource],
    last_updated_at: str,
    match_basis: str | None = None,
) -> dict[str, Any]:
    version_keys = {candidate.version_type or "unknown" for candidate in candidates}
    verified = [c for c in candidates if c.is_verified_pdf]
    accessible_sources = {
        (c.source_name or c.provider_label) for c in candidates if c.verification_status == "verified"
    }
    restricted = [c for c in candidates if c.verification_status in {"restricted", "blocked"}]
    unverified = [c for c in candidates if c.verification_status == "unverified"]
    failed = [c for c in candidates if c.verification_status in {"invalid", "unavailable", "mismatch"}]
    return {
        "paper_id": paper_id,
        "total_versions": len(version_keys),
        "verified_pdf_count": len(verified),
        "accessible_source_count": len(accessible_sources),
        "restricted_source_count": len(restricted),
        "unverified_count": len(unverified),
        "failed_count": len(failed),
        "candidate_count": len(candidates),
        "last_updated_at": last_updated_at,
        "match_basis": match_basis or "doi_query",
        "note": "候选结果来自当前已启用来源，不代表全球全部学术资源总量。",
    }


class FullTextAggregator:
    """Collects OA locations from every source, verifies PDFs, deduplicates and ranks them."""

    def __init__(
        self,
        pdf_service: PdfService,
        *,
        max_candidates: int = 24,
        check_concurrency: int = 4,
        source_cache_ttl_seconds: int = 300,
        candidate_timeout_seconds: float = 6.0,
        sync_verify_limit: int | None = None,
    ) -> None:
        self.pdf_service = pdf_service
        self.max_candidates = max(1, int(max_candidates))
        self.sync_verify_limit = (
            self.max_candidates
            if sync_verify_limit is None
            else max(1, min(int(sync_verify_limit), self.max_candidates))
        )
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
        state.verification_status = result.verification_status or verification_status_from_check(
            result.status,
            verified=result.verified,
            identity_status=getattr(result, "identity_status", None),
            restricted=result.status == "restricted",
        )
        state.identity_status = getattr(result, "identity_status", None) or "unverified"
        state.identity_basis = (
            getattr(result, "identity_basis", None)
            or getattr(result, "identity_reason", None)
            or state.identity_basis
        )
        state.identity_confidence = getattr(result, "identity_confidence", None) or "none"
        state.identity_score = float(getattr(result, "identity_score", 0.0) or 0.0)
        state.identity_evidence = list(getattr(result, "identity_evidence", None) or [])
        state.extracted_doi = getattr(result, "extracted_doi", None)
        state.extracted_title = getattr(result, "extracted_title", None)
        state.extracted_authors = list(getattr(result, "extracted_authors", None) or [])
        state.extracted_year = getattr(result, "extracted_year", None)
        state.extracted_journal = getattr(result, "extracted_journal", None)
        state.pdf_text_extracted = bool(getattr(result, "pdf_text_extracted", False))
        state.text_extraction_status = getattr(result, "text_extraction_status", None)
        state.doi_match = bool(getattr(result, "doi_match", False))
        state.title_match = bool(getattr(result, "title_match", False))
        state.author_match = bool(getattr(result, "author_match", False))
        state.year_match = bool(getattr(result, "year_match", False))
        state.source_metadata_match = bool(getattr(result, "source_metadata_match", False))
        state.verification_evidence = list(getattr(result, "verification_evidence", None) or [])
        state.file_size = getattr(result, "file_size", None)
        state.access_restriction = getattr(result, "access_restriction", None)
        state.page_count = getattr(result, "page_count", None)
        state.document_type = str(getattr(result, "document_type", None) or "unknown")
        state.is_full_paper = bool(getattr(result, "is_full_paper", False))
        state.is_conference_abstract = bool(getattr(result, "is_conference_abstract", False))

    async def _safe_resolve_candidates(self, landing_url: str | None) -> list[str]:
        if not landing_url:
            return []
        try:
            return await self.pdf_service.resolve_pdf_candidates(landing_url)
        except Exception:
            logger.exception("Landing-page PDF discovery failed for %s", landing_url)
            return []

    async def _prepare(
        self,
        state: _CandidateState,
        *,
        expected_doi: str | None = None,
        expected_title: str | None = None,
        expected_authors: list[str] | None = None,
        expected_year: int | None = None,
    ) -> None:
        async with self._check_semaphore:
            try:
                await asyncio.wait_for(
                    self._prepare_impl(
                        state,
                        expected_doi=expected_doi,
                        expected_title=expected_title,
                        expected_authors=expected_authors,
                        expected_year=expected_year,
                    ),
                    timeout=self.candidate_timeout_seconds,
                )
            except asyncio.TimeoutError:
                state.check_status = "timeout"
                state.check_message = "检查该来源超时，已跳过此候选，未计入可用全文。"
                state.last_checked_at = utc_now_iso()
                state.direct_access = False
                state.verification_status = "unavailable"
            except Exception as exc:
                logger.exception("Unexpected PDF check failure")
                state.check_status = "unreachable"
                state.check_message = "检查该来源时出现异常，暂时无法确认是否可直接访问。"
                state.last_checked_at = utc_now_iso()
                state.direct_access = False
                state.verification_status = "unavailable"
                _ = exc

    async def _prepare_impl(
        self,
        state: _CandidateState,
        *,
        expected_doi: str | None = None,
        expected_title: str | None = None,
        expected_authors: list[str] | None = None,
        expected_year: int | None = None,
    ) -> None:
        check_kwargs = {
            "expected_doi": expected_doi,
            "expected_title": expected_title,
            "expected_authors": expected_authors,
            "expected_year": expected_year,
            "license_info": state.raw.license,
            "source_metadata_match": bool(
                state.raw.match_basis or state.raw.identity_status == "source_match"
            ),
        }
        if state.pdf_url:
            result = await self.pdf_service.check_pdf(state.pdf_url, **check_kwargs)
            if (
                not result.verified
                and state.landing_page_url
                and canonicalize_url(state.landing_page_url) != canonicalize_url(state.pdf_url)
            ):
                resolved = await self._safe_resolve_candidates(state.landing_page_url)
                for candidate_url in resolved:
                    if canonicalize_url(candidate_url) == canonicalize_url(state.pdf_url):
                        continue
                    alternative = await self.pdf_service.check_pdf(candidate_url, **check_kwargs)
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
                result = await self.pdf_service.check_pdf(candidate_url, **check_kwargs)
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
                state.verification_status = "unverified"
            return

        state.check_status = "unchecked"
        state.check_message = "缺少可检查的 PDF 地址或来源页面。"
        state.last_checked_at = utc_now_iso()
        state.verification_status = "unverified"

    async def search(
        self,
        doi: str,
        sources: list[FullTextSource],
        *,
        oa_status: str | None,
        title: str | None = None,
        authors: list[str] | None = None,
        year: int | None = None,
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
        states: list[_CandidateState] = []
        for raw in deduplicated:
            if not raw.source_url:
                raw.source_url = raw.landing_page_url
            if not raw.paper_id:
                raw.paper_id = f"doi:{normalize_doi(doi) or doi}"
            version_type = version_type_key(raw.version, host_type=raw.host_type, pdf_url=raw.pdf_url)
            version_evidence = raw.version_evidence or (
                f"{raw.provider_label} 返回 version={raw.version}" if raw.version else "来源未提供版本信息"
            )
            source_match_basis = raw.match_basis or "doi_query"
            source_identity = "source_match" if raw.identity_status == "source_match" or raw.match_basis else "source_unverified"
            states.append(
                _CandidateState(
                    raw=raw,
                    pdf_url=raw.pdf_url,
                    landing_page_url=raw.landing_page_url,
                    score=_raw_score(raw),
                    version_type=version_type,
                    version_evidence=version_evidence,
                    verification_status="unverified",
                    identity_status=source_identity,
                    identity_basis=source_match_basis,
                )
            )

        pending_verification_count = max(0, len(states) - self.sync_verify_limit)
        await asyncio.gather(
            *(
                self._prepare(
                    state,
                    expected_doi=doi,
                    expected_title=title,
                    expected_authors=authors,
                    expected_year=year,
                )
                for state in states[: self.sync_verify_limit]
            )
        )
        for state in states[self.sync_verify_limit :]:
            state.check_status = "unchecked"
            state.check_message = (
                f"候选数量超过本次同步验证上限（{self.sync_verify_limit} 条），"
                "保留为尚未验证候选；可通过单个 PDF 验证接口按需检查。"
            )
            state.last_checked_at = utc_now_iso()
            state.direct_access = False
            state.verification_status = "unverified"

        def sort_key(state: _CandidateState) -> tuple[int, int, int, int, int, int, str]:
            if state.check_status == "verified_pdf" and state.direct_access:
                group = 0
            elif state.check_status == "unverified_pdf":
                group = 1
            elif state.check_status in {"landing_page_only", "unchecked"}:
                group = 2
            else:
                group = 3
            # Prefer verified PDF > Version of Record/Published PDF > accepted > preprint > unknown.
            verification_rank = 0 if state.verification_status == "verified" else 1
            content_rank = 1 if state.document_type == "conference_abstract" else 0
            version_rank = {
                "published_pdf": 0,
                "version_of_record": 1,
                "accepted_manuscript": 2,
                "preprint": 3,
                "unknown": 4,
            }.get(state.version_type, 4)
            license_rank = 0 if state.raw.license else 1
            return (group, verification_rank, content_rank, version_rank, license_rank, -state.score, (state.pdf_url or state.landing_page_url or "").lower())

        states.sort(key=sort_key)

        candidates: list[PdfSource] = []
        recommended_assigned = False
        verified_count = 0
        broken_links = 0
        source_verified_hits: dict[str, int] = {}

        for state in states:
            raw = state.raw
            verified = bool(
                state.check_status == "verified_pdf"
                and state.direct_access
                and state.verification_status == "verified"
                and state.identity_status in {"match", "not_applicable"}
            )
            if verified:
                verified_count += 1
                source_verified_hits[raw.provider] = source_verified_hits.get(raw.provider, 0) + 1
            if state.pdf_url and state.check_status not in {"verified_pdf", "unverified_pdf", "landing_page_only", "unchecked"}:
                broken_links += 1

            is_recommended = verified and not recommended_assigned
            if is_recommended:
                recommended_assigned = True

            verification_status = state.verification_status or verification_status_from_check(
                state.check_status, verified=verified, identity_status=state.identity_status
            )
            identity_status = state.identity_status
            if verification_status in {"mismatch", "restricted"}:
                verified = False
            downloadable = bool(
                verified
                and verification_status == "verified"
                and identity_status in {"match", "not_applicable"}
            )
            license_category, license_category_text, is_redistributable = normalize_license_category(
                raw.license, access_restriction=state.access_restriction
            )
            license_status = license_status_for(
                license_category=license_category,
                license_text=raw.license,
                verification_status=verification_status,
                is_open_access=raw.is_open_access,
                is_verified_pdf=verified,
                access_restriction=state.access_restriction,
            )
            if state.is_conference_abstract or state.document_type == "conference_abstract":
                doc_type, doc_full_paper, doc_conference_abstract = "conference_abstract", False, True
            elif state.version_type in {"published_pdf", "version_of_record"} and state.is_full_paper:
                doc_type, doc_full_paper, doc_conference_abstract = "published_version", True, False
            elif state.version_type == "accepted_manuscript" and state.is_full_paper:
                doc_type, doc_full_paper, doc_conference_abstract = "accepted_manuscript", True, False
            elif state.version_type == "preprint" and state.is_full_paper:
                doc_type, doc_full_paper, doc_conference_abstract = "preprint", True, False
            elif state.is_full_paper:
                doc_type, doc_full_paper, doc_conference_abstract = "full_paper", True, False
            else:
                doc_type, doc_full_paper, doc_conference_abstract = (state.document_type or "unknown"), False, False
            if doc_type == "unknown" and state.version_type == "unknown" and state.page_count is not None and state.page_count >= 2:
                doc_type, doc_full_paper, doc_conference_abstract = "full_paper", True, False
            target_doi = normalize_doi(raw.paper_id.split("doi:", 1)[1] if str(raw.paper_id).startswith("doi:") else None)
            extracted_doi_norm = normalize_doi(state.extracted_doi)
            if state.doi_match:
                doi_relation = "target_doi_exact"
            elif extracted_doi_norm and target_doi and extracted_doi_norm != target_doi:
                doi_relation = "different_version_doi" if (state.title_match or state.author_match) else "doi_conflict"
            elif extracted_doi_norm:
                doi_relation = "pdf_doi_only"
            else:
                doi_relation = "no_doi_in_pdf"
            version_relation = "conference_abstract_of_work" if doc_type == "conference_abstract" else ("same_work_variant" if verified else "unknown")
            candidates.append(
                PdfSource(
                    provider=raw.provider,
                    provider_label=raw.provider_label,
                    host_name=raw.host_name or raw.repository_name,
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
                    paper_id=raw.paper_id,
                    source_name=raw.provider_label,
                    source_url=raw.source_url or raw.landing_page_url,
                    version_type=state.version_type,
                    version_type_label=version_type_label(state.version_type),
                    is_open_access=raw.is_open_access,
                    is_downloadable=downloadable,
                    is_verified_pdf=verified,
                    verification_status=verification_status,
                    verification_status_label=verification_status_label(verification_status),
                    identity_status=identity_status,
                    identity_match_basis=state.identity_basis,
                    identity_confidence=state.identity_confidence,
                    identity_score=state.identity_score,
                    identity_evidence=state.identity_evidence,
                    extracted_doi=state.extracted_doi,
                    extracted_title=state.extracted_title,
                    extracted_authors=state.extracted_authors,
                    extracted_year=state.extracted_year,
                    extracted_journal=state.extracted_journal,
                    pdf_text_extracted=state.pdf_text_extracted,
                    text_extraction_status=state.text_extraction_status,
                    doi_match=state.doi_match,
                    title_match=state.title_match,
                    author_match=state.author_match,
                    year_match=state.year_match,
                    source_metadata_match=state.source_metadata_match,
                    verification_evidence=state.verification_evidence,
                    version_evidence=state.version_evidence,
                    embargo=raw.embargo,
                    access_restriction=state.access_restriction,
                    license_category=license_category,
                    license_category_label=license_category_text,
                    license_status=license_status,
                    license_status_label=license_status_label(license_status),
                    license_evidence=raw.license or raw.source_url or raw.landing_page_url,
                    is_redistributable=is_redistributable,
                    page_count=state.page_count,
                    document_type=doc_type,
                    document_type_label=pdf_document_type_label(doc_type),
                    is_full_paper=doc_full_paper,
                    is_conference_abstract=doc_conference_abstract,
                    doi_relation=doi_relation,
                    version_relation=version_relation,
                    file_size=state.file_size,
                    repository_name=raw.repository_name or raw.host_name,
                    institution_name=raw.institution_name,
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
            pending_verification_count=pending_verification_count,
        )