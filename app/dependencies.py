from __future__ import annotations

import secrets
from dataclasses import dataclass

from app.config import Settings
from app.security import PdfTokenSigner
from app.services.arxiv import ArxivService
from app.services.advanced_search import AdvancedSearchService
from app.services.author_service import AuthorService
from app.services.citation_service import CitationService
from app.services.crossref import CrossrefService
from app.services.fulltext.aggregator import FullTextAggregator
from app.services.http_client import HttpClient
from app.services.multi_search import MultiSearchService
from app.services.openalex import OpenAlexService
from app.services.pdf_service import PdfService
from app.services.pubmed import PubMedService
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
    pubmed: PubMedService
    aggregator: FullTextAggregator
    stats: StatsStore
    search: SearchService
    multi_search: MultiSearchService
    advanced_search: AdvancedSearchService
    author_service: AuthorService
    citation_service: CitationService
    search_limiter: SlidingWindowRateLimiter
    pdf_limiter: SlidingWindowRateLimiter


def build_dependencies(settings: Settings, http: HttpClient) -> AppDependencies:
    secret = settings.app_secret_key or secrets.token_urlsafe(48)
    signer = PdfTokenSigner(secret, ttl_seconds=settings.pdf_token_ttl_seconds)

    pdf_service = PdfService(
        http,
        check_timeout=settings.pdf_check_timeout,
        resolve_dns=settings.enable_dns_guard,
        openalex_api_key=settings.openalex_api_key,
        check_cache_ttl_seconds=settings.pdf_check_cache_ttl_seconds,
    )
    crossref = CrossrefService(http, mailto=settings.crossref_mailto)
    openalex = OpenAlexService(http, mailto=settings.openalex_mailto)
    unpaywall = UnpaywallService(http, email=settings.unpaywall_email)
    pubmed = PubMedService(http, email=settings.contact_email)
    arxiv = ArxivService(http)
    stats = StatsStore(settings.stats_file)
    aggregator = FullTextAggregator(
        pdf_service,
        source_cache_ttl_seconds=settings.source_cache_ttl_seconds,
    )
    search = SearchService(
        crossref=crossref,
        openalex=openalex,
        unpaywall=unpaywall,
        aggregator=aggregator,
        stats=stats,
        signer=signer,
        http=http,
        openalex_api_key=settings.openalex_api_key,
        core_api_key=settings.core_api_key,
        contact_email=settings.contact_email,
        source_cache_ttl_seconds=settings.source_cache_ttl_seconds,
    )
    multi_search = MultiSearchService(
        crossref=crossref,
        openalex=openalex,
        pubmed=pubmed,
        unpaywall=unpaywall,
        arxiv=arxiv,
    )
    advanced_search = AdvancedSearchService(
        crossref=crossref,
        openalex=openalex,
        pubmed=pubmed,
        arxiv=arxiv,
        pdf_service=pdf_service,
        settings=settings,
        stats=stats,
    )
    author_service = AuthorService(http, settings)
    citation_service = CitationService(http, openalex, crossref, settings)

    return AppDependencies(
        settings=settings,
        http=http,
        pdf=pdf_service,
        signer=signer,
        crossref=crossref,
        openalex=openalex,
        unpaywall=unpaywall,
        pubmed=pubmed,
        aggregator=aggregator,
        stats=stats,
        search=search,
        multi_search=multi_search,
        advanced_search=advanced_search,
        author_service=author_service,
        citation_service=citation_service,
        search_limiter=SlidingWindowRateLimiter(settings.rate_limit_per_minute),
        pdf_limiter=SlidingWindowRateLimiter(settings.pdf_rate_limit_per_minute),
    )