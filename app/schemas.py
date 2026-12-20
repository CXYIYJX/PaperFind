from __future__ import annotations

from pydantic import BaseModel, Field


class Author(BaseModel):
    name: str
    affiliation: str | None = None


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


class AccessField(BaseModel):
    label: str
    value: str


class AccessOptions(BaseModel):
    provider: str = "科研通"
    entry_url: str
    entry_label: str = "前往科研通发布求助"
    help_text: str
    fields: list[AccessField] = Field(default_factory=list)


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
    open_access: OpenAccessInfo
    free_pdf_status: str = "unknown"
    free_pdf_label: str = "开放获取状态未知"
    pdf_url: str | None = None
    pdf_source: str | None = None
    pdf_version: str | None = None
    pdf_version_label: str | None = None
    license: str | None = None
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