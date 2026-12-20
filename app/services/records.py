from __future__ import annotations

from dataclasses import dataclass, field

from app.schemas import Author


@dataclass(slots=True)
class MetadataRecord:
    source: str
    title: str | None = None
    authors: list[Author] = field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    publisher: str | None = None
    abstract: str | None = None
    landing_page_url: str | None = None
    is_oa: bool | None = None
    oa_status: str | None = None
    oa_url: str | None = None
    doi: str | None = None
    pmid: str | None = None
    arxiv_id: str | None = None
    keywords: list[str] = field(default_factory=list)
    oa_pdf_url: str | None = None
    oa_version: str | None = None
    oa_license: str | None = None
    oa_source: str | None = None