from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    func,
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Paper(Base):
    __tablename__ = "papers"
    __table_args__ = (
        Index(
            "ux_papers_openalex_id",
            "openalex_id",
            unique=True,
            postgresql_where=text("openalex_id IS NOT NULL"),
            sqlite_where=text("openalex_id IS NOT NULL"),
        ),
        Index(
            "ux_papers_pmid",
            "pmid",
            unique=True,
            postgresql_where=text("pmid IS NOT NULL"),
            sqlite_where=text("pmid IS NOT NULL"),
        ),
        Index(
            "ux_papers_arxiv_id",
            "arxiv_id",
            unique=True,
            postgresql_where=text("arxiv_id IS NOT NULL"),
            sqlite_where=text("arxiv_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doi: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    openalex_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pmid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="标题暂缺")
    authors_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    journal: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_oa: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    oa_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    document_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class Author(Base):
    __tablename__ = "authors"
    __table_args__ = (
        Index(
            "ux_authors_openalex_id",
            "openalex_id",
            unique=True,
            postgresql_where=text("openalex_id IS NOT NULL"),
            sqlite_where=text("openalex_id IS NOT NULL"),
        ),
        Index(
            "ux_authors_orcid",
            "orcid",
            unique=True,
            postgresql_where=text("orcid IS NOT NULL"),
            sqlite_where=text("orcid IS NOT NULL"),
        ),
        CheckConstraint("openalex_id IS NOT NULL OR orcid IS NOT NULL", name="authors_identity_check"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    openalex_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    orcid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    display_name_alt: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    biography: Mapped[str | None] = mapped_column(Text, nullable=True)
    homepage_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    works_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cited_by_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cited_by_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    h_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    i10_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_known_institutions: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    topics: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    keywords: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="OpenAlex")
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class AuthorAffiliation(Base):
    __tablename__ = "author_affiliations"
    __table_args__ = (
        CheckConstraint(
            "start_year IS NULL OR end_year IS NULL OR start_year <= end_year",
            name="author_affiliations_year_check",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id", ondelete="CASCADE"), nullable=False, index=True)
    institution_name: Mapped[str] = mapped_column(Text, nullable=False)
    ror: Mapped[str | None] = mapped_column(Text, nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    start_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="OpenAlex")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PaperAuthor(Base):
    __tablename__ = "paper_authors"
    __table_args__ = (
        UniqueConstraint("paper_id", "author_position", name="ux_paper_authors_order"),
        CheckConstraint("author_id IS NOT NULL OR raw_author_name IS NOT NULL", name="paper_authors_author_check"),
        Index("ix_paper_authors_author", "author_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("authors.id", ondelete="SET NULL"), nullable=True)
    raw_author_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_position: Mapped[int] = mapped_column(Integer, nullable=False)
    is_first_author: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_corresponding_author: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    affiliation_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Reference(Base):
    __tablename__ = "references"
    __table_args__ = (
        Index(
            "ux_references_source_external_id",
            "source_paper_id",
            "source",
            "source_reference_id",
            unique=True,
            postgresql_where=text("source_reference_id IS NOT NULL"),
            sqlite_where=text("source_reference_id IS NOT NULL"),
        ),
        CheckConstraint("source IN ('OpenAlex', 'Crossref', 'Publisher', 'Other')", name="references_source_check"),
        CheckConstraint("match_status IN ('matched', 'unmatched', 'ambiguous')", name="references_match_check"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    cited_paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_reference_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    doi: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    authors_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    journal: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unstructured: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unmatched")
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class Citation(Base):
    __tablename__ = "citations"
    __table_args__ = (
        UniqueConstraint("citing_paper_id", "cited_paper_id", "source", name="ux_citations_pair_source"),
        CheckConstraint("citing_paper_id <> cited_paper_id", name="citations_no_self_loop"),
        CheckConstraint("source IN ('OpenAlex', 'Crossref', 'Other')", name="citations_source_check"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    citing_paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    cited_paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_citation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    citing_doi: Mapped[str | None] = mapped_column(Text, nullable=True)
    citing_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    citing_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    match_status: Mapped[str] = mapped_column(String(32), nullable=False, default="matched")
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class PaperCitationMetric(Base):
    __tablename__ = "paper_citation_metrics"
    __table_args__ = (
        CheckConstraint("source IN ('OpenAlex', 'Crossref')", name="paper_citation_metrics_source_check"),
    )

    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True)
    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    cited_by_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    references_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    raw_extra: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class SourceRecord(Base):
    __tablename__ = "source_records"
    __table_args__ = (
        UniqueConstraint("entity_type", "entity_key", "source", name="ux_source_records_entity_source"),
        Index("ix_source_records_entity", "entity_type", "entity_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    username: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class UserCollection(Base):
    __tablename__ = "user_collections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class UserFavorite(Base):
    __tablename__ = "user_favorites"
    __table_args__ = (
        UniqueConstraint("user_id", "paper_id", name="ux_user_favorites_user_paper"),
        CheckConstraint(
            "reading_status IN ('unread', 'reading', 'read', 'key')",
            name="user_favorites_reading_status_check",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="RESTRICT"), nullable=False, index=True)
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_collections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reading_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unread")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class UserNote(Base):
    __tablename__ = "user_notes"
    __table_args__ = (
        UniqueConstraint("user_id", "paper_id", name="ux_user_notes_user_paper"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SearchHistory(Base):
    __tablename__ = "search_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    query_type: Mapped[str] = mapped_column(String(32), nullable=False)
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    result_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class PaperFulltext(Base):
    __tablename__ = "paper_fulltexts"
    __table_args__ = (
        UniqueConstraint("paper_id", "source_url_hash", name="ux_paper_fulltexts_paper_source"),
        Index("ix_paper_fulltexts_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_provider: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pdf_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    ocr_status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_required")
    has_text_layer: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False, default="phase5-pymupdf-1")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    structured_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class PaperPage(Base):
    __tablename__ = "paper_pages"
    __table_args__ = (
        UniqueConstraint("fulltext_id", "page_number", name="ux_paper_pages_fulltext_page"),
        Index("ix_paper_pages_paper_id", "paper_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fulltext_id: Mapped[int] = mapped_column(ForeignKey("paper_fulltexts.id", ondelete="CASCADE"), nullable=False, index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PaperSection(Base):
    __tablename__ = "paper_sections"
    __table_args__ = (
        Index("ix_paper_sections_fulltext_order", "fulltext_id", "order_index"),
        Index("ix_paper_sections_paper_id", "paper_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fulltext_id: Mapped[int] = mapped_column(ForeignKey("paper_fulltexts.id", ondelete="CASCADE"), nullable=False, index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False)
    section_name: Mapped[str] = mapped_column(Text, nullable=False)
    section_type: Mapped[str] = mapped_column(String(64), nullable=False, default="other")
    section_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    start_page: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    end_page: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    extraction_method: Mapped[str] = mapped_column(String(64), nullable=False, default="pymupdf_heading_heuristic")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.6)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class PaperChunk(Base):
    __tablename__ = "paper_chunks"
    __table_args__ = (
        UniqueConstraint("fulltext_id", "chunk_index", name="ux_paper_chunks_fulltext_index"),
        Index("ix_paper_chunks_paper_id", "paper_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fulltext_id: Mapped[int] = mapped_column(ForeignKey("paper_fulltexts.id", ondelete="CASCADE"), nullable=False, index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    section_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FulltextJob(Base):
    __tablename__ = "fulltext_jobs"
    __table_args__ = (
        Index("ix_fulltext_jobs_status_created", "status", "created_at"),
        Index("ix_fulltext_jobs_paper_id", "paper_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False)
    fulltext_id: Mapped[int | None] = mapped_column(ForeignKey("paper_fulltexts.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_provider: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pdf_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    logs_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class ReadingProgress(Base):
    __tablename__ = "reading_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "paper_id", name="ux_reading_progress_user_paper"),
        CheckConstraint("current_page >= 1", name="reading_progress_page_check"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    current_page: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    total_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    progress_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    reading_status: Mapped[str] = mapped_column(String(32), nullable=False, default="reading")
    last_read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class PaperAnalysis(Base):
    __tablename__ = "paper_analyses"
    __table_args__ = (
        Index("ix_paper_analyses_paper_type", "paper_id", "analysis_type"),
        UniqueConstraint("paper_id", "analysis_type", "source_fulltext_id", name="ux_paper_analyses_paper_type_source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    analysis_type: Mapped[str] = mapped_column(String(32), nullable=False, default="summary")
    model_name: Mapped[str] = mapped_column(String(128), nullable=False, default="extractive")
    content_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    source_fulltext_id: Mapped[int | None] = mapped_column(ForeignKey("paper_fulltexts.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------------------
# Phase 6: roles / permissions / invitations / private + shared PDF library
# ---------------------------------------------------------------------------


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (
        UniqueConstraint("user_id", name="ux_user_roles_user"),
        Index("ix_user_roles_role_id", "role_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False)
    assigned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class Invitation(Base):
    __tablename__ = "invitations"
    __table_args__ = (
        CheckConstraint("max_uses >= 1", name="invitations_max_uses_check"),
        CheckConstraint("used_count >= 0", name="invitations_used_count_check"),
        CheckConstraint("used_count <= max_uses", name="invitations_usage_limit_check"),
        CheckConstraint("status IN ('active', 'disabled', 'revoked')", name="invitations_status_check"),
        Index("ix_invitations_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    code_prefix: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class InvitationUsage(Base):
    __tablename__ = "invitation_usages"
    __table_args__ = (
        Index("ix_invitation_usages_invitation", "invitation_id", "used_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invitation_id: Mapped[int] = mapped_column(ForeignKey("invitations.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        Index("ix_admin_audit_logs_action_created", "action", "created_at"),
        Index("ix_admin_audit_logs_actor_created", "actor_user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="system")
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class PdfBlob(Base):
    __tablename__ = "pdf_blobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    storage_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False, default="application/pdf")
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserPdf(Base):
    __tablename__ = "user_pdfs"
    __table_args__ = (
        UniqueConstraint("user_id", "sha256", name="ux_user_pdfs_user_sha256"),
        CheckConstraint("reading_status IN ('unread', 'reading', 'read', 'key')", name="user_pdfs_reading_status_check"),
        Index("ix_user_pdfs_user_created", "user_id", "created_at"),
        Index("ix_user_pdfs_storage_key", "storage_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    doi: Mapped[str | None] = mapped_column(Text, nullable=True)
    authors_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False, default="application/pdf")
    source_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    reading_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unread")
    private_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SharingRequest(Base):
    __tablename__ = "sharing_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'withdrawn')",
            name="sharing_requests_status_check",
        ),
        Index("ix_sharing_requests_status_created", "status", "created_at"),
        Index("ix_sharing_requests_owner_created", "owner_user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_pdf_id: Mapped[int] = mapped_column(ForeignKey("user_pdfs.id", ondelete="RESTRICT"), nullable=False, index=True)
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    source_info: Mapped[str] = mapped_column(Text, nullable=False)
    license_info: Mapped[str] = mapped_column(Text, nullable=False)
    version_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    copyright_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SharedPaper(Base):
    __tablename__ = "shared_papers"
    __table_args__ = (
        CheckConstraint(
            "status IN ('approved', 'withdrawn', 'disabled')",
            name="shared_papers_status_check",
        ),
        Index("ix_shared_papers_status_shared", "status", "shared_at"),
        Index("ix_shared_papers_owner", "owner_user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[int | None] = mapped_column(
        ForeignKey("sharing_requests.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    user_pdf_id: Mapped[int] = mapped_column(ForeignKey("user_pdfs.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    doi: Mapped[str | None] = mapped_column(Text, nullable=True)
    authors_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_info: Mapped[str] = mapped_column(Text, nullable=False)
    license_info: Mapped[str] = mapped_column(Text, nullable=False)
    version_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    download_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="approved")
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SharedPaperFile(Base):
    __tablename__ = "shared_paper_files"
    __table_args__ = (
        UniqueConstraint("shared_paper_id", name="ux_shared_paper_files_paper"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shared_paper_id: Mapped[int] = mapped_column(ForeignKey("shared_papers.id", ondelete="CASCADE"), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False, default="application/pdf")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SharingReview(Base):
    __tablename__ = "sharing_reviews"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('approved', 'rejected', 'withdrawn', 'disabled', 'enabled')",
            name="sharing_reviews_decision_check",
        ),
        Index("ix_sharing_reviews_request_created", "request_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("sharing_requests.id", ondelete="CASCADE"), nullable=False)
    shared_paper_id: Mapped[int | None] = mapped_column(
        ForeignKey("shared_papers.id", ondelete="SET NULL"), nullable=True
    )
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FileAccessLog(Base):
    __tablename__ = "file_access_logs"
    __table_args__ = (
        CheckConstraint("file_type IN ('user_pdf', 'shared_pdf')", name="file_access_logs_type_check"),
        Index("ix_file_access_logs_file_created", "file_type", "file_id", "created_at"),
        Index("ix_file_access_logs_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_type: Mapped[str] = mapped_column(String(32), nullable=False)
    file_id: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserReport(Base):
    __tablename__ = "user_reports"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'resolved', 'dismissed')", name="user_reports_status_check"),
        Index("ix_user_reports_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reporter_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    shared_paper_id: Mapped[int] = mapped_column(ForeignKey("shared_papers.id", ondelete="CASCADE"), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    handled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class UserSharedFavorite(Base):
    __tablename__ = "user_shared_favorites"
    __table_args__ = (
        UniqueConstraint("user_id", "shared_paper_id", name="ux_user_shared_favorites_user_paper"),
        Index("ix_user_shared_favorites_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    shared_paper_id: Mapped[int] = mapped_column(ForeignKey("shared_papers.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# Functional / partial unique indexes declared after all mapped classes exist.
Index(
    "ux_papers_doi_lower",
    func.lower(Paper.doi),
    unique=True,
    postgresql_where=text("doi IS NOT NULL"),
    sqlite_where=text("doi IS NOT NULL"),
)
Index("ix_authors_display_name", func.lower(Author.display_name))
Index(
    "ux_author_affiliations_identity",
    AuthorAffiliation.author_id,
    func.lower(AuthorAffiliation.institution_name),
    func.coalesce(AuthorAffiliation.start_year, -1),
    func.coalesce(AuthorAffiliation.end_year, -1),
    unique=True,
)
Index(
    "ux_references_source_doi",
    Reference.source_paper_id,
    Reference.source,
    func.lower(Reference.doi),
    unique=True,
    postgresql_where=text("doi IS NOT NULL"),
    sqlite_where=text("doi IS NOT NULL"),
)
Index("ux_users_email_lower", func.lower(User.email), unique=True)
Index(
    "ux_users_username_lower",
    func.lower(User.username),
    unique=True,
    postgresql_where=text("username IS NOT NULL"),
    sqlite_where=text("username IS NOT NULL"),
)
Index("ux_user_collections_user_name", UserCollection.user_id, func.lower(UserCollection.name), unique=True)


class Database:
    """SQLAlchemy 2.x database wrapper.

    When DATABASE_URL is not configured the original stateless deployment mode is
    preserved (existing unit tests and local development keep working). When it is
    configured the app verifies connectivity while starting and fails loudly if the
    database cannot be reached instead of silently pretending persistence worked.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.url = settings.normalized_database_url
        self.configured = bool(self.url)
        self.engine: Engine | None = None
        self.SessionLocal: sessionmaker[Session] | None = None
        if not self.configured or not self.url:
            return

        engine_kwargs: dict[str, Any] = {"pool_pre_ping": True, "future": True}
        if self.url.startswith("sqlite"):
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in self.url:
                engine_kwargs["poolclass"] = StaticPool
        else:
            engine_kwargs.update(
                pool_size=max(1, settings.db_pool_size),
                max_overflow=max(0, settings.db_max_overflow),
                pool_timeout=max(1.0, settings.db_pool_timeout_seconds),
                connect_args={"connect_timeout": max(1, settings.db_connect_timeout_seconds)},
            )
        self.engine = create_engine(self.url, **engine_kwargs)
        if self.url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _sqlite_fk(dbapi_connection: Any, _record: Any) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()
        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False, future=True)

    def check_connection(self) -> bool:
        if not self.configured or self.engine is None:
            return False
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True

    def migration_revision(self) -> str | None:
        if not self.configured or self.engine is None:
            return None
        try:
            inspector = inspect(self.engine)
            if "alembic_version" not in inspector.get_table_names():
                return None
            with self.engine.connect() as conn:
                row = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).first()
                return str(row[0]) if row and row[0] else None
        except Exception:
            return None

    def dialect_name(self) -> str | None:
        return self.engine.dialect.name if self.engine is not None else None

    @contextmanager
    def session(self) -> Iterator[Session]:
        if self.SessionLocal is None:
            raise RuntimeError("数据库尚未配置。")
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        if self.engine is not None:
            self.engine.dispose()
# ===== Phase 7: global full-text discovery models =====


class PaperFulltextSource(Base):
    __tablename__ = "paper_fulltext_sources"
    __table_args__ = (
        UniqueConstraint("paper_id", "source_provider", "file_key", name="ux_paper_fulltext_sources_file"),
        Index("ix_paper_fulltext_sources_doi_verified", "doi", "is_verified_pdf"),
        Index("ix_paper_fulltext_sources_checked", "last_checked_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    paper_id: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_key: Mapped[str] = mapped_column(String(64), nullable=False)
    version_type: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    version_label: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    version_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    license: Mapped[str | None] = mapped_column(String(255), nullable=True)
    embargo: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_open_access: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_downloadable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_verified_pdf: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    identity_status: Mapped[str] = mapped_column(String(32), nullable=False, default="source_unverified")
    identity_match_basis: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class PaperVersion(Base):
    __tablename__ = "paper_versions"
    __table_args__ = (
        UniqueConstraint("paper_id", "version_type", name="ux_paper_versions_paper_type"),
        Index("ix_paper_versions_doi", "doi"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    paper_id: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    version_type: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    version_label: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    version_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    license: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PaperVersionFile(Base):
    __tablename__ = "paper_version_files"
    __table_args__ = (
        UniqueConstraint("version_id", "file_key", name="ux_paper_version_files_version_file"),
        Index("ix_paper_version_files_verified", "is_verified_pdf"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("paper_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    file_key: Mapped[str] = mapped_column(String(64), nullable=False)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    source_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    license: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    identity_status: Mapped[str] = mapped_column(String(32), nullable=False, default="source_unverified")
    is_verified_pdf: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_downloadable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FulltextVerificationRecord(Base):
    __tablename__ = "fulltext_verification_records"
    __table_args__ = (
        Index("ix_fulltext_verification_url_checked", "url_hash", "checked_at"),
        Index("ix_fulltext_verification_status_checked", "verification_status", "checked_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    check_status: Mapped[str] = mapped_column(String(32), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    identity_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    identity_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RepositorySource(Base):
    __tablename__ = "repository_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="api")
    base_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    official_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    requires_key: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    api_key_configured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    coverage_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    country: Mapped[str | None] = mapped_column(String(80), nullable=True)
    institution_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    search_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_pdf_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SourceMetricEvent(Base):
    """Persistent per-source request metrics used by Phase 8 diagnostics."""

    __tablename__ = "source_metric_events"
    __table_args__ = (
        Index("ix_source_metric_events_source_created", "source_key", "created_at"),
        Index("ix_source_metric_events_role_created", "role", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="fulltext")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ok")
    candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verified: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RepositorySearchLog(Base):
    __tablename__ = "repository_search_logs"
    __table_args__ = (
        Index("ix_repository_search_logs_doi_created", "doi", "created_at"),
        Index("ix_repository_search_logs_repo_created", "repository_name", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doi: Mapped[str] = mapped_column(String(255), nullable=False)
    repository_name: Mapped[str] = mapped_column(String(120), nullable=False)
    query: Mapped[str | None] = mapped_column(String(255), nullable=True)
    candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verified: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ok")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AuthorPublicProfile(Base):
    __tablename__ = "author_public_profiles"
    __table_args__ = (
        UniqueConstraint("profile_key", name="ux_author_public_profiles_key"),
        Index("ix_author_public_profiles_doi_orcid", "doi", "orcid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_key: Mapped[str] = mapped_column(String(64), nullable=False)
    paper_id: Mapped[str | None] = mapped_column(String(300), nullable=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    author_key: Mapped[str] = mapped_column(String(200), nullable=False)
    author_name: Mapped[str] = mapped_column(String(200), nullable=False)
    openalex_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    orcid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    institution: Mapped[str | None] = mapped_column(String(300), nullable=True)
    profile_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    homepage_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False, default="OpenAlex")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contact_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
