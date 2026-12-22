from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Author(BaseModel):
    name: str
    affiliation: str | None = None
    openalex_id: str | None = None
    orcid: str | None = None


class PaperMetadata(BaseModel):
    doi: str
    title: str
    authors: list[Author] = Field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    publisher: str | None = None
    abstract: str | None = None
    landing_page_url: str | None = None
    publisher_url: str
    metadata_sources: list[str] = Field(default_factory=list)


class OpenAccessInfo(BaseModel):
    is_oa: bool | None = None
    status: str | None = None
    status_label: str = "开放获取状态未知"
    source: str | None = None


class PdfSource(BaseModel):
    provider: str
    provider_label: str
    host_name: str | None = None
    host_type: str = "unknown"
    host_type_label: str = "其他来源"
    version: str | None = None
    version_label: str = "其他公开版本"
    oa_status: str | None = None
    oa_status_label: str = "开放获取状态未知"
    license: str | None = None
    published_date: str | None = None
    is_cached: bool = False
    has_tei: bool = False
    pdf_url: str | None = None
    landing_page_url: str | None = None
    final_url: str | None = None
    direct_access: bool = False
    check_status: str = "unchecked"
    check_message: str = "尚未检查"
    last_checked_at: str
    http_status: int | None = None
    content_type: str | None = None
    is_recommended: bool = False
    preview_path: str | None = None
    download_path: str | None = None
    # Phase 7 unified discovery fields
    paper_id: str | None = None
    source_name: str | None = None
    source_url: str | None = None
    version_type: str = "unknown"
    version_type_label: str = "未知版本（Unknown Version）"
    is_open_access: bool | None = True
    is_downloadable: bool = False
    is_verified_pdf: bool = False
    verification_status: str = "unverified"
    verification_status_label: str = "尚未完成验证"
    identity_status: str = "source_unverified"
    identity_match_basis: str | None = None
    identity_confidence: str = "none"
    identity_score: float = 0.0
    identity_evidence: list[str] = Field(default_factory=list)
    extracted_doi: str | None = None
    extracted_title: str | None = None
    extracted_authors: list[str] = Field(default_factory=list)
    extracted_year: int | None = None
    extracted_journal: str | None = None
    pdf_text_extracted: bool = False
    text_extraction_status: str | None = None
    doi_match: bool = False
    title_match: bool = False
    author_match: bool = False
    year_match: bool = False
    source_metadata_match: bool = False
    verification_evidence: list[str] = Field(default_factory=list)
    version_evidence: str | None = None
    embargo: str | None = None
    access_restriction: str | None = None
    license_category: str | None = None
    license_category_label: str | None = None
    license_status: str = "unknown"
    license_status_label: str = "其他情况无法判断"
    license_evidence: str | None = None
    is_redistributable: bool = False
    page_count: int | None = None
    document_type: str = "unknown"
    document_type_label: str = "无法确定内容类型"
    is_full_paper: bool = False
    is_conference_abstract: bool = False
    doi_relation: str | None = None
    version_relation: str | None = None
    file_size: int | None = None
    repository_name: str | None = None
    institution_name: str | None = None


class SourceStatus(BaseModel):
    provider: str
    provider_label: str
    status: str = "empty"  # ok | empty | skipped | error | timeout
    message: str | None = None
    candidates: int = 0
    verified: int = 0
    duration_ms: int = 0
    cached: bool = False


class VersionGroup(BaseModel):
    version: str
    label: str
    count: int = 0
    verified_count: int = 0
    sources: list[str] = Field(default_factory=list)
    version_type: str | None = None
    version_type_label: str | None = None
    licenses: list[str] = Field(default_factory=list)


class FulltextVersionFile(BaseModel):
    source_name: str
    provider: str | None = None
    source_url: str | None = None
    pdf_url: str | None = None
    license: str | None = None
    version: str = "unknown"
    version_label: str = "其他公开版本"
    version_type: str = "unknown"
    version_type_label: str = "未知版本（Unknown Version）"
    version_evidence: str | None = None
    verification_status: str = "unverified"
    verification_status_label: str = "尚未完成验证"
    check_status: str = "unchecked"
    check_message: str | None = None
    is_verified_pdf: bool = False
    is_downloadable: bool = False
    direct_access: bool = False
    identity_status: str = "source_unverified"
    identity_match_basis: str | None = None
    identity_confidence: str = "none"
    identity_score: float = 0.0
    identity_evidence: list[str] = Field(default_factory=list)
    extracted_doi: str | None = None
    extracted_title: str | None = None
    extracted_authors: list[str] = Field(default_factory=list)
    extracted_year: int | None = None
    extracted_journal: str | None = None
    pdf_text_extracted: bool = False
    text_extraction_status: str | None = None
    doi_match: bool = False
    title_match: bool = False
    author_match: bool = False
    year_match: bool = False
    source_metadata_match: bool = False
    verification_evidence: list[str] = Field(default_factory=list)
    published_date: str | None = None
    embargo: str | None = None
    license_note: str | None = None
    access_restriction: str | None = None
    license_category: str | None = None
    license_category_label: str | None = None
    license_status: str = "unknown"
    license_status_label: str = "其他情况无法判断"
    license_evidence: str | None = None
    is_redistributable: bool = False
    page_count: int | None = None
    document_type: str = "unknown"
    document_type_label: str = "无法确定内容类型"
    is_full_paper: bool = False
    is_conference_abstract: bool = False
    doi_relation: str | None = None
    version_relation: str | None = None
    preview_path: str | None = None
    download_path: str | None = None
    last_checked_at: str | None = None


class FulltextVersion(BaseModel):
    version: str
    version_label: str
    version_type: str
    version_type_label: str
    files: list[FulltextVersionFile] = Field(default_factory=list)
    verified_pdf_count: int = 0
    sources: list[str] = Field(default_factory=list)


class FulltextDiscoverySummary(BaseModel):
    paper_id: str | None = None
    total_versions: int = 0
    verified_pdf_count: int = 0
    accessible_source_count: int = 0
    restricted_source_count: int = 0
    unverified_count: int = 0
    failed_count: int = 0
    candidate_count: int = 0
    last_updated_at: str
    match_basis: str | None = None
    note: str = "候选结果来自当前已启用来源，不代表全球全部学术资源总量。"


class RepositoryRecord(BaseModel):
    repository_name: str
    institution_name: str | None = None
    source_url: str | None = None
    pdf_url: str | None = None
    version_type: str = "unknown"
    version_label: str = "未知版本（Unknown Version）"
    license: str | None = None
    is_verified_pdf: bool = False
    verification_status: str = "unverified"
    verification_status_label: str = "尚未完成验证"
    source_provider: str | None = None
    source_name: str | None = None


class AuthorPublicProfile(BaseModel):
    author_name: str
    openalex_id: str | None = None
    orcid: str | None = None
    institution: str | None = None
    profile_url: str | None = None
    homepage_url: str | None = None
    source_name: str
    verified: bool = False
    contact_note: str | None = None
    last_checked_at: str | None = None


class AccessField(BaseModel):
    label: str
    value: str


class AccessChannel(BaseModel):
    name: str
    url: str
    description: str
    note: str | None = None
    official: bool = True


class AccessOptions(BaseModel):
    provider: str = "科研通"
    entry_url: str
    entry_label: str = "前往科研通发布求助"
    help_text: str
    fields: list[AccessField] = Field(default_factory=list)
    # Phase 7 acquisition assistant
    author_email_subject: str | None = None
    author_email_body: str | None = None
    library_request_text: str | None = None
    channels: list[AccessChannel] = Field(default_factory=list)
    publisher_note: str | None = None


class SearchResponse(BaseModel):
    query_doi: str
    metadata: PaperMetadata
    open_access: OpenAccessInfo
    pdf_sources: list[PdfSource] = Field(default_factory=list)
    verified_pdf_count: int = 0
    publisher_url: str
    fallback_message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    scanned_at: str
    source_statuses: list[SourceStatus] = Field(default_factory=list)
    version_groups: list[VersionGroup] = Field(default_factory=list)
    access_options: AccessOptions | None = None
    result_state: str = "no_free_fulltext"
    result_state_label: str = "C · 有论文信息，暂未找到免费全文"
    # Phase 7 fulltext discovery (optional for backward compatibility with cached responses)
    fulltext_discovery: FulltextDiscoverySummary | None = None
    versions: list[FulltextVersion] = Field(default_factory=list)
    author_profiles: list[AuthorPublicProfile] = Field(default_factory=list)
    repository_records: list[RepositoryRecord] = Field(default_factory=list)


class PaperSearchItem(BaseModel):
    key: str
    title: str
    authors: list[Author] = Field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    doi: str | None = None
    pmid: str | None = None
    arxiv_id: str | None = None
    arxiv_url: str | None = None
    abstract: str | None = None
    first_author: str | None = None
    corresponding_authors: list[str] = Field(default_factory=list)
    affiliations: list[str] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list)
    document_type: str | None = None
    document_type_label: str | None = None
    language: str | None = None
    cited_by_count: int | None = None
    cited_by_source: str | None = None
    match_type: str = "keyword"
    match_label: str = "关键词相关匹配"
    relevance_score: float | None = None
    pdf_verified: bool | None = None
    pdf_check_status: str | None = None
    open_access: OpenAccessInfo
    free_pdf_status: str = "unknown"
    free_pdf_label: str = "开放获取状态未知"
    pdf_url: str | None = None
    pdf_source: str | None = None
    pdf_version: str | None = None
    pdf_version_label: str | None = None
    license: str | None = None
    license_category: str | None = None
    license_category_label: str | None = None
    license_status: str | None = None
    license_status_label: str | None = None
    pdf_version_type: str | None = None
    is_public_fulltext: bool = False
    sources: list[str] = Field(default_factory=list)
    landing_page_url: str | None = None
    pubmed_url: str | None = None
    result_state: str = "no_free_fulltext"
    result_state_label: str = "C · 有论文信息，暂未找到免费全文"


class MultiSearchResponse(BaseModel):
    mode: str
    query: str
    page: int
    page_size: int
    total: int
    total_pages: int
    results: list[PaperSearchItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    result_state: str | None = None
    result_state_label: str | None = None
    candidate_limit_per_source: int | None = None
    coverage_note: str | None = None
    sources_queried: list[str] = Field(default_factory=list)
    sort: str = "relevance"
    filters: dict[str, Any] = Field(default_factory=dict)
    source_totals: dict[str, int | None] = Field(default_factory=dict)
    source_diagnostics: list[SourceDiagnostic] = Field(default_factory=list)
    filter_capabilities: list[FilterCapability] = Field(default_factory=list)
    has_more: bool = False
    next_page: int | None = None


class AdvancedCondition(BaseModel):
    field: str = "topic"
    value: str
    operator: str = "AND"
    match: str = "contains"


class AdvancedSearchRequest(BaseModel):
    conditions: list[AdvancedCondition] = Field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None
    author: str | None = None
    journal: str | None = None
    affiliation: str | None = None
    subject: str | None = None
    doc_type: str | None = None
    language: str | None = None
    is_oa: bool | None = None
    has_pdf: bool | None = None
    has_public_fulltext: bool | None = None
    pdf_version: str | None = None
    country: str | None = None
    orcid: str | None = None
    issn: str | None = None
    secondary_query: str | None = None
    sort: str = "relevance"
    page: int = 1
    page_size: int = 10


class SourceDiagnostic(BaseModel):
    provider: str
    provider_label: str
    role: str = "metadata_search"
    used_in_search: bool = True
    enabled: bool = True
    configured: bool = True
    status: str = "unknown"
    message: str | None = None
    fetched: int | None = None
    matched: int | None = None
    hits: int | None = None
    duration_ms: int | None = None
    attempts: int | None = None
    errors: int | None = None
    skipped_attempts: int | None = None
    average_duration_ms: float | None = None
    skip_reason: str | None = None
    # Phase 7 diagnostics
    api_key_configured: bool | None = None
    candidates: int | None = None
    matched_papers: int | None = None
    unique_papers: int | None = None
    verified_pdf_count: int | None = None
    last_success_at: str | None = None
    last_failure_at: str | None = None
    status_label: str | None = None
    manual_only: bool = False
    failure_reason: str | None = None
    timeout_count: int | None = None
    rate_limit_count: int | None = None
    budget_limit_count: int | None = None
    forbidden_count: int | None = None
    error_category: str | None = None


class CandidateCoverage(BaseModel):
    candidate_limit_per_source: int
    fetched_by_source: dict[str, int] = Field(default_factory=dict)
    merged_candidates: int = 0
    filtered_candidates: int = 0
    total_is_limited_candidates: bool = True
    note: str


class FilterCapability(BaseModel):
    filter_key: str
    label: str
    applied_mode: str
    note: str


class IdentityDiscoveryRequest(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    journal: str | None = Field(default=None, max_length=300)
    doi: str | None = Field(default=None, max_length=300)


class AdvancedSearchResponse(BaseModel):
    query: str
    conditions: list[AdvancedCondition] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int
    results: list[PaperSearchItem] = Field(default_factory=list)
    sort: str = "relevance"
    result_state: str | None = None
    result_state_label: str | None = None
    warnings: list[str] = Field(default_factory=list)
    coverage: CandidateCoverage
    source_diagnostics: list[SourceDiagnostic] = Field(default_factory=list)
    filter_capabilities: list[FilterCapability] = Field(default_factory=list)
    secondary_query: str | None = None
    match_counts: dict[str, int] = Field(default_factory=dict)


class FulltextCheckRequest(BaseModel):
    doi: str
    force_refresh: bool = False


class FulltextCheckResponse(BaseModel):
    doi: str
    title: str | None = None
    status: str = "C"
    status_label: str = "C · 未发现可用开放全文"
    reason: str = ""
    result_state: str = "no_free_fulltext"
    result_state_label: str = "C · 有论文信息，暂未找到免费全文"
    checked_at: str
    cached: bool = False
    verified_pdf_count: int = 0
    candidate_count: int = 0
    pdf_sources: list[PdfSource] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    source_statuses: list[SourceStatus] = Field(default_factory=list)


class Phase3SourceStatus(BaseModel):
    source: str
    status: str = "ok"
    message: str | None = None
    fetched: int | None = None
    duration_ms: int | None = None


class AuthorSearchItem(BaseModel):
    id: str
    openalex_id: str | None = None
    orcid: str | None = None
    name: str
    institutions: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    works_count: int | None = None
    cited_by_count: int | None = None
    cited_by_source: str | None = None
    homepage_url: str | None = None
    profile_url: str | None = None
    source: str = "OpenAlex"
    sources: list[str] = Field(default_factory=list)
    updated_at: str | None = None
    same_name_possible: bool = False


class AuthorSearchResponse(BaseModel):
    query: str | None = None
    orcid: str | None = None
    affiliation: str | None = None
    field: str | None = None
    page: int = 1
    page_size: int = 10
    total: int = 0
    total_pages: int = 1
    results: list[AuthorSearchItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    source_statuses: list[Phase3SourceStatus] = Field(default_factory=list)
    disambiguation_note: str
    coverage_note: str
    updated_at: str


class AuthorAffiliationItem(BaseModel):
    name: str
    years: list[int] = Field(default_factory=list)
    country_code: str | None = None
    ror: str | None = None


class AuthorWorkItem(BaseModel):
    openalex_id: str | None = None
    title: str
    authors: list[str] = Field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    doi: str | None = None
    cited_by_count: int | None = None
    cited_by_source: str | None = None
    document_type: str | None = None
    document_type_label: str | None = None
    is_oa: bool | None = None
    url: str | None = None


class CoauthorItem(BaseModel):
    openalex_id: str | None = None
    orcid: str | None = None
    name: str
    works_together: int = 0
    institutions: list[str] = Field(default_factory=list)
    profile_url: str | None = None


class AuthorDetailResponse(BaseModel):
    id: str
    openalex_id: str | None = None
    orcid: str | None = None
    name: str
    biography: str | None = None
    institutions: list[str] = Field(default_factory=list)
    affiliations: list[AuthorAffiliationItem] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    homepage_url: str | None = None
    profile_url: str | None = None
    orcid_url: str | None = None
    works_count: int | None = None
    cited_by_count: int | None = None
    cited_by_source: str | None = None
    h_index: int | None = None
    i10_index: int | None = None
    works: list[AuthorWorkItem] = Field(default_factory=list)
    works_total: int = 0
    coauthors: list[CoauthorItem] = Field(default_factory=list)
    coauthors_coverage_note: str
    counts_by_year: list[dict] = Field(default_factory=list)
    data_sources: list[str] = Field(default_factory=list)
    source_statuses: list[Phase3SourceStatus] = Field(default_factory=list)
    updated_at: str | None = None
    retrieved_at: str
    warnings: list[str] = Field(default_factory=list)
    same_name_warning: str | None = None


class CitationCount(BaseModel):
    source: str
    label: str
    count: int | None = None
    updated_at: str | None = None
    note: str | None = None


class CitationWorkItem(BaseModel):
    title: str
    authors: list[str] = Field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    doi: str | None = None
    openalex_id: str | None = None
    cited_by_count: int | None = None
    cited_by_source: str | None = None
    source: str = "OpenAlex"
    url: str | None = None


class CitationReferenceItem(BaseModel):
    source: str
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    doi: str | None = None
    openalex_id: str | None = None
    unstructured: str | None = None
    url: str | None = None


class CitationTrendPoint(BaseModel):
    year: int
    count: int


class CitationCoauthorItem(BaseModel):
    openalex_id: str | None = None
    orcid: str | None = None
    name: str
    institutions: list[str] = Field(default_factory=list)
    profile_url: str | None = None


class CitationGraphNode(BaseModel):
    id: str
    label: str
    type: str
    year: int | None = None
    doi: str | None = None
    url: str | None = None


class CitationGraphEdge(BaseModel):
    source: str
    target: str
    relation: str
    label: str


class CitationGraphResponse(BaseModel):
    doi: str
    title: str | None = None
    year: int | None = None
    journal: str | None = None
    openalex_id: str | None = None
    authors: list[str] = Field(default_factory=list)
    citation_counts: list[CitationCount] = Field(default_factory=list)
    references: list[CitationReferenceItem] = Field(default_factory=list)
    references_count_by_source: dict[str, int] = Field(default_factory=dict)
    cited_by: list[CitationWorkItem] = Field(default_factory=list)
    cited_by_total: int = 0
    cited_by_total_unfiltered: int | None = None
    cited_by_page: int = 1
    cited_by_page_size: int = 10
    cited_by_total_pages: int = 1
    year_from: int | None = None
    year_to: int | None = None
    similar: list[CitationWorkItem] = Field(default_factory=list)
    coauthors: list[CitationCoauthorItem] = Field(default_factory=list)
    citation_trend: list[CitationTrendPoint] = Field(default_factory=list)
    graph_nodes: list[CitationGraphNode] = Field(default_factory=list)
    graph_edges: list[CitationGraphEdge] = Field(default_factory=list)
    source_statuses: list[Phase3SourceStatus] = Field(default_factory=list)
    data_sources: list[str] = Field(default_factory=list)
    retrieved_at: str
    updated_at: dict[str, str | None] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)