from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.schemas import IdentityDiscoveryRequest, SourceDiagnostic
from app.services.arxiv import ArxivService
from app.services.crossref import CrossrefService
from app.services.fulltext.aggregator import FullTextAggregator
from app.services.fulltext.base import RawLocation
from app.services.fulltext.matching import (
    match_paper_identity,
    normalize_doi,
    normalize_title,
    title_similarity,
)
from app.services.labels import (
    license_category_label,
    license_status_for,
    license_status_label,
    normalize_license_category,
    pdf_document_type_label,
    verification_status_from_check,
    verification_status_label,
    version_label,
    version_type_key,
    version_type_label,
)
from app.services.metadata_sources import (
    CoreSearchService,
    DoajSearchService,
    EuropePmcSearchService,
    OpenAireSearchService,
    SemanticScholarSearchService,
)
from app.services.multi_search import MultiSearchService
from app.services.openalex import OpenAlexService
from app.services.pdf_service import PdfService
from app.services.records import MetadataRecord
from app.services.urls import canonicalize_url, clean_http_url

logger = logging.getLogger(__name__)

_SOURCE_PRIORITY = {
    "Crossref": 0,
    "OpenAlex": 1,
    "Semantic Scholar": 2,
    "Europe PMC": 3,
    "OpenAIRE": 4,
    "DOAJ": 5,
    "arXiv": 6,
    "CORE": 7,
    "PubMed": 8,
}

_PROVIDER_KEYS = {
    "Crossref": "crossref",
    "OpenAlex": "openalex",
    "Semantic Scholar": "semantic_scholar",
    "Europe PMC": "europepmc",
    "OpenAIRE": "openaire",
    "DOAJ": "doaj",
    "arXiv": "arxiv",
    "CORE": "core",
    "PubMed": "pubmed",
}


def _compact_metadata(record: MetadataRecord, match: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": record.title,
        "doi": normalize_doi(record.doi),
        "year": record.year,
        "journal": record.journal,
        "authors": [author.name for author in record.authors],
        "source": record.source,
        "landing_page_url": record.landing_page_url,
        "oa_url": record.oa_url,
        "oa_pdf_url": record.oa_pdf_url,
        "identity_basis": match.get("basis"),
        "identity_reason": match.get("reason"),
        "identity_score": match.get("score"),
    }


def _dump(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return [_dump(item) for item in value]
    return vars(value) if hasattr(value, "__dict__") else value


class IdentityFulltextService:
    """Non-DOI fulltext discovery: resolve a paper identity first, then reuse DOI discovery.

    Hits never rely on title similarity alone: a candidate is accepted only when DOI
    conflicts are absent and title/author/year evidence passes ``match_paper_identity``.
    If a matching DOI is found, the existing 14-source DOI aggregator is reused. If no
    DOI exists, only directly observed OA locations from matched records are verified.
    """

    def __init__(
        self,
        *,
        crossref: CrossrefService,
        openalex: OpenAlexService,
        semantic_scholar: SemanticScholarSearchService | None,
        openaire_search: OpenAireSearchService | None,
        europepmc: EuropePmcSearchService | None,
        doaj: DoajSearchService | None,
        arxiv: ArxivService | None,
        core: CoreSearchService | None,
        search_service: Any,
        pdf_service: PdfService,
        aggregator: FullTextAggregator | None = None,
    ) -> None:
        self.crossref = crossref
        self.openalex = openalex
        self.semantic_scholar = semantic_scholar
        self.openaire_search = openaire_search
        self.europepmc = europepmc
        self.doaj = doaj
        self.arxiv = arxiv
        self.core = core
        self.search_service = search_service
        self.pdf_service = pdf_service
        self.aggregator = aggregator

    @staticmethod
    def _accepted(match: dict[str, Any], target_title: str | None, candidate_title: str | None) -> bool:
        if match.get("status") == "matched":
            return True
        if match.get("status") == "possible" and match.get("basis") in {"title_exact_no_author", "title_exact"}:
            target_norm = normalize_title(target_title)
            candidate_norm = normalize_title(candidate_title)
            return bool(target_norm and target_norm == candidate_norm and title_similarity(target_title, candidate_title) >= 0.999)
        return False

    async def _collect_title_candidates(
        self, title: str
    ) -> tuple[list[MetadataRecord], list[str], list[SourceDiagnostic]]:
        tasks: list[tuple[str, str, Any]] = [
            ("Crossref", "crossref", self.crossref.search_works(title, mode="title", rows=6, offset=0)),
            ("OpenAlex", "openalex", self.openalex.search_works(title, mode="title", per_page=6, page=1)),
        ]
        if self.semantic_scholar is not None:
            tasks.append(
                ("Semantic Scholar", "semantic_scholar", self.semantic_scholar.search_works(title, mode="title", limit=6, offset=0))
            )
        if self.openaire_search is not None:
            tasks.append(("OpenAIRE", "openaire", self.openaire_search.search_works(title, mode="title", limit=6, page=1)))
        if self.europepmc is not None:
            tasks.append(("Europe PMC", "europepmc", self.europepmc.search_works(title, mode="title", limit=6, page=1)))
        if self.doaj is not None:
            tasks.append(("DOAJ", "doaj", self.doaj.search_works(title, mode="title", limit=6, page=1)))
        if self.arxiv is not None:
            tasks.append(("arXiv", "arxiv", self.arxiv.search(title, mode="title", limit=6, offset=0)))
        core_skipped: SourceDiagnostic | None = None
        if self.core is not None and self.core.configured:
            tasks.append(("CORE", "core", self.core.search_works(title, mode="title", limit=6, offset=0)))
        elif self.core is not None:
            core_skipped = SourceDiagnostic(
                provider="core",
                provider_label="CORE",
                role="metadata_search",
                used_in_search=False,
                enabled=False,
                configured=False,
                api_key_configured=False,
                status="skipped",
                message="CORE_API_KEY 未配置，CORE 元数据检索已跳过。",
                skip_reason="CORE_API_KEY 未配置",
            )

        started = time.perf_counter()
        outcomes = await asyncio.gather(*(task for _, _, task in tasks), return_exceptions=True)
        records: list[MetadataRecord] = []
        warnings: list[str] = []
        diagnostics: list[SourceDiagnostic] = []
        for (label, provider, _), outcome in zip(tasks, outcomes):
            if isinstance(outcome, Exception):
                message = getattr(outcome, "message", None) or str(outcome)
                warnings.append(f"{label} 标题检索暂时不可用：{message}")
                err_text = str(outcome)
                status = (
                    "timeout"
                    if "超时" in err_text or "timeout" in err_text.lower()
                    else "rate_limited"
                    if "429" in err_text or "频率受限" in err_text or "冷却" in err_text
                    else "forbidden"
                    if "403" in err_text
                    else "error"
                )
                diagnostics.append(
                    SourceDiagnostic(
                        provider=provider,
                        provider_label=label,
                        role="metadata_search",
                        status=status,
                        message=message,
                        fetched=0,
                        candidates=0,
                        errors=1,
                        failure_reason=message,
                    )
                )
                continue
            if label == "OpenAlex":
                works, total = outcome  # type: ignore[misc]
                parsed = MultiSearchService._openalex_records(works or [], self.openalex)
            else:
                parsed, total = outcome  # type: ignore[misc]
                parsed = list(parsed or [])
            records.extend(parsed)
            diagnostics.append(
                SourceDiagnostic(
                    provider=provider,
                    provider_label=label,
                    role="metadata_search",
                    status="ok" if parsed else "empty",
                    fetched=len(parsed),
                    candidates=len(parsed),
                    hits=int(total) if isinstance(total, int) and total >= 0 else None,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            )
        if core_skipped is not None:
            diagnostics.append(core_skipped)
        return records, warnings, diagnostics

    async def _doi_result(self, doi: str, *, matched_by: str | None, match_basis: str | None, warnings: list[str]) -> dict[str, Any]:
        response = await self.search_service.search(doi, use_cache=True)
        metadata = response.metadata
        return {
            "mode": "doi_full_discovery",
            "query": {"title": metadata.title, "doi": doi, "matched_by": matched_by, "match_basis": match_basis},
            "matched_doi": doi,
            "matched_metadata": {
                "title": metadata.title,
                "doi": metadata.doi or doi,
                "year": metadata.year,
                "journal": metadata.journal,
                "authors": [author.name for author in metadata.authors],
                "matched_by": matched_by,
                "identity_basis": match_basis or "doi_input",
            },
            "result_state": response.result_state,
            "result_state_label": response.result_state_label,
            "fulltext_discovery": _dump(response.fulltext_discovery),
            "verified_pdf_count": getattr(response.fulltext_discovery, "verified_pdf_count", 0) if response.fulltext_discovery else 0,
            "candidate_count": len(response.pdf_sources),
            "pdf_sources": [_dump(source) for source in response.pdf_sources],
            "versions": [_dump(version) for version in response.versions],
            "source_statuses": [_dump(status) for status in response.source_statuses],
            "access_options": _dump(response.access_options),
            "warnings": [*warnings, *response.warnings],
            "source_diagnostics": [],
            "note": "已通过匹配到的 DOI 复用现有 14 来源全文发现与真实 PDF 验证流程。",
        }

    async def discover(self, payload: IdentityDiscoveryRequest) -> dict[str, Any]:
        started = time.perf_counter()
        title = (payload.title or "").strip()
        doi_input = normalize_doi(payload.doi)
        authors = [name.strip() for name in (payload.authors or []) if name and name.strip()]
        year = int(payload.year) if payload.year else None
        if not title and not doi_input:
            return {
                "mode": "no_match",
                "matched_doi": None,
                "verified_pdf_count": 0,
                "candidate_count": 0,
                "candidates": [],
                "matched_metadata": [],
                "warnings": ["请提供论文标题或 DOI。"],
                "source_diagnostics": [],
                "elapsed_ms": 0,
                "note": "未提供标题或 DOI，未执行检索。",
            }

        if doi_input:
            result = await self._doi_result(
                doi_input,
                matched_by="user_input_doi",
                match_basis="doi_input",
                warnings=[],
            )
            result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return result

        records, warnings, diagnostics = await self._collect_title_candidates(title)
        matched_records: list[tuple[MetadataRecord, dict[str, Any]]] = []
        for record in records:
            match = match_paper_identity(
                target_doi=None,
                target_title=title,
                target_authors=authors,
                target_year=year,
                candidate_doi=record.doi,
                candidate_title=record.title,
                candidate_authors=[author.name for author in record.authors],
                candidate_year=record.year,
            )
            if self._accepted(match, title, record.title):
                matched_records.append((record, match))

        for diagnostic in diagnostics:
            if not diagnostic.used_in_search or diagnostic.status in {
                "error",
                "timeout",
                "rate_limited",
                "forbidden",
                "skipped",
                "not_configured",
                "not_queried",
            }:
                continue
            record_source = {
                "crossref": "Crossref",
                "openalex": "OpenAlex",
                "semantic_scholar": "Semantic Scholar",
                "openaire": "OpenAIRE",
                "europepmc": "Europe PMC",
                "doaj": "DOAJ",
                "arxiv": "arXiv",
                "core": "CORE",
            }.get(diagnostic.provider, diagnostic.provider_label)
            matched = sum(1 for record, _ in matched_records if record.source == record_source)
            diagnostic.matched = matched
            diagnostic.matched_papers = matched
        diagnostic_dump = [d.model_dump() for d in diagnostics]

        if not matched_records:
            return {
                "mode": "no_match",
                "query": {"title": title, "authors": authors, "year": year},
                "matched_doi": None,
                "matched_metadata": [],
                "verified_pdf_count": 0,
                "candidate_count": 0,
                "candidates": [],
                "warnings": warnings,
                "source_diagnostics": diagnostic_dump,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                "note": "未找到通过标题/作者/年份匹配规则确认的论文；不会仅凭相似标题合并或伪造全文链接。",
            }

        # Prefer DOI-bearing records by source priority and match strength.
        matched_records.sort(
            key=lambda item: (
                0 if normalize_doi(item[0].doi) else 1,
                _SOURCE_PRIORITY.get(item[0].source, 99),
                -float(item[1].get("score") or 0),
            )
        )
        best_record, best_match = matched_records[0]
        matched_doi = normalize_doi(best_record.doi)
        if matched_doi:
            result = await self._doi_result(
                matched_doi,
                matched_by=best_record.source,
                match_basis=best_match.get("basis"),
                warnings=warnings,
            )
            result["query"] = {"title": title, "authors": authors, "year": year}
            result["matched_metadata"]["matched_title"] = best_record.title
            result["all_matched_sources"] = sorted({record.source for record, _ in matched_records})
            result["source_diagnostics"] = diagnostic_dump
            result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return result

        # No DOI found: verify only directly exposed OA locations from identity-matched records.
        raw_locations: list[RawLocation] = []
        seen: set[str] = set()
        for record, match in matched_records:
            provider = _PROVIDER_KEYS.get(record.source, record.source.lower().replace(" ", "_"))
            pdf_urls = [url for url in [record.oa_pdf_url, *record.oa_pdf_urls] if clean_http_url(url)]
            if not pdf_urls and clean_http_url(record.oa_url or record.landing_page_url):
                pdf_urls = [None]  # landing-only candidate
            for raw_pdf in pdf_urls:
                landing = clean_http_url(record.landing_page_url) or clean_http_url(record.oa_url)
                pdf_url = clean_http_url(raw_pdf) if raw_pdf else None
                identity_key = canonicalize_url(pdf_url or landing or record.title or "")
                if not identity_key or identity_key in seen:
                    continue
                seen.add(identity_key)
                raw_locations.append(
                    RawLocation(
                        provider=provider,
                        provider_label=record.source,
                        host_name=record.journal or record.source,
                        host_type="repository" if record.source in {"arXiv", "Europe PMC", "OpenAIRE", "DOAJ", "CORE"} else "publisher",
                        version=record.oa_version or ("submittedVersion" if record.source == "arXiv" else None),
                        license=record.oa_license,
                        pdf_url=pdf_url,
                        landing_page_url=landing,
                        source_url=landing,
                        is_open_access=record.is_oa if record.is_oa is not None else True,
                        match_basis=match.get("basis"),
                        identity_status="source_match",
                        repository_name=record.source,
                    )
                )

        semaphore = asyncio.Semaphore(8)
        candidates: list[dict[str, Any]] = []

        async def verify(raw: RawLocation) -> dict[str, Any]:
            version_type = version_type_key(raw.version, host_type=raw.host_type, pdf_url=raw.pdf_url)
            result = None
            if raw.pdf_url:
                async with semaphore:
                    try:
                        result = await self.pdf_service.check_pdf(
                            raw.pdf_url,
                            expected_title=title,
                            expected_authors=authors,
                            expected_year=year,
                            license_info=raw.license,
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.info("Identity candidate check failed: %s", exc)
            if result is not None:
                verification_status = result.verification_status or verification_status_from_check(
                    result.status, verified=result.verified
                )
                check_status = result.status
                check_message = result.message
                verified = bool(result.verified)
                final_url = result.final_url
                http_status = result.http_status
                content_type = result.content_type
                identity_status = result.identity_status
                identity_reason = result.identity_reason or raw.match_basis
                last_checked_at = result.checked_at
                structure_checked = result.structure_checked
                has_eof = result.has_eof
                header_checked = result.header_checked
                eof_checked = result.eof_checked
                dangerous_action_found = result.dangerous_action_found
                blocked_reason = result.blocked_reason
                file_size = result.file_size
                access_restriction = result.access_restriction
                identity_confidence = result.identity_confidence
                identity_score = result.identity_score
                identity_evidence = list(result.identity_evidence)
                identity_basis = result.identity_basis
                extracted_doi = result.extracted_doi
                extracted_title = result.extracted_title
                extracted_authors = list(result.extracted_authors)
                extracted_year = result.extracted_year
                extracted_journal = result.extracted_journal
                pdf_text_extracted = result.pdf_text_extracted
                text_extraction_status = result.text_extraction_status
                page_count = result.page_count
                document_type = result.document_type
                is_full_paper = result.is_full_paper
                is_conference_abstract = result.is_conference_abstract
            else:
                verification_status = "unverified"
                check_status = "landing_page_only"
                check_message = "仅发现来源页面，未自动确认可验证 PDF 直链。"
                verified = False
                final_url = None
                http_status = None
                content_type = None
                identity_status = "source_match"
                identity_reason = raw.match_basis
                last_checked_at = None
                structure_checked = False
                has_eof = False
                header_checked = False
                eof_checked = False
                dangerous_action_found = False
                blocked_reason = None
                file_size = None
                access_restriction = None
                identity_confidence = "none"
                identity_score = 0.0
                identity_evidence = []
                identity_basis = raw.match_basis
                extracted_doi = None
                extracted_title = None
                extracted_authors = []
                extracted_year = None
                extracted_journal = None
                pdf_text_extracted = False
                text_extraction_status = "not_attempted"
                page_count = None
                document_type = "unknown"
                is_full_paper = False
                is_conference_abstract = False
            license_category, license_text, is_redistributable = normalize_license_category(
                raw.license, access_restriction=access_restriction
            )
            if is_conference_abstract or document_type == "conference_abstract":
                resolved_doc_type, resolved_full, resolved_conf = "conference_abstract", False, True
            elif version_type in {"published_pdf", "version_of_record"} and is_full_paper:
                resolved_doc_type, resolved_full, resolved_conf = "published_version", True, False
            elif version_type == "accepted_manuscript" and is_full_paper:
                resolved_doc_type, resolved_full, resolved_conf = "accepted_manuscript", True, False
            elif version_type == "preprint" and is_full_paper:
                resolved_doc_type, resolved_full, resolved_conf = "preprint", True, False
            elif is_full_paper or (document_type == "full_paper"):
                resolved_doc_type, resolved_full, resolved_conf = "full_paper", True, False
            elif page_count is not None and page_count >= 2 and verified:
                resolved_doc_type, resolved_full, resolved_conf = "full_paper", True, False
            else:
                resolved_doc_type, resolved_full, resolved_conf = "unknown", False, False
            license_status = license_status_for(
                license_category=license_category,
                license_text=raw.license,
                verification_status=verification_status,
                is_open_access=raw.is_open_access if raw.is_open_access is not None else True,
                is_verified_pdf=verified,
                access_restriction=access_restriction,
            )
            return {
                "source_name": raw.provider_label,
                "provider": raw.provider,
                "source_url": raw.source_url,
                "pdf_url": raw.pdf_url,
                "landing_page_url": raw.landing_page_url,
                "final_url": final_url,
                "version": raw.version or "unknown",
                "version_label": version_label(raw.version),
                "version_type": version_type,
                "version_type_label": version_type_label(version_type),
                "license": raw.license,
                "license_category": license_category,
                "license_category_label": license_category_label(license_category),
                "license_status": license_status,
                "license_status_label": license_status_label(license_status),
                "license_evidence": raw.license or raw.source_url or raw.landing_page_url,
                "is_redistributable": is_redistributable,
                "page_count": page_count,
                "document_type": resolved_doc_type,
                "document_type_label": pdf_document_type_label(resolved_doc_type),
                "is_full_paper": resolved_full,
                "is_conference_abstract": resolved_conf,
                "verification_status": verification_status,
                "verification_status_label": verification_status_label(verification_status),
                "check_status": check_status,
                "check_message": check_message,
                "is_verified_pdf": verified,
                "direct_access": verified,
                "identity_status": identity_status,
                "identity_match_basis": identity_reason,
                "identity_basis": identity_basis,
                "identity_confidence": identity_confidence,
                "identity_score": identity_score,
                "identity_evidence": identity_evidence,
                "extracted_doi": extracted_doi,
                "extracted_title": extracted_title,
                "extracted_authors": extracted_authors,
                "extracted_year": extracted_year,
                "extracted_journal": extracted_journal,
                "pdf_text_extracted": pdf_text_extracted,
                "text_extraction_status": text_extraction_status,
                "http_status": http_status,
                "content_type": content_type,
                "file_size": file_size,
                "structure_checked": structure_checked,
                "has_eof": has_eof,
                "header_checked": header_checked,
                "eof_checked": eof_checked,
                "dangerous_action_found": dangerous_action_found,
                "blocked_reason": blocked_reason,
                "access_restriction": access_restriction,
                "last_checked_at": last_checked_at,
            }

        if raw_locations:
            candidates = list(await asyncio.gather(*(verify(raw) for raw in raw_locations[:10])))
            candidates.sort(
                key=lambda item: (
                    0 if item.get("is_verified_pdf") else 1,
                    1 if item.get("is_conference_abstract") else 0,
                    0 if item.get("pdf_url") else 1,
                    item.get("source_name") or "",
                )
            )
        verified_count = sum(1 for item in candidates if item.get("is_verified_pdf"))
        return {
            "mode": "identity_sources_only",
            "query": {"title": title, "authors": authors, "year": year},
            "matched_doi": None,
            "matched_metadata": [_compact_metadata(record, match) for record, match in matched_records[:8]],
            "verified_pdf_count": verified_count,
            "candidate_count": len(candidates),
            "candidates": candidates,
            "warnings": warnings,
            "source_diagnostics": diagnostic_dump,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "note": (
                "未从匹配记录中找到可用 DOI，已仅对通过标题/作者/年份核验的来源公开链接执行真实 PDF 检查；"
                "未验证的 landing page 不标记为可下载 PDF。"
            ),
        }