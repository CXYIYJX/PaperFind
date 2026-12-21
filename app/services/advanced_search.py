from __future__ import annotations

import asyncio
import copy
import logging
import math
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from app.config import Settings
from app.errors import InvalidSearchQueryError, PaperFindError, UpstreamTimeoutError
from app.schemas import (
    AdvancedCondition,
    AdvancedSearchRequest,
    AdvancedSearchResponse,
    CandidateCoverage,
    FilterCapability,
    PaperSearchItem,
    SourceDiagnostic,
)
from app.services.arxiv import ArxivService
from app.services.crossref import CrossrefService
from app.services.labels import (
    DOCUMENT_TYPE_LABELS,
    match_type_label,
    normalize_document_type,
)
from app.services.multi_search import (
    MATCH_RANK,
    SOURCE_PROVIDER_TO_RECORD_SOURCE,
    MultiSearchService,
    _title_similarity,
    classify_title_match,
    normalize_text,
    tokenize,
)
from app.services.metadata_sources import (
    CoreSearchService,
    DoajSearchService,
    EuropePmcSearchService,
    OpenAireSearchService,
    SemanticScholarSearchService,
)
from app.services.openalex import OpenAlexService
from app.services.pdf_service import PdfService
from app.services.pubmed import PubMedService
from app.services.stats import StatsStore

logger = logging.getLogger(__name__)

ADVANCED_FIELDS = {
    "topic": "主题",
    "title": "篇名",
    "keywords": "关键词",
    "author": "作者",
    "first_author": "第一作者",
    "corresponding_author": "通讯作者",
    "affiliation": "作者单位",
    "abstract": "摘要",
    "journal": "期刊名称",
    "doi": "DOI",
}
OPERATORS = {"AND", "OR", "NOT"}
MATCH_MODES = {"contains", "exact", "fuzzy"}
SORT_OPTIONS = {"relevance", "year", "cited_by", "free_pdf_first", "version_of_record_first"}
FETCH_LIMIT = 60
MAX_CONDITIONS = 10

DOC_TYPE_ALIASES = {
    "journal": "journal",
    "学术期刊": "journal",
    "期刊": "journal",
    "conference": "conference",
    "会议论文": "conference",
    "会议": "conference",
    "thesis": "thesis",
    "学位论文": "thesis",
    "硕士": "thesis",
    "博士": "thesis",
    "book": "book",
    "图书": "book",
    "newspaper": "newspaper",
    "报纸": "newspaper",
    "patent": "patent",
    "专利": "patent",
    "standard": "standard",
    "标准": "standard",
    "preprint": "preprint",
    "预印本": "preprint",
    "report": "report",
    "研究报告": "report",
    "other": "other",
    "其他": "other",
}

LANGUAGE_ALIASES = {
    "zh": "zh",
    "中文": "zh",
    "chinese": "zh",
    "zh-cn": "zh",
    "en": "en",
    "英文": "en",
    "english": "en",
    "en-us": "en",
}


@dataclass(slots=True)
class _FetchOutcome:
    label: str
    provider_key: str
    records: list[Any]
    diagnostic: SourceDiagnostic
    warning: str | None = None


class AdvancedSearchService:
    """Federated advanced search with real local boolean evaluation and filtering.

    External metadata APIs only provide a bounded candidate pool. All boolean
    conditions and filters are evaluated on that merged candidate pool, and the
    response explicitly reports this coverage limit instead of pretending it is
    a global database count.
    """

    def __init__(
        self,
        *,
        crossref: CrossrefService,
        openalex: OpenAlexService,
        pubmed: PubMedService,
        arxiv: ArxivService,
        semantic_scholar: SemanticScholarSearchService | None = None,
        openaire_search: OpenAireSearchService | None = None,
        europepmc: EuropePmcSearchService | None = None,
        doaj: DoajSearchService | None = None,
        core: CoreSearchService | None = None,
        pdf_service: PdfService,
        settings: Settings,
        stats: StatsStore,
    ) -> None:
        self.crossref = crossref
        self.openalex = openalex
        self.pubmed = pubmed
        self.arxiv = arxiv
        self.semantic_scholar = semantic_scholar
        self.openaire_search = openaire_search
        self.europepmc = europepmc
        self.doaj = doaj
        self.core = core
        self.pdf_service = pdf_service
        self.settings = settings
        self.stats = stats
        self._background_tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------
    # Validation / query planning
    # ------------------------------------------------------------------
    @staticmethod
    def _clean_text(value: str | None) -> str:
        return " ".join((value or "").split()).strip()

    def _validate(self, request: AdvancedSearchRequest) -> AdvancedSearchRequest:
        conditions: list[AdvancedCondition] = []
        if len(request.conditions) > MAX_CONDITIONS:
            raise InvalidSearchQueryError(f"最多支持 {MAX_CONDITIONS} 个高级检索条件。")
        for raw in request.conditions:
            field = (raw.field or "").strip().lower()
            if field not in ADVANCED_FIELDS:
                raise InvalidSearchQueryError(f"不支持的高级检索字段：{raw.field}")
            operator = (raw.operator or "AND").strip().upper()
            if operator not in OPERATORS:
                raise InvalidSearchQueryError("逻辑关系仅支持 AND、OR、NOT。")
            match = (raw.match or "contains").strip().lower()
            if match not in MATCH_MODES:
                raise InvalidSearchQueryError("匹配方式仅支持 contains、exact、fuzzy。")
            value = self._clean_text(raw.value)
            if not value:
                continue
            if field == "doi" and len(value) > 300:
                raise InvalidSearchQueryError("DOI 条件过长。")
            conditions.append(
                AdvancedCondition(field=field, value=value, operator=operator, match=match)
            )
        if conditions and conditions[0].operator == "NOT":
            raise InvalidSearchQueryError("NOT 排除条件前需要至少一个 AND 或 OR 正向条件。")
        if conditions and all(item.operator == "NOT" for item in conditions):
            raise InvalidSearchQueryError("NOT 排除条件需要至少一个 AND 或 OR 正向条件。")

        year_from = request.year_from
        year_to = request.year_to
        if year_from is not None and not 1400 <= year_from <= 2200:
            raise InvalidSearchQueryError("起始年份应在 1400 到 2200 之间。")
        if year_to is not None and not 1400 <= year_to <= 2200:
            raise InvalidSearchQueryError("结束年份应在 1400 到 2200 之间。")
        if year_from is not None and year_to is not None and year_from > year_to:
            raise InvalidSearchQueryError("起始年份不能大于结束年份。")

        sort = (request.sort or "relevance").strip().lower()
        if sort not in SORT_OPTIONS:
            raise InvalidSearchQueryError(
                "排序方式仅支持 relevance、year、cited_by、free_pdf_first 或 version_of_record_first。"
            )
        if self._clean_text(request.issn):
            raise InvalidSearchQueryError("高级检索暂未支持 ISSN 精确筛选，请使用综合检索的 ISSN 模式。")

        doc_type = self._clean_text(request.doc_type)
        if doc_type:
            doc_type = DOC_TYPE_ALIASES.get(doc_type.lower(), DOC_TYPE_ALIASES.get(doc_type))
            if doc_type is None:
                doc_type = DOC_TYPE_ALIASES.get(doc_type or "", None)
            if doc_type is None:
                key = normalize_document_type(request.doc_type)
                if key == "unknown" or key == "other":
                    raise InvalidSearchQueryError("不支持的文献类型筛选值。")
                doc_type = key

        language = self._clean_text(request.language)
        if language:
            language = LANGUAGE_ALIASES.get(language.lower(), LANGUAGE_ALIASES.get(language))
            if language is None:
                raise InvalidSearchQueryError("语言筛选仅支持中文（zh）或英文（en）。")

        secondary = self._clean_text(request.secondary_query)
        has_filter = any(
            [
                request.year_from is not None,
                request.year_to is not None,
                self._clean_text(request.author),
                self._clean_text(request.journal),
                self._clean_text(request.affiliation),
                self._clean_text(request.subject),
                doc_type,
                language,
                request.is_oa is not None,
                request.has_pdf is not None,
                request.has_public_fulltext is not None,
                self._clean_text(request.pdf_version),
                self._clean_text(request.country),
                self._clean_text(request.orcid),
                secondary,
            ]
        )
        if not conditions and not has_filter:
            raise InvalidSearchQueryError("请至少填写一个检索条件或筛选条件。")

        return AdvancedSearchRequest(
            conditions=conditions,
            year_from=year_from,
            year_to=year_to,
            author=self._clean_text(request.author) or None,
            journal=self._clean_text(request.journal) or None,
            affiliation=self._clean_text(request.affiliation) or None,
            subject=self._clean_text(request.subject) or None,
            doc_type=doc_type or None,
            language=language or None,
            is_oa=request.is_oa,
            has_pdf=request.has_pdf,
            has_public_fulltext=request.has_public_fulltext,
            pdf_version=self._clean_text(request.pdf_version) or None,
            country=self._clean_text(request.country) or None,
            orcid=self._clean_text(request.orcid) or None,
            issn=None,
            secondary_query=secondary or None,
            sort=sort,
            page=max(1, int(request.page or 1)),
            page_size=max(1, min(int(request.page_size or 10), 50)),
        )

    def _plan_seed(self, conditions: list[AdvancedCondition]) -> tuple[str, str]:
        positive = [c for c in conditions if c.operator != "NOT"]
        if not positive:
            raise InvalidSearchQueryError("NOT 排除条件需要至少一个 AND 或 OR 正向条件。")
        if any(c.field == "doi" for c in positive):
            return "doi", positive[0].value if positive[0].field == "doi" else next(
                c.value for c in positive if c.field == "doi"
            )
        if len(positive) == 1:
            condition = positive[0]
            mapping = {
                "title": "title",
                "author": "author",
                "first_author": "author",
                "corresponding_author": "author",
                "journal": "journal",
                "affiliation": "affiliation",
            }
            return mapping.get(condition.field, "keywords"), condition.value
        fields = {c.field for c in positive}
        values: list[str] = []
        for condition in positive:
            if condition.value and condition.value not in values:
                values.append(condition.value)
        joined = " ".join(values)[:300]
        if fields <= {"title"}:
            return "title", joined
        if fields <= {"author", "first_author", "corresponding_author"}:
            return "author", joined
        if fields <= {"journal"}:
            return "journal", joined
        if fields <= {"affiliation"}:
            return "affiliation", joined
        return "keywords", joined

    # ------------------------------------------------------------------
    # Source diagnostics
    # ------------------------------------------------------------------
    @staticmethod
    def _source_warning(label: str, error: Exception) -> str:
        if isinstance(error, UpstreamTimeoutError):
            return f"{label} 响应超时，本次候选结果可能不完整。"
        if isinstance(error, PaperFindError):
            return f"{label} 暂时不可用：{error.message}"
        return f"{label} 暂时不可用，本次候选结果可能不完整。"

    def _fulltext_source_diagnostics(self) -> list[SourceDiagnostic]:
        s = self.settings
        entries: list[SourceDiagnostic] = []
        specs = [
            (
                "unpaywall",
                "Unpaywall",
                bool(s.unpaywall_email),
                "未配置 UNPAYWALL_EMAIL，已跳过 Unpaywall 全文查询。" if not s.unpaywall_email else None,
                "仅用于 DOI 单篇全文/开放获取补全；不提供元数据候选检索。",
            ),
            (
                "europepmc",
                "Europe PMC",
                True,
                None,
                "全文发现配置状态；元数据检索适配器另行参与综合/高级检索，详见 metadata_source_diagnostics。",
            ),
            (
                "pmc",
                "PubMed Central",
                True,
                None,
                "仅用于 DOI 单篇全文查找，不提供元数据候选检索。",
            ),
            (
                "doaj",
                "DOAJ",
                True,
                None,
                "全文发现配置状态；元数据检索适配器另行参与综合/高级检索，详见 metadata_source_diagnostics。",
            ),
            (
                "core",
                "CORE",
                bool(s.core_api_key),
                "未配置 CORE_API_KEY，已跳过 CORE 来源。" if not s.core_api_key else None,
                "全文发现配置状态；配置 CORE_API_KEY 后同时用于元数据检索与 DOI 全文流程。",
            ),
            (
                "openalex_content",
                "OpenAlex 全文存档",
                bool(s.openalex_api_key),
                "未配置 OPENALEX_API_KEY，已跳过 OpenAlex 全文存档（PDF / TEI XML）下载。"
                if not s.openalex_api_key
                else None,
                "全文存档下载；按次计费，仅在 DOI 单篇全文流程中按需启用。",
            ),
            (
                "biorxiv",
                "bioRxiv / medRxiv",
                True,
                None,
                "仅用于 DOI 单篇全文查找，不提供元数据候选检索。",
            ),
            (
                "osf_preprints",
                "OSF Preprints",
                bool(getattr(s, "osf_preprints_enabled", True)),
                None if getattr(s, "osf_preprints_enabled", True) else "OSF Preprints 已通过环境变量禁用。",
                "OSF Preprints 官方 API（PsyArXiv/SocArXiv/EdArXiv 等）；用于 DOI 单篇全文发现，不参与元数据候选检索。",
            ),
            (
                "openaire_graph",
                "OpenAIRE Graph v2",
                bool(getattr(s, "openaire_graph_enabled", True)),
                None if getattr(s, "openaire_graph_enabled", True) else "OpenAIRE Graph v2 已通过环境变量禁用。",
                "OpenAIRE Graph v2 官方 API；用于 DOI 单篇全文发现（欧洲机构知识库 OPEN 实例），不参与元数据候选检索。",
            ),
        ]
        for provider, label, configured, skip_reason, note in specs:
            entries.append(
                SourceDiagnostic(
                    provider=provider,
                    provider_label=label,
                    role="fulltext_or_doi_enrichment",
                    used_in_search=False,
                    enabled=configured,
                    configured=configured,
                    status="skipped" if not configured else "ready",
                    message=note,
                    fetched=None,
                    matched=None,
                    hits=None,
                    skip_reason=skip_reason,
                )
            )
        return entries

    async def source_status(self) -> dict[str, Any]:
        """Configuration + historical per-source metrics without treating skipped as zero hits."""

        summary = await self.stats.summary()
        metrics = summary.get("source_metrics") or {}
        metadata_meta = [
            ("crossref", "Crossref", True, True, "元数据检索来源；无需密钥。"),
            ("openalex", "OpenAlex", True, True, "元数据检索与开放获取信息；元数据 API 无需 Key。"),
            ("pubmed", "NCBI PubMed", True, True, "医学文献元数据检索；无需密钥。"),
            ("arxiv", "arXiv", True, True, "预印本元数据检索；无需密钥。"),
        ]
        diagnostics: list[SourceDiagnostic] = []
        for provider, label, enabled, configured, note in metadata_meta:
            metric = metrics.get(provider) or {}
            attempts = int(metric.get("attempts") or 0)
            errors = int(metric.get("errors") or 0)
            if attempts == 0:
                runtime_status = "ready"
            elif errors >= attempts:
                runtime_status = "error"
            elif errors > 0:
                runtime_status = "degraded"
            else:
                runtime_status = "ok"
            diagnostics.append(
                SourceDiagnostic(
                    provider=provider,
                    provider_label=label,
                    role="metadata_search",
                    used_in_search=True,
                    enabled=enabled,
                    configured=configured,
                    status=runtime_status,
                    message=f"{note} 历史统计主要记录全文/检索来源状态，可结合每次高级检索响应中的 source_diagnostics 查看本次命中。",
                    fetched=None,
                    matched=None,
                    hits=(
                        int(metric.get("verified_hits") or 0)
                        if attempts > 0
                        else None
                    ),
                    attempts=attempts or None,
                    errors=(int(metric.get("errors") or 0) if attempts > 0 else None),
                    skipped_attempts=(int(metric.get("skipped") or 0) if attempts > 0 else None),
                    average_duration_ms=(
                        float(metric.get("average_duration_ms"))
                        if attempts > 0 and metric.get("average_duration_ms") is not None
                        else None
                    ),
                    duration_ms=None,
                    skip_reason=None,
                )
            )
        for item in self._fulltext_source_diagnostics():
            metric = metrics.get(item.provider) or {}
            attempts = int(metric.get("attempts") or 0)
            errors = int(metric.get("errors") or 0)
            if item.status != "skipped":
                if attempts and errors >= attempts:
                    item.status = "error"
                elif attempts and errors > 0:
                    item.status = "degraded"
                elif attempts:
                    item.status = "ok"
                item.message = (
                    f"{item.message} 历史尝试 {attempts} 次。"
                    if attempts
                    else item.message
                )
                item.attempts = attempts or None
                item.errors = int(metric.get("errors") or 0) if attempts else None
                item.skipped_attempts = int(metric.get("skipped") or 0) if attempts else None
                item.average_duration_ms = (
                    float(metric.get("average_duration_ms"))
                    if attempts and metric.get("average_duration_ms") is not None
                    else None
                )
                # hits only present when the source was actually attempted.
                item.hits = int(metric.get("verified_hits") or 0) if attempts else None
            else:
                # Never report skipped sources as zero hits.
                item.hits = None
                item.attempts = None
                item.errors = None
            diagnostics.append(item)

        return {
            "generated_at": __import__("app.services.clock", fromlist=["utc_now_iso"]).utc_now_iso(),
            "sources": [item.model_dump() for item in diagnostics],
            "notes": [
                "综合检索元数据来源：Crossref、OpenAlex、NCBI PubMed、arXiv、Semantic Scholar、OpenAIRE、Europe PMC、DOAJ、CORE（配置 CORE_API_KEY 后启用）。",
                "高级检索在标题/作者/关键词种子下同样查询上述 8 个可用元数据来源；DOI 精确种子只查询 Crossref/OpenAlex。",
                "Unpaywall、PubMed Central、OpenAlex 全文存档、bioRxiv/medRxiv、HAL、Zenodo、Figshare、OSF Preprints 用于 DOI 单篇全文查找或全文/机构库发现，不参与元数据候选检索。",
                "被跳过或未配置的来源 hits/candidates 为 null，不统计为零命中；历史统计窗口为最近 30 天，与单次检索响应中的 source_diagnostics 分开。",
                "OPENALEX_API_KEY 未配置时只跳过 OpenAlex 全文存档下载，不影响 OpenAlex 元数据检索。",
            ],
        }

    # ------------------------------------------------------------------
    # Candidate acquisition
    # ------------------------------------------------------------------
    async def _timed(self, provider_key: str, label: str, coro: Any, parser: Any) -> _FetchOutcome:
        started = time.perf_counter()
        try:
            outcome = await coro
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            records = parser(outcome)
            status = "ok" if records else "empty"
            return _FetchOutcome(
                label=label,
                provider_key=provider_key,
                records=records,
                diagnostic=SourceDiagnostic(
                    provider=provider_key,
                    provider_label=label,
                    role="metadata_search",
                    used_in_search=True,
                    enabled=True,
                    configured=True,
                    status=status,
                    message="返回候选记录。" if records else "未返回候选记录。",
                    fetched=len(records),
                    matched=None,
                    hits=0,
                    duration_ms=elapsed_ms,
                ),
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("Advanced source %s failed: %s", label, exc)
            timeout = isinstance(exc, UpstreamTimeoutError)
            err_text = str(exc)
            error_status = (
                "timeout"
                if timeout
                else "rate_limited"
                if ("429" in err_text or "频率受限" in err_text or "冷却" in err_text)
                else "forbidden"
                if "403" in err_text
                else "error"
            )
            warning = self._source_warning(label, exc)
            return _FetchOutcome(
                label=label,
                provider_key=provider_key,
                records=[],
                diagnostic=SourceDiagnostic(
                    provider=provider_key,
                    provider_label=label,
                    role="metadata_search",
                    used_in_search=True,
                    enabled=True,
                    configured=True,
                    status=error_status,
                    message=warning,
                    fetched=0,
                    matched=None,
                    hits=None,
                    duration_ms=elapsed_ms,
                ),
                warning=warning,
            )

    async def _fetch_candidates(
        self, seed_mode: str, seed_query: str
    ) -> tuple[list[Any], list[SourceDiagnostic], list[str]]:
        outcomes: list[_FetchOutcome] = []
        if seed_mode == "doi":
            doi = seed_query.strip()
            tasks = [
                (
                    "crossref",
                    "Crossref",
                    self._timed(
                        "crossref",
                        "Crossref",
                        self.crossref.fetch(doi),
                        lambda rec: [rec] if rec is not None else [],
                    ),
                ),
                (
                    "openalex",
                    "OpenAlex",
                    self._timed(
                        "openalex",
                        "OpenAlex",
                        self.openalex.fetch_work(doi),
                        lambda work: [self.openalex.parse_metadata(doi, work)]
                        if isinstance(work, dict)
                        else [],
                    ),
                ),
            ]
            for _, _, coro in tasks:
                outcomes.append(await coro)
            diagnostics = [o.diagnostic for o in outcomes]
            for skipped_provider, skipped_label in [
                ("pubmed", "NCBI PubMed"),
                ("arxiv", "arXiv"),
            ]:
                diagnostics.append(
                    SourceDiagnostic(
                        provider=skipped_provider,
                        provider_label=skipped_label,
                        role="metadata_search",
                        used_in_search=False,
                        enabled=True,
                        configured=True,
                        status="not_queried",
                        message="DOI 精确条件已直接按 DOI 查询 Crossref/OpenAlex，未执行该来源的关键词搜索。",
                        fetched=None,
                        matched=None,
                        hits=None,
                    )
                )
            return [r for o in outcomes for r in o.records], diagnostics, [
                w for o in outcomes if o.warning for w in [o.warning]
            ]

        tasks = [
            (
                "crossref",
                "Crossref",
                self._timed(
                    "crossref",
                    "Crossref",
                    self.crossref.search_works(seed_query, mode=seed_mode, rows=FETCH_LIMIT, offset=0),
                    lambda result: result[0] if isinstance(result, tuple) else [],
                ),
            ),
            (
                "openalex",
                "OpenAlex",
                self._timed(
                    "openalex",
                    "OpenAlex",
                    self.openalex.search_works(seed_query, mode=seed_mode, per_page=FETCH_LIMIT, page=1),
                    lambda result: MultiSearchService._openalex_records(result[0], self.openalex)
                    if isinstance(result, tuple)
                    else [],
                ),
            ),
            (
                "pubmed",
                "NCBI PubMed",
                self._timed(
                    "pubmed",
                    "NCBI PubMed",
                    self.pubmed.search(seed_query, mode=seed_mode, limit=FETCH_LIMIT),
                    lambda result: result[0] if isinstance(result, tuple) else [],
                ),
            ),
        ]
        if seed_mode in {"title", "author", "keywords"}:
            tasks.append(
                (
                    "arxiv",
                    "arXiv",
                    self._timed(
                        "arxiv",
                        "arXiv",
                        self.arxiv.search(seed_query, mode=seed_mode, limit=40),
                        lambda result: result[0] if isinstance(result, tuple) else [],
                    ),
                )
            )
            tuple_parser = lambda result: result[0] if isinstance(result, tuple) else []
            if self.semantic_scholar is not None:
                tasks.append(
                    (
                        "semantic_scholar",
                        "Semantic Scholar",
                        self._timed(
                            "semantic_scholar",
                            "Semantic Scholar",
                            self.semantic_scholar.search_works(seed_query, mode=seed_mode, limit=FETCH_LIMIT, offset=0),
                            tuple_parser,
                        ),
                    )
                )
            if self.openaire_search is not None:
                tasks.append(
                    (
                        "openaire",
                        "OpenAIRE",
                        self._timed(
                            "openaire",
                            "OpenAIRE",
                            self.openaire_search.search_works(seed_query, mode=seed_mode, limit=FETCH_LIMIT, page=1),
                            tuple_parser,
                        ),
                    )
                )
            if self.europepmc is not None:
                tasks.append(
                    (
                        "europepmc",
                        "Europe PMC",
                        self._timed(
                            "europepmc",
                            "Europe PMC",
                            self.europepmc.search_works(seed_query, mode=seed_mode, limit=FETCH_LIMIT, page=1),
                            tuple_parser,
                        ),
                    )
                )
            if self.doaj is not None:
                tasks.append(
                    (
                        "doaj",
                        "DOAJ",
                        self._timed(
                            "doaj",
                            "DOAJ",
                            self.doaj.search_works(seed_query, mode=seed_mode, limit=FETCH_LIMIT, page=1),
                            tuple_parser,
                        ),
                    )
                )
        if seed_mode in {"title", "author", "keywords"} and self.core is not None:
            skipped_core = None
            if self.core.configured:
                tasks.append(
                    (
                        "core",
                        "CORE",
                        self._timed(
                            "core",
                            "CORE",
                            self.core.search_works(seed_query, mode=seed_mode, limit=FETCH_LIMIT, offset=0),
                            lambda result: result[0] if isinstance(result, tuple) else [],
                        ),
                    )
                )
            else:
                skipped_core = SourceDiagnostic(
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
                    fetched=None,
                    matched=None,
                    hits=None,
                )
        else:
            skipped_core = None
        outcomes = list(await asyncio.gather(*(coro for _, _, coro in tasks)))
        diagnostics = [o.diagnostic for o in outcomes]
        if skipped_core is not None:
            diagnostics.append(skipped_core)
        if seed_mode not in {"title", "author", "keywords"}:
            diagnostics.append(
                SourceDiagnostic(
                    provider="arxiv",
                    provider_label="arXiv",
                    role="metadata_search",
                    used_in_search=False,
                    enabled=True,
                    configured=True,
                    status="not_queried",
                    message="arXiv 搜索按标题、作者、关键词构建；当前种子字段未查询 arXiv。",
                    fetched=None,
                    matched=None,
                    hits=None,
                )
            )
        return [r for o in outcomes for r in o.records], diagnostics, [
            w for o in outcomes if o.warning for w in [o.warning]
        ]

    # ------------------------------------------------------------------
    # Boolean evaluation and filters
    # ------------------------------------------------------------------
    @staticmethod
    def _field_values(paper: Any, field: str) -> list[str]:
        if field == "title":
            return [paper.title] if paper.title else []
        if field == "topic":
            values = [paper.title, paper.abstract, paper.journal]
            values.extend(paper.keywords)
            values.extend(paper.subjects)
            return [v for v in values if v]
        if field == "keywords":
            return [v for v in [*paper.keywords, *paper.subjects] if v]
        if field == "author":
            return [a.name for a in paper.authors if a.name]
        if field == "first_author":
            value = paper.first_author or (paper.authors[0].name if paper.authors else None)
            return [value] if value else []
        if field == "corresponding_author":
            return [v for v in paper.corresponding_authors if v]
        if field == "affiliation":
            return [v for v in paper.affiliations if v]
        if field == "abstract":
            return [paper.abstract] if paper.abstract else []
        if field == "journal":
            return [paper.journal] if paper.journal else []
        if field == "doi":
            return [paper.doi] if paper.doi else []
        return []

    @staticmethod
    def _fuzzy_match(query: str, text: str) -> bool:
        nq = normalize_text(query)
        nt = normalize_text(text)
        if not nq or not nt:
            return False
        if nq in nt or nt in nq:
            return True
        ratio = SequenceMatcher(None, nq, nt).ratio()
        if ratio >= 0.62:
            return True
        q_tokens = {t for t in tokenize(nq) if len(t) >= 2}
        t_tokens = {t for t in tokenize(nt) if len(t) >= 2}
        if q_tokens and t_tokens:
            overlap = len(q_tokens & t_tokens) / len(q_tokens)
            if overlap >= 0.6:
                return True
        return False

    def _match_condition(self, paper: Any, condition: AdvancedCondition) -> bool:
        values = self._field_values(paper, condition.field)
        if not values:
            return False
        raw_value = condition.value
        if condition.field == "doi":
            from app.services.multi_search import clean_doi

            target = clean_doi(raw_value)
            paper_doi = clean_doi(paper.doi)
            if not target or not paper_doi:
                return False
            return paper_doi.lower() == target.lower() if condition.match == "exact" else target.lower() in paper_doi.lower()

        normalized_query = normalize_text(raw_value)
        if not normalized_query:
            return False
        for value in values:
            normalized_value = normalize_text(value)
            if not normalized_value:
                continue
            if condition.match == "exact":
                if normalized_value == normalized_query:
                    return True
            elif condition.match == "fuzzy":
                if self._fuzzy_match(raw_value, value):
                    return True
            else:
                if normalized_query in normalized_value:
                    return True
        return False

    def _evaluate_conditions(self, paper: Any, conditions: list[AdvancedCondition]) -> bool:
        if not conditions:
            return True
        result: bool | None = None
        for condition in conditions:
            matched = self._match_condition(paper, condition)
            if result is None:
                result = matched
            elif condition.operator == "OR":
                result = result or matched
            elif condition.operator == "NOT":
                result = result and not matched
            else:
                result = result and matched
        return bool(result)

    def _passes_filters(
        self, paper: Any, request: AdvancedSearchRequest
    ) -> bool:
        if request.year_from is not None and (paper.year is None or paper.year < request.year_from):
            return False
        if request.year_to is not None and (paper.year is None or paper.year > request.year_to):
            return False
        if request.author:
            needle = normalize_text(request.author)
            if not any(needle in normalize_text(a.name) for a in paper.authors if a.name):
                return False
        if request.journal:
            if not paper.journal or normalize_text(request.journal) not in normalize_text(paper.journal):
                return False
        if request.affiliation:
            needle = normalize_text(request.affiliation)
            if not any(needle in normalize_text(v) for v in paper.affiliations):
                return False
        if request.subject:
            needle = normalize_text(request.subject)
            subject_values = [*paper.subjects, *paper.keywords]
            if not any(needle in normalize_text(v) for v in subject_values):
                return False
        if request.doc_type:
            if normalize_document_type(paper.document_type) != request.doc_type:
                return False
        if request.language:
            if (paper.language or "").lower() != request.language:
                return False
        if request.is_oa is True:
            if paper.is_oa is not True:
                return False
        elif request.is_oa is False:
            if paper.is_oa is not False:
                return False
        if request.has_public_fulltext is not None:
            public_fulltext = bool(
                paper.pdf_verified is True
                or paper.oa_pdf_url
                or paper.oa_pdf_urls
                or paper.oa_url
                or paper.arxiv_id
                or paper.is_oa is True
            )
            if public_fulltext is not bool(request.has_public_fulltext):
                return False
        if request.pdf_version:
            version_type = MultiSearchService._version_type(paper)
            target = request.pdf_version.strip().lower()
            if target in {"version_of_record", "published", "published_pdf"}:
                if version_type not in {"version_of_record", "published_pdf"}:
                    return False
            elif target in {"accepted_manuscript", "accepted"}:
                if version_type != "accepted_manuscript":
                    return False
            elif target in {"preprint", "submitted"}:
                if version_type != "preprint":
                    return False
            elif version_type != target:
                return False
        if request.country:
            target_country = request.country.strip().upper()
            if not any(value.upper() == target_country for value in getattr(paper, "countries", [])):
                return False
        if request.orcid:
            target_orcid = request.orcid.lower().replace("https://orcid.org/", "").replace("http://orcid.org/", "")
            if not any(
                (a.orcid or "").lower().replace("https://orcid.org/", "").replace("http://orcid.org/", "") == target_orcid
                for a in paper.authors
            ):
                return False
        if request.secondary_query:
            haystack = normalize_text(
                " ".join(
                    [
                        paper.title or "",
                        paper.abstract or "",
                        " ".join(paper.keywords),
                        " ".join(paper.subjects),
                        " ".join(a.name for a in paper.authors),
                        paper.journal or "",
                    ]
                )
            )
            needle = normalize_text(request.secondary_query)
            tokens = [t for t in tokenize(needle) if len(t) >= 2]
            if needle in haystack:
                pass
            elif tokens and all(t in haystack for t in tokens):
                pass
            else:
                return False
        return True

    async def _check_pdf_availability(
        self,
        papers: list[Any],
        warnings: list[str],
        *,
        enrich: bool = True,
    ) -> None:
        """Verify PDFs for all explicitly supplied candidates (with PDF cached in Redis).

        No fixed first-20 truncation: callers decide which page / candidate slice
        needs checking (current page on normal queries, all filtered candidates for
        has_pdf filters, next page in a background warm-up task).
        """

        if not papers:
            return
        # Unpaywall may expose an additional publisher PDF URL when OpenAlex's first URL is blocked.
        if enrich:
            await self._enrich_unpaywall(papers, warnings)
        semaphore = asyncio.Semaphore(8)

        async def check(paper: Any) -> None:
            candidates: list[str] = []
            for url in [paper.oa_pdf_url, *paper.oa_pdf_urls]:
                if url and url not in candidates:
                    candidates.append(url)
            if not candidates:
                paper.pdf_verified = False
                paper.pdf_check_status = "no_pdf_candidate"
                return
            last_status = "unreachable"
            async with semaphore:
                for url in candidates[:4]:
                    try:
                        result = await self.pdf_service.check_pdf(url)
                        last_status = result.status
                        if result.verified:
                            paper.pdf_verified = True
                            paper.pdf_check_status = result.status
                            paper.oa_pdf_url = url
                            paper.oa_pdf_source = paper.oa_pdf_source or paper.oa_source or "OA"
                            return
                    except Exception:
                        last_status = "unreachable"
                # Direct PDF URLs may be blocked while an open landing page exposes a publisher PDF.
                landing = paper.oa_url or paper.landing_page_url
                if landing:
                    try:
                        resolved = await self.pdf_service.resolve_pdf_candidates(landing)
                    except Exception:
                        resolved = []
                    for url in resolved[:2]:
                        if url in candidates:
                            continue
                        try:
                            result = await self.pdf_service.check_pdf(url)
                            last_status = result.status
                            if result.verified:
                                paper.pdf_verified = True
                                paper.pdf_check_status = result.status
                                paper.oa_pdf_url = url
                                paper.oa_pdf_source = paper.oa_pdf_source or paper.oa_source or "OA"
                                return
                        except Exception:
                            last_status = "unreachable"
            paper.pdf_verified = False
            paper.pdf_check_status = last_status

        await asyncio.gather(*(check(paper) for paper in papers))

    async def _warm_page_pdfs(self, papers: list[Any]) -> None:
        try:
            snapshot = copy.deepcopy(papers)
            await self._check_pdf_availability(snapshot, [], enrich=True)
            # PDF check results are cached by PdfService (Redis when configured);
            # a future request for this page will hit the cache instead of the network.
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Background PDF warm-up failed")

    def _schedule_background_pdf_check(self, papers: list[Any]) -> None:
        if not papers:
            return
        if self.settings.app_env.lower() in {"test", "testing"}:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._warm_page_pdfs(papers))
        self._background_tasks.add(task)

        def _done(t: asyncio.Task[Any]) -> None:
            self._background_tasks.discard(t)
            try:
                t.result()
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Background PDF prefetch task failed")

        task.add_done_callback(_done)

    # ------------------------------------------------------------------
    # Ranking / response construction
    # ------------------------------------------------------------------
    @staticmethod
    def _match_type_for_paper(paper: Any, conditions: list[AdvancedCondition]) -> str:
        positive = [c for c in conditions if c.operator != "NOT"]
        title_conditions = [c for c in positive if c.field == "title"]
        if any(c.field == "doi" for c in positive):
            return "exact"
        if title_conditions:
            best = "keyword"
            for condition in title_conditions:
                match = classify_title_match(condition.value, paper.title)
                if match == "exact":
                    return "exact"
                if match == "high":
                    best = "high"
            return best
        text_conditions = [c for c in positive if c.field in {"topic", "keywords", "abstract"}]
        if text_conditions:
            combined = " ".join(c.value for c in text_conditions if c.value)
            return classify_title_match(combined, paper.title)
        return "keyword"

    @staticmethod
    def _relevance(paper: Any, conditions: list[AdvancedCondition], secondary: str | None) -> float:
        score = 40.0
        title_norm = normalize_text(paper.title)
        abstract_norm = normalize_text(paper.abstract)
        keyword_norm = normalize_text(" ".join([*paper.keywords, *paper.subjects]))
        for condition in conditions:
            if condition.operator == "NOT":
                continue
            value_norm = normalize_text(condition.value)
            if not value_norm:
                continue
            if condition.field in {"title", "topic"}:
                if value_norm and value_norm in title_norm:
                    score += 28
                else:
                    score += _title_similarity(paper.title, condition.value) * 22
                if condition.field == "topic" and value_norm in abstract_norm:
                    score += 8
            elif condition.field in {"keywords", "abstract"}:
                if value_norm in abstract_norm or value_norm in keyword_norm:
                    score += 14
                else:
                    score += 5
            else:
                score += 8
        if secondary:
            needle = normalize_text(secondary)
            if needle and needle in title_norm:
                score += 10
            elif needle and (needle in abstract_norm or needle in keyword_norm):
                score += 5
        if paper.cited_by_count is not None and paper.cited_by_count > 0:
            score += min(8.0, math.log10(paper.cited_by_count + 1) * 3.0)
        score += min(len(paper.sources), 4) * 1.5
        return round(score, 1)

    def _filter_capabilities(self, request: AdvancedSearchRequest) -> list[FilterCapability]:
        return [
            FilterCapability(
                filter_key="year_from/year_to",
                label="起止年份",
                applied_mode="本地候选筛选 + 上游按字段检索",
                note="年份过滤在合并后的真实候选集上执行，候选集仍受每来源抓取上限限制。",
            ),
            FilterCapability(
                filter_key="author",
                label="作者",
                applied_mode="本地候选筛选",
                note="在候选记录的作者字段中匹配；作者姓名可能有别名和拼写差异。",
            ),
            FilterCapability(
                filter_key="journal",
                label="期刊",
                applied_mode="本地候选筛选",
                note="匹配候选记录的期刊名称，不等同于期刊数据库全量检索。",
            ),
            FilterCapability(
                filter_key="affiliation",
                label="机构",
                applied_mode="本地候选筛选",
                note="仅使用候选记录中已解析的作者单位；部分来源（如 PubMed 摘要记录）可能未提供单位。",
            ),
            FilterCapability(
                filter_key="subject",
                label="学科",
                applied_mode="本地候选筛选",
                note="学科来自 OpenAlex concepts/topics 或 Crossref subject；未提供学科字段的来源无法命中该筛选。",
            ),
            FilterCapability(
                filter_key="doc_type",
                label="文献类型",
                applied_mode="本地候选筛选",
                note="把 OpenAlex/Crossref/PubMed 原始类型映射为统一类型；当前来源不覆盖学位论文、专利、标准、报纸专库。",
            ),
            FilterCapability(
                filter_key="language",
                label="语言",
                applied_mode="本地候选筛选",
                note="主要来自 OpenAlex language 字段；缺少语言元数据的记录会因语言筛选被排除。",
            ),
            FilterCapability(
                filter_key="is_oa",
                label="开放获取状态",
                applied_mode="本地候选筛选",
                note="使用 OpenAlex/arXiv 等候选记录中的 OA 标记；未做逐个候选 Unpaywall 补查。",
            ),
            FilterCapability(
                filter_key="has_pdf",
                label="是否存在可验证 PDF",
                applied_mode="本地实时 PDF 检查（按当前筛选/分页触发，结果缓存）",
                note="开启该筛选时对当前条件命中的全部候选执行真实 HTTP/PDF 文件头检查（不再只查前 20 条）；普通检索只检查当前页并后台预热下一页，PDF 验证结果会缓存以复用。",
            ),
            FilterCapability(
                filter_key="has_public_fulltext",
                label="是否有公开全文版本",
                applied_mode="Unpaywall 补全 + 本地候选筛选",
                note="有开放获取页面、PDF 链接、预印本或 OA 标记；不代表 PDF 已经验证或允许再分发。",
            ),
            FilterCapability(
                filter_key="pdf_version",
                label="PDF 版本",
                applied_mode="本地候选筛选",
                note="支持 version_of_record/published_pdf、accepted_manuscript、preprint；版本来自来源元数据，未知版本不匹配具体版本筛选。",
            ),
            FilterCapability(
                filter_key="country",
                label="国家/地区代码",
                applied_mode="本地候选筛选",
                note="目前主要来自 OpenAlex 作者机构 country_code；其他来源缺少国别字段时不会命中。",
            ),
            FilterCapability(
                filter_key="orcid",
                label="作者 ORCID",
                applied_mode="本地候选筛选",
                note="仅对返回了作者 ORCID 的候选生效（主要来自 OpenAlex）。",
            ),
        ]

    async def search(self, raw_request: AdvancedSearchRequest) -> AdvancedSearchResponse:
        request = self._validate(raw_request)
        seed_mode, seed_query = self._plan_seed(request.conditions)

        records, diagnostics, warnings = await self._fetch_candidates(seed_mode, seed_query)
        from app.services.multi_search import merge_records

        papers = merge_records(records)

        if request.has_public_fulltext is not None:
            await self._enrich_unpaywall(papers, warnings)

        filtered: list[Any] = []
        for paper in papers:
            if not self._evaluate_conditions(paper, request.conditions):
                continue
            if not self._passes_filters(paper, request):
                continue
            paper.match_type = self._match_type_for_paper(paper, request.conditions)
            paper.relevance_score = self._relevance(paper, request.conditions, request.secondary_query)
            paper.relevance = paper.relevance_score
            filtered.append(paper)

        if request.has_pdf is not None:
            await self._check_pdf_availability(filtered, warnings)
            if request.has_pdf is True:
                filtered = [p for p in filtered if p.pdf_verified is True]
            else:
                filtered = [p for p in filtered if p.pdf_verified is not True]

        if request.sort == "year":
            filtered.sort(
                key=lambda p: (
                    -(p.year or 0),
                    -float(p.relevance_score or 0),
                    normalize_text(p.title),
                )
            )
        elif request.sort == "cited_by":
            filtered.sort(
                key=lambda p: (
                    0 if p.cited_by_count is not None else 1,
                    -(p.cited_by_count or 0),
                    -float(p.relevance_score or 0),
                    normalize_text(p.title),
                )
            )
        elif request.sort == "free_pdf_first":
            def _pdf_tier(paper: Any) -> int:
                if paper.pdf_verified is True:
                    return 0
                if paper.oa_pdf_url or paper.oa_pdf_urls:
                    return 1
                if paper.oa_url or paper.arxiv_id:
                    return 2
                return 3

            filtered.sort(
                key=lambda p: (
                    _pdf_tier(p),
                    -float(p.relevance_score or 0),
                    -(p.year or 0),
                    normalize_text(p.title),
                )
            )
        elif request.sort == "version_of_record_first":
            _version_rank = {
                "published_pdf": 0,
                "version_of_record": 0,
                "accepted_manuscript": 1,
                "preprint": 2,
                "unknown": 3,
            }
            filtered.sort(
                key=lambda p: (
                    _version_rank.get(MultiSearchService._version_type(p), 3),
                    -float(p.relevance_score or 0),
                    -(p.year or 0),
                )
            )
        else:
            filtered.sort(
                key=lambda p: (
                    MATCH_RANK.get(p.match_type, 2),
                    -float(p.relevance_score or 0),
                    -(p.year or 0),
                    normalize_text(p.title),
                )
            )

        # Source diagnostics matched counts after all conditions/filters.
        source_to_label = dict(SOURCE_PROVIDER_TO_RECORD_SOURCE)
        for diagnostic in diagnostics:
            if diagnostic.role != "metadata_search":
                continue
            if diagnostic.status in {
                "error",
                "timeout",
                "rate_limited",
                "forbidden",
                "skipped",
                "not_queried",
                "not_configured",
            } or not diagnostic.used_in_search:
                diagnostic.matched = None
                diagnostic.matched_papers = None
                diagnostic.unique_papers = None
                diagnostic.hits = None
                continue
            source_label = source_to_label.get(diagnostic.provider, diagnostic.provider_label)
            matched = sum(1 for paper in filtered if source_label in paper.sources)
            unique = sum(
                1 for paper in filtered if len(paper.sources) == 1 and paper.sources[0] == source_label
            )
            diagnostic.matched = matched
            diagnostic.matched_papers = matched
            diagnostic.unique_papers = unique
            diagnostic.hits = matched

        # Append fulltext/skipped config sources with historical metrics (hits=null if skipped/not attempted).
        diagnostics.extend(self._fulltext_source_diagnostics())

        total = len(filtered)
        page = request.page
        page_size = request.page_size
        total_pages = max(1, math.ceil(total / page_size)) if total else 1
        start = (page - 1) * page_size
        page_papers = filtered[start : start + page_size]

        # Enrich page items with Unpaywall OA info when DOI exists (same behavior as multi-search).
        # For the has_pdf filter all matching candidates were already enriched/checked
        # before filtering; otherwise only the current page is checked synchronously and
        # the next page is warmed asynchronously using the PDF verification cache.
        page_already_checked = request.has_pdf is not None
        if page_papers and not page_already_checked:
            await self._enrich_unpaywall(page_papers, warnings)
            await self._check_pdf_availability(page_papers, warnings, enrich=False)

        result_state = None
        result_state_label = None
        if total == 0:
            all_failed = bool(diagnostics) and all(
                d.status in {"error", "timeout"}
                for d in diagnostics
                if d.used_in_search
            ) and any(d.used_in_search for d in diagnostics)
            result_state = "source_error" if all_failed or (warnings and not records) else "not_found"
            from app.services.labels import result_state_label as state_label

            result_state_label = state_label(result_state)

        match_counts = {"exact": 0, "high": 0, "keyword": 0}
        for paper in filtered:
            match_counts[paper.match_type] = match_counts.get(paper.match_type, 0) + 1

        fetched_by_source = {
            item.provider_label: int(item.fetched or 0)
            for item in diagnostics
            if item.used_in_search
        }
        queried_labels = [
            item.provider_label
            for item in diagnostics
            if item.role == "metadata_search" and item.used_in_search and item.fetched is not None
        ]
        queried_note = "、".join(queried_labels) if queried_labels else "已配置的元数据来源"
        coverage = CandidateCoverage(
            candidate_limit_per_source=FETCH_LIMIT,
            fetched_by_source=fetched_by_source,
            merged_candidates=len(papers),
            filtered_candidates=total,
            total_is_limited_candidates=True,
            note=(
                f"结果总数 {total} 是本次从 {queried_note} 获取的有限候选集"
                f"（每来源最多约 {FETCH_LIMIT} 条，共合并 {len(papers)} 条）经真实条件与筛选后的候选结果数，"
                "不是全球学术数据库的全部命中数量。"
            ),
        )

        response = AdvancedSearchResponse(
            query=seed_query,
            conditions=request.conditions,
            page=page,
            page_size=page_size,
            total=total,
            total_pages=total_pages,
            results=[MultiSearchService._to_item(paper) for paper in page_papers],
            sort=request.sort,
            result_state=result_state,
            result_state_label=result_state_label,
            warnings=warnings,
            coverage=coverage,
            source_diagnostics=diagnostics,
            filter_capabilities=self._filter_capabilities(request),
            secondary_query=request.secondary_query,
            match_counts=match_counts,
        )
        if not page_already_checked and page < total_pages:
            next_start = page * page_size
            next_papers = filtered[next_start : next_start + page_size]
            self._schedule_background_pdf_check(next_papers)
        return response

    async def _enrich_unpaywall(self, papers: list[Any], warnings: list[str]) -> None:
        if not self.settings.unpaywall_email:
            return
        semaphore = asyncio.Semaphore(4)

        async def enrich(paper: Any) -> bool:
            doi = paper.doi
            if not doi:
                return True
            async with semaphore:
                try:
                    data = await self._unpaywall_fetch(doi)
                except Exception:
                    return False
            if not isinstance(data, dict):
                return True
            if data.get("is_oa") is not None:
                paper.is_oa = bool(data.get("is_oa"))
            if data.get("oa_status"):
                paper.oa_status = str(data.get("oa_status"))
                paper.oa_source = "Unpaywall"
            locations = data.get("oa_locations")
            if isinstance(locations, list):
                from app.services.urls import clean_http_url

                for location in locations:
                    if not isinstance(location, dict):
                        continue
                    pdf_url = clean_http_url(location.get("url_for_pdf"))
                    if pdf_url:
                        if not paper.oa_pdf_url:
                            paper.oa_pdf_url = pdf_url
                            paper.oa_pdf_source = "Unpaywall"
                        if pdf_url not in paper.oa_pdf_urls:
                            paper.oa_pdf_urls.append(pdf_url)
                    if not paper.oa_url:
                        paper.oa_url = clean_http_url(location.get("url_for_landing_page")) or clean_http_url(
                            location.get("url")
                        )
                    if not paper.oa_version:
                        version = location.get("version")
                        if isinstance(version, str) and version.strip():
                            paper.oa_version = version.strip()
                    if not paper.oa_license:
                        license_value = location.get("license")
                        if isinstance(license_value, str) and license_value.strip():
                            paper.oa_license = license_value.strip()
            return True

        outcomes = await asyncio.gather(*(enrich(p) for p in papers), return_exceptions=True)
        if any(o is False or isinstance(o, Exception) for o in outcomes):
            warnings.append("部分候选论文的 Unpaywall 开放获取信息暂时不可用。")

    async def _unpaywall_fetch(self, doi: str) -> dict[str, Any] | None:
        # Lazy import avoids a circular dependency at module load time.
        from app.services.http_client import HttpClient
        from app.services.unpaywall import UnpaywallService

        if not hasattr(self, "_unpaywall_service"):
            self._unpaywall_service = UnpaywallService(
                _SharedHttpProxy(self.openalex.http), email=self.settings.unpaywall_email
            )
        return await self._unpaywall_service.fetch(doi)


class _SharedHttpProxy:
    """Tiny proxy exposing only `.get` so UnpaywallService reuses the shared HttpClient."""

    def __init__(self, http: Any) -> None:
        self._http = http

    async def get(self, url: str, *, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Any:
        return await self._http.get(url, params=params, headers=headers)