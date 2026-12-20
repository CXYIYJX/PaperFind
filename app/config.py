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
    pdf_check_timeout: float = 8.0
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
            pdf_check_timeout=max(2.0, _float_env("PDF_CHECK_TIMEOUT_SECONDS", 8.0)),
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
        )