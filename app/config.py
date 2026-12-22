from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent


def _clean(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def _float_env(name: str, default: float) -> float:
    raw = _clean(os.getenv(name))
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _int_env(name: str, default: int) -> int:
    raw = _clean(os.getenv(name))
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _bool_env(name: str, default: bool) -> bool:
    raw = _clean(os.getenv(name))
    if raw is None:
        return default
    return raw.lower() not in {"0", "false", "no", "off"}


@dataclass(slots=True)
class Settings:
    app_name: str = "PaperFind"
    app_env: str = "development"
    base_dir: Path = BASE_DIR
    unpaywall_email: str | None = None
    crossref_mailto: str | None = None
    openalex_mailto: str | None = None
    openalex_api_key: str | None = None
    core_api_key: str | None = None
    app_secret_key: str | None = None
    http_timeout: float = 10.0
    pdf_check_timeout: float = 10.0
    upstream_max_retries: int = 1
    rate_limit_per_minute: int = 20
    pdf_rate_limit_per_minute: int = 30
    stats_file: Path = BASE_DIR / "data" / "stats.jsonl"
    pdf_token_ttl_seconds: int = 6 * 60 * 60
    enable_dns_guard: bool = True
    source_cache_ttl_seconds: int = 300
    pdf_check_cache_ttl_seconds: int = 300

    # ---- Phase 4: PostgreSQL / Redis / Auth / cache TTLs ----
    database_url: str | None = None
    redis_url: str | None = None
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_timeout_seconds: float = 10.0
    db_connect_timeout_seconds: int = 5
    cache_ttl_doi_seconds: int = 7 * 24 * 3600
    cache_ttl_title_search_seconds: int = 12 * 3600
    cache_ttl_author_search_seconds: int = 12 * 3600
    cache_ttl_author_detail_seconds: int = 24 * 3600
    cache_ttl_citation_seconds: int = 24 * 3600
    cache_ttl_pdf_result_seconds: int = 24 * 3600
    cache_ttl_pdf_invalid_seconds: int = 3600
    cache_ttl_source_status_seconds: int = 300
    auth_rate_limit_per_minute: int = 10
    library_rate_limit_per_minute: int = 120
    session_ttl_seconds: int = 7 * 24 * 3600
    session_cookie_secure: bool | None = None
    login_max_failed_attempts: int = 10

    # ---- Phase 5: PDF reader / fulltext extraction / AI research assistant ----
    fulltext_max_pdf_bytes: int = 30 * 1024 * 1024
    fulltext_max_pages: int = 300
    fulltext_job_max_attempts: int = 3
    fulltext_job_timeout_seconds: int = 120
    fulltext_worker_enabled: bool = True
    fulltext_worker_poll_seconds: float = 2.0
    fulltext_search_candidate_limit: int = 500
    ai_api_key: str | None = None
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"
    ai_timeout_seconds: float = 45.0
    ai_max_output_tokens: int = 1400
    ai_rate_limit_per_minute: int = 20
    ai_context_chars: int = 14000

    # ---- Phase 6: private invitations / RBAC / private and shared PDF library ----
    bootstrap_super_admin_email: str | None = None
    bootstrap_super_admin_password: str | None = None
    bootstrap_super_admin_username: str | None = None
    bootstrap_super_admin_name: str | None = None
    private_pdf_max_bytes: int = 20 * 1024 * 1024
    private_file_token_ttl_seconds: int = 900
    # ---- Phase 7: global fulltext discovery ----
    semantic_scholar_api_key: str | None = None
    semantic_scholar_enabled: bool = True
    hal_enabled: bool = True
    zenodo_enabled: bool = True
    figshare_enabled: bool = True
    osf_preprints_enabled: bool = True
    openaire_enabled: bool = True
    openaire_graph_enabled: bool = True
    repository_discovery_enabled: bool = True
    author_profile_discovery_enabled: bool = True
    # ---- Phase 8: global metadata search + deeper fulltext discovery ----
    fulltext_max_candidates: int = 28
    fulltext_sync_verify_limit: int = 20
    fulltext_candidate_timeout_seconds: float = 15.0
    openalex_cache_ttl_seconds: int = 12 * 3600
    metadata_search_candidate_cap: int = 100
    europepmc_search_enabled: bool = True
    doaj_enabled: bool = True
    openaire_search_enabled: bool = True
    semantic_scholar_min_interval_seconds: float = 0.0
    semantic_scholar_max_retries: int = 1
    semantic_scholar_backoff_seconds: float = 2.0
    semantic_scholar_timeout_seconds: float = 8.0
    semantic_scholar_cache_ttl_seconds: int = 6 * 3600

    @property
    def ai_configured(self) -> bool:
        return bool(self.ai_api_key and self.ai_base_url and self.ai_model)

    @property
    def normalized_database_url(self) -> str | None:
        raw = _clean(self.database_url)
        if not raw:
            return None
        if raw.startswith("postgres://"):
            return "postgresql+psycopg://" + raw[len("postgres://"):]
        if raw.startswith("postgresql://") and "+psycopg" not in raw:
            return "postgresql+psycopg://" + raw[len("postgresql://"):]
        return raw

    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.app_env.lower() in {"production", "prod"}

    @property
    def contact_email(self) -> str | None:
        return self.unpaywall_email or self.crossref_mailto or self.openalex_mailto

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "Settings":
        path = Path(env_file) if env_file is not None else BASE_DIR / ".env"
        load_dotenv(path, override=False)

        unpaywall = _clean(os.getenv("UNPAYWALL_EMAIL"))
        crossref = _clean(os.getenv("CROSSREF_MAILTO")) or unpaywall
        openalex = _clean(os.getenv("OPENALEX_MAILTO")) or unpaywall

        stats_raw = _clean(os.getenv("STATS_FILE"))
        stats_path = Path(stats_raw) if stats_raw else BASE_DIR / "data" / "stats.jsonl"
        if not stats_path.is_absolute():
            stats_path = (BASE_DIR / stats_path).resolve()

        return cls(
            app_env=_clean(os.getenv("APP_ENV")) or "development",
            unpaywall_email=unpaywall,
            crossref_mailto=crossref,
            openalex_mailto=openalex,
            openalex_api_key=_clean(os.getenv("OPENALEX_API_KEY")),
            core_api_key=_clean(os.getenv("CORE_API_KEY")),
            app_secret_key=_clean(os.getenv("APP_SECRET_KEY")),
            http_timeout=max(2.0, _float_env("REQUEST_TIMEOUT_SECONDS", 10.0)),
            pdf_check_timeout=max(2.0, _float_env("PDF_CHECK_TIMEOUT_SECONDS", 10.0)),
            upstream_max_retries=max(0, _int_env("UPSTREAM_MAX_RETRIES", 1)),
            rate_limit_per_minute=max(1, _int_env("RATE_LIMIT_PER_MINUTE", 20)),
            pdf_rate_limit_per_minute=max(1, _int_env("PDF_RATE_LIMIT_PER_MINUTE", 30)),
            stats_file=stats_path,
            pdf_token_ttl_seconds=max(300, _int_env("PDF_TOKEN_TTL_SECONDS", 6 * 60 * 60)),
            enable_dns_guard=_bool_env("ENABLE_DNS_GUARD", True),
            source_cache_ttl_seconds=max(0, _int_env("SOURCE_CACHE_TTL_SECONDS", 300)),
            pdf_check_cache_ttl_seconds=max(0, _int_env("PDF_CHECK_CACHE_TTL_SECONDS", 300)),
            database_url=_clean(os.getenv("DATABASE_URL")),
            redis_url=_clean(os.getenv("REDIS_URL")),
            db_pool_size=max(1, _int_env("DB_POOL_SIZE", 5)),
            db_max_overflow=max(0, _int_env("DB_MAX_OVERFLOW", 5)),
            db_pool_timeout_seconds=max(1.0, _float_env("DB_POOL_TIMEOUT_SECONDS", 10.0)),
            db_connect_timeout_seconds=max(1, _int_env("DB_CONNECT_TIMEOUT_SECONDS", 5)),
            cache_ttl_doi_seconds=max(60, _int_env("CACHE_TTL_DOI_SECONDS", 7 * 24 * 3600)),
            cache_ttl_title_search_seconds=max(60, _int_env("CACHE_TTL_TITLE_SEARCH_SECONDS", 12 * 3600)),
            cache_ttl_author_search_seconds=max(60, _int_env("CACHE_TTL_AUTHOR_SEARCH_SECONDS", 12 * 3600)),
            cache_ttl_author_detail_seconds=max(60, _int_env("CACHE_TTL_AUTHOR_DETAIL_SECONDS", 24 * 3600)),
            cache_ttl_citation_seconds=max(60, _int_env("CACHE_TTL_CITATION_SECONDS", 24 * 3600)),
            cache_ttl_pdf_result_seconds=max(60, _int_env("CACHE_TTL_PDF_RESULT_SECONDS", 24 * 3600)),
            cache_ttl_pdf_invalid_seconds=max(30, _int_env("CACHE_TTL_PDF_INVALID_SECONDS", 3600)),
            cache_ttl_source_status_seconds=max(30, _int_env("CACHE_TTL_SOURCE_STATUS_SECONDS", 300)),
            auth_rate_limit_per_minute=max(1, _int_env("AUTH_RATE_LIMIT_PER_MINUTE", 10)),
            library_rate_limit_per_minute=max(10, _int_env("LIBRARY_RATE_LIMIT_PER_MINUTE", 120)),
            session_ttl_seconds=max(300, _int_env("SESSION_TTL_SECONDS", 7 * 24 * 3600)),
            session_cookie_secure=(
                _bool_env("SESSION_COOKIE_SECURE", True)
                if _clean(os.getenv("SESSION_COOKIE_SECURE")) is not None
                else None
            ),
            login_max_failed_attempts=max(1, _int_env("LOGIN_MAX_FAILED_ATTEMPTS", 10)),
            fulltext_max_pdf_bytes=max(1024 * 1024, _int_env("FULLTEXT_MAX_PDF_BYTES", 30 * 1024 * 1024)),
            fulltext_max_pages=max(10, _int_env("FULLTEXT_MAX_PAGES", 300)),
            fulltext_job_max_attempts=max(1, _int_env("FULLTEXT_JOB_MAX_ATTEMPTS", 3)),
            fulltext_job_timeout_seconds=max(10, _int_env("FULLTEXT_JOB_TIMEOUT_SECONDS", 120)),
            fulltext_worker_enabled=_bool_env("FULLTEXT_WORKER_ENABLED", True),
            fulltext_worker_poll_seconds=max(0.2, _float_env("FULLTEXT_WORKER_POLL_SECONDS", 2.0)),
            fulltext_search_candidate_limit=max(50, _int_env("FULLTEXT_SEARCH_CANDIDATE_LIMIT", 500)),
            ai_api_key=_clean(os.getenv("AI_API_KEY")),
            ai_base_url=(_clean(os.getenv("AI_BASE_URL")) or "https://api.openai.com/v1").rstrip("/"),
            ai_model=_clean(os.getenv("AI_MODEL")) or "gpt-4o-mini",
            ai_timeout_seconds=max(5.0, _float_env("AI_TIMEOUT_SECONDS", 45.0)),
            ai_max_output_tokens=max(200, _int_env("AI_MAX_OUTPUT_TOKENS", 1400)),
            ai_rate_limit_per_minute=max(1, _int_env("AI_RATE_LIMIT_PER_MINUTE", 20)),
            ai_context_chars=max(2000, _int_env("AI_CONTEXT_CHARS", 14000)),
            bootstrap_super_admin_email=_clean(os.getenv("BOOTSTRAP_SUPER_ADMIN_EMAIL")),
            bootstrap_super_admin_password=_clean(os.getenv("BOOTSTRAP_SUPER_ADMIN_PASSWORD")),
            bootstrap_super_admin_username=_clean(os.getenv("BOOTSTRAP_SUPER_ADMIN_USERNAME")),
            bootstrap_super_admin_name=_clean(os.getenv("BOOTSTRAP_SUPER_ADMIN_NAME")),
            private_pdf_max_bytes=max(1024 * 1024, _int_env("PRIVATE_PDF_MAX_BYTES", 20 * 1024 * 1024)),
            private_file_token_ttl_seconds=max(60, _int_env("PRIVATE_FILE_TOKEN_TTL_SECONDS", 900)),
            semantic_scholar_api_key=_clean(os.getenv("SEMANTIC_SCHOLAR_API_KEY")),
            semantic_scholar_enabled=_bool_env("SEMANTIC_SCHOLAR_ENABLED", True),
            hal_enabled=_bool_env("HAL_ENABLED", True),
            zenodo_enabled=_bool_env("ZENODO_ENABLED", True),
            figshare_enabled=_bool_env("FIGSHARE_ENABLED", True),
            osf_preprints_enabled=_bool_env("OSF_PREPRINTS_ENABLED", True),
            openaire_enabled=_bool_env("OPENAIRE_ENABLED", True),
            openaire_graph_enabled=_bool_env("OPENAIRE_GRAPH_ENABLED", True),
            repository_discovery_enabled=_bool_env("REPOSITORY_DISCOVERY_ENABLED", True),
            author_profile_discovery_enabled=_bool_env("AUTHOR_PROFILE_DISCOVERY_ENABLED", True),
            fulltext_max_candidates=max(6, _int_env("FULLTEXT_MAX_CANDIDATES", 28)),
            fulltext_sync_verify_limit=max(4, _int_env("FULLTEXT_SYNC_VERIFY_LIMIT", 20)),
            fulltext_candidate_timeout_seconds=max(
                4.0, _float_env("FULLTEXT_CANDIDATE_TIMEOUT_SECONDS", 35.0)
            ),
            openalex_cache_ttl_seconds=max(
                60, _int_env("OPENALEX_CACHE_TTL_SECONDS", 12 * 3600)
            ),
            metadata_search_candidate_cap=max(40, _int_env("METADATA_SEARCH_CANDIDATE_CAP", 100)),
            europepmc_search_enabled=_bool_env("EUROPEPMC_SEARCH_ENABLED", True),
            doaj_enabled=_bool_env("DOAJ_ENABLED", True),
            openaire_search_enabled=_bool_env("OPENAIRE_SEARCH_ENABLED", True),
            semantic_scholar_min_interval_seconds=max(
                0.0, _float_env("SEMANTIC_SCHOLAR_MIN_INTERVAL_SECONDS", 0.0)
            ),
            semantic_scholar_max_retries=max(0, _int_env("SEMANTIC_SCHOLAR_MAX_RETRIES", 1)),
            semantic_scholar_backoff_seconds=max(
                0.0, _float_env("SEMANTIC_SCHOLAR_BACKOFF_SECONDS", 2.0)
            ),
            semantic_scholar_timeout_seconds=max(
                2.0, _float_env("SEMANTIC_SCHOLAR_TIMEOUT_SECONDS", 8.0)
            ),
            semantic_scholar_cache_ttl_seconds=max(
                60, _int_env("SEMANTIC_SCHOLAR_CACHE_TTL_SECONDS", 6 * 3600)
            ),
        )