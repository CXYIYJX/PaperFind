from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.database import (
    Author,
    AuthorAffiliation,
    Citation,
    Database,
    Paper,
    PaperAuthor,
    PaperCitationMetric,
    Reference,
    SearchHistory,
    SourceRecord,
    User,
    UserCollection,
    UserFavorite,
    UserNote,
)
from app.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


def _clean(value: Any) -> str | None:
    if isinstance(value, str):
        text = " ".join(value.split()).strip()
        return text or None
    if isinstance(value, (int, float)):
        return str(value)
    return None


def _clean_doi(value: Any) -> str | None:
    text = _clean(value)
    if not text:
        return None
    text = text.replace("https://doi.org/", "").replace("http://doi.org/", "")
    return text.strip().lower() or None


def _clean_orcid(value: Any) -> str | None:
    text = _clean(value)
    if not text:
        return None
    text = text.replace("https://orcid.org/", "").replace("http://orcid.org/", "").replace("orcid:", "")
    return text.strip().upper() or None


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class PersistenceService:
    """All PostgreSQL/SQLAlchemy persistence operations for Phase 4.

    Sync methods are intentionally small and idempotent; async wrappers run them
    in Starlette's threadpool so existing async routes remain non-blocking.
    """

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return self.database.configured

    def require_database(self) -> None:
        if not self.enabled:
            raise DatabaseUnavailableError(
                "数据库尚未配置（缺少 DATABASE_URL），个人文献管理与数据持久化暂不可用。"
            )

    # ------------------------------------------------------------------
    # Low-level upsert helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _get_paper_by_identifiers(
        session: Any,
        *,
        doi: str | None = None,
        openalex_id: str | None = None,
        pmid: str | None = None,
        arxiv_id: str | None = None,
    ) -> Paper | None:
        if doi:
            hit = session.scalars(select(Paper).where(func.lower(Paper.doi) == doi.lower())).first()
            if hit is not None:
                return hit
        if openalex_id:
            hit = session.scalars(select(Paper).where(Paper.openalex_id == openalex_id)).first()
            if hit is not None:
                return hit
        if pmid:
            hit = session.scalars(select(Paper).where(Paper.pmid == str(pmid))).first()
            if hit is not None:
                return hit
        if arxiv_id:
            hit = session.scalars(select(Paper).where(Paper.arxiv_id == arxiv_id)).first()
            if hit is not None:
                return hit
        return None

    def _upsert_paper(
        self,
        session: Any,
        *,
        doi: Any = None,
        openalex_id: Any = None,
        pmid: Any = None,
        arxiv_id: Any = None,
        title: Any = None,
        journal: Any = None,
        year: Any = None,
        abstract: Any = None,
        is_oa: Any = None,
        oa_status: Any = None,
        document_type: Any = None,
        language: Any = None,
        authors_json: Any = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> Paper | None:
        doi_clean = _clean_doi(doi)
        oa_clean = _clean(openalex_id)
        pmid_clean = _clean(pmid)
        arxiv_clean = _clean(arxiv_id)
        if not any([doi_clean, oa_clean, pmid_clean, arxiv_clean]):
            return None
        paper = self._get_paper_by_identifiers(
            session, doi=doi_clean, openalex_id=oa_clean, pmid=pmid_clean, arxiv_id=arxiv_clean
        )
        now = _utcnow()
        if paper is None:
            paper = Paper(
                doi=doi_clean,
                openalex_id=oa_clean,
                pmid=pmid_clean,
                arxiv_id=arxiv_clean,
                title=_clean(title) or "标题暂缺",
                authors_json=authors_json if isinstance(authors_json, list) else [],
                journal=_clean(journal),
                year=year if isinstance(year, int) else None,
                abstract=_clean(abstract),
                is_oa=is_oa if isinstance(is_oa, bool) else None,
                oa_status=_clean(oa_status),
                document_type=_clean(document_type),
                language=_clean(language),
                metadata_json=metadata_json,
                created_at=now,
                updated_at=now,
            )
            session.add(paper)
            session.flush()
            return paper
        # Preserve existing values; fill missing / prefer non-empty incoming values.
        if doi_clean and not paper.doi:
            paper.doi = doi_clean
        if oa_clean and not paper.openalex_id:
            paper.openalex_id = oa_clean
        if pmid_clean and not paper.pmid:
            paper.pmid = pmid_clean
        if arxiv_clean and not paper.arxiv_id:
            paper.arxiv_id = arxiv_clean
        if _clean(title) and (not paper.title or paper.title == "标题暂缺"):
            paper.title = _clean(title)
        if _clean(journal):
            paper.journal = _clean(journal)
        if isinstance(year, int):
            paper.year = year
        if _clean(abstract):
            paper.abstract = _clean(abstract)
        if isinstance(is_oa, bool):
            paper.is_oa = is_oa
        if _clean(oa_status):
            paper.oa_status = _clean(oa_status)
        if _clean(document_type):
            paper.document_type = _clean(document_type)
        if _clean(language):
            paper.language = _clean(language)
        if isinstance(authors_json, list) and authors_json:
            paper.authors_json = authors_json
        if metadata_json:
            merged = dict(paper.metadata_json or {})
            merged.update(metadata_json)
            paper.metadata_json = merged
        paper.updated_at = now
        session.flush()
        return paper

    def _upsert_author(
        self,
        session: Any,
        *,
        openalex_id: Any = None,
        orcid: Any = None,
        display_name: Any = None,
        **fields: Any,
    ) -> Author | None:
        oa_clean = _clean(openalex_id)
        orcid_clean = _clean_orcid(orcid)
        if not oa_clean and not orcid_clean:
            return None
        author = None
        if oa_clean:
            author = session.scalars(select(Author).where(Author.openalex_id == oa_clean)).first()
        if author is None and orcid_clean:
            author = session.scalars(select(Author).where(func.upper(Author.orcid) == orcid_clean)).first()
        now = _utcnow()
        if author is None:
            author = Author(
                openalex_id=oa_clean,
                orcid=orcid_clean,
                display_name=_clean(display_name) or "姓名暂缺",
                display_name_alt=[],
                last_known_institutions=[],
                topics=[],
                keywords=[],
                source=_clean(fields.get("source")) or "OpenAlex",
                created_at=now,
                updated_at=now,
            )
            session.add(author)
        else:
            if oa_clean and not author.openalex_id:
                author.openalex_id = oa_clean
            if orcid_clean and not author.orcid:
                author.orcid = orcid_clean
            if _clean(display_name):
                if author.display_name and display_name and author.display_name.lower() != _clean(display_name).lower():
                    alts = list(author.display_name_alt or [])
                    if author.display_name not in alts:
                        alts.append(author.display_name)
                    alt_name = _clean(display_name)
                    if alt_name and alt_name not in alts:
                        alts.append(alt_name)
                    author.display_name_alt = alts[:20]
                if not author.display_name or author.display_name == "姓名暂缺":
                    author.display_name = _clean(display_name)
        for key in (
            "biography",
            "homepage_url",
            "profile_url",
            "works_count",
            "cited_by_count",
            "cited_by_source",
            "h_index",
            "i10_index",
            "raw_payload",
        ):
            value = fields.get(key)
            if value is not None and value != "":
                setattr(author, key, value)
        for key in ("last_known_institutions", "topics", "keywords"):
            value = fields.get(key)
            if isinstance(value, (list, dict)) and value:
                setattr(author, key, value)
        if _clean(fields.get("source")):
            author.source = _clean(fields.get("source")) or author.source
        author.updated_at = now
        session.flush()
        return author

    def _upsert_affiliations(
        self,
        session: Any,
        author: Author,
        institutions: list[Any],
        *,
        source: str = "OpenAlex",
    ) -> None:
        for raw in institutions or []:
            if isinstance(raw, dict):
                name = _clean(raw.get("name") or raw.get("display_name") or raw.get("institution_name"))
                ror = _clean(raw.get("ror"))
                country = _clean(raw.get("country_code"))
                start_year = raw.get("start_year") if isinstance(raw.get("start_year"), int) else None
                end_year = raw.get("end_year") if isinstance(raw.get("end_year"), int) else None
                years = raw.get("years") if isinstance(raw.get("years"), list) else []
                if start_year is None and years:
                    start_year = min(y for y in years if isinstance(y, int)) if any(isinstance(y, int) for y in years) else None
                if end_year is None and years:
                    end_year = max(y for y in years if isinstance(y, int)) if any(isinstance(y, int) for y in years) else None
                is_primary = bool(raw.get("is_primary", False))
            else:
                name = _clean(raw)
                ror = country = None
                start_year = end_year = None
                is_primary = False
            if not name:
                continue
            existing = session.scalars(
                select(AuthorAffiliation).where(
                    AuthorAffiliation.author_id == author.id,
                    func.lower(AuthorAffiliation.institution_name) == name.lower(),
                    func.coalesce(AuthorAffiliation.start_year, -1) == (start_year if start_year is not None else -1),
                    func.coalesce(AuthorAffiliation.end_year, -1) == (end_year if end_year is not None else -1),
                )
            ).first()
            if existing is not None:
                if ror and not existing.ror:
                    existing.ror = ror
                if country and not existing.country_code:
                    existing.country_code = country
                if is_primary:
                    existing.is_primary = True
                continue
            session.add(
                AuthorAffiliation(
                    author_id=author.id,
                    institution_name=name,
                    ror=ror,
                    country_code=country,
                    start_year=start_year,
                    end_year=end_year,
                    is_primary=is_primary,
                    source=source,
                    created_at=_utcnow(),
                )
            )
        session.flush()

    def _upsert_source_record(
        self,
        session: Any,
        *,
        entity_type: str,
        entity_key: str,
        source: str,
        source_url: str | None = None,
        source_updated_at: Any = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        key = str(entity_key or "").strip()
        src = _clean(source)
        if not key or not src:
            return
        record = session.scalars(
            select(SourceRecord).where(
                SourceRecord.entity_type == entity_type,
                SourceRecord.entity_key == key,
                SourceRecord.source == src,
            )
        ).first()
        now = _utcnow()
        parsed_updated = _parse_dt(source_updated_at)
        if record is None:
            session.add(
                SourceRecord(
                    entity_type=entity_type,
                    entity_key=key,
                    source=src,
                    source_url=_clean(source_url),
                    source_updated_at=parsed_updated,
                    retrieved_at=now,
                    payload=payload,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            if _clean(source_url):
                record.source_url = _clean(source_url)
            if parsed_updated is not None:
                record.source_updated_at = parsed_updated
            record.retrieved_at = now
            if payload:
                existing_payload = dict(record.payload or {})
                existing_payload.update(payload)
                record.payload = existing_payload
            record.updated_at = now
        session.flush()

    def _upsert_metric(
        self,
        session: Any,
        paper_id: int,
        source: str,
        *,
        cited_by_count: int | None = None,
        references_count: int | None = None,
        source_updated_at: Any = None,
        raw_extra: dict[str, Any] | None = None,
    ) -> None:
        if source not in {"OpenAlex", "Crossref"}:
            return
        metric = session.get(PaperCitationMetric, (paper_id, source))
        now = _utcnow()
        parsed_updated = _parse_dt(source_updated_at)
        if metric is None:
            metric = PaperCitationMetric(
                paper_id=paper_id,
                source=source,
                cited_by_count=cited_by_count,
                references_count=references_count,
                source_updated_at=parsed_updated,
                retrieved_at=now,
                raw_extra=raw_extra,
            )
            session.add(metric)
        else:
            if cited_by_count is not None:
                metric.cited_by_count = cited_by_count
            if references_count is not None:
                metric.references_count = references_count
            if parsed_updated is not None:
                metric.source_updated_at = parsed_updated
            metric.retrieved_at = now
            if raw_extra:
                extra = dict(metric.raw_extra or {})
                extra.update(raw_extra)
                metric.raw_extra = extra
        session.flush()

    def _upsert_paper_author(
        self,
        session: Any,
        paper_id: int,
        *,
        author_id: int | None = None,
        raw_author_name: str | None = None,
        position: int = 1,
        is_first_author: bool | None = None,
        is_corresponding_author: bool = False,
        affiliation_text: str | None = None,
        source: str | None = None,
    ) -> None:
        if author_id is None and not raw_author_name:
            return
        row = session.scalars(
            select(PaperAuthor).where(
                PaperAuthor.paper_id == paper_id,
                PaperAuthor.author_position == position,
            )
        ).first()
        if row is None and author_id is not None:
            row = session.scalars(
                select(PaperAuthor).where(
                    PaperAuthor.paper_id == paper_id,
                    PaperAuthor.author_id == author_id,
                )
            ).first()
        if row is None:
            row = PaperAuthor(
                paper_id=paper_id,
                author_id=author_id,
                raw_author_name=_clean(raw_author_name),
                author_position=max(1, position),
                is_first_author=bool(is_first_author) if is_first_author is not None else position == 1,
                is_corresponding_author=bool(is_corresponding_author),
                affiliation_text=_clean(affiliation_text),
                source=source,
                created_at=_utcnow(),
            )
            session.add(row)
        else:
            if author_id is not None and row.author_id is None:
                row.author_id = author_id
            if _clean(raw_author_name):
                row.raw_author_name = _clean(raw_author_name)
            if _clean(affiliation_text):
                row.affiliation_text = _clean(affiliation_text)
            if is_corresponding_author:
                row.is_corresponding_author = True
        session.flush()

    def _link_paper_author_from_metadata(
        self,
        session: Any,
        paper: Paper,
        authors: list[Any],
        *,
        source: str | None = None,
    ) -> None:
        for index, author in enumerate(authors or []):
            if isinstance(author, dict):
                name = _clean(author.get("name"))
                oa_id = _clean(author.get("openalex_id"))
                orcid = _clean(author.get("orcid"))
                affiliation = _clean(author.get("affiliation"))
            else:
                name = _clean(getattr(author, "name", None))
                oa_id = _clean(getattr(author, "openalex_id", None))
                orcid = _clean(getattr(author, "orcid", None))
                affiliation = _clean(getattr(author, "affiliation", None))
            if not name:
                continue
            author_row = None
            if oa_id or orcid:
                author_row = self._upsert_author(
                    session, openalex_id=oa_id, orcid=orcid, display_name=name, source=source or "PaperMetadata"
                )
                if author_row is not None:
                    self._upsert_source_record(
                        session,
                        entity_type="author",
                        entity_key=(author_row.openalex_id or author_row.orcid or str(author_row.id)),
                        source=source or "PaperMetadata",
                        payload={"name": name},
                    )
                    self._upsert_affiliations(session, author_row, [affiliation] if affiliation else [], source=source or "PaperMetadata")
            self._upsert_paper_author(
                session,
                paper.id,
                author_id=author_row.id if author_row is not None else None,
                raw_author_name=name,
                position=index + 1,
                is_first_author=index == 0,
                affiliation_text=affiliation,
                source=source,
            )

    # ------------------------------------------------------------------
    # Search / author / citation persistence
    # ------------------------------------------------------------------
    def _save_search_response_sync(self, response: Any, user_id: int | None = None) -> int | None:
        meta = response.metadata
        with self.database.session() as session:
            authors_list = [a.model_dump(mode="json") if hasattr(a, "model_dump") else a for a in meta.authors]
            paper = self._upsert_paper(
                session,
                doi=meta.doi,
                title=meta.title,
                journal=meta.journal,
                year=meta.year,
                abstract=meta.abstract,
                is_oa=response.open_access.is_oa,
                oa_status=response.open_access.status,
                authors_json=authors_list,
                metadata_json={
                    "doi": meta.doi,
                    "title": meta.title,
                    "journal": meta.journal,
                    "year": meta.year,
                    "volume": meta.volume,
                    "issue": meta.issue,
                    "pages": meta.pages,
                    "publisher": meta.publisher,
                    "landing_page_url": meta.landing_page_url,
                    "publisher_url": meta.publisher_url,
                    "metadata_sources": meta.metadata_sources,
                },
            )
            if paper is None:
                return None
            self._link_paper_author_from_metadata(session, paper, meta.authors, source="PaperMetadata")
            paper_key = (paper.doi or f"paper:{paper.id}").lower()
            scanned_at = getattr(response, "scanned_at", None)
            sources: set[str] = set(meta.metadata_sources or [])
            if response.open_access.source:
                sources.add(response.open_access.source)
            if response.open_access.status:
                self._upsert_metric(
                    session,
                    paper.id,
                    "OpenAlex" if (response.open_access.source or "").lower() == "openalex" else "Crossref",
                    raw_extra={"oa_status": response.open_access.status, "is_oa": response.open_access.is_oa},
                )
            for candidate in response.pdf_sources:
                sources.add(candidate.provider)
            for status in response.source_statuses:
                if status.status != "skipped":
                    sources.add(status.provider)
            for source in sorted(sources):
                url = None
                if source.lower() == "openalex":
                    url = f"https://openalex.org/{paper.openalex_id}" if paper.openalex_id else None
                elif meta.landing_page_url and source in {"OpenAlex", "Crossref", "Unpaywall"}:
                    url = meta.landing_page_url
                elif source == "Unpaywall":
                    url = f"https://api.unpaywall.org/v2/{paper.doi}"
                self._upsert_source_record(
                    session,
                    entity_type="paper",
                    entity_key=paper_key,
                    source=source,
                    source_url=url,
                    source_updated_at=scanned_at,
                    payload={"doi": paper.doi, "title": paper.title},
                )
            for candidate in response.pdf_sources:
                if not candidate.pdf_url:
                    continue
                pdf_key = hashlib.sha256(candidate.pdf_url.encode("utf-8")).hexdigest()
                self._upsert_source_record(
                    session,
                    entity_type="pdf_candidate",
                    entity_key=pdf_key,
                    source=candidate.provider or "unknown",
                    source_url=candidate.pdf_url,
                    source_updated_at=candidate.last_checked_at,
                    payload={
                        "doi": paper.doi,
                        "check_status": candidate.check_status,
                        "direct_access": candidate.direct_access,
                        "version": candidate.version,
                        "license": candidate.license,
                    },
                )
            if user_id is not None:
                self._record_history_sync(session, user_id, "doi", meta.doi, 1)
            return paper.id

    async def save_search_response(self, response: Any, user_id: int | None = None) -> str | None:
        if not self.enabled:
            return None
        try:
            await run_in_threadpool(self._save_search_response_sync, response, user_id)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.exception("Failed to persist DOI search response")
            return f"数据库持久化失败（本次检索结果仍可用）：{type(exc).__name__}"

    def _save_paper_items_sync(self, items: list[Any], query_type: str, query_text: str, user_id: int | None = None) -> None:
        with self.database.session() as session:
            for item in items or []:
                authors = item.authors if isinstance(getattr(item, "authors", None), list) else []
                paper = self._upsert_paper(
                    session,
                    doi=getattr(item, "doi", None),
                    pmid=getattr(item, "pmid", None),
                    arxiv_id=getattr(item, "arxiv_id", None),
                    title=getattr(item, "title", None),
                    journal=getattr(item, "journal", None),
                    year=getattr(item, "year", None),
                    abstract=getattr(item, "abstract", None),
                    is_oa=(item.open_access.is_oa if getattr(item, "open_access", None) is not None else None),
                    oa_status=(item.open_access.status if getattr(item, "open_access", None) is not None else None),
                    document_type=getattr(item, "document_type", None),
                    language=getattr(item, "language", None),
                    authors_json=[
                        (a.model_dump(mode="json") if hasattr(a, "model_dump") else a) for a in authors
                    ],
                    metadata_json={
                        "title": getattr(item, "title", None),
                        "doi": getattr(item, "doi", None),
                        "sources": getattr(item, "sources", []),
                    },
                )
                if paper is None:
                    continue
                self._link_paper_author_from_metadata(session, paper, authors, source="SearchResult")
                paper_key = (paper.doi or f"paper:{paper.id}").lower()
                for source in getattr(item, "sources", []) or []:
                    self._upsert_source_record(
                        session,
                        entity_type="paper",
                        entity_key=paper_key,
                        source=source,
                        source_url=getattr(item, "landing_page_url", None),
                        payload={"title": paper.title, "doi": paper.doi},
                    )
                cited = getattr(item, "cited_by_count", None)
                cited_source = getattr(item, "cited_by_source", None)
                if isinstance(cited, int) and cited_source in {"OpenAlex", "Crossref"}:
                    self._upsert_metric(session, paper.id, cited_source, cited_by_count=cited)
            if user_id is not None and query_text:
                self._record_history_sync(session, user_id, query_type, query_text, len(items or []))

    async def save_paper_items(self, items: list[Any], query_type: str, query_text: str, user_id: int | None = None) -> str | None:
        if not self.enabled:
            return None
        try:
            await run_in_threadpool(self._save_paper_items_sync, items, query_type, query_text, user_id)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.exception("Failed to persist search result items")
            return f"数据库持久化失败（本次检索结果仍可用）：{type(exc).__name__}"

    def _save_author_search_sync(self, response: Any) -> None:
        with self.database.session() as session:
            for item in response.results or []:
                if not (item.openalex_id or item.orcid):
                    continue
                author = self._upsert_author(
                    session,
                    openalex_id=item.openalex_id,
                    orcid=item.orcid,
                    display_name=item.name,
                    works_count=item.works_count,
                    cited_by_count=item.cited_by_count,
                    cited_by_source=item.cited_by_source,
                    homepage_url=item.homepage_url,
                    profile_url=item.profile_url,
                    last_known_institutions=item.institutions,
                    topics=item.topics,
                    source=item.source,
                    raw_payload=item.model_dump(mode="json") if hasattr(item, "model_dump") else None,
                )
                if author is None:
                    continue
                self._upsert_affiliations(session, author, item.institutions, source=item.source or "OpenAlex")
                author_key = author.openalex_id or author.orcid or str(author.id)
                for source in item.sources or [item.source or "OpenAlex"]:
                    self._upsert_source_record(
                        session,
                        entity_type="author",
                        entity_key=author_key,
                        source=source,
                        source_url=author.profile_url,
                        source_updated_at=item.updated_at,
                        payload={"name": author.display_name, "orcid": author.orcid},
                    )

    async def save_author_search(self, response: Any) -> str | None:
        if not self.enabled:
            return None
        try:
            await run_in_threadpool(self._save_author_search_sync, response)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.exception("Failed to persist author search")
            return f"作者数据持久化失败：{type(exc).__name__}"

    def _save_author_detail_sync(self, response: Any) -> None:
        with self.database.session() as session:
            author = self._upsert_author(
                session,
                openalex_id=response.openalex_id,
                orcid=response.orcid,
                display_name=response.name,
                biography=response.biography,
                homepage_url=response.homepage_url,
                profile_url=response.profile_url,
                works_count=response.works_count,
                cited_by_count=response.cited_by_count,
                cited_by_source=response.cited_by_source,
                h_index=response.h_index,
                i10_index=response.i10_index,
                last_known_institutions=response.institutions,
                topics=response.topics,
                keywords=response.keywords,
                source=(response.data_sources[0] if response.data_sources else "OpenAlex"),
                raw_payload={
                    "id": response.id,
                    "openalex_id": response.openalex_id,
                    "orcid": response.orcid,
                    "same_name_warning": response.same_name_warning,
                },
            )
            if author is None:
                return
            affiliation_objs = [
                a.model_dump(mode="json") if hasattr(a, "model_dump") else a for a in response.affiliations
            ]
            self._upsert_affiliations(session, author, response.institutions, source="OpenAlex")
            self._upsert_affiliations(session, author, affiliation_objs, source="OpenAlex")
            author_key = author.openalex_id or author.orcid or str(author.id)
            for source in response.data_sources or ["OpenAlex"]:
                self._upsert_source_record(
                    session,
                    entity_type="author",
                    entity_key=author_key,
                    source=source,
                    source_url=author.profile_url,
                    source_updated_at=response.updated_at,
                    payload={"name": author.display_name},
                )
            for work in response.works or []:
                paper = self._upsert_paper(
                    session,
                    doi=work.doi,
                    openalex_id=work.openalex_id,
                    title=work.title,
                    journal=work.journal,
                    year=work.year,
                    is_oa=work.is_oa,
                    document_type=work.document_type,
                    metadata_json={"authors": work.authors, "url": work.url},
                )
                if paper is None:
                    continue
                self._upsert_paper_author(
                    session,
                    paper.id,
                    author_id=author.id,
                    raw_author_name=author.display_name,
                    position=1,
                    source="AuthorProfile",
                )
                paper_key = (paper.doi or paper.openalex_id or f"paper:{paper.id}").lower()
                for source in response.data_sources or ["OpenAlex"]:
                    self._upsert_source_record(
                        session,
                        entity_type="paper",
                        entity_key=paper_key,
                        source=source,
                        source_url=work.url or (f"https://doi.org/{paper.doi}" if paper.doi else None),
                        payload={"title": paper.title, "doi": paper.doi},
                    )
                if isinstance(work.cited_by_count, int):
                    self._upsert_metric(
                        session,
                        paper.id,
                        work.cited_by_source or "OpenAlex",
                        cited_by_count=work.cited_by_count,
                    )
            for coauthor in response.coauthors or []:
                if not (coauthor.openalex_id or coauthor.orcid):
                    continue
                co = self._upsert_author(
                    session,
                    openalex_id=coauthor.openalex_id,
                    orcid=coauthor.orcid,
                    display_name=coauthor.name,
                    last_known_institutions=coauthor.institutions,
                    source="OpenAlex",
                )
                if co is not None:
                    self._upsert_source_record(
                        session,
                        entity_type="author",
                        entity_key=co.openalex_id or co.orcid or str(co.id),
                        source="OpenAlex",
                        source_url=coauthor.profile_url,
                        payload={"name": co.display_name},
                    )

    async def save_author_detail(self, response: Any) -> str | None:
        if not self.enabled:
            return None
        try:
            await run_in_threadpool(self._save_author_detail_sync, response)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.exception("Failed to persist author detail")
            return f"作者详情持久化失败：{type(exc).__name__}"

    def _save_citation_graph_sync(self, response: Any) -> None:
        with self.database.session() as session:
            authors_json = [{"name": name} for name in response.authors or []]
            center = self._upsert_paper(
                session,
                doi=response.doi,
                openalex_id=response.openalex_id,
                title=response.title or f"DOI {response.doi}",
                journal=response.journal,
                year=response.year,
                authors_json=authors_json,
                metadata_json={"authors": response.authors, "doi": response.doi},
            )
            if center is None:
                return
            # Center paper authors: raw names (IDs unknown here unless coauthor list has them).
            for index, name in enumerate(response.authors or []):
                self._upsert_paper_author(
                    session,
                    center.id,
                    raw_author_name=name,
                    position=index + 1,
                    is_first_author=index == 0,
                    source="CitationSummary",
                )
            center_key = (center.doi or center.openalex_id or f"paper:{center.id}").lower()
            updated_map = response.updated_at or {}
            for source in response.data_sources or []:
                self._upsert_source_record(
                    session,
                    entity_type="paper",
                    entity_key=center_key,
                    source=source,
                    source_url=f"https://doi.org/{center.doi}" if center.doi else None,
                    source_updated_at=updated_map.get(source),
                    payload={"title": center.title, "doi": center.doi},
                )
            for metric in response.citation_counts or []:
                self._upsert_metric(
                    session,
                    center.id,
                    metric.source,
                    cited_by_count=metric.count,
                    source_updated_at=metric.updated_at,
                    raw_extra={"label": metric.label, "note": metric.note},
                )
            for source, ref_count in (response.references_count_by_source or {}).items():
                self._upsert_metric(session, center.id, source, references_count=ref_count)

            for ref in response.references or []:
                source = ref.source if ref.source in {"OpenAlex", "Crossref"} else "Other"
                cited_paper = None
                if ref.doi or ref.openalex_id:
                    cited_paper = self._upsert_paper(
                        session,
                        doi=ref.doi,
                        openalex_id=ref.openalex_id,
                        title=ref.title or ref.unstructured or "参考文献",
                        journal=ref.journal,
                        year=ref.year,
                    )
                match_status = "matched" if cited_paper is not None else "unmatched"
                existing_ref = None
                if ref.openalex_id:
                    existing_ref = session.scalars(
                        select(Reference).where(
                            Reference.source_paper_id == center.id,
                            Reference.source == source,
                            Reference.source_reference_id == ref.openalex_id,
                        )
                    ).first()
                if existing_ref is None and ref.doi:
                    existing_ref = session.scalars(
                        select(Reference).where(
                            Reference.source_paper_id == center.id,
                            Reference.source == source,
                            func.lower(Reference.doi) == ref.doi.lower(),
                        )
                    ).first()
                if existing_ref is None and not ref.openalex_id and not ref.doi:
                    existing_ref = session.scalars(
                        select(Reference).where(
                            Reference.source_paper_id == center.id,
                            Reference.source == source,
                            func.coalesce(Reference.title, "") == (ref.title or ""),
                            func.coalesce(Reference.unstructured, "") == (ref.unstructured or ""),
                        )
                    ).first()
                if existing_ref is None:
                    session.add(
                        Reference(
                            source_paper_id=center.id,
                            cited_paper_id=cited_paper.id if cited_paper is not None else None,
                            source=source,
                            source_reference_id=ref.openalex_id,
                            doi=ref.doi,
                            title=ref.title,
                            authors_json=ref.authors or [],
                            journal=ref.journal,
                            year=ref.year,
                            unstructured=ref.unstructured,
                            match_status=match_status,
                            retrieved_at=_parse_dt(response.retrieved_at) or _utcnow(),
                            created_at=_utcnow(),
                            updated_at=_utcnow(),
                        )
                    )
                else:
                    existing_ref.cited_paper_id = cited_paper.id if cited_paper is not None else existing_ref.cited_paper_id
                    existing_ref.title = ref.title or existing_ref.title
                    existing_ref.authors_json = ref.authors or existing_ref.authors_json
                    existing_ref.journal = ref.journal or existing_ref.journal
                    existing_ref.year = ref.year or existing_ref.year
                    existing_ref.unstructured = ref.unstructured or existing_ref.unstructured
                    existing_ref.match_status = match_status if cited_paper is not None else existing_ref.match_status
                    existing_ref.updated_at = _utcnow()
                    existing_ref.retrieved_at = _parse_dt(response.retrieved_at) or _utcnow()
                session.flush()

            for cited in response.cited_by or []:
                if not (cited.openalex_id or cited.doi):
                    continue
                citing_paper = self._upsert_paper(
                    session,
                    doi=cited.doi,
                    openalex_id=cited.openalex_id,
                    title=cited.title,
                    journal=cited.journal,
                    year=cited.year,
                    metadata_json={"authors": cited.authors, "source": cited.source},
                )
                if citing_paper is None or citing_paper.id == center.id:
                    continue
                for index, name in enumerate(cited.authors or []):
                    self._upsert_paper_author(
                        session,
                        citing_paper.id,
                        raw_author_name=name,
                        position=index + 1,
                        is_first_author=index == 0,
                        source=cited.source,
                    )
                citing_key = (citing_paper.doi or citing_paper.openalex_id or f"paper:{citing_paper.id}").lower()
                self._upsert_source_record(
                    session,
                    entity_type="paper",
                    entity_key=citing_key,
                    source=cited.source or "OpenAlex",
                    source_url=cited.url,
                    source_updated_at=updated_map.get(cited.source or "OpenAlex"),
                    payload={"title": citing_paper.title, "doi": citing_paper.doi},
                )
                existing_citation = session.scalars(
                    select(Citation).where(
                        Citation.citing_paper_id == citing_paper.id,
                        Citation.cited_paper_id == center.id,
                        Citation.source == (cited.source or "OpenAlex"),
                    )
                ).first()
                if existing_citation is None:
                    session.add(
                        Citation(
                            citing_paper_id=citing_paper.id,
                            cited_paper_id=center.id,
                            source=cited.source or "OpenAlex",
                            citing_doi=cited.doi,
                            citing_title=cited.title,
                            citing_year=cited.year,
                            match_status="matched",
                            retrieved_at=_parse_dt(response.retrieved_at) or _utcnow(),
                            created_at=_utcnow(),
                            updated_at=_utcnow(),
                        )
                    )
                if isinstance(cited.cited_by_count, int):
                    self._upsert_metric(
                        session,
                        citing_paper.id,
                        cited.cited_by_source or "OpenAlex",
                        cited_by_count=cited.cited_by_count,
                    )
                session.flush()

            for similar in response.similar or []:
                if not (similar.openalex_id or similar.doi):
                    continue
                sim_paper = self._upsert_paper(
                    session,
                    doi=similar.doi,
                    openalex_id=similar.openalex_id,
                    title=similar.title,
                    journal=similar.journal,
                    year=similar.year,
                    metadata_json={"authors": similar.authors, "source": similar.source},
                )
                if sim_paper is None:
                    continue
                sim_key = (sim_paper.doi or sim_paper.openalex_id or f"paper:{sim_paper.id}").lower()
                self._upsert_source_record(
                    session,
                    entity_type="paper",
                    entity_key=sim_key,
                    source=similar.source or "OpenAlex",
                    source_url=similar.url,
                    payload={"title": sim_paper.title, "relation": "related_works"},
                )

            for coauthor in response.coauthors or []:
                if not (coauthor.openalex_id or coauthor.orcid):
                    continue
                co = self._upsert_author(
                    session,
                    openalex_id=coauthor.openalex_id,
                    orcid=coauthor.orcid,
                    display_name=coauthor.name,
                    last_known_institutions=coauthor.institutions,
                    source="OpenAlex",
                )
                if co is None:
                    continue
                existing_link = session.scalars(
                    select(PaperAuthor).where(
                        PaperAuthor.paper_id == center.id,
                        PaperAuthor.author_id == co.id,
                    )
                ).first()
                if existing_link is None:
                    raw_match = session.scalars(
                        select(PaperAuthor).where(
                            PaperAuthor.paper_id == center.id,
                            PaperAuthor.author_id.is_(None),
                            func.lower(PaperAuthor.raw_author_name) == co.display_name.lower(),
                        )
                    ).first()
                    if raw_match is not None:
                        raw_match.author_id = co.id
                    else:
                        max_pos = session.scalar(
                            select(func.coalesce(func.max(PaperAuthor.author_position), 0)).where(
                                PaperAuthor.paper_id == center.id
                            )
                        )
                        self._upsert_paper_author(
                            session,
                            center.id,
                            author_id=co.id,
                            raw_author_name=co.display_name,
                            position=int(max_pos or 0) + 1,
                            source="OpenAlex",
                        )
            session.flush()

    async def save_citation_graph(self, response: Any) -> str | None:
        if not self.enabled:
            return None
        try:
            await run_in_threadpool(self._save_citation_graph_sync, response)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.exception("Failed to persist citation graph")
            return f"引文数据持久化失败：{type(exc).__name__}"

    # ------------------------------------------------------------------
    # Search history
    # ------------------------------------------------------------------
    def _record_history_sync(self, session: Any, user_id: int, query_type: str, query_text: str, result_count: int | None = None) -> None:
        user = session.get(User, user_id)
        if user is None:
            return
        session.add(
            SearchHistory(
                user_id=user_id,
                query_type=(query_type or "unknown")[:32],
                query_text=(query_text or "")[:2000],
                result_count=result_count,
                created_at=_utcnow(),
            )
        )
        session.flush()

    async def record_history(self, user_id: int | None, query_type: str, query_text: str, result_count: int | None = None) -> None:
        if not self.enabled or user_id is None:
            return
        try:
            def _run() -> None:
                with self.database.session() as session:
                    self._record_history_sync(session, user_id, query_type, query_text, result_count)
            await run_in_threadpool(_run)
        except Exception:
            logger.exception("Failed to record search history")
            # FK violation due to a deleted user / invalid user_id: clear cookie is handled client side.

    def list_history_sync(self, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            rows = session.scalars(
                select(SearchHistory)
                .where(SearchHistory.user_id == user_id)
                .order_by(SearchHistory.created_at.desc(), SearchHistory.id.desc())
                .limit(max(1, min(limit, 200)))
            ).all()
            return [
                {
                    "id": row.id,
                    "query_type": row.query_type,
                    "query_text": row.query_text,
                    "result_count": row.result_count,
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ]

    def clear_history_sync(self, user_id: int) -> int:
        self.require_database()
        with self.database.session() as session:
            rows = session.scalars(select(SearchHistory).where(SearchHistory.user_id == user_id)).all()
            for row in rows:
                session.delete(row)
            return len(rows)

    def delete_history_sync(self, user_id: int, history_id: int) -> bool:
        self.require_database()
        with self.database.session() as session:
            row = session.scalars(
                select(SearchHistory).where(SearchHistory.id == history_id, SearchHistory.user_id == user_id)
            ).first()
            if row is None:
                return False
            session.delete(row)
            return True

    # ------------------------------------------------------------------
    # Users / collections / favorites / notes
    # ------------------------------------------------------------------
    @staticmethod
    def _user_dict(user: User) -> dict[str, Any]:
        return {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "is_active": bool(user.is_active),
            "created_at": _iso(user.created_at),
        }

    def create_user_sync(self, email: str, password_hash: str, display_name: str | None = None) -> dict[str, Any] | None:
        self.require_database()
        normalized = email.strip().lower()
        with self.database.session() as session:
            existing = session.scalars(select(User).where(func.lower(User.email) == normalized)).first()
            if existing is not None:
                return None
            user = User(
                email=normalized,
                password_hash=password_hash,
                display_name=_clean(display_name),
                is_active=True,
                created_at=_utcnow(),
                updated_at=_utcnow(),
            )
            session.add(user)
            try:
                session.flush()
            except IntegrityError:
                return None
            return self._user_dict(user)

    def get_user_by_email_sync(self, email: str) -> dict[str, Any] | None:
        self.require_database()
        normalized = email.strip().lower()
        with self.database.session() as session:
            user = session.scalars(select(User).where(func.lower(User.email) == normalized)).first()
            if user is None:
                return None
            data = self._user_dict(user)
            data["password_hash"] = user.password_hash
            return data

    def get_user_by_id_sync(self, user_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            user = session.get(User, user_id)
            return self._user_dict(user) if user is not None else None

    def update_user_profile_sync(self, user_id: int, display_name: str | None) -> dict[str, Any] | None:
        self.require_database()
        with self.database.session() as session:
            user = session.get(User, user_id)
            if user is None:
                return None
            if display_name is not None:
                user.display_name = _clean(display_name)
            user.updated_at = _utcnow()
            session.flush()
            return self._user_dict(user)

    @staticmethod
    def _paper_dict(paper: Paper) -> dict[str, Any]:
        authors = []
        for item in paper.authors_json or []:
            if isinstance(item, dict) and item.get("name"):
                authors.append({"name": item.get("name"), "affiliation": item.get("affiliation")})
        return {
            "id": paper.id,
            "doi": paper.doi,
            "openalex_id": paper.openalex_id,
            "pmid": paper.pmid,
            "arxiv_id": paper.arxiv_id,
            "title": paper.title,
            "authors": authors,
            "journal": paper.journal,
            "year": paper.year,
            "abstract": paper.abstract,
            "is_oa": paper.is_oa,
            "oa_status": paper.oa_status,
            "document_type": paper.document_type,
            "language": paper.language,
            "created_at": _iso(paper.created_at),
            "updated_at": _iso(paper.updated_at),
        }

    def find_paper_by_doi_sync(self, doi: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        clean = _clean_doi(doi)
        if not clean:
            return None
        with self.database.session() as session:
            paper = session.scalars(select(Paper).where(func.lower(Paper.doi) == clean)).first()
            return self._paper_dict(paper) if paper is not None else None

    def _collection_dict(self, collection: UserCollection, favorite_count: int = 0) -> dict[str, Any]:
        return {
            "id": collection.id,
            "name": collection.name,
            "description": collection.description,
            "favorite_count": favorite_count,
            "created_at": _iso(collection.created_at),
            "updated_at": _iso(collection.updated_at),
        }

    def list_collections_sync(self, user_id: int) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            rows = session.scalars(
                select(UserCollection).where(UserCollection.user_id == user_id).order_by(UserCollection.created_at.asc())
            ).all()
            counts: dict[int, int] = {}
            for fav in session.scalars(select(UserFavorite).where(UserFavorite.user_id == user_id)).all():
                if fav.collection_id is not None:
                    counts[fav.collection_id] = counts.get(fav.collection_id, 0) + 1
            return [self._collection_dict(row, counts.get(row.id, 0)) for row in rows]

    def create_collection_sync(self, user_id: int, name: str, description: str | None = None) -> dict[str, Any] | None:
        self.require_database()
        clean_name = _clean(name)
        if not clean_name or len(clean_name) > 80:
            raise ValueError("分类名称不能为空且不超过 80 个字符。")
        with self.database.session() as session:
            existing = session.scalars(
                select(UserCollection).where(
                    UserCollection.user_id == user_id,
                    func.lower(UserCollection.name) == clean_name.lower(),
                )
            ).first()
            if existing is not None:
                return None
            row = UserCollection(
                user_id=user_id,
                name=clean_name,
                description=_clean(description),
                created_at=_utcnow(),
                updated_at=_utcnow(),
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError:
                return None
            return self._collection_dict(row, 0)

    def _owned_collection(self, session: Any, user_id: int, collection_id: int) -> UserCollection | None:
        return session.scalars(
            select(UserCollection).where(UserCollection.id == collection_id, UserCollection.user_id == user_id)
        ).first()

    def update_collection_sync(self, user_id: int, collection_id: int, name: str | None = None, description: str | None = None) -> dict[str, Any] | None:
        self.require_database()
        with self.database.session() as session:
            row = self._owned_collection(session, user_id, collection_id)
            if row is None:
                return None
            if name is not None:
                clean_name = _clean(name)
                if not clean_name or len(clean_name) > 80:
                    raise ValueError("分类名称不能为空且不超过 80 个字符。")
                duplicate = session.scalars(
                    select(UserCollection).where(
                        UserCollection.user_id == user_id,
                        func.lower(UserCollection.name) == clean_name.lower(),
                        UserCollection.id != collection_id,
                    )
                ).first()
                if duplicate is not None:
                    return None
                row.name = clean_name
            if description is not None:
                row.description = _clean(description)
            row.updated_at = _utcnow()
            session.flush()
            count = len(session.scalars(select(UserFavorite).where(UserFavorite.user_id == user_id, UserFavorite.collection_id == collection_id)).all())
            return self._collection_dict(row, count)

    def delete_collection_sync(self, user_id: int, collection_id: int) -> bool:
        self.require_database()
        with self.database.session() as session:
            row = self._owned_collection(session, user_id, collection_id)
            if row is None:
                return False
            # Explicitly detach favorites first (works on SQLite too where FK actions may vary).
            favorites = session.scalars(
                select(UserFavorite).where(UserFavorite.user_id == user_id, UserFavorite.collection_id == collection_id)
            ).all()
            for fav in favorites:
                fav.collection_id = None
                fav.updated_at = _utcnow()
            session.delete(row)
            session.flush()
            return True

    def _favorite_dict(
        self,
        fav: UserFavorite,
        paper: Paper,
        collection: UserCollection | None,
        note: UserNote | None,
    ) -> dict[str, Any]:
        return {
            "id": fav.id,
            "paper_id": paper.id,
            "collection_id": fav.collection_id,
            "collection_name": collection.name if collection is not None else None,
            "reading_status": fav.reading_status,
            "created_at": _iso(fav.created_at),
            "updated_at": _iso(fav.updated_at),
            "paper": self._paper_dict(paper),
            "note": {
                "id": note.id,
                "content": note.content,
                "updated_at": _iso(note.updated_at),
            }
            if note is not None
            else None,
        }

    def list_favorites_sync(
        self,
        user_id: int,
        *,
        collection_id: int | None = None,
        reading_status: str | None = None,
    ) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            query = select(UserFavorite).where(UserFavorite.user_id == user_id)
            if collection_id is not None:
                if collection_id == 0:
                    query = query.where(UserFavorite.collection_id.is_(None))
                else:
                    query = query.where(UserFavorite.collection_id == collection_id)
            if reading_status:
                query = query.where(UserFavorite.reading_status == reading_status)
            favorites = session.scalars(query.order_by(UserFavorite.updated_at.desc(), UserFavorite.id.desc())).all()
            results: list[dict[str, Any]] = []
            for fav in favorites:
                paper = session.get(Paper, fav.paper_id)
                if paper is None:
                    continue
                collection = session.get(UserCollection, fav.collection_id) if fav.collection_id else None
                note = session.scalars(
                    select(UserNote).where(UserNote.user_id == user_id, UserNote.paper_id == fav.paper_id)
                ).first()
                results.append(self._favorite_dict(fav, paper, collection, note))
            return results

    def add_favorite_sync(
        self,
        user_id: int,
        paper_id: int,
        *,
        collection_id: int | None = None,
        reading_status: str = "unread",
    ) -> dict[str, Any] | None:
        self.require_database()
        if reading_status not in {"unread", "reading", "read", "key"}:
            raise ValueError("阅读状态仅支持 unread / reading / read / key。")
        with self.database.session() as session:
            if collection_id is not None and self._owned_collection(session, user_id, collection_id) is None:
                return None
            paper = session.get(Paper, paper_id)
            if paper is None:
                return None
            fav = session.scalars(
                select(UserFavorite).where(UserFavorite.user_id == user_id, UserFavorite.paper_id == paper_id)
            ).first()
            if fav is None:
                fav = UserFavorite(
                    user_id=user_id,
                    paper_id=paper_id,
                    collection_id=collection_id,
                    reading_status=reading_status,
                    created_at=_utcnow(),
                    updated_at=_utcnow(),
                )
                session.add(fav)
            else:
                if collection_id is not None:
                    fav.collection_id = collection_id
                fav.reading_status = reading_status
                fav.updated_at = _utcnow()
            try:
                session.flush()
            except IntegrityError:
                return None
            collection = session.get(UserCollection, fav.collection_id) if fav.collection_id else None
            note = session.scalars(
                select(UserNote).where(UserNote.user_id == user_id, UserNote.paper_id == paper_id)
            ).first()
            return self._favorite_dict(fav, paper, collection, note)

    def update_favorite_sync(
        self,
        user_id: int,
        favorite_id: int,
        *,
        collection_id: Any = "__unset__",
        reading_status: str | None = None,
    ) -> dict[str, Any] | None:
        self.require_database()
        if reading_status is not None and reading_status not in {"unread", "reading", "read", "key"}:
            raise ValueError("阅读状态仅支持 unread / reading / read / key。")
        with self.database.session() as session:
            fav = session.scalars(
                select(UserFavorite).where(UserFavorite.id == favorite_id, UserFavorite.user_id == user_id)
            ).first()
            if fav is None:
                return None
            if collection_id != "__unset__":
                if collection_id is None:
                    fav.collection_id = None
                else:
                    try:
                        cid = int(collection_id)
                    except (TypeError, ValueError):
                        raise ValueError("分类 ID 格式不正确。") from None
                    if self._owned_collection(session, user_id, cid) is None:
                        return None
                    fav.collection_id = cid
            if reading_status is not None:
                fav.reading_status = reading_status
            fav.updated_at = _utcnow()
            session.flush()
            paper = session.get(Paper, fav.paper_id)
            if paper is None:
                return None
            collection = session.get(UserCollection, fav.collection_id) if fav.collection_id else None
            note = session.scalars(
                select(UserNote).where(UserNote.user_id == user_id, UserNote.paper_id == fav.paper_id)
            ).first()
            return self._favorite_dict(fav, paper, collection, note)

    def delete_favorite_sync(self, user_id: int, favorite_id: int) -> bool:
        self.require_database()
        with self.database.session() as session:
            fav = session.scalars(
                select(UserFavorite).where(UserFavorite.id == favorite_id, UserFavorite.user_id == user_id)
            ).first()
            if fav is None:
                return False
            # Only the personal favorite row is removed; public papers/authors remain untouched.
            session.delete(fav)
            session.flush()
            return True

    def favorite_dois_sync(self, user_id: int) -> list[str]:
        self.require_database()
        with self.database.session() as session:
            rows = session.scalars(
                select(Paper.doi)
                .join(UserFavorite, UserFavorite.paper_id == Paper.id)
                .where(UserFavorite.user_id == user_id, Paper.doi.is_not(None))
            ).all()
            return sorted({str(d).lower() for d in rows if d})

    def _note_dict(self, note: UserNote, paper: Paper) -> dict[str, Any]:
        return {
            "id": note.id,
            "paper_id": paper.id,
            "content": note.content,
            "created_at": _iso(note.created_at),
            "updated_at": _iso(note.updated_at),
            "paper": self._paper_dict(paper),
        }

    def list_notes_sync(self, user_id: int) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            notes = session.scalars(
                select(UserNote).where(UserNote.user_id == user_id).order_by(UserNote.updated_at.desc(), UserNote.id.desc())
            ).all()
            result = []
            for note in notes:
                paper = session.get(Paper, note.paper_id)
                if paper is not None:
                    result.append(self._note_dict(note, paper))
            return result

    def upsert_note_sync(self, user_id: int, paper_id: int, content: str) -> dict[str, Any] | None:
        self.require_database()
        text = (content or "").strip()
        if len(text) > 10000:
            raise ValueError("笔记内容不能超过 10000 个字符。")
        if not text:
            raise ValueError("笔记内容不能为空。")
        with self.database.session() as session:
            paper = session.get(Paper, paper_id)
            if paper is None:
                return None
            note = session.scalars(
                select(UserNote).where(UserNote.user_id == user_id, UserNote.paper_id == paper_id)
            ).first()
            now = _utcnow()
            if note is None:
                note = UserNote(user_id=user_id, paper_id=paper_id, content=text, created_at=now, updated_at=now)
                session.add(note)
            else:
                note.content = text
                note.updated_at = now
            session.flush()
            return self._note_dict(note, paper)

    def update_note_sync(self, user_id: int, note_id: int, content: str) -> dict[str, Any] | None:
        self.require_database()
        text = (content or "").strip()
        if not text:
            raise ValueError("笔记内容不能为空。")
        if len(text) > 10000:
            raise ValueError("笔记内容不能超过 10000 个字符。")
        with self.database.session() as session:
            note = session.scalars(
                select(UserNote).where(UserNote.id == note_id, UserNote.user_id == user_id)
            ).first()
            if note is None:
                return None
            note.content = text
            note.updated_at = _utcnow()
            session.flush()
            paper = session.get(Paper, note.paper_id)
            return self._note_dict(note, paper) if paper is not None else None

    def delete_note_sync(self, user_id: int, note_id: int) -> bool:
        self.require_database()
        with self.database.session() as session:
            note = session.scalars(
                select(UserNote).where(UserNote.id == note_id, UserNote.user_id == user_id)
            ).first()
            if note is None:
                return False
            session.delete(note)
            session.flush()
            return True

    def library_overview_sync(self, user_id: int) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            favorites = len(session.scalars(select(UserFavorite.id).where(UserFavorite.user_id == user_id)).all())
            collections = len(session.scalars(select(UserCollection.id).where(UserCollection.user_id == user_id)).all())
            notes = len(session.scalars(select(UserNote.id).where(UserNote.user_id == user_id)).all())
            history = len(session.scalars(select(SearchHistory.id).where(SearchHistory.user_id == user_id)).all())
            return {
                "favorites": favorites,
                "collections": collections,
                "notes": notes,
                "history": history,
            }

    def get_paper_db_counts_sync(self, doi: str | None = None) -> dict[str, int]:
        """Read-only helper used by tests/quality reports; never exposed as private user data."""

        self.require_database()
        with self.database.session() as session:
            tables = {
                "papers": Paper,
                "authors": Author,
                "paper_authors": PaperAuthor,
                "references": Reference,
                "citations": Citation,
                "paper_citation_metrics": PaperCitationMetric,
                "source_records": SourceRecord,
                "users": User,
                "user_collections": UserCollection,
                "user_favorites": UserFavorite,
                "user_notes": UserNote,
                "search_history": SearchHistory,
                "author_affiliations": AuthorAffiliation,
            }
            return {name: int(session.scalar(select(func.count()).select_from(model)) or 0) for name, model in tables.items()}