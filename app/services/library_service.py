from __future__ import annotations

import json
import logging
import re
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.errors import DOINotFoundError, InvalidSearchQueryError, PaperFindError, ResourceNotFoundError
from app.services.persistence import PersistenceService, _clean_doi
from app.services.search_service import SearchService

logger = logging.getLogger(__name__)

READING_STATUS_LABELS = {
    "unread": "未阅读",
    "reading": "阅读中",
    "read": "已读",
    "key": "重点文献",
}


class LibraryService:
    def __init__(self, persistence: PersistenceService, search: SearchService) -> None:
        self.persistence = persistence
        self.search = search

    async def resolve_paper(self, raw_doi: str) -> dict[str, Any]:
        """Resolve a DOI to a persisted public paper row (no private user data)."""

        from app.services.doi import normalize_doi

        doi = normalize_doi(raw_doi)
        existing = await run_in_threadpool(self.persistence.find_paper_by_doi_sync, doi)
        if existing is not None:
            return existing
        response = await self.search.search(doi)
        await self.persistence.save_search_response(response)
        paper = await run_in_threadpool(self.persistence.find_paper_by_doi_sync, doi)
        if paper is None:
            raise DOINotFoundError(f"未查询到 DOI「{doi}」对应的论文，无法加入个人文献库。")
        return paper

    async def add_favorite(
        self,
        user_id: int,
        raw_doi: str,
        *,
        collection_id: int | None = None,
        reading_status: str = "unread",
    ) -> dict[str, Any]:
        paper = await self.resolve_paper(raw_doi)
        try:
            fav = await run_in_threadpool(
                self.persistence.add_favorite_sync,
                user_id,
                paper["id"],
                collection_id=collection_id,
                reading_status=reading_status,
            )
        except ValueError as exc:
            raise InvalidSearchQueryError(str(exc)) from exc
        if fav is None:
            raise ResourceNotFoundError("分类不存在，或无法添加该收藏。")
        await self.persistence.record_history(user_id, "doi", paper.get("doi") or raw_doi, 1)
        return fav

    async def update_favorite(
        self,
        user_id: int,
        favorite_id: int,
        *,
        collection_id: Any = "__unset__",
        reading_status: str | None = None,
    ) -> dict[str, Any]:
        try:
            fav = await run_in_threadpool(
                self.persistence.update_favorite_sync,
                user_id,
                favorite_id,
                collection_id=collection_id,
                reading_status=reading_status,
            )
        except ValueError as exc:
            raise InvalidSearchQueryError(str(exc)) from exc
        if fav is None:
            raise ResourceNotFoundError("收藏不存在，或无权修改该收藏。")
        return fav

    async def upsert_note(self, user_id: int, raw_doi: str, content: str) -> dict[str, Any]:
        paper = await self.resolve_paper(raw_doi)
        try:
            note = await run_in_threadpool(self.persistence.upsert_note_sync, user_id, paper["id"], content)
        except ValueError as exc:
            raise InvalidSearchQueryError(str(exc)) from exc
        if note is None:
            raise ResourceNotFoundError("论文不存在，无法保存笔记。")
        return note

    async def import_dois(
        self,
        user_id: int,
        raw_text: str | list[str] | None = None,
        *,
        dois: list[str] | None = None,
        collection_id: int | None = None,
    ) -> list[dict[str, Any]]:
        tokens: list[str] = []
        if isinstance(raw_text, list):
            tokens = [str(x).strip() for x in raw_text if str(x).strip()]
        elif isinstance(raw_text, str):
            tokens = [part for part in re.split(r"[\s,;]+", raw_text.strip()) if part]
        if dois:
            tokens.extend(str(x).strip() for x in dois if str(x).strip())
        # de-duplicate while preserving order
        seen: set[str] = set()
        ordered: list[str] = []
        for token in tokens:
            key = token.lower()
            if key not in seen:
                seen.add(key)
                ordered.append(token)
        if not ordered:
            raise InvalidSearchQueryError("请至少输入一个 DOI。")
        if len(ordered) > 20:
            raise InvalidSearchQueryError("一次最多导入 20 个 DOI，请分批导入。")

        results: list[dict[str, Any]] = []
        for token in ordered:
            try:
                clean = _clean_doi(token)
                if not clean:
                    raise InvalidSearchQueryError("DOI 格式为空或无法识别。")
                fav = await self.add_favorite(
                    user_id, clean, collection_id=collection_id, reading_status="unread"
                )
                paper = fav["paper"]
                results.append(
                    {
                        "input": token,
                        "doi": paper.get("doi"),
                        "status": "ok",
                        "message": "已加入收藏",
                        "favorite_id": fav.get("id"),
                        "title": paper.get("title"),
                    }
                )
            except PaperFindError as exc:
                results.append({"input": token, "doi": _clean_doi(token), "status": "error", "message": exc.message})
            except Exception as exc:  # noqa: BLE001
                logger.exception("Import DOI failed for %s", token)
                results.append({"input": token, "doi": _clean_doi(token), "status": "error", "message": f"导入失败：{type(exc).__name__}"})
        return results

    @staticmethod
    def _bibtex_escape(value: Any) -> str:
        text = str(value or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
        return " ".join(text.split())

    def _bisect_key(self, paper: dict[str, Any], index: int) -> str:
        authors = paper.get("authors") or []
        first = authors[0]["name"].split()[-1] if authors and authors[0].get("name") else "paper"
        first = re.sub(r"[^A-Za-z0-9]", "", first) or "paper"
        year = paper.get("year") or "n.d."
        doi_part = re.sub(r"[^A-Za-z0-9]", "", str(paper.get("doi") or ""))[:24]
        return f"{first}{year}{doi_part or index}"

    def _export_bibtex(self, favorites: list[dict[str, Any]]) -> str:
        lines: list[str] = []
        for index, fav in enumerate(favorites, start=1):
            paper = fav["paper"]
            authors = " and ".join(a.get("name", "") for a in (paper.get("authors") or []) if a.get("name"))
            fields = [
                f"  title = {{{self._bibtex_escape(paper.get('title'))}}}",
            ]
            if authors:
                fields.append(f"  author = {{{self._bibtex_escape(authors)}}}")
            if paper.get("journal"):
                fields.append(f"  journal = {{{self._bibtex_escape(paper.get('journal'))}}}")
            if paper.get("year"):
                fields.append(f"  year = {{{paper.get('year')}}}")
            if paper.get("doi"):
                fields.append(f"  doi = {{{paper.get('doi')}}}")
                fields.append(f"  url = {{https://doi.org/{paper.get('doi')}}}")
            if fav.get("note") and fav["note"].get("content"):
                fields.append(f"  note = {{{self._bibtex_escape(fav['note']['content'])}}}")
            key = self._bisect_key(paper, index)
            lines.append(f"@article{{{key},\n" + ",\n".join(fields) + "\n}\n")
        return "\n".join(lines).strip() + ("\n" if lines else "")

    def _export_ris(self, favorites: list[dict[str, Any]]) -> str:
        entries: list[str] = []
        for fav in favorites:
            paper = fav["paper"]
            lines = ["TY  - JOUR"]
            if paper.get("title"):
                lines.append(f"TI  - {paper['title']}")
            for author in paper.get("authors") or []:
                if author.get("name"):
                    lines.append(f"AU  - {author['name']}")
            if paper.get("journal"):
                lines.append(f"JO  - {paper['journal']}")
            if paper.get("year"):
                lines.append(f"PY  - {paper['year']}")
            if paper.get("doi"):
                lines.append(f"DO  - {paper['doi']}")
                lines.append(f"UR  - https://doi.org/{paper['doi']}")
            if fav.get("note") and fav["note"].get("content"):
                lines.append(f"N1  - {' '.join(fav['note']['content'].split())}")
            lines.append("ER  - ")
            entries.append("\n".join(lines))
        return "\n\n".join(entries) + ("\n" if entries else "")

    async def export_favorites(self, user_id: int, fmt: str = "bibtex", collection_id: int | None = None) -> tuple[str, str, str]:
        fmt = (fmt or "bibtex").strip().lower()
        if fmt not in {"bibtex", "ris", "json"}:
            raise InvalidSearchQueryError("导出格式仅支持 bibtex、ris 或 json。")
        favorites = await run_in_threadpool(
            self.persistence.list_favorites_sync, user_id, collection_id=collection_id, reading_status=None
        )
        if fmt == "bibtex":
            return self._export_bibtex(favorites), "application/x-bibtex; charset=utf-8", "paperfind-favorites.bib"
        if fmt == "ris":
            return self._export_ris(favorites), "application/x-research-info-systems; charset=utf-8", "paperfind-favorites.ris"
        payload = [
            {
                "reading_status": fav["reading_status"],
                "collection": fav.get("collection_name"),
                "paper": fav["paper"],
                "note": fav["note"]["content"] if fav.get("note") else None,
            }
            for fav in favorites
        ]
        return json.dumps(payload, ensure_ascii=False, indent=2), "application/json; charset=utf-8", "paperfind-favorites.json"