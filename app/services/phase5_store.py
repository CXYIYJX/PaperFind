from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select

from app.config import Settings
from app.database import (
    Database,
    FulltextJob,
    Paper,
    PaperAnalysis,
    PaperChunk,
    PaperFulltext,
    PaperPage,
    PaperSection,
    ReadingProgress,
    UserCollection,
    UserFavorite,
    UserNote,
)
from app.errors import DatabaseUnavailableError


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def hash_source_url(url: str | None) -> str:
    return hashlib.sha256((url or "unknown-source").strip().encode("utf-8")).hexdigest()


def paper_to_dict(paper: Paper) -> dict[str, Any]:
    authors = []
    for item in paper.authors_json or []:
        if isinstance(item, dict):
            name = item.get("name")
            if name:
                authors.append({"name": name, "openalex_id": item.get("openalex_id"), "orcid": item.get("orcid"), "affiliation": item.get("affiliation")})
        elif isinstance(item, str) and item.strip():
            authors.append({"name": item.strip()})
    return {
        "id": paper.id,
        "doi": paper.doi,
        "openalex_id": paper.openalex_id,
        "pmid": paper.pmid,
        "arxiv_id": paper.arxiv_id,
        "title": paper.title or "标题暂缺",
        "authors": authors,
        "journal": paper.journal,
        "year": paper.year,
        "abstract": paper.abstract,
        "is_oa": paper.is_oa,
        "oa_status": paper.oa_status,
        "document_type": paper.document_type,
        "language": paper.language,
        "metadata": paper.metadata_json or {},
        "created_at": _iso(paper.created_at),
        "updated_at": _iso(paper.updated_at),
    }


def job_to_dict(job: FulltextJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "paper_id": job.paper_id,
        "fulltext_id": job.fulltext_id,
        "status": job.status,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "progress": job.progress,
        "message": job.message,
        "error_message": job.error_message,
        "source_provider": job.source_provider,
        "pdf_version": job.pdf_version,
        "worker_id": job.worker_id,
        "logs": list(job.logs_json or []),
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
        "updated_at": _iso(job.updated_at),
    }


def fulltext_to_dict(ft: PaperFulltext, *, include_structured: bool = True) -> dict[str, Any]:
    return {
        "id": ft.id,
        "paper_id": ft.paper_id,
        "source_url": ft.source_url,
        "source_provider": ft.source_provider,
        "pdf_version": ft.pdf_version,
        "file_sha256": ft.file_sha256,
        "page_count": ft.page_count,
        "char_count": ft.char_count,
        "status": ft.status,
        "ocr_status": ft.ocr_status,
        "has_text_layer": bool(ft.has_text_layer),
        "parser_version": ft.parser_version,
        "error_message": ft.error_message,
        "structured": ft.structured_json if include_structured else None,
        "processed_at": _iso(ft.processed_at),
        "created_at": _iso(ft.created_at),
        "updated_at": _iso(ft.updated_at),
    }


def section_to_dict(sec: PaperSection) -> dict[str, Any]:
    return {
        "id": sec.id,
        "fulltext_id": sec.fulltext_id,
        "paper_id": sec.paper_id,
        "section_name": sec.section_name,
        "section_type": sec.section_type,
        "section_text": sec.section_text,
        "start_page": sec.start_page,
        "end_page": sec.end_page,
        "extraction_method": sec.extraction_method,
        "confidence": sec.confidence,
        "order_index": sec.order_index,
        "created_at": _iso(sec.created_at),
        "updated_at": _iso(sec.updated_at),
    }


def chunk_to_dict(chunk: PaperChunk) -> dict[str, Any]:
    return {
        "id": chunk.id,
        "fulltext_id": chunk.fulltext_id,
        "paper_id": chunk.paper_id,
        "chunk_index": chunk.chunk_index,
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "section_name": chunk.section_name,
        "text": chunk.text,
        "char_count": chunk.char_count,
    }


class Phase5Store:
    """Persistence for Phase 5: fulltext documents, jobs, chunks, progress and analyses."""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return self.database.configured

    def require_database(self) -> None:
        if not self.enabled:
            raise DatabaseUnavailableError("数据库尚未配置（缺少 DATABASE_URL），第五阶段功能暂不可用。")

    # ------------------------------------------------------------------
    # Papers / user state
    # ------------------------------------------------------------------
    def get_paper_sync(self, paper_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            paper = session.get(Paper, paper_id)
            return paper_to_dict(paper) if paper is not None else None

    def get_paper_by_doi_sync(self, doi: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        clean = (doi or "").strip().lower()
        if not clean:
            return None
        with self.database.session() as session:
            paper = session.scalars(select(Paper).where(func.lower(Paper.doi) == clean)).first()
            return paper_to_dict(paper) if paper is not None else None

    def get_papers_by_ids_sync(self, paper_ids: list[int]) -> list[dict[str, Any]]:
        if not self.enabled or not paper_ids:
            return []
        with self.database.session() as session:
            rows = session.scalars(select(Paper).where(Paper.id.in_(paper_ids))).all()
            by_id = {p.id: paper_to_dict(p) for p in rows}
            return [by_id[pid] for pid in paper_ids if pid in by_id]

    def get_favorite_papers_sync(self, user_id: int, collection_id: int | None = None) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            query = select(Paper).join(UserFavorite, UserFavorite.paper_id == Paper.id).where(UserFavorite.user_id == user_id)
            if collection_id is not None:
                if collection_id == 0:
                    query = query.where(UserFavorite.collection_id.is_(None))
                else:
                    owned = session.scalars(
                        select(UserCollection.id).where(UserCollection.id == collection_id, UserCollection.user_id == user_id)
                    ).first()
                    if owned is None:
                        return []
                    query = query.where(UserFavorite.collection_id == collection_id)
            rows = session.scalars(query.order_by(UserFavorite.updated_at.desc())).all()
            return [paper_to_dict(p) for p in rows]

    def get_reader_user_state_sync(self, user_id: int, paper_id: int) -> dict[str, Any]:
        if not self.enabled:
            return {"favorite_id": None, "note": None, "progress": None}
        with self.database.session() as session:
            fav = session.scalars(
                select(UserFavorite).where(UserFavorite.user_id == user_id, UserFavorite.paper_id == paper_id)
            ).first()
            note = session.scalars(
                select(UserNote).where(UserNote.user_id == user_id, UserNote.paper_id == paper_id)
            ).first()
            prog = session.scalars(
                select(ReadingProgress).where(ReadingProgress.user_id == user_id, ReadingProgress.paper_id == paper_id)
            ).first()
            return {
                "favorite_id": fav.id if fav else None,
                "favorite_reading_status": fav.reading_status if fav else None,
                "favorite_collection_id": fav.collection_id if fav else None,
                "note": {
                    "id": note.id,
                    "content": note.content,
                    "updated_at": _iso(note.updated_at),
                } if note else None,
                "progress": self._progress_dict(prog) if prog else None,
            }

    # ------------------------------------------------------------------
    # Reading progress
    # ------------------------------------------------------------------
    @staticmethod
    def _progress_dict(prog: ReadingProgress) -> dict[str, Any]:
        return {
            "paper_id": prog.paper_id,
            "current_page": prog.current_page,
            "total_pages": prog.total_pages,
            "progress_percent": prog.progress_percent,
            "reading_status": prog.reading_status,
            "last_read_at": _iso(prog.last_read_at),
            "updated_at": _iso(prog.updated_at),
        }

    def get_progress_sync(self, user_id: int, paper_id: int) -> dict[str, Any] | None:
        self.require_database()
        with self.database.session() as session:
            prog = session.scalars(
                select(ReadingProgress).where(ReadingProgress.user_id == user_id, ReadingProgress.paper_id == paper_id)
            ).first()
            return self._progress_dict(prog) if prog else None

    def upsert_progress_sync(
        self,
        user_id: int,
        paper_id: int,
        *,
        current_page: int,
        total_pages: int,
        progress_percent: float,
        reading_status: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        allowed = {"unread", "reading", "read", "key"}
        with self.database.session() as session:
            paper = session.get(Paper, paper_id)
            if paper is None:
                raise ValueError("论文不存在。")
            current_page = max(1, int(current_page))
            total_pages = max(1, int(total_pages))
            if current_page > total_pages:
                current_page = total_pages
            progress_percent = max(0.0, min(100.0, float(progress_percent)))
            if reading_status is not None and reading_status not in allowed:
                raise ValueError("阅读状态仅支持 unread / reading / read / key。")
            now = _utcnow()
            prog = session.scalars(
                select(ReadingProgress).where(ReadingProgress.user_id == user_id, ReadingProgress.paper_id == paper_id)
            ).first()
            if prog is None:
                prog = ReadingProgress(
                    user_id=user_id,
                    paper_id=paper_id,
                    current_page=current_page,
                    total_pages=total_pages,
                    progress_percent=progress_percent,
                    reading_status=reading_status or "reading",
                    last_read_at=now,
                    created_at=now,
                    updated_at=now,
                )
                session.add(prog)
            else:
                prog.current_page = current_page
                prog.total_pages = total_pages
                prog.progress_percent = progress_percent
                if reading_status is not None:
                    prog.reading_status = reading_status
                prog.last_read_at = now
                prog.updated_at = now
            # Keep favorite reading status consistent when a favorite exists.
            fav = session.scalars(
                select(UserFavorite).where(UserFavorite.user_id == user_id, UserFavorite.paper_id == paper_id)
            ).first()
            if fav is not None and reading_status is not None and reading_status in allowed:
                fav.reading_status = reading_status
                fav.updated_at = now
            session.flush()
            return self._progress_dict(prog)

    # ------------------------------------------------------------------
    # Fulltext documents
    # ------------------------------------------------------------------
    def get_fulltext_by_id_sync(self, fulltext_id: int) -> PaperFulltext | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            ft = session.get(PaperFulltext, fulltext_id)
            if ft is not None:
                session.expunge(ft)
            return ft

    def latest_fulltext_sync(self, paper_id: int, *, ready_only: bool = False) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            query = select(PaperFulltext).where(PaperFulltext.paper_id == paper_id)
            if ready_only:
                query = query.where(PaperFulltext.status == "ready")
            ft = session.scalars(query.order_by(PaperFulltext.updated_at.desc(), PaperFulltext.id.desc())).first()
            return fulltext_to_dict(ft) if ft is not None else None

    def find_ready_fulltext_sync(self, paper_id: int, source_url_hash: str | None = None, *, file_sha256: str | None = None) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            query = select(PaperFulltext).where(PaperFulltext.paper_id == paper_id, PaperFulltext.status == "ready")
            if source_url_hash:
                query = query.where(PaperFulltext.source_url_hash == source_url_hash)
            if file_sha256:
                query = query.where(PaperFulltext.file_sha256 == file_sha256)
            ft = session.scalars(query.order_by(PaperFulltext.updated_at.desc())).first()
            return fulltext_to_dict(ft) if ft is not None else None

    def save_fulltext_result_sync(
        self,
        paper_id: int,
        *,
        source_url: str | None,
        source_provider: str | None,
        pdf_version: str | None,
        result: Any,
    ) -> int:
        """Persist extraction output for one PDF source version; replaces pages/sections/chunks atomically."""
        self.require_database()
        source_hash = hash_source_url(source_url)
        now = _utcnow()
        with self.database.session() as session:
            paper = session.get(Paper, paper_id)
            if paper is None:
                raise ValueError("论文不存在。")
            ft = session.scalars(
                select(PaperFulltext).where(PaperFulltext.paper_id == paper_id, PaperFulltext.source_url_hash == source_hash)
            ).first()
            if ft is None:
                ft = PaperFulltext(
                    paper_id=paper_id,
                    source_url_hash=source_hash,
                    created_at=now,
                )
                session.add(ft)
                session.flush()
            # Remove previous pages/sections/chunks for this fulltext version (old extraction is replaced).
            for model in (PaperPage, PaperSection, PaperChunk):
                session.query(model).filter(model.fulltext_id == ft.id).delete(synchronize_session=False)
            ft.source_url = source_url
            ft.source_provider = source_provider
            ft.pdf_version = pdf_version
            ft.file_sha256 = getattr(result, "file_sha256", None)
            ft.page_count = int(getattr(result, "page_count", 0) or 0)
            ft.char_count = int(getattr(result, "char_count", 0) or 0)
            ft.status = str(getattr(result, "status", "failed"))
            ft.ocr_status = str(getattr(result, "ocr_status", "not_required"))
            ft.has_text_layer = bool(getattr(result, "has_text_layer", False))
            ft.parser_version = str(getattr(result, "parser_version", "phase5-pymupdf-1"))
            ft.error_message = getattr(result, "error_message", None)
            ft.structured_json = getattr(result, "structured", None) or None
            ft.processed_at = now if ft.status in {"ready", "needs_ocr"} else None
            ft.updated_at = now
            session.flush()
            if ft.status == "ready":
                for page in getattr(result, "pages", []) or []:
                    session.add(
                        PaperPage(
                            fulltext_id=ft.id,
                            paper_id=paper_id,
                            page_number=int(page["page_number"]),
                            text=page.get("text", ""),
                            char_count=int(page.get("char_count", len(page.get("text", "")))),
                            created_at=now,
                        )
                    )
                for sec in getattr(result, "sections", []) or []:
                    session.add(
                        PaperSection(
                            fulltext_id=ft.id,
                            paper_id=paper_id,
                            section_name=sec["section_name"],
                            section_type=sec["section_type"],
                            section_text=sec["section_text"],
                            start_page=int(sec["start_page"]),
                            end_page=int(sec["end_page"]),
                            extraction_method=sec.get("extraction_method", "pymupdf_heading_heuristic"),
                            confidence=float(sec.get("confidence", 0.6)),
                            order_index=int(sec.get("order_index", 0)),
                            created_at=now,
                            updated_at=now,
                        )
                    )
                for chunk in getattr(result, "chunks", []) or []:
                    session.add(
                        PaperChunk(
                            fulltext_id=ft.id,
                            paper_id=paper_id,
                            chunk_index=int(chunk["chunk_index"]),
                            page_start=int(chunk["page_start"]),
                            page_end=int(chunk["page_end"]),
                            section_name=chunk.get("section_name"),
                            text=chunk["text"],
                            char_count=int(chunk.get("char_count", len(chunk["text"]))),
                            created_at=now,
                        )
                    )
            session.flush()
            return ft.id

    def get_sections_sync(self, fulltext_id: int, *, include_text: bool = True) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            rows = session.scalars(
                select(PaperSection).where(PaperSection.fulltext_id == fulltext_id).order_by(PaperSection.order_index.asc(), PaperSection.id.asc())
            ).all()
            result = []
            for row in rows:
                item = section_to_dict(row)
                if not include_text:
                    item["section_text"] = ""
                result.append(item)
            return result

    def get_chunks_sync(self, paper_id: int, *, fulltext_id: int | None = None, limit: int = 500) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            if fulltext_id is None:
                ft = session.scalars(
                    select(PaperFulltext).where(PaperFulltext.paper_id == paper_id, PaperFulltext.status == "ready").order_by(PaperFulltext.updated_at.desc())
                ).first()
                if ft is None:
                    return []
                fulltext_id = ft.id
            rows = session.scalars(
                select(PaperChunk).where(PaperChunk.paper_id == paper_id, PaperChunk.fulltext_id == fulltext_id)
                .order_by(PaperChunk.chunk_index.asc()).limit(max(1, min(limit, 2000)))
            ).all()
            return [chunk_to_dict(row) for row in rows]

    def get_page_texts_sync(self, fulltext_id: int, pages: list[int] | None = None) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            query = select(PaperPage).where(PaperPage.fulltext_id == fulltext_id)
            if pages:
                query = query.where(PaperPage.page_number.in_(pages))
            rows = session.scalars(query.order_by(PaperPage.page_number.asc())).all()
            return [{"page_number": r.page_number, "text": r.text, "char_count": r.char_count} for r in rows]

    def get_fulltext_bundle_sync(self, paper_id: int, *, ready_only: bool = True, include_chunks: bool = False) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            paper = session.get(Paper, paper_id)
            if paper is None:
                return {"exists": False}
            query = select(PaperFulltext).where(PaperFulltext.paper_id == paper_id)
            if ready_only:
                query = query.where(PaperFulltext.status == "ready")
            ft = session.scalars(query.order_by(PaperFulltext.updated_at.desc(), PaperFulltext.id.desc())).first()
            if ft is None:
                return {"exists": True, "paper": paper_to_dict(paper), "fulltext": None, "sections": [], "chunks_count": 0}
            sections = session.scalars(
                select(PaperSection).where(PaperSection.fulltext_id == ft.id).order_by(PaperSection.order_index.asc())
            ).all()
            chunk_rows = session.scalars(
                select(PaperChunk).where(PaperChunk.fulltext_id == ft.id).order_by(PaperChunk.chunk_index.asc())
            ).all()
            payload: dict[str, Any] = {
                "exists": True,
                "paper": paper_to_dict(paper),
                "fulltext": fulltext_to_dict(ft),
                "sections": [section_to_dict(s) for s in sections],
                "chunks_count": len(chunk_rows),
            }
            if include_chunks:
                payload["chunks"] = [chunk_to_dict(c) for c in chunk_rows[:600]]
            return payload

    def fulltext_index_stats_sync(self) -> dict[str, int]:
        self.require_database()
        with self.database.session() as session:
            ready = int(session.scalar(select(func.count()).select_from(PaperFulltext).where(PaperFulltext.status == "ready")) or 0)
            needs_ocr = int(session.scalar(select(func.count()).select_from(PaperFulltext).where(PaperFulltext.status == "needs_ocr")) or 0)
            failed = int(session.scalar(select(func.count()).select_from(PaperFulltext).where(PaperFulltext.status == "failed")) or 0)
            papers = int(session.scalar(select(func.count(func.distinct(PaperFulltext.paper_id))).where(PaperFulltext.status == "ready")) or 0)
            pages = int(session.scalar(select(func.count()).select_from(PaperPage)) or 0)
            sections = int(session.scalar(select(func.count()).select_from(PaperSection)) or 0)
            chunks = int(session.scalar(select(func.count()).select_from(PaperChunk)) or 0)
            queued = int(session.scalar(select(func.count()).select_from(FulltextJob).where(FulltextJob.status == "queued")) or 0)
            running = int(session.scalar(select(func.count()).select_from(FulltextJob).where(FulltextJob.status == "running")) or 0)
            return {
                "indexed_papers": papers,
                "pages": pages,
                "sections": sections,
                "chunks": chunks,
                "ready_fulltexts": ready,
                "needs_ocr": needs_ocr,
                "failed": failed,
                "queued_jobs": queued,
                "running_jobs": running,
            }

    # ------------------------------------------------------------------
    # Jobs
    # ------------------------------------------------------------------
    def active_job_for_paper_sync(self, paper_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            job = session.scalars(
                select(FulltextJob).where(FulltextJob.paper_id == paper_id, FulltextJob.status.in_(["queued", "running"]))
                .order_by(FulltextJob.created_at.desc())
            ).first()
            return job_to_dict(job) if job else None

    def latest_job_for_paper_sync(self, paper_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            job = session.scalars(
                select(FulltextJob).where(FulltextJob.paper_id == paper_id).order_by(FulltextJob.created_at.desc(), FulltextJob.id.desc())
            ).first()
            return job_to_dict(job) if job else None

    def create_job_sync(
        self,
        paper_id: int,
        *,
        source_url: str | None = None,
        source_provider: str | None = None,
        pdf_version: str | None = None,
        max_attempts: int = 3,
        message: str | None = None,
        status: str = "queued",
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            paper = session.get(Paper, paper_id)
            if paper is None:
                raise ValueError("论文不存在。")
            now = _utcnow()
            job = FulltextJob(
                paper_id=paper_id,
                status=status,
                attempts=0,
                max_attempts=max(1, int(max_attempts)),
                progress=0 if status == "queued" else 100,
                message=message or "任务已排队，等待后台 Worker 处理。",
                source_url=source_url,
                source_provider=source_provider,
                pdf_version=pdf_version,
                logs_json=[{"at": _iso(now), "level": "info", "message": message or "任务已创建并进入队列。"}],
                created_at=now,
                updated_at=now,
                finished_at=now if status in {"succeeded", "failed"} else None,
            )
            session.add(job)
            session.flush()
            return job_to_dict(job)

    def get_job_sync(self, job_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            job = session.get(FulltextJob, job_id)
            return job_to_dict(job) if job else None

    def claim_next_job_sync(self, worker_id: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            query = (
                select(FulltextJob)
                .where(FulltextJob.status == "queued", FulltextJob.attempts < FulltextJob.max_attempts)
                .order_by(FulltextJob.created_at.asc(), FulltextJob.id.asc())
                .limit(1)
            )
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect == "postgresql":
                query = query.with_for_update(skip_locked=True)
            job = session.scalars(query).first()
            if job is None:
                return None
            now = _utcnow()
            job.status = "running"
            job.attempts = int(job.attempts or 0) + 1
            job.worker_id = worker_id
            job.started_at = now
            job.finished_at = None
            job.updated_at = now
            job.progress = max(int(job.progress or 0), 10)
            job.message = f"Worker 已领取任务（第 {job.attempts}/{job.max_attempts} 次尝试）。"
            logs = list(job.logs_json or [])
            logs.append({"at": _iso(now), "level": "info", "message": job.message})
            job.logs_json = logs[-80:]
            session.flush()
            return job_to_dict(job)

    def update_job_sync(
        self,
        job_id: int,
        *,
        status: str | None = None,
        progress: int | None = None,
        message: str | None = None,
        error_message: str | None = None,
        fulltext_id: int | None = None,
        log_level: str = "info",
        log_message: str | None = None,
        finished: bool = False,
    ) -> dict[str, Any] | None:
        self.require_database()
        with self.database.session() as session:
            job = session.get(FulltextJob, job_id)
            if job is None:
                return None
            now = _utcnow()
            if status is not None:
                job.status = status
            if progress is not None:
                job.progress = max(0, min(100, int(progress)))
            if message is not None:
                job.message = message
            if error_message is not None:
                job.error_message = error_message
            if fulltext_id is not None:
                job.fulltext_id = fulltext_id
            if finished or status in {"succeeded", "failed"}:
                job.finished_at = now
            if log_message:
                logs = list(job.logs_json or [])
                logs.append({"at": _iso(now), "level": log_level, "message": log_message})
                job.logs_json = logs[-80:]
            job.updated_at = now
            session.flush()
            return job_to_dict(job)

    def recover_stale_jobs_sync(self, stale_seconds: int) -> int:
        """Requeue jobs stuck in running state after a crash/restart (multi-replica safe)."""
        if not self.enabled:
            return 0
        cutoff = _utcnow() - timedelta(seconds=max(30, int(stale_seconds)))
        with self.database.session() as session:
            rows = session.scalars(select(FulltextJob).where(FulltextJob.status == "running")).all()
            count = 0
            for job in rows:
                started = job.started_at or job.updated_at or job.created_at
                if started is not None and started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                if started is not None and started > cutoff:
                    continue
                count += 1
                logs = list(job.logs_json or [])
                if job.attempts >= job.max_attempts:
                    job.status = "failed"
                    job.error_message = "Worker 中断且已达到最大重试次数。"
                    job.message = "任务失败：Worker 中断或超时超过最大重试次数。"
                    job.finished_at = _utcnow()
                else:
                    job.status = "queued"
                    job.message = "Worker 中断，任务已重新排队等待重试。"
                    job.worker_id = None
                logs.append({"at": _iso(_utcnow()), "level": "warn", "message": "启动时检测到超时未完成任务：" + (job.message or "")})
                job.logs_json = logs[-80:]
                job.updated_at = _utcnow()
            session.flush()
            return count

    # ------------------------------------------------------------------
    # Analyses
    # ------------------------------------------------------------------
    def get_latest_analysis_sync(self, paper_id: int, analysis_type: str = "summary") -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            row = session.scalars(
                select(PaperAnalysis).where(PaperAnalysis.paper_id == paper_id, PaperAnalysis.analysis_type == analysis_type)
                .order_by(PaperAnalysis.updated_at.desc(), PaperAnalysis.id.desc())
            ).first()
            if row is None:
                return None
            return {
                "id": row.id,
                "paper_id": row.paper_id,
                "analysis_type": row.analysis_type,
                "model_name": row.model_name,
                "content": row.content_json or {},
                "source_fulltext_id": row.source_fulltext_id,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }

    def save_analysis_sync(
        self,
        paper_id: int,
        analysis_type: str,
        source_fulltext_id: int | None,
        model_name: str,
        content: dict[str, Any],
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            row = None
            if source_fulltext_id is not None:
                row = session.scalars(
                    select(PaperAnalysis).where(
                        PaperAnalysis.paper_id == paper_id,
                        PaperAnalysis.analysis_type == analysis_type,
                        PaperAnalysis.source_fulltext_id == source_fulltext_id,
                    )
                ).first()
            now = _utcnow()
            if row is None:
                row = PaperAnalysis(
                    paper_id=paper_id,
                    analysis_type=analysis_type,
                    source_fulltext_id=source_fulltext_id,
                    model_name=model_name,
                    content_json=content,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.model_name = model_name
                row.content_json = content
                row.updated_at = now
            session.flush()
            return {
                "id": row.id,
                "paper_id": row.paper_id,
                "analysis_type": row.analysis_type,
                "model_name": row.model_name,
                "content": row.content_json or {},
                "source_fulltext_id": row.source_fulltext_id,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }

    def get_ready_fulltext_ids_sync(self, paper_ids: list[int]) -> dict[int, dict[str, Any]]:
        if not self.enabled or not paper_ids:
            return {}
        with self.database.session() as session:
            rows = session.scalars(
                select(PaperFulltext).where(PaperFulltext.paper_id.in_(paper_ids), PaperFulltext.status == "ready")
                .order_by(PaperFulltext.updated_at.desc())
            ).all()
            result: dict[int, dict[str, Any]] = {}
            for ft in rows:
                if ft.paper_id not in result:
                    result[ft.paper_id] = fulltext_to_dict(ft)
            return result