from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

from sqlalchemy import Text, and_, cast, func, or_, select
from starlette.concurrency import run_in_threadpool

from app.errors import AuthenticationError, InvalidSearchQueryError
from app.database import Paper, PaperFulltext, PaperPage, PaperSection, UserFavorite
from app.services.labels import normalize_document_type
from app.services.phase5_store import Phase5Store, paper_to_dict

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._-]*|[\u3400-\u4dbf\u4e00-\u9fff]+")


def normalize_search_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").strip().lower()


def tokenize_fulltext_query(q: str) -> list[str]:
    text = normalize_search_text(q)
    if not text:
        return []
    tokens: list[str] = []
    for part in TOKEN_RE.findall(text):
        if CJK_RE.fullmatch(part):
            if len(part) <= 2:
                if part not in tokens:
                    tokens.append(part)
            else:
                for index in range(len(part) - 1):
                    bigram = part[index : index + 2]
                    if bigram not in tokens:
                        tokens.append(bigram)
        else:
            cleaned = part.strip("._-")
            if len(cleaned) >= 2 or cleaned.isdigit():
                if cleaned not in tokens:
                    tokens.append(cleaned)
    return tokens[:12]


def _like_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _count_occurrences(haystack: str, needle: str) -> int:
    if not needle:
        return 0
    count = 0
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            break
        count += 1
        start = idx + max(1, len(needle))
        if count >= 50:
            break
    return count


def build_snippet(text: str, tokens: list[str], *, before: int = 140, after: int = 300) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if not cleaned:
        return ""
    lower = cleaned.lower()
    positions = [lower.find(token) for token in tokens if token and lower.find(token) >= 0]
    if not positions:
        return cleaned[:before + after] + ("…" if len(cleaned) > before + after else "")
    pos = min(positions)
    start = max(0, pos - before)
    end = min(len(cleaned), pos + after)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(cleaned) else ""
    return f"{prefix}{cleaned[start:end]}{suffix}"


class FulltextSearchService:
    """Full-text search over extracted PDF pages + metadata-only search mode."""

    def __init__(self, store: Phase5Store) -> None:
        self.store = store

    async def search(
        self,
        *,
        q: str = "",
        doi: str | None = None,
        title: str | None = None,
        author: str | None = None,
        section: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        doc_type: str | None = None,
        favorites_only: bool = False,
        user_id: int | None = None,
        scope: str = "fulltext",
        page: int = 1,
        page_size: int = 10,
    ) -> dict[str, Any]:
        self.store.require_database()
        scope = (scope or "fulltext").strip().lower()
        if scope not in {"fulltext", "metadata"}:
            raise InvalidSearchQueryError("全文检索范围仅支持 fulltext（已提取全文）或 metadata（仅元数据）。")
        q = (q or "").strip()
        if len(q) > 200:
            raise InvalidSearchQueryError("全文检索关键词不能超过 200 个字符。")
        doi_clean = (doi or "").strip().lower()
        if doi_clean.startswith("https://doi.org/"):
            doi_clean = doi_clean[len("https://doi.org/"):]
        if doi_clean.startswith("http://doi.org/"):
            doi_clean = doi_clean[len("http://doi.org/"):]
        title_clean = (title or "").strip()
        author_clean = (author or "").strip()
        section_clean = (section or "").strip()
        doc_type_clean: list[str] | None = None
        if doc_type:
            normalized = normalize_document_type(doc_type)
            if normalized in {"unknown", "other"}:
                raise InvalidSearchQueryError("不支持的文献类型筛选值。")
            doc_type_clean = sorted({doc_type.strip().lower(), normalized})
        if year_from is not None and year_to is not None and year_from > year_to:
            raise InvalidSearchQueryError("起始年份不能大于结束年份。")
        if not any([q, doi_clean, title_clean, author_clean, section_clean, year_from is not None, year_to is not None, doc_type_clean, favorites_only]):
            raise InvalidSearchQueryError("请至少输入全文关键词、DOI、标题、作者、章节或其他筛选条件。")
        if favorites_only and user_id is None:
            raise AuthenticationError("使用“只搜索我的收藏”需要先登录。")
        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size or 10), 50))
        if scope == "metadata":
            return await run_in_threadpool(
                self._search_metadata_sync,
                q=q, doi=doi_clean, title=title_clean, author=author_clean,
                year_from=year_from, year_to=year_to, doc_type=doc_type_clean,
                favorites_only=favorites_only, user_id=user_id, page=page, page_size=page_size,
            )
        return await run_in_threadpool(
            self._search_fulltext_sync,
            q=q, doi=doi_clean, title=title_clean, author=author_clean, section=section_clean,
            year_from=year_from, year_to=year_to, doc_type=doc_type_clean,
            favorites_only=favorites_only, user_id=user_id, page=page, page_size=page_size,
        )

    def _base_filters(
        self,
        *,
        doi: str,
        title: str,
        author: str,
        year_from: int | None,
        year_to: int | None,
        doc_type: list[str] | None,
        favorites_only: bool,
        user_id: int | None,
    ) -> list[Any]:
        clauses: list[Any] = []
        if doi:
            clauses.append(func.lower(Paper.doi) == doi)
        if title:
            clauses.append(func.lower(Paper.title).like(_like_pattern(title.lower())))
        if author:
            author_text = func.lower(cast(Paper.authors_json, Text))
            clauses.append(author_text.like(_like_pattern(author.lower())))
        if year_from is not None:
            clauses.append(Paper.year.is_not(None))
            clauses.append(Paper.year >= int(year_from))
        if year_to is not None:
            clauses.append(Paper.year.is_not(None))
            clauses.append(Paper.year <= int(year_to))
        if doc_type:
            clauses.append(func.lower(func.coalesce(Paper.document_type, "")).in_([d.lower() for d in doc_type]))
        return clauses

    def _search_fulltext_sync(
        self,
        *,
        q: str,
        doi: str,
        title: str,
        author: str,
        section: str,
        year_from: int | None,
        year_to: int | None,
        doc_type: list[str] | None,
        favorites_only: bool,
        user_id: int | None,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        tokens = tokenize_fulltext_query(q)
        limit = max(10, int(self.store.settings.fulltext_search_candidate_limit))
        with self.store.database.session() as session:
            dialect = session.bind.dialect.name if session.bind is not None else ""
            stmt = (
                select(PaperPage, PaperFulltext, Paper)
                .join(PaperFulltext, PaperFulltext.id == PaperPage.fulltext_id)
                .join(Paper, Paper.id == PaperPage.paper_id)
                .where(PaperFulltext.status == "ready")
            )
            for clause in self._base_filters(
                doi=doi, title=title, author=author, year_from=year_from, year_to=year_to,
                doc_type=doc_type, favorites_only=favorites_only, user_id=user_id,
            ):
                stmt = stmt.where(clause)
            if favorites_only and user_id is not None:
                stmt = stmt.join(UserFavorite, and_(UserFavorite.paper_id == Paper.id, UserFavorite.user_id == user_id))
            if section:
                sec_pat = _like_pattern(section.lower())
                sec_exists = (
                    select(PaperSection.id)
                    .where(
                        PaperSection.fulltext_id == PaperPage.fulltext_id,
                        PaperPage.page_number >= PaperSection.start_page,
                        PaperPage.page_number <= PaperSection.end_page,
                        or_(
                            func.lower(PaperSection.section_name).like(sec_pat),
                            func.lower(PaperSection.section_type).like(sec_pat),
                        ),
                    )
                    .exists()
                )
                stmt = stmt.where(sec_exists)
            if tokens:
                fallback = and_(*[func.lower(PaperPage.text).like(_like_pattern(token)) for token in tokens])
                if dialect == "postgresql":
                    # Uses expression GIN index ix_paper_pages_fts_gin created in migration 0002.
                    fts = func.to_tsvector("simple", PaperPage.text).bool_op("@@")(func.plainto_tsquery("simple", q))
                    stmt = stmt.where(or_(fts, fallback))
                else:
                    stmt = stmt.where(fallback)
            stmt = stmt.order_by(PaperPage.paper_id.asc(), PaperPage.page_number.asc()).limit(limit + 1)
            rows = session.execute(stmt).all()
            truncated = len(rows) > limit
            rows = rows[:limit]
            fulltext_ids = {row[0].fulltext_id for row in rows}
            section_map: dict[int, list[PaperSection]] = {}
            if fulltext_ids:
                for sec in session.scalars(select(PaperSection).where(PaperSection.fulltext_id.in_(fulltext_ids))).all():
                    section_map.setdefault(sec.fulltext_id, []).append(sec)
            metrics = self.store.fulltext_index_stats_sync() if not rows else None

            ranked: list[dict[str, Any]] = []
            for page_row, ft_row, paper_row in rows:
                text = page_row.text or ""
                lower = text.lower()
                if tokens:
                    counts = {token: _count_occurrences(lower, token) for token in tokens}
                    if q and all(count == 0 for count in counts.values()):
                        continue
                    score = sum(count * max(1, min(len(token), 12)) for token, count in counts.items())
                    phrase = normalize_search_text(q)
                    if phrase and len(phrase) >= 2 and phrase in lower:
                        score += 6
                    matched_terms = [token for token, count in counts.items() if count > 0]
                else:
                    score = 1.0
                    matched_terms = []
                sec_name = ""
                for sec in section_map.get(ft_row.id, []):
                    if sec.start_page <= page_row.page_number <= sec.end_page:
                        sec_name = sec.section_name
                        break
                snippet = build_snippet(text, tokens) if tokens else re.sub(r"\s+", " ", text[:360]).strip()
                ranked.append(
                    {
                        "result_scope": "fulltext",
                        "searched_fulltext": True,
                        "paper_id": paper_row.id,
                        "title": paper_row.title or "标题暂缺",
                        "authors": paper_to_dict(paper_row)["authors"],
                        "journal": paper_row.journal,
                        "year": paper_row.year,
                        "doi": paper_row.doi,
                        "document_type": paper_row.document_type,
                        "page_number": page_row.page_number,
                        "section_name": sec_name or "正文",
                        "snippet": snippet,
                        "matched_terms": matched_terms,
                        "match_score": round(float(score), 3),
                        "source_provider": ft_row.source_provider,
                        "pdf_version": ft_row.pdf_version,
                        "fulltext_id": ft_row.id,
                        "fulltext_status": ft_row.status,
                        "ocr_status": ft_row.ocr_status,
                        "reader_url": f"/reader/{paper_row.id}?page={page_row.page_number}" + (f"&q={q}" if q else ""),
                    }
                )
            ranked.sort(key=lambda item: (-item["match_score"], -(item["year"] or 0), item["paper_id"], item["page_number"]))
            total = len(ranked)
            total_pages = max(1, math.ceil(total / page_size)) if total else 0
            start = (page - 1) * page_size
            results = ranked[start : start + page_size]
            stats = metrics or self.store.fulltext_index_stats_sync()
            matched_papers = len({item["paper_id"] for item in ranked})
            return {
                "scope": "fulltext",
                "query": q,
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": total_pages,
                "results": results,
                "coverage": {
                    "scope": "fulltext",
                    "searched_fulltext": True,
                    "indexed_papers": stats.get("indexed_papers", 0),
                    "indexed_pages": stats.get("pages", 0),
                    "indexed_sections": stats.get("sections", 0),
                    "needs_ocr_fulltexts": stats.get("needs_ocr", 0),
                    "matched_papers": matched_papers,
                    "matched_pages": total,
                    "candidate_limit": limit,
                    "candidate_truncated": truncated,
                    "total_is_index_corpus_count": True,
                    "note": (
                        "仅搜索 PaperFind 已成功提取全文并建立索引的论文页面；"
                        "统计不是全球论文总量。扫描版/无文本层 PDF 会标记为需要 OCR，不参与全文检索。"
                    ),
                },
            }

    def _search_metadata_sync(
        self,
        *,
        q: str,
        doi: str,
        title: str,
        author: str,
        year_from: int | None,
        year_to: int | None,
        doc_type: list[str] | None,
        favorites_only: bool,
        user_id: int | None,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        tokens = tokenize_fulltext_query(q)
        limit = max(50, int(self.store.settings.fulltext_search_candidate_limit))
        with self.store.database.session() as session:
            stmt = select(Paper)
            for clause in self._base_filters(
                doi=doi, title=title, author=author, year_from=year_from, year_to=year_to,
                doc_type=doc_type, favorites_only=favorites_only, user_id=user_id,
            ):
                stmt = stmt.where(clause)
            if favorites_only and user_id is not None:
                stmt = stmt.join(UserFavorite, and_(UserFavorite.paper_id == Paper.id, UserFavorite.user_id == user_id))
            if tokens:
                token_clauses = []
                title_col = func.lower(func.coalesce(Paper.title, ""))
                abstract_col = func.lower(func.coalesce(Paper.abstract, ""))
                author_col = func.lower(cast(Paper.authors_json, Text))
                journal_col = func.lower(func.coalesce(Paper.journal, ""))
                doi_col = func.lower(func.coalesce(Paper.doi, ""))
                for token in tokens:
                    pat = _like_pattern(token)
                    token_clauses.append(or_(title_col.like(pat), abstract_col.like(pat), author_col.like(pat), journal_col.like(pat), doi_col.like(pat)))
                stmt = stmt.where(and_(*token_clauses))
            stmt = stmt.order_by(Paper.year.desc().nullslast(), Paper.id.desc()).limit(limit + 1)
            rows = session.scalars(stmt).all()
            truncated = len(rows) > limit
            rows = rows[:limit]
            ft_map: dict[int, dict[str, Any]] = {}
            if rows:
                ft_rows = session.scalars(
                    select(PaperFulltext).where(PaperFulltext.paper_id.in_([p.id for p in rows])).order_by(PaperFulltext.updated_at.desc())
                ).all()
                for ft in ft_rows:
                    ft_map.setdefault(ft.paper_id, {"status": ft.status, "ocr_status": ft.ocr_status, "id": ft.id, "page_count": ft.page_count})
        ranked = []
        for paper in rows:
            info = ft_map.get(paper.id)
            paper_dict = paper_to_dict(paper)
            abstract = paper.abstract or ""
            snippet = build_snippet(abstract or paper.title or "", tokens) or (paper.title or "")[:360]
            if info and info["status"] == "ready":
                indexed = True
                ft_status = "ready"
                scope_note = "本条按论文元数据匹配（未搜索正文）；该论文已有全文索引，可切换到“全文内容”范围检索正文。"
            elif info and info["status"] == "needs_ocr":
                indexed = False
                ft_status = "needs_ocr"
                scope_note = "本条按论文元数据匹配；该论文 PDF 需要 OCR，尚未建立全文索引。"
            else:
                indexed = False
                ft_status = "not_indexed"
                scope_note = "本条按论文元数据匹配（仅元数据，未搜索正文）；该论文尚未提取全文。"
            ranked.append(
                {
                    "result_scope": "metadata_only",
                    "searched_fulltext": False,
                    "paper_id": paper.id,
                    "title": paper.title or "标题暂缺",
                    "authors": paper_dict["authors"],
                    "journal": paper.journal,
                    "year": paper.year,
                    "doi": paper.doi,
                    "document_type": paper.document_type,
                    "page_number": None,
                    "section_name": None,
                    "snippet": snippet,
                    "matched_terms": tokens,
                    "match_score": 1.0,
                    "source_provider": None,
                    "pdf_version": None,
                    "fulltext_id": info["id"] if info else None,
                    "fulltext_indexed": indexed,
                    "fulltext_status": ft_status,
                    "ocr_status": info["ocr_status"] if info else "not_available",
                    "scope_note": scope_note,
                    "reader_url": f"/reader/{paper.id}",
                }
            )
        total = len(ranked)
        total_pages = max(1, math.ceil(total / page_size)) if total else 0
        start = (page - 1) * page_size
        results = ranked[start : start + page_size]
        stats = self.store.fulltext_index_stats_sync()
        return {
            "scope": "metadata",
            "query": q,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "results": results,
            "coverage": {
                "scope": "metadata",
                "searched_fulltext": False,
                "indexed_papers": stats.get("indexed_papers", 0),
                "candidate_limit": limit,
                "candidate_truncated": truncated,
                "total_is_index_corpus_count": True,
                "note": "当前为“仅元数据”检索：只匹配 PaperFind 已保存的论文元数据（标题、摘要、作者、期刊、DOI），未搜索 PDF 正文；不代表全球论文总量。",
            },
        }