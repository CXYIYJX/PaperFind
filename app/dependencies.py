from __future__ import annotations

import secrets
from dataclasses import dataclass

from app.config import Settings
from app.database import Database
from app.security import FileAccessSigner, PdfTokenSigner
from app.services.ai_service import AIService
from app.services.arxiv import ArxivService
from app.services.advanced_search import AdvancedSearchService
from app.services.auth_service import AuthService
from app.services.author_profile import AuthorProfileDiscovery
from app.services.author_service import AuthorService
from app.services.citation_service import CitationService
from app.services.collaboration_store import CollaborationStore
from app.services.discovery_store import DiscoveryStore
from app.services.crossref import CrossrefService
from app.services.fulltext.aggregator import FullTextAggregator
from app.services.fulltext.identity_discovery import IdentityFulltextService
from app.services.fulltext_check import FulltextCheckService
from app.services.fulltext_queue import FulltextQueue
from app.services.fulltext_search import FulltextSearchService
from app.services.http_client import HttpClient
from app.services.library_service import LibraryService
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
from app.services.persistence import PersistenceService
from app.services.phase5_store import Phase5Store
from app.services.private_files import PrivateFileService
from app.services.reader_service import ReaderService
from app.services.shared_library import SharedLibraryService
from app.services.pubmed import PubMedService
from app.services.rate_limit import SlidingWindowRateLimiter
from app.services.redis_cache import RedisCache
from app.services.search_service import SearchService
from app.services.stats import StatsStore
from app.services.unpaywall import UnpaywallService


@dataclass(slots=True)
class AppDependencies:
    settings: Settings
    http: HttpClient
    database: Database
    cache: RedisCache
    persistence: PersistenceService
    auth: AuthService
    library: LibraryService
    fulltext_check: FulltextCheckService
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
    auth_limiter: SlidingWindowRateLimiter
    library_limiter: SlidingWindowRateLimiter
    # Phase 5
    phase5_store: Phase5Store
    fulltext_queue: FulltextQueue
    fulltext_search: FulltextSearchService
    ai_service: AIService
    reader_service: ReaderService
    ai_limiter: SlidingWindowRateLimiter
    # Phase 6
    collaboration: CollaborationStore
    file_signer: FileAccessSigner
    private_files: PrivateFileService
    shared_library: SharedLibraryService
    # Phase 7
    discovery_store: DiscoveryStore
    author_profile_discovery: AuthorProfileDiscovery
    # Phase 8
    identity_discovery: IdentityFulltextService


def build_dependencies(settings: Settings, http: HttpClient, *, redis_client: object | None = None) -> AppDependencies:
    secret = settings.app_secret_key or secrets.token_urlsafe(48)
    signer = PdfTokenSigner(secret, ttl_seconds=settings.pdf_token_ttl_seconds)
    file_signer = FileAccessSigner(secret, ttl_seconds=settings.private_file_token_ttl_seconds)
    database = Database(settings)
    cache = RedisCache(settings.redis_url, client=redis_client)

    pdf_service = PdfService(
        http,
        check_timeout=settings.pdf_check_timeout,
        resolve_dns=settings.enable_dns_guard,
        openalex_api_key=settings.openalex_api_key,
        check_cache_ttl_seconds=settings.pdf_check_cache_ttl_seconds,
        cache=cache,
        redis_cache_ttl_seconds=settings.cache_ttl_pdf_result_seconds,
        redis_invalid_cache_ttl_seconds=settings.cache_ttl_pdf_invalid_seconds,
    )
    crossref = CrossrefService(http, mailto=settings.crossref_mailto)
    openalex = OpenAlexService(
        http,
        mailto=settings.openalex_mailto,
        api_key=settings.openalex_api_key,
        cache=cache,
        cache_ttl_seconds=settings.openalex_cache_ttl_seconds,
    )
    unpaywall = UnpaywallService(http, email=settings.unpaywall_email)
    pubmed = PubMedService(http, email=settings.contact_email)
    arxiv = ArxivService(http)
    stats = StatsStore(settings.stats_file)
    aggregator = FullTextAggregator(
        pdf_service,
        source_cache_ttl_seconds=settings.source_cache_ttl_seconds,
        max_candidates=settings.fulltext_max_candidates,
        sync_verify_limit=settings.fulltext_sync_verify_limit,
        candidate_timeout_seconds=settings.fulltext_candidate_timeout_seconds,
    )
    semantic_scholar_search = (
        SemanticScholarSearchService(
            http,
            api_key=settings.semantic_scholar_api_key,
            cache=cache,
            min_interval_seconds=settings.semantic_scholar_min_interval_seconds,
            max_retries=settings.semantic_scholar_max_retries,
            backoff_seconds=settings.semantic_scholar_backoff_seconds,
            timeout_seconds=settings.semantic_scholar_timeout_seconds,
            cache_ttl_seconds=settings.semantic_scholar_cache_ttl_seconds,
        )
        if settings.semantic_scholar_enabled
        else None
    )
    openaire_search = (
        OpenAireSearchService(http, mailto=settings.contact_email)
        if settings.openaire_search_enabled
        else None
    )
    europepmc_search = (
        EuropePmcSearchService(http, email=settings.contact_email)
        if settings.europepmc_search_enabled
        else None
    )
    doaj_search = DoajSearchService(http) if settings.doaj_enabled else None
    core_search = CoreSearchService(http, api_key=settings.core_api_key)
    discovery_store = DiscoveryStore(database, settings)
    author_profile_discovery = AuthorProfileDiscovery(http, mailto=settings.contact_email) if settings.author_profile_discovery_enabled else None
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
        cache=cache,
        doi_cache_ttl_seconds=settings.cache_ttl_doi_seconds,
        semantic_scholar_api_key=settings.semantic_scholar_api_key,
        source_overrides={
            "openaire": settings.openaire_enabled,
            "openaire_graph": settings.openaire_graph_enabled,
            "semantic_scholar": settings.semantic_scholar_enabled,
            "hal": settings.hal_enabled,
            "zenodo": settings.zenodo_enabled,
            "figshare": settings.figshare_enabled,
            "osf_preprints": settings.osf_preprints_enabled,
        },
        author_profile_discovery=author_profile_discovery,
        discovery_store=discovery_store,
    )
    multi_search = MultiSearchService(
        crossref=crossref,
        openalex=openalex,
        pubmed=pubmed,
        unpaywall=unpaywall,
        arxiv=arxiv,
        semantic_scholar=semantic_scholar_search,
        openaire_search=openaire_search,
        europepmc=europepmc_search,
        doaj=doaj_search,
        core=core_search,
        pdf_service=pdf_service,
        candidate_cap=settings.metadata_search_candidate_cap,
    )
    identity_discovery = IdentityFulltextService(
        crossref=crossref,
        openalex=openalex,
        semantic_scholar=semantic_scholar_search,
        openaire_search=openaire_search,
        europepmc=europepmc_search,
        doaj=doaj_search,
        arxiv=arxiv,
        core=core_search,
        search_service=search,
        pdf_service=pdf_service,
        aggregator=aggregator,
    )
    advanced_search = AdvancedSearchService(
        crossref=crossref,
        openalex=openalex,
        pubmed=pubmed,
        arxiv=arxiv,
        semantic_scholar=semantic_scholar_search,
        openaire_search=openaire_search,
        europepmc=europepmc_search,
        doaj=doaj_search,
        core=core_search,
        pdf_service=pdf_service,
        settings=settings,
        stats=stats,
    )
    author_service = AuthorService(http, settings, cache=cache)
    citation_service = CitationService(http, openalex, crossref, settings, cache=cache)
    persistence = PersistenceService(database, settings)
    collaboration = CollaborationStore(database, settings)
    private_files = PrivateFileService(database, settings, file_signer)
    shared_library = SharedLibraryService(database, settings, file_signer, private_files)
    auth = AuthService(persistence, settings, secret, collaboration=collaboration)
    library = LibraryService(persistence, search)
    fulltext_check = FulltextCheckService(search, cache)
    phase5_store = Phase5Store(database, settings)
    fulltext_queue = FulltextQueue(phase5_store, pdf_service, search, settings)
    fulltext_search = FulltextSearchService(phase5_store)
    ai_service = AIService(settings, phase5_store)
    reader_service = ReaderService(phase5_store, search, persistence, signer, settings)

    return AppDependencies(
        settings=settings,
        http=http,
        database=database,
        cache=cache,
        persistence=persistence,
        auth=auth,
        library=library,
        fulltext_check=fulltext_check,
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
        auth_limiter=SlidingWindowRateLimiter(settings.auth_rate_limit_per_minute),
        library_limiter=SlidingWindowRateLimiter(settings.library_rate_limit_per_minute),
        phase5_store=phase5_store,
        fulltext_queue=fulltext_queue,
        fulltext_search=fulltext_search,
        ai_service=ai_service,
        reader_service=reader_service,
        ai_limiter=SlidingWindowRateLimiter(settings.ai_rate_limit_per_minute),
        collaboration=collaboration,
        file_signer=file_signer,
        private_files=private_files,
        shared_library=shared_library,
        discovery_store=discovery_store,
        author_profile_discovery=author_profile_discovery,
        identity_discovery=identity_discovery,
    )