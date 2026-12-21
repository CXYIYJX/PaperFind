from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.errors import PaperFindError, ResourceNotFoundError
from app.security import PdfTokenSigner
from app.services.doi import normalize_doi
from app.services.persistence import PersistenceService
from app.services.phase5_store import Phase5Store, fulltext_to_dict
from app.services.search_service import SearchService

logger = logging.getLogger(__name__)


class ReaderService:
    """Resolves papers, verified PDF access and user reader state for /reader."""

    def __init__(
        self,
        store: Phase5Store,
        search: SearchService,
        persistence: PersistenceService,
        signer: PdfTokenSigner,
        settings: Settings,
    ) -> None:
        self.store = store
        self.search = search
        self.persistence = persistence
        self.signer = signer
        self.settings = settings

    async def resolve_paper(self, *, paper_id: int | None = None, doi: str | None = None) -> dict[str, Any]:
        self.store.require_database()
        if paper_id is not None:
            paper = await run_in_threadpool(self.store.get_paper_sync, int(paper_id))
            if paper is None:
                raise ResourceNotFoundError("论文不存在，无法打开阅读器。")
            return paper
        raw = (doi or "").strip()
        if not raw:
            raise ResourceNotFoundError("缺少论文标识，无法打开阅读器。")
        try:
            normalized = normalize_doi(raw)
        except PaperFindError:
            raise ResourceNotFoundError("论文 DOI 格式无效，无法打开阅读器。")
        paper = await run_in_threadpool(self.store.get_paper_by_doi_sync, normalized)
        if paper is not None:
            return paper
        response = await self.search.search(normalized)
        await self.persistence.save_search_response(response)
        paper = await run_in_threadpool(self.store.get_paper_by_doi_sync, normalized)
        if paper is None:
            raise ResourceNotFoundError("未能将该 DOI 解析为论文记录。")
        return paper

    async def build_bootstrap(
        self,
        *,
        paper_id: int | None = None,
        doi: str | None = None,
        token: str | None = None,
        user_id: int | None = None,
        requested_page: int | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        paper = await self.resolve_paper(paper_id=paper_id, doi=doi)
        pid = int(paper["id"])
        pdf: dict[str, Any] = {
            "available": False,
            "preview_path": None,
            "download_path": None,
            "source_provider": None,
            "pdf_version": None,
            "license": None,
            "message": None,
            "publisher_url": paper.get("metadata", {}).get("publisher_url") or (f"https://doi.org/{paper['doi']}" if paper.get("doi") else None),
            "access_options": None,
        }
        if token:
            # Signed URLs are only ever produced by PaperFind's own search/reader flows.
            original_url = self.signer.verify(token)  # raises PDFTokenError when invalid/expired
            if original_url:
                name = quote(paper.get("doi") or "paper", safe="")
                pdf.update(
                    {
                        "available": True,
                        "preview_path": f"/api/pdf/view?token={quote(token, safe='')}",
                        "download_path": f"/api/pdf/download?token={quote(token, safe='')}&name={name}",
                        "source_provider": "已签名的开放获取 PDF 代理",
                    }
                )
        elif paper.get("doi"):
            try:
                response = await self.search.search(paper["doi"])
                verified = next((c for c in (response.pdf_sources or []) if c.direct_access and c.pdf_url), None)
                if verified is not None:
                    fresh_token = self.signer.sign(verified.pdf_url)
                    name = quote(paper.get("doi") or "paper", safe="")
                    pdf.update(
                        {
                            "available": True,
                            "preview_path": f"/api/pdf/view?token={quote(fresh_token, safe='')}",
                            "download_path": f"/api/pdf/download?token={quote(fresh_token, safe='')}&name={name}",
                            "source_provider": verified.provider,
                            "pdf_version": verified.version_label or verified.version,
                            "license": verified.license,
                            "message": None,
                        }
                    )
                else:
                    pdf["message"] = response.fallback_message or "未找到已验证可访问的合法开放获取 PDF；本论文仅提供元数据与正规获取入口。"
                    if response.access_options is not None:
                        pdf["access_options"] = response.access_options.model_dump(mode="json")
            except PaperFindError as exc:
                pdf["message"] = f"暂时无法验证开放获取 PDF：{exc.message}"
            except Exception as exc:  # noqa: BLE001
                logger.warning("Reader PDF resolution failed: %s", type(exc).__name__)
                pdf["message"] = "暂时无法连接全文来源，请稍后重试或返回检索页重新检查全文。"
        else:
            pdf["message"] = "该论文缺少 DOI 且没有可用的已签名 PDF 链接，阅读器无法加载 PDF。"

        latest_ft = await run_in_threadpool(self.store.latest_fulltext_sync, pid, ready_only=False)
        latest_job = await run_in_threadpool(self.store.latest_job_for_paper_sync, pid)
        user_state: dict[str, Any] = {
            "authenticated": user_id is not None,
            "favorite_id": None,
            "note": None,
            "progress": None,
            "reading_status": None,
        }
        if user_id is not None:
            state = await run_in_threadpool(self.store.get_reader_user_state_sync, user_id, pid)
            user_state.update(state)
            user_state["authenticated"] = True
            user_state["reading_status"] = state.get("favorite_reading_status") or (state.get("progress") or {}).get("reading_status") or "unread"
        progress = user_state.get("progress") or {}
        desired_page = max(1, int(requested_page or progress.get("current_page") or 1))
        return {
            "paper": paper,
            "pdf": pdf,
            "fulltext": latest_ft,
            "latest_job": latest_job,
            "user": user_state,
            "desired_page": desired_page,
            "query": (query or "").strip()[:120] or None,
            "notice": "阅读进度、收藏、笔记与 AI 分析关联登录账户；未登录时仅可阅读已签名 PDF。",
        }