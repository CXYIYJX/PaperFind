from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.errors import DOINotFoundError, PaperFindError, UpstreamError, UpstreamTimeoutError
from app.schemas import OpenAccessInfo, PaperMetadata, SearchResponse, VersionGroup
from app.security import PdfTokenSigner
from app.services.access_assistant import build_access_options
from app.services.clock import utc_now_iso
from app.services.crossref import CrossrefService
from app.services.doi import doi_url, normalize_doi
from app.services.fulltext.aggregator import FullTextAggregator, build_discovery_summary, build_versions
from app.services.fulltext.arxiv_source import ArxivSource
from app.services.fulltext.base import FullTextSource
from app.services.fulltext.biorxiv_source import BiorxivSource
from app.services.fulltext.core_source import CoreSource
from app.services.fulltext.doaj_source import DoajSource
from app.services.fulltext.europepmc_source import EuropePmcSource
from app.services.fulltext.figshare_source import FigshareSource
from app.services.fulltext.hal_source import HalSource
from app.services.fulltext.openaire_source import OpenAireSource
from app.services.fulltext.openaire_graph_source import OpenAireGraphSource
from app.services.fulltext.osf_preprints_source import OsfPreprintsSource
from app.services.fulltext.semantic_scholar_source import SemanticScholarSource
from app.services.fulltext.zenodo_source import ZenodoSource
from app.services.fulltext.openalex_content_source import OpenAlexContentSource
from app.services.fulltext.openalex_source import OpenAlexSource
from app.services.fulltext.pmc_source import PmcSource
from app.services.fulltext.unpaywall_source import UnpaywallSource
from app.services.http_client import HttpClient
from app.services.labels import (
    VERSION_ORDER,
    oa_status_label,
    result_state_label,
    version_group,
    version_label,
)
from app.services.openalex import OpenAlexService
from app.services.repository_discovery import build_repository_logs, build_repository_records
from app.services.records import MetadataRecord
from app.services.stats import StatsStore
from app.services.unpaywall import UnpaywallService

logger = logging.getLogger(__name__)


class SearchService:
    def __init__(
        self,
        *,
        crossref: CrossrefService,
        openalex: OpenAlexService,
        unpaywall: UnpaywallService,
        aggregator: FullTextAggregator,
        stats: StatsStore,
        signer: PdfTokenSigner,
        http: HttpClient | None = None,
        openalex_api_key: str | None = None,
        core_api_key: str | None = None,
        contact_email: str | None = None,
        source_cache_ttl_seconds: int = 300,
        cache: Any | None = None,
        doi_cache_ttl_seconds: int = 7 * 24 * 3600,
        semantic_scholar_api_key: str | None = None,
        source_overrides: dict[str, bool] | None = None,
        author_profile_discovery: Any | None = None,
        discovery_store: Any | None = None,
    ) -> None:
        self.crossref = crossref
        self.openalex = openalex
        self.unpaywall = unpaywall
        self.aggregator = aggregator
        self.stats = stats
        self.signer = signer
        self.http = http
        self.openalex_api_key = (openalex_api_key or "").strip() or None
        self.core_api_key = (core_api_key or "").strip() or None
        self.contact_email = (contact_email or "").strip() or None
        self.source_cache_ttl_seconds = source_cache_ttl_seconds
        self.cache = cache
        self.doi_cache_ttl_seconds = max(60, int(doi_cache_ttl_seconds))
        self.semantic_scholar_api_key = (semantic_scholar_api_key or "").strip() or None
        self.source_overrides = dict(source_overrides or {})
        self.author_profile_discovery = author_profile_discovery
        self.discovery_store = discovery_store

    @staticmethod
    def _refresh_pdf_tokens(response: SearchResponse, signer: PdfTokenSigner) -> None:
        token_map: dict[str, tuple[str, str]] = {}
        for candidate in response.pdf_sources:
            if candidate.check_status == "verified_pdf" and candidate.direct_access and candidate.pdf_url:
                token = signer.sign(candidate.pdf_url)
                candidate.preview_path = f"/api/pdf/view?token={token}"
                candidate.download_path = f"/api/pdf/download?token={token}"
                token_map[candidate.pdf_url] = (candidate.preview_path, candidate.download_path)
        for version in response.versions or []:
            for version_file in version.files:
                if version_file.pdf_url in token_map and version_file.is_verified_pdf:
                    version_file.preview_path, version_file.download_path = token_map[version_file.pdf_url]

    @staticmethod
    def _doi_cache_key(doi: str) -> str:
        return f"search:doi:v11:{doi.lower()}"

    async def _record_safely(self, event: dict[str, Any]) -> None:
        try:
            await self.stats.record(event)
        except Exception:
            logger.exception("Failed to record search statistics")

    @staticmethod
    def _metadata_from_unpaywall(doi: str, data: dict[str, Any]) -> MetadataRecord:
        title = data.get("title")
        title = title.strip() if isinstance(title, str) and title.strip() else None
        journal = data.get("journal_name")
        journal = journal.strip() if isinstance(journal, str) and journal.strip() else None
        publisher = data.get("publisher")
        publisher = publisher.strip() if isinstance(publisher, str) and publisher.strip() else None
        year = data.get("year")
        if not isinstance(year, int) or not (1400 <= year <= 2200):
            year = None

        landing: str | None = None
        best = data.get("best_oa_location")
        if isinstance(best, dict):
            for key in ("url_for_landing_page", "url"):
                value = best.get(key)
                if isinstance(value, str) and value.strip().lower().startswith(("http://", "https://")):
                    landing = value.strip()
                    break
        if not landing:
            landing = doi_url(doi)

        return MetadataRecord(
            source="Unpaywall",
            title=title,
            journal=journal,
            year=year,
            publisher=publisher,
            landing_page_url=landing,
            is_oa=data.get("is_oa") if isinstance(data.get("is_oa"), bool) else None,
            oa_status=data.get("oa_status") if isinstance(data.get("oa_status"), str) else None,
        )

    @staticmethod
    def _merge_metadata(
        doi: str,
        records: list[MetadataRecord],
    ) -> PaperMetadata:
        def first_text(attr: str) -> str | None:
            for record in records:
                value = getattr(record, attr)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            return None

        def first_value(attr: str) -> Any:
            for record in records:
                value = getattr(record, attr)
                if value not in (None, "", []):
                    return value
            return None

        authors = []
        for record in records:
            if record.authors:
                authors = record.authors
                break

        abstracts = [record.abstract for record in records if record.abstract]
        abstract = max(abstracts, key=len) if abstracts else None

        landing = None
        for record in records:
            value = record.landing_page_url
            if isinstance(value, str) and value.strip().lower().startswith(("http://", "https://")):
                landing = value.strip()
                break

        return PaperMetadata(
            doi=doi,
            title=first_text("title") or "标题暂缺",
            authors=authors,
            journal=first_text("journal"),
            year=first_value("year"),
            volume=first_text("volume"),
            issue=first_text("issue"),
            pages=first_text("pages"),
            publisher=first_text("publisher"),
            abstract=abstract,
            landing_page_url=landing,
            publisher_url=doi_url(doi),
            metadata_sources=[record.source for record in records],
        )

    @staticmethod
    def _open_access_info(
        unpaywall_data: dict[str, Any] | None,
        openalex_work: dict[str, Any] | None,
    ) -> OpenAccessInfo:
        def build(raw_is_oa: Any, raw_status: Any, source: str) -> OpenAccessInfo | None:
            is_oa = raw_is_oa if isinstance(raw_is_oa, bool) else None
            status = raw_status.strip().lower() if isinstance(raw_status, str) and raw_status.strip() else None
            if is_oa is None and not status:
                return None
            if status:
                label = oa_status_label(status)
            elif is_oa is True:
                label = "开放获取"
            elif is_oa is False:
                label = "非开放获取"
            else:
                label = "开放获取状态未知"
            return OpenAccessInfo(is_oa=is_oa, status=status, status_label=label, source=source)

        if isinstance(unpaywall_data, dict):
            info = build(unpaywall_data.get("is_oa"), unpaywall_data.get("oa_status"), "Unpaywall")
            if info is not None:
                return info

        if isinstance(openalex_work, dict) and isinstance(openalex_work.get("open_access"), dict):
            oa = openalex_work["open_access"]
            info = build(oa.get("is_oa"), oa.get("oa_status"), "OpenAlex")
            if info is not None:
                return info

        return OpenAccessInfo()

    async def search(self, raw_doi: str, *, use_cache: bool = True) -> SearchResponse:
        doi = normalize_doi(raw_doi)
        cache_key = self._doi_cache_key(doi)
        if use_cache and self.cache is not None:
            cached_data = await self.cache.get_json(cache_key)
            if isinstance(cached_data, dict):
                try:
                    cached = SearchResponse.model_validate(cached_data)
                    self._refresh_pdf_tokens(cached, self.signer)
                    return cached
                except Exception:
                    pass
        warnings: list[str] = []

        tasks: dict[str, Any] = {
            "crossref": self.crossref.fetch(doi),
            "openalex": self.openalex.fetch_work(doi),
        }
        if self.unpaywall.configured:
            tasks["unpaywall"] = self.unpaywall.fetch(doi)
        else:
            warnings.append("当前未配置 UNPAYWALL_EMAIL，本次仅使用 OpenAlex 的开放获取信息。")

        task_names = list(tasks.keys())
        outcomes = await asyncio.gather(*(tasks[name] for name in task_names), return_exceptions=True)
        values: dict[str, Any] = {}
        errors: dict[str, Exception] = {}

        for name, outcome in zip(task_names, outcomes):
            if isinstance(outcome, Exception):
                if isinstance(outcome, PaperFindError):
                    errors[name] = outcome
                else:
                    logger.exception("Unexpected %s error", name, exc_info=outcome)
                    errors[name] = UpstreamError(f"{name} 服务处理失败。", service=name)
            else:
                values[name] = outcome

        cr_record = values.get("crossref") if isinstance(values.get("crossref"), MetadataRecord) else None
        openalex_work = values.get("openalex") if isinstance(values.get("openalex"), dict) else None
        unpaywall_data = values.get("unpaywall") if isinstance(values.get("unpaywall"), dict) else None

        for name, label in (("crossref", "Crossref"), ("openalex", "OpenAlex"), ("unpaywall", "Unpaywall")):
            error = errors.get(name)
            if error is None:
                continue
            if name == "crossref" and cr_record is None and openalex_work is None and unpaywall_data is None:
                continue
            if isinstance(error, UpstreamTimeoutError):
                warnings.append(f"{label} 响应超时，部分信息可能不完整。")
            else:
                warnings.append(f"{label} 暂时不可用：{error.message if isinstance(error, PaperFindError) else '请求失败'}")

        records: list[MetadataRecord] = []
        if cr_record is not None:
            records.append(cr_record)
        if openalex_work is not None:
            records.append(self.openalex.parse_metadata(doi, openalex_work))
        if unpaywall_data is not None:
            records.append(self._metadata_from_unpaywall(doi, unpaywall_data))

        # If metadata providers both failed but Unpaywall responded, we can still show basic data.
        if not records:
            if errors:
                timeout_only = all(isinstance(err, UpstreamTimeoutError) for err in errors.values())
                if timeout_only:
                    raise UpstreamTimeoutError("文献检索服务响应超时，请稍后重试。")
                raise UpstreamError("文献检索服务暂时不可用，请稍后重试。")

            await self._record_safely(
                {
                    "event": "search",
                    "doi": doi,
                    "metadata_found": False,
                    "fulltext_found": False,
                    "verified_pdf_count": 0,
                    "candidate_count": 0,
                    "broken_links": 0,
                    "source_verified_hits": {},
                    "warning_count": len(warnings),
                }
            )
            raise DOINotFoundError(
                f"未查询到 DOI「{doi}」对应的论文，请确认 DOI 是否完整、正确。"
            )

        metadata = self._merge_metadata(doi, records)
        oa_info = self._open_access_info(unpaywall_data, openalex_work)

        sources: list[FullTextSource] = []
        if openalex_work is not None:
            sources.append(OpenAlexSource(openalex_work))
            sources.append(
                OpenAlexContentSource(
                    openalex_work,
                    enabled=bool(self.openalex_api_key),
                )
            )
        if unpaywall_data is not None:
            sources.append(UnpaywallSource(unpaywall_data))
        if self.http is not None:
            sources.append(EuropePmcSource(self.http))
            sources.append(PmcSource(self.http, email=self.contact_email))
            sources.append(DoajSource(self.http))
            sources.append(CoreSource(self.http, api_key=self.core_api_key))
            if metadata.title and metadata.title != "标题暂缺":
                sources.append(ArxivSource(self.http, title=metadata.title))
            sources.append(BiorxivSource(self.http))
            # Phase 7 global sources (each fails isolated in FullTextAggregator)
            if self.source_overrides.get("openaire", True):
                sources.append(OpenAireSource(self.http))
            if self.source_overrides.get("openaire_graph", True):
                sources.append(OpenAireGraphSource(self.http))
            if self.source_overrides.get("semantic_scholar", True):
                sources.append(SemanticScholarSource(self.http, api_key=self.semantic_scholar_api_key))
            if self.source_overrides.get("hal", True):
                sources.append(HalSource(self.http))
            if self.source_overrides.get("zenodo", True):
                sources.append(ZenodoSource(self.http))
            if self.source_overrides.get("figshare", True):
                sources.append(FigshareSource(self.http))
            if (
                metadata.title
                and metadata.title != "标题暂缺"
                and self.source_overrides.get("osf_preprints", True)
            ):
                sources.append(
                    OsfPreprintsSource(
                        self.http,
                        title=metadata.title,
                        authors=[author.name for author in metadata.authors],
                        year=metadata.year,
                    )
                )

        try:
            aggregation = await self.aggregator.search(
                doi,
                sources,
                oa_status=oa_info.status,
                title=metadata.title,
                authors=[author.name for author in metadata.authors],
                year=metadata.year,
            )
        except Exception:
            logger.exception("Full-text aggregation failed")
            aggregation = None
            warnings.append("全文来源检索时出现异常，本次仅返回论文基本信息。")

        pdf_sources = aggregation.candidates if aggregation is not None else []
        verified_count = aggregation.verified_count if aggregation is not None else 0
        candidate_count = aggregation.candidate_count if aggregation is not None else 0
        broken_links = aggregation.broken_links if aggregation is not None else 0
        source_hits = aggregation.source_verified_hits if aggregation is not None else {}
        source_statuses = aggregation.source_statuses if aggregation is not None else []

        if aggregation is not None:
            warnings.extend(aggregation.errors)

        for candidate in pdf_sources:
            if candidate.check_status == "verified_pdf" and candidate.direct_access and candidate.pdf_url:
                token = self.signer.sign(candidate.pdf_url)
                candidate.preview_path = f"/api/pdf/view?token={token}"
                candidate.download_path = f"/api/pdf/download?token={token}"

        scanned_at = utc_now_iso()
        versions = build_versions(pdf_sources)
        discovery_summary = build_discovery_summary(
            paper_id=f"doi:{doi}",
            candidates=pdf_sources,
            last_updated_at=scanned_at,
            match_basis="doi_query",
        )
        repository_records = build_repository_records(pdf_sources)
        repository_logs = build_repository_logs(source_statuses, pdf_sources)
        author_profiles: list[dict[str, Any]] = []
        if self.author_profile_discovery is not None:
            try:
                author_profiles = await self.author_profile_discovery.discover(
                    doi=doi,
                    openalex_work=openalex_work,
                    authors=metadata.authors,
                )
            except Exception:
                logger.warning("Author public profile discovery failed", exc_info=True)
                author_profiles = []

        fallback_message: str | None = None
        if verified_count == 0:
            if any(
                getattr(candidate, "check_status", None) == "unverified_pdf"
                or (
                    bool(getattr(candidate, "is_pdf", False))
                    and getattr(candidate, "verification_status", None) == "unverified"
                )
                for candidate in pdf_sources
            ):
                fallback_message = (
                    "找到了有效 PDF 文件，但正文中没有足够证据确认其属于目标论文（论文身份待确认），"
                    "因此未计为已验证全文；请打开原始来源页面核对，或通过出版社、科研通、学校图书馆等正规渠道获取。"
                )
            elif not pdf_sources:
                fallback_message = "暂未发现合法的开放获取全文记录。可通过科研通、出版社页面或学校图书馆等正规渠道获取。"
            else:
                fallback_message = (
                    "发现了开放获取记录，但当前没有通过 PDF 结构与论文身份核验、可直接访问的全文。"
                    "可以尝试打开来源页面，或通过科研通、出版社及学校图书馆等正规渠道获取。"
                )

        version_groups = self._version_groups(pdf_sources)
        state = self._classify_result_state(verified_count, pdf_sources, source_statuses)
        access_options = build_access_options(
            doi=doi,
            title=metadata.title,
            authors=[author.name for author in metadata.authors],
            journal=metadata.journal,
            year=metadata.year,
            publisher_url=metadata.publisher_url,
            pages=metadata.pages,
            volume=metadata.volume,
            issue=metadata.issue,
            has_verified_pdf=verified_count > 0,
        )

        await self._record_safely(
            {
                "event": "search",
                "doi": doi,
                "metadata_found": True,
                "fulltext_found": verified_count > 0,
                "verified_pdf_count": verified_count,
                "candidate_count": candidate_count,
                "broken_links": broken_links,
                "source_verified_hits": source_hits,
                "warning_count": len(warnings),
                "source_statuses": [status.model_dump() for status in source_statuses],
            }
        )

        response = SearchResponse(
            query_doi=doi,
            metadata=metadata,
            open_access=oa_info,
            pdf_sources=pdf_sources,
            verified_pdf_count=verified_count,
            publisher_url=doi_url(doi),
            fallback_message=fallback_message,
            warnings=warnings,
            scanned_at=scanned_at,
            source_statuses=source_statuses,
            version_groups=version_groups,
            access_options=access_options,
            result_state=state,
            result_state_label=result_state_label(state),
            fulltext_discovery=discovery_summary,
            versions=versions,
            author_profiles=author_profiles,
            repository_records=repository_records,
        )
        if self.discovery_store is not None:
            try:
                await asyncio.to_thread(
                    self.discovery_store.save_discovery_sync,
                    doi=doi,
                    title=metadata.title,
                    pdf_sources=pdf_sources,
                    versions=versions,
                    summary=discovery_summary,
                    repository_logs=repository_logs,
                    author_profiles=author_profiles,
                    source_statuses=source_statuses,
                )
            except Exception:
                logger.warning("Failed to persist Phase 7 discovery snapshot", exc_info=True)
        if self.cache is not None and state != "source_error":
            try:
                await self.cache.set_json(
                    cache_key, response.model_dump(mode="json"), self.doi_cache_ttl_seconds
                )
            except Exception:
                logger.warning("Failed to cache DOI search response")
        return response

    @staticmethod
    def _classify_result_state(verified_count: int, pdf_sources: list[Any], source_statuses: list[Any]) -> str:
        if verified_count > 0:
            return "free_pdf"
        if pdf_sources:
            if any(
                getattr(candidate, "check_status", None) == "unverified_pdf"
                or (
                    bool(getattr(candidate, "is_pdf", False))
                    and getattr(candidate, "verification_status", None) == "unverified"
                )
                for candidate in pdf_sources
            ):
                return "pdf_unverified"
            failed_statuses = {"blocked", "restricted", "unreachable", "timeout", "not_pdf", "invalid_pdf", "mismatch", "unavailable"}
            if all(getattr(candidate, "check_status", None) in failed_statuses for candidate in pdf_sources):
                return "no_free_fulltext"
            return "landing_only"
        active = [
            status
            for status in source_statuses
            if getattr(status, "status", None) not in {None, "skipped"}
        ]
        if active and all(getattr(status, "status", None) in {"error", "timeout"} for status in active):
            return "source_error"
        return "no_free_fulltext"

    @staticmethod
    def _version_groups(candidates: list[Any]) -> list[VersionGroup]:
        grouped: dict[str, VersionGroup] = {}
        for candidate in candidates:
            key = version_group(getattr(candidate, "version", None))
            if key not in grouped:
                grouped[key] = VersionGroup(version=key, label=version_label(key))
            group = grouped[key]
            group.count += 1
            if getattr(candidate, "direct_access", False):
                group.verified_count += 1
            provider = getattr(candidate, "provider", None)
            if provider and provider not in group.sources:
                group.sources.append(provider)
        ordered_keys = [key for key in VERSION_ORDER if key in grouped]
        return [grouped[key] for key in ordered_keys]