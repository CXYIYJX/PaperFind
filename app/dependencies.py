from __future__ import annotations

import secrets
from dataclasses import dataclass

from app.config import Settings
from app.security import PdfTokenSigner
from app.services.crossref import CrossrefService
from app.services.fulltext.aggregator import FullTextAggregator
from app.services.http_client import HttpClient
from app.services.openalex import OpenAlexService
from app.services.pdf_service import PdfService
from app.services.rate_limit import SlidingWindowRateLimiter
from app.services.search_service import SearchService
from app.services.stats import StatsStore
from app.services.unpaywall import UnpaywallService


@dataclass(slots=True)
class AppDependencies:
    settings: Settings
    http: HttpClient
    pdf: PdfService
    signer: PdfTokenSigner
    crossref: CrossrefService
    openalex: OpenAlexService
    unpaywall: UnpaywallService
    aggregator: FullTextAggregator
    stats: StatsStore
    search: SearchService
    search_limiter: SlidingWindowRateLimiter
    pdf_limiter: SlidingWindowRateLimiter


def build_dependencies(settings: Settings, http: HttpClient) -> AppDependencies:
    secret = settings.app_secret_key or secrets.token_urlsafe(48)
    signer = PdfTokenSigner(secret, ttl_seconds=settings.pdf_token_ttl_seconds)

    pdf_service = PdfService(
        http,
        check_timeout=settings.pdf_check_timeout,
        resolve_dns=settings.enable_dns_guard,
    )
    crossref = CrossrefService(http, mailto=settings.crossref_mailto)
    openalex = OpenAlexService(http, mailto=settings.openalex_mailto)
    unpaywall = UnpaywallService(http, email=settings.unpaywall_email)
    stats = StatsStore(settings.stats_file)
    aggregator = FullTextAggregator(pdf_service)
    search = SearchService(
        crossref=crossref,
        openalex=openalex,
        unpaywall=unpaywall,
        aggregator=aggregator,
        stats=stats,
        signer=signer,
    )

    return AppDependencies(
        settings=settings,
        http=http,
        pdf=pdf_service,
        signer=signer,
        crossref=crossref,
        openalex=openalex,
        unpaywall=unpaywall,
        aggregator=aggregator,
        stats=stats,
        search=search,
        search_limiter=SlidingWindowRateLimiter(settings.rate_limit_per_minute),
        pdf_limiter=SlidingWindowRateLimiter(settings.pdf_rate_limit_per_minute),
    )