from __future__ import annotations

from typing import Any

METADATA_STATUS_LABELS = {
    "normal": "正常",
    "degraded": "部分失败（30 天窗口内出现过限流/超时/错误）",
    "request_failed": "请求失败",
    "configured_untested": "已配置未测试",
    "not_configured": "未配置",
    "disabled": "已禁用",
}

# Explicit inventory of sources that can return paper metadata records.  A source
# is only listed here if there is a real adapter that fetches/returns metadata;
# full-text-only sources belong to build_fulltext_source_diagnostics instead.
METADATA_SOURCE_SPECS: list[dict[str, Any]] = [
    {
        "source_key": "crossref",
        "provider_label": "Crossref",
        "requires_key": False,
        "api_key_env": None,
        "query_modes": ["title", "keywords", "author", "pmid_enrichment", "arxiv_enrichment", "issn", "doi_metadata"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": True,
            "doi_fulltext": False,
        },
        "note": "元数据主力来源：标题/关键词/作者/ISSN 与 DOI 元数据；PMID/arXiv 模式用于 DOI 补全。",
    },
    {
        "source_key": "openalex",
        "provider_label": "OpenAlex",
        "requires_key": False,
        "api_key_env": "OPENALEX_API_KEY",
        "api_key_optional_for_metadata": True,
        "query_modes": ["title", "keywords", "author", "orcid", "issn", "pmid_enrichment", "arxiv_enrichment", "doi_metadata"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": True,
            "doi_fulltext": True,
        },
        "note": "元数据检索无需 Key；OPENALEX_API_KEY 仅用于可选全文存档下载，不参与元数据检索判定。",
    },
    {
        "source_key": "pubmed",
        "provider_label": "NCBI PubMed",
        "requires_key": False,
        "api_key_env": None,
        "query_modes": ["title", "keywords", "author", "orcid", "issn", "pmid"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": False,
            "doi_metadata": False,
            "doi_fulltext": False,
        },
        "note": "医学/生命科学元数据检索；支持 PMID、ORCID、ISSN 与标题/作者/关键词。ORCID 模式只查询 OpenAlex 与 PubMed。",
    },
    {
        "source_key": "arxiv",
        "provider_label": "arXiv",
        "requires_key": False,
        "api_key_env": None,
        "query_modes": ["title", "keywords", "author", "arxiv_id"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": False,
            "doi_fulltext": True,
        },
        "note": "预印本元数据；arXiv ID 模式会按 DOI 补充 Crossref/OpenAlex。",
    },
    {
        "source_key": "semantic_scholar",
        "provider_label": "Semantic Scholar",
        "requires_key": False,
        "api_key_env": "SEMANTIC_SCHOLAR_API_KEY",
        "query_modes": ["title", "keywords", "author"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": False,
            "doi_fulltext": True,
        },
        "note": "无需 Key 可匿名访问，但匿名共享池经常 HTTP 429；配置 Key 可提高配额。",
    },
    {
        "source_key": "openaire",
        "provider_label": "OpenAIRE",
        "requires_key": False,
        "api_key_env": None,
        "query_modes": ["title", "keywords", "author"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": False,
            "doi_fulltext": True,
        },
        "note": "欧洲/机构知识库聚合元数据与公开版本；不直接支持 ISSN 或 ORCID 过滤。",
    },
    {
        "source_key": "europepmc",
        "provider_label": "Europe PMC",
        "requires_key": False,
        "api_key_env": None,
        "query_modes": ["title", "keywords", "author", "pmid"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": False,
            "doi_fulltext": True,
        },
        "note": "医学/生命科学元数据及开放全文来源；支持标题/作者/关键词/PMID。",
    },
    {
        "source_key": "doaj",
        "provider_label": "DOAJ",
        "requires_key": False,
        "api_key_env": None,
        "query_modes": ["title", "keywords", "author"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": False,
            "doi_fulltext": True,
        },
        "note": "开放获取期刊元数据；覆盖 OA 期刊文章，不等于覆盖所有收费期刊。",
    },
    {
        "source_key": "core",
        "provider_label": "CORE",
        "requires_key": True,
        "api_key_env": "CORE_API_KEY",
        "query_modes": ["title", "keywords", "author"],
        "participates_in": {
            "multi_search": True,
            "advanced_search": True,
            "identity_discovery": True,
            "doi_metadata": False,
            "doi_fulltext": True,
        },
        "note": "机构知识库聚合；需要 CORE_API_KEY。未配置时明确跳过，不计为零命中。",
    },
]

METADATA_SOURCE_KEYS = {spec["source_key"] for spec in METADATA_SOURCE_SPECS}


def _bool_attr(settings: Any, name: str, default: bool = True) -> bool:
    value = getattr(settings, name, default)
    return bool(value)


def build_metadata_source_catalog(settings: Any) -> list[dict[str, Any]]:
    """Return configured/enabled state and participation for every metadata adapter."""

    catalog: list[dict[str, Any]] = []
    for spec in METADATA_SOURCE_SPECS:
        key = spec["source_key"]
        env_name = spec.get("api_key_env")
        if key == "semantic_scholar":
            api_key_configured = bool(getattr(settings, "semantic_scholar_api_key", None))
            enabled = _bool_attr(settings, "semantic_scholar_enabled", True)
            configured = enabled
        elif key == "openaire":
            api_key_configured = None
            enabled = _bool_attr(settings, "openaire_search_enabled", True)
            configured = enabled
        elif key == "europepmc":
            api_key_configured = None
            enabled = _bool_attr(settings, "europepmc_search_enabled", True)
            configured = enabled
        elif key == "doaj":
            api_key_configured = None
            enabled = _bool_attr(settings, "doaj_enabled", True)
            configured = enabled
        elif key == "core":
            api_key_configured = bool(getattr(settings, "core_api_key", None))
            enabled = api_key_configured
            configured = api_key_configured
        elif key == "openalex":
            api_key_configured = bool(getattr(settings, "openalex_api_key", None))
            enabled = True
            configured = True
        else:
            api_key_configured = None
            enabled = True
            configured = True
        configured = bool(configured and enabled) if spec.get("requires_key") else bool(enabled)
        entry = {
            "source_key": key,
            "provider_label": spec["provider_label"],
            "role": "metadata_search",
            "requires_key": bool(spec.get("requires_key")),
            "api_key_env": env_name,
            "api_key_configured": api_key_configured,
            "enabled": bool(enabled),
            "configured": configured,
            "query_modes": list(spec.get("query_modes") or []),
            "participates_in": dict(spec.get("participates_in") or {}),
            "note": spec.get("note"),
        }
        catalog.append(entry)
    return catalog


def build_metadata_source_diagnostics(
    settings: Any,
    persistent_metrics: dict[str, dict[str, Any]] | None = None,
    *,
    window_days: int = 30,
) -> list[dict[str, Any]]:
    """Map persisted 30-day metadata events onto the explicit metadata source inventory.

    - A source is only ``normal`` when there is at least one real (non-skipped) attempt
      and fewer errors than attempts in the window.
    - Skipped/unconfigured sources never report zero candidates/hits as if tested.
    - ``candidates`` is the sum of raw fetched records across actual attempts.
    - ``matched_papers`` is the sum of per-request deduplicated matched papers across
      attempts (historical event total; same paper can be counted in different queries).
      Single-request accurate values are in the search response source_diagnostics.
    """

    metrics = persistent_metrics or {}
    diagnostics: list[dict[str, Any]] = []
    for entry in build_metadata_source_catalog(settings):
        key = entry["source_key"]
        metric = metrics.get(key) or {}
        attempts = int(metric.get("attempts") or 0)
        errors = int(metric.get("errors") or 0)
        skipped = int(metric.get("skipped") or 0)
        configured = bool(entry["configured"])
        enabled = bool(entry["enabled"])
        if entry["requires_key"] and not configured:
            status = "not_configured"
            skip_reason = f"{entry.get('api_key_env') or 'API Key'} 未配置，{entry['provider_label']} 检索已跳过。"
        elif not enabled:
            status = "disabled"
            skip_reason = f"{entry['provider_label']} 已通过环境变量禁用。"
        elif attempts == 0:
            status = "configured_untested"
            skip_reason = None
        elif errors >= attempts:
            status = "request_failed"
            skip_reason = None
        elif errors > 0:
            status = "degraded"
            skip_reason = None
        else:
            status = "normal"
            skip_reason = None
        tested = attempts > 0
        last_skipped_at = metric.get("last_skipped_at")
        matched_total = metric.get("matched_total")
        if matched_total is None:
            matched_total = metric.get("candidate_searches") or 0
        diagnostics.append(
            {
                **entry,
                "status": status,
                "status_label": METADATA_STATUS_LABELS.get(status, status),
                "tested": tested,
                "attempts": attempts if tested else None,
                "errors": errors if tested else None,
                "error_count": int(metric.get("error_count") or 0) if tested else 0,
                "timeout_count": int(metric.get("timeout_count") or metric.get("timeouts") or 0) if tested else 0,
                "rate_limit_count": int(metric.get("rate_limit_count") or 0) if tested else 0,
                "budget_limit_count": int(metric.get("budget_limit_count") or 0) if tested else 0,
                "forbidden_count": int(metric.get("forbidden_count") or 0) if tested else 0,
                "skipped_attempts": skipped if skipped else None,
                "candidates": int(metric.get("candidates") or 0) if tested else None,
                "matched_papers": int(matched_total) if tested else None,
                "unique_papers": None,
                "average_latency": metric.get("average_duration_ms") if tested else None,
                "last_checked_at": metric.get("last_checked_at") if tested else None,
                "last_success_at": metric.get("last_success_at") if tested else None,
                "last_failure_at": metric.get("last_failure_at") if tested else None,
                "last_skipped_at": last_skipped_at,
                "last_error": metric.get("last_error") or None,
                "skip_reason": skip_reason or metric.get("skip_reason"),
                "stats_window_days": window_days,
                "stats_source": "postgresql:source_metric_events",
                "matched_papers_semantics": (
                    "最近 30 天持久化命中累计（每次请求命中该来源的去重论文数之和，跨查询可能重复计数）；"
                    "单次请求的准确去重结果见检索响应 source_diagnostics.matched/unique_papers。"
                ),
            }
        )
    return diagnostics