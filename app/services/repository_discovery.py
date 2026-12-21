from __future__ import annotations

from typing import Any

from app.services.fulltext.matching import normalize_doi


def build_repository_registry(settings: Any) -> list[dict[str, Any]]:
    """Curated registry of official APIs / OAI-PMH endpoints and manual-only search entries.

    BASE and SSRN are intentionally manual-only because they do not provide an
    open public search API suitable for automated scraping under their terms.
    """

    def enabled(value: bool) -> bool:
        return bool(value)

    entries = [
        {
            "name": "OpenAIRE",
            "source_type": "api",
            "base_url": "https://api.openaire.eu/search/publications",
            "official_url": "https://www.openaire.eu/",
            "enabled": enabled(getattr(settings, "openaire_enabled", True)),
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "OpenAIRE 公共搜索 API（JSON）；聚合欧洲及全球机构知识库、Crossref、DOAJ、PMC 等公开记录。",
        },
        {
            "name": "OpenAIRE Graph v2",
            "source_type": "api",
            "base_url": "https://api.openaire.eu/graph/v2/researchProducts",
            "official_url": "https://graph.openaire.eu/",
            "enabled": enabled(getattr(settings, "openaire_graph_enabled", True)),
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": (
                "OpenAIRE Graph v2 官方公开 API（无需 Key）：按 DOI 精确匹配论文并读取 OPEN 实例，"
                "发现 HAL、eScholarship、ORA、剑桥 Apollo 等欧洲机构知识库公开版本；候选 PDF 由正文身份核验。"
            ),
        },
        {
            "name": "CORE",
            "source_type": "api",
            "base_url": "https://api.core.ac.uk/v3/search/works",
            "official_url": "https://core.ac.uk/",
            "enabled": True,
            "requires_key": True,
            "api_key_configured": bool(getattr(settings, "core_api_key", None)),
            "coverage_note": "CORE API v3 聚合全球机构知识库；必须配置 CORE_API_KEY，未配置时跳过且不计为零命中。",
        },
        {
            "name": "OpenAlex",
            "source_type": "api",
            "base_url": "https://api.openalex.org/works",
            "official_url": "https://openalex.org/",
            "enabled": True,
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "OpenAlex 元数据与 OA locations；全文存档需 OPENALEX_API_KEY（按次计费）。",
        },
        {
            "name": "Unpaywall",
            "source_type": "api",
            "base_url": "https://api.unpaywall.org/v2/",
            "official_url": "https://unpaywall.org/",
            "enabled": bool(getattr(settings, "unpaywall_email", None)),
            "requires_key": False,
            "api_key_configured": bool(getattr(settings, "unpaywall_email", None)),
            "coverage_note": "Unpaywall 按 DOI 查询合法 OA 位置；需要 UNPAYWALL_EMAIL。",
        },
        {
            "name": "DOAJ",
            "source_type": "api",
            "base_url": "https://doaj.org/api/search/articles/",
            "official_url": "https://doaj.org/",
            "enabled": True,
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "DOAJ 开放获取期刊目录 API。",
        },
        {
            "name": "Europe PMC",
            "source_type": "api",
            "base_url": "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            "official_url": "https://europepmc.org/",
            "enabled": True,
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "Europe PMC REST API（生命科学开放全文）。",
        },
        {
            "name": "PubMed Central",
            "source_type": "api",
            "base_url": "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/",
            "official_url": "https://www.ncbi.nlm.nih.gov/pmc/",
            "enabled": True,
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "PMC 公开全文记录；OAI-PMH 入口 https://www.ncbi.nlm.nih.gov/pmc/oai/oai.cgi 。",
        },
        {
            "name": "Semantic Scholar",
            "source_type": "api",
            "base_url": "https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}",
            "official_url": "https://www.semanticscholar.org/",
            "enabled": enabled(getattr(settings, "semantic_scholar_enabled", True)),
            "requires_key": False,
            "api_key_configured": bool(getattr(settings, "semantic_scholar_api_key", None)),
            "coverage_note": "Semantic Scholar Academic Graph API；未配置 SEMANTIC_SCHOLAR_API_KEY 时遵守公开限流，可能返回 429。",
        },
        {
            "name": "HAL",
            "source_type": "api",
            "base_url": "https://api.archives-ouvertes.fr/search/",
            "official_url": "https://hal.science/",
            "enabled": enabled(getattr(settings, "hal_enabled", True)),
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "HAL 官方 Solr API（法国国家开放仓储）；网络不可达时单独记录失败，不影响其他来源。",
        },
        {
            "name": "Zenodo",
            "source_type": "api",
            "base_url": "https://zenodo.org/api/records",
            "official_url": "https://zenodo.org/",
            "enabled": enabled(getattr(settings, "zenodo_enabled", True)),
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "Zenodo 官方 REST API（CERN 开放仓储）。",
        },
        {
            "name": "Figshare",
            "source_type": "api",
            "base_url": "https://api.figshare.com/v2/articles/search",
            "official_url": "https://figshare.com/",
            "enabled": enabled(getattr(settings, "figshare_enabled", True)),
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "Figshare 官方 API v2；受网络/访问策略限制返回 403 时如实记录失败。",
        },
        {
            "name": "OSF Preprints",
            "source_type": "api",
            "base_url": "https://api.osf.io/v2/preprints/",
            "official_url": "https://osf.io/preprints/",
            "enabled": enabled(getattr(settings, "osf_preprints_enabled", True)),
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": (
                "OSF Preprints 官方公开 API v2（PsyArXiv、SocArXiv、EdArXiv 等预印本社区）；"
                "按标题筛选并解析主文件下载链接，PDF 身份由正文文本核验，不凭文件名认定。"
            ),
        },
        {
            "name": "arXiv",
            "source_type": "api",
            "base_url": "https://export.arxiv.org/api/query",
            "official_url": "https://arxiv.org/",
            "enabled": True,
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "arXiv Atom API；标题匹配需通过标题/作者/年份核验，避免误匹配。",
        },
        {
            "name": "bioRxiv / medRxiv",
            "source_type": "api",
            "base_url": "https://api.biorxiv.org/details",
            "official_url": "https://www.biorxiv.org/",
            "enabled": True,
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "bioRxiv/medRxiv details API（仅 10.1101/* DOI）。",
        },
        {
            "name": "BASE",
            "source_type": "manual",
            "base_url": "",
            "official_url": "https://www.base-search.net/",
            "enabled": False,
            "requires_key": False,
            "api_key_configured": False,
            "coverage_note": "BASE 不提供开放公开检索 API（需机构申请/白名单）；PaperFind 不抓取，仅保留官方检索入口。",
        },
        {
            "name": "SSRN",
            "source_type": "manual",
            "base_url": "",
            "official_url": "https://www.ssrn.com/",
            "enabled": False,
            "requires_key": False,
            "api_key_configured": False,
            "coverage_note": "SSRN 无稳定公开 API 且限制自动访问；仅提供官方检索入口，不抓取。",
        },
        {
            "name": "DSpace@MIT（OAI-PMH 示例）",
            "source_type": "oai",
            "base_url": "https://dspace.mit.edu/oai/request",
            "official_url": "https://dspace.mit.edu/",
            "enabled": True,
            "requires_key": False,
            "api_key_configured": True,
            "coverage_note": "OAI-PMH 2.0 公开协议入口示例；OAI-PMH 不支持按 DOI 任意检索，PaperFind 通过 OpenAIRE/OpenAlex/CORE 聚合其公开记录，不进行越权或批量镜像抓取。",
        },
    ]
    repository_meta = {
        "OpenAIRE": ("EU / Global", "OpenAIRE"),
        "OpenAIRE Graph v2": ("EU / Global", "OpenAIRE"),
        "CORE": ("Global", "CORE (Open University)"),
        "OpenAlex": ("US / Global", "OurResearch"),
        "Unpaywall": ("US / Global", "OurResearch"),
        "DOAJ": ("Sweden / Global", "DOAJ"),
        "Europe PMC": ("Europe", "EMBL-EBI"),
        "PubMed Central": ("US", "NCBI / NIH"),
        "Semantic Scholar": ("US", "Allen Institute for AI"),
        "HAL": ("France", "CNRS"),
        "Zenodo": ("EU", "CERN"),
        "Figshare": ("UK / Global", "Digital Science"),
        "OSF Preprints": ("US / Global", "Center for Open Science"),
        "arXiv": ("US", "Cornell University"),
        "bioRxiv / medRxiv": ("US", "Cold Spring Harbor Laboratory"),
        "BASE": ("Germany", "Bielefeld University"),
        "SSRN": ("US", "Elsevier"),
        "DSpace@MIT（OAI-PMH 示例）": ("US", "MIT"),
    }
    for entry in entries:
        country, institution = repository_meta.get(entry["name"], ("Global", "Open repository"))
        entry["country"] = country
        entry["institution_name"] = institution
    return entries


FULLTEXT_DIAGNOSTIC_STATUS_LABELS = {
    "not_configured": "未配置",
    "configured_untested": "已配置未测试",
    "normal": "正常",
    "degraded": "部分失败",
    "request_failed": "请求失败",
    "restricted": "访问受限",
    "temporarily_unavailable": "暂时不可用",
    "manual_only": "仅官方入口（不自动抓取）",
    "skipped": "已跳过",
}

# source_key -> (display name, registry name, requires key/settings check, manual-only)
_FULLTEXT_DIAGNOSTIC_SPECS = (
    ("openalex", "OpenAlex", "OpenAlex", False, False),
    ("unpaywall", "Unpaywall", "Unpaywall", True, False),
    ("europepmc", "Europe PMC", "Europe PMC", False, False),
    ("pmc", "PubMed Central", "PubMed Central", False, False),
    ("doaj", "DOAJ", "DOAJ", False, False),
    ("core", "CORE", "CORE", True, False),
    ("openalex_content", "OpenAlex 全文存档", "OpenAlex", True, False),
    ("openaire", "OpenAIRE", "OpenAIRE", False, False),
    ("openaire_graph", "OpenAIRE Graph v2", "OpenAIRE Graph v2", False, False),
    ("semantic_scholar", "Semantic Scholar", "Semantic Scholar", False, False),
    ("hal", "HAL", "HAL", False, False),
    ("zenodo", "Zenodo", "Zenodo", False, False),
    ("figshare", "Figshare", "Figshare", False, False),
    ("osf_preprints", "OSF Preprints", "OSF Preprints", False, False),
    ("arxiv", "arXiv", "arXiv", False, False),
    ("biorxiv", "bioRxiv / medRxiv", "bioRxiv / medRxiv", False, False),
    ("base", "BASE", "BASE", False, True),
    ("ssrn", "SSRN", "SSRN", False, True),
)


def _source_key_configured(settings: Any, source_key: str) -> bool:
    if source_key == "unpaywall":
        return bool(getattr(settings, "unpaywall_email", None))
    if source_key == "core":
        return bool(getattr(settings, "core_api_key", None))
    if source_key == "openalex_content":
        return bool(getattr(settings, "openalex_api_key", None))
    if source_key == "semantic_scholar":
        # Public pool works without key; key only improves limits.
        return True
    if source_key == "openaire":
        return bool(getattr(settings, "openaire_enabled", True))
    if source_key == "openaire_graph":
        return bool(getattr(settings, "openaire_graph_enabled", True))
    if source_key == "hal":
        return bool(getattr(settings, "hal_enabled", True))
    if source_key == "zenodo":
        return bool(getattr(settings, "zenodo_enabled", True))
    if source_key == "figshare":
        return bool(getattr(settings, "figshare_enabled", True))
    if source_key == "osf_preprints":
        return bool(getattr(settings, "osf_preprints_enabled", True))
    return True


def _source_enabled(settings: Any, source_key: str) -> bool:
    return _source_key_configured(settings, source_key)


def build_fulltext_source_diagnostics(
    settings: Any,
    source_metrics: dict[str, Any],
    repository_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build per-source Phase 7 diagnostics; never reports skipped/unconfigured as normal."""

    row_by_name = {str(r.get("name") or ""): r for r in (repository_rows or [])}
    registry_by_name = {r["name"]: r for r in build_repository_registry(settings)}
    diagnostics: list[dict[str, Any]] = []
    for source_key, label, registry_name, requires_key, manual_only in _FULLTEXT_DIAGNOSTIC_SPECS:
        metric = source_metrics.get(source_key) or {}
        attempts = int(metric.get("attempts") or 0)
        errors = int(metric.get("errors") or 0)
        skipped = int(metric.get("skipped") or 0)
        measured_attempts = max(0, attempts - skipped)
        verified_hits = int(metric.get("verified_hits") or 0) if measured_attempts else None
        avg_ms = metric.get("average_duration_ms") if measured_attempts else None
        repo_row = row_by_name.get(registry_name) or {}
        registry = registry_by_name.get(registry_name) or {}
        api_key_configured = (
            bool(getattr(settings, "semantic_scholar_api_key", None))
            if source_key == "semantic_scholar"
            else _source_key_configured(settings, source_key)
        )
        enabled = _source_enabled(settings, source_key) and not manual_only
        if manual_only:
            status = "manual_only"
            failure_reason = "该来源无开放公开检索 API 或限制自动访问，仅提供官方检索入口。"
        elif not enabled:
            status = "not_configured"
            if source_key == "core":
                failure_reason = "未配置 CORE_API_KEY，已跳过 CORE 来源，不计为零命中。"
            elif source_key == "unpaywall":
                failure_reason = "未配置 UNPAYWALL_EMAIL，已跳过 Unpaywall。"
            elif source_key == "openalex_content":
                failure_reason = "未配置 OPENALEX_API_KEY，已跳过 OpenAlex 全文存档。"
            else:
                failure_reason = "该来源已被配置禁用。"
        elif not api_key_configured and requires_key:
            status = "not_configured"
            failure_reason = "缺少必要 API Key。"
        elif measured_attempts == 0:
            status = "configured_untested"
            failure_reason = None
        elif errors >= measured_attempts:
            status = "request_failed"
            failure_reason = metric.get("last_error") or "最近历史请求均失败（可能受网络、限流或访问策略影响）。"
        elif errors > 0:
            status = "degraded"
            failure_reason = metric.get("last_error") or "部分历史请求失败。"
        else:
            status = "normal"
            failure_reason = None
        display_measured = measured_attempts if status not in ("not_configured", "manual_only") else 0
        if not display_measured:
            verified_hits = None
            avg_ms = None
        candidates_total = int(metric.get("candidates") or 0) if display_measured else None
        matched_value = metric.get("matched_total")
        if matched_value is None:
            matched_value = metric.get("candidate_searches") or 0
        matched_papers_total = int(matched_value) if display_measured else None
        last_skipped_at = metric.get("last_skipped_at")
        persistent_checked = metric.get("last_checked_at") or repo_row.get("last_checked_at")
        persistent_success = metric.get("last_success_at") or repo_row.get("last_success_at")
        persistent_failure = metric.get("last_failure_at") or repo_row.get("last_failure_at")
        # A configured source that has never been called stays "configured_untested" (not "normal").
        diagnostics.append(
            {
                "source_name": registry.get("name") or label,
                "source_key": source_key,
                "provider_label": label,
                "country": registry.get("country") or repo_row.get("country"),
                "institution_name": registry.get("institution_name") or repo_row.get("institution_name"),
                "enabled": enabled,
                "api_key_configured": api_key_configured,
                "requires_key": requires_key,
                "request_status": status,
                "status": status,
                "status_label": FULLTEXT_DIAGNOSTIC_STATUS_LABELS.get(status, status),
                "response_time_ms": round(float(avg_ms), 1) if isinstance(avg_ms, (int, float)) else None,
                "average_latency": round(float(avg_ms), 1) if isinstance(avg_ms, (int, float)) else None,
                "candidates": candidates_total,
                "matched_papers": matched_papers_total,
                "verified_pdf_count": verified_hits,
                "verified_pdfs": verified_hits,
                "attempts": display_measured if display_measured else None,
                "errors": errors if display_measured else None,
                "error_count": int(metric.get("error_count") or 0) if display_measured else 0,
                "timeout_count": int(metric.get("timeout_count") or metric.get("timeouts") or 0) if display_measured else 0,
                "rate_limit_count": int(metric.get("rate_limit_count") or 0) if display_measured else 0,
                "budget_limit_count": int(metric.get("budget_limit_count") or 0) if display_measured else 0,
                "forbidden_count": int(metric.get("forbidden_count") or 0) if display_measured else 0,
                "skipped_attempts": skipped if skipped else None,
                "failure_reason": failure_reason,
                "last_error": metric.get("last_error") or repo_row.get("error_reason"),
                "skip_reason": metric.get("skip_reason") or failure_reason,
                "last_success_at": persistent_success,
                "last_failure_at": persistent_failure,
                "last_checked_at": persistent_checked,
                "last_skipped_at": last_skipped_at,
                "matched_papers_semantics": "最近 30 天持久化命中请求/事件累计（非去重独立论文数）；单次检索请查看响应 source_diagnostics.matched/unique_papers。",
                "search_count": repo_row.get("search_count"),
                "valid_pdf_count": repo_row.get("valid_pdf_count"),
                "official_url": registry.get("official_url"),
                "coverage_note": registry.get("coverage_note"),
                "manual_only": manual_only,
            }
        )
    return diagnostics


def build_repository_records(pdf_sources: list[Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for candidate in pdf_sources:
        if getattr(candidate, "host_type", None) != "repository":
            continue
        source_url = getattr(candidate, "source_url", None) or getattr(candidate, "landing_page_url", None)
        repo_name = getattr(candidate, "host_name", None) or getattr(candidate, "source_name", None) or getattr(candidate, "provider_label", None) or "Repository"
        key = (source_url or candidate.pdf_url or "", str(getattr(candidate, "version_type", "")))
        if key in seen:
            continue
        seen.add(key)
        records.append(
            {
                "repository_name": str(repo_name),
                "institution_name": getattr(candidate, "repository_name", None) if getattr(candidate, "institution_name", None) else None,
                "source_url": source_url,
                "pdf_url": candidate.pdf_url,
                "version_type": candidate.version_type,
                "version_label": candidate.version_type_label,
                "license": candidate.license,
                "is_verified_pdf": bool(candidate.is_verified_pdf),
                "verification_status": candidate.verification_status,
                "verification_status_label": candidate.verification_status_label,
                "source_provider": candidate.provider,
                "source_name": candidate.source_name or candidate.provider_label,
            }
        )
    return records


def build_repository_logs(source_statuses: list[Any], pdf_sources: list[Any]) -> list[dict[str, Any]]:
    repo_providers = {
        "openaire",
        "openaire_graph",
        "core",
        "hal",
        "zenodo",
        "figshare",
        "osf_preprints",
        "semantic_scholar",
        "doaj",
        "europepmc",
        "pmc",
        "arxiv",
        "biorxiv",
        "medrxiv",
    }
    logs: list[dict[str, Any]] = []
    for status in source_statuses:
        if status.provider not in repo_providers:
            continue
        matched = sum(1 for c in pdf_sources if c.provider == status.provider or c.provider.startswith(status.provider + "_"))
        verified = sum(1 for c in pdf_sources if (c.provider == status.provider or c.provider.startswith(status.provider + "_")) and c.is_verified_pdf)
        logs.append(
            {
                "repository_name": status.provider_label,
                "query": status.provider,
                "candidates": status.candidates,
                "matched": matched,
                "verified": verified,
                "duration_ms": status.duration_ms,
                "status": status.status,
                "error": status.message if status.status in {"error", "timeout"} else None,
            }
        )
    return logs