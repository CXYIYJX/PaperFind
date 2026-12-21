from __future__ import annotations

import asyncio
import logging
import socket
import uuid
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.errors import InvalidSearchQueryError, ResourceNotFoundError
from app.services.pdf_extractor import extract_pdf_document
from app.services.pdf_service import PdfService
from app.services.phase5_store import Phase5Store, hash_source_url
from app.services.search_service import SearchService

logger = logging.getLogger(__name__)


class FulltextQueue:
    """Durable PostgreSQL-backed full-text extraction queue.

    Job state, attempts, logs and progress live in ``fulltext_jobs`` so multiple web
    replicas can share the queue (PostgreSQL ``FOR UPDATE SKIP LOCKED`` claims one job
    atomically). The background loop only pulls work from the database; it keeps no
    authoritative state in process memory. A single replica still gets background
    processing without requiring a separate Railway worker service.
    """

    def __init__(
        self,
        store: Phase5Store,
        pdf_service: PdfService,
        search_service: SearchService,
        settings: Settings,
    ) -> None:
        self.store = store
        self.pdf_service = pdf_service
        self.search = search_service
        self.settings = settings
        self.worker_id = f"worker-{socket.gethostname()[:24]}-{uuid.uuid4().hex[:8]}"
        self._task: asyncio.Task[Any] | None = None
        self._stop = asyncio.Event()
        self.processed_count = 0
        self.failed_count = 0
        self.last_error: str | None = None

    # ------------------------------------------------------------------
    # Queue lifecycle
    # ------------------------------------------------------------------
    async def startup(self) -> None:
        if not self.store.enabled:
            return
        try:
            await run_in_threadpool(self.store.recover_stale_jobs_sync, self.settings.fulltext_job_timeout_seconds * 2)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Fulltext job recovery skipped: %s", type(exc).__name__)
        if not self.settings.fulltext_worker_enabled:
            return
        if self._task is None or self._task.done():
            self._stop = asyncio.Event()
            self._task = asyncio.create_task(self._loop(), name="paperfind-fulltext-worker")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    def status(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.settings.fulltext_worker_enabled),
            "running": bool(self._task is not None and not self._task.done()),
            "worker_id": self.worker_id,
            "poll_seconds": self.settings.fulltext_worker_poll_seconds,
            "max_attempts": self.settings.fulltext_job_max_attempts,
            "timeout_seconds": self.settings.fulltext_job_timeout_seconds,
            "processed_in_process": self.processed_count,
            "failed_in_process": self.failed_count,
            "last_error": self.last_error,
        }

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                processed = await self.process_next_job()
                if processed:
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("Fulltext worker loop error")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.settings.fulltext_worker_poll_seconds)
            except asyncio.TimeoutError:
                continue

    # ------------------------------------------------------------------
    # Enqueue
    # ------------------------------------------------------------------
    async def enqueue(
        self,
        paper_id: int,
        *,
        source_url: str | None = None,
        source_provider: str | None = None,
        pdf_version: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        self.store.require_database()
        paper = await run_in_threadpool(self.store.get_paper_sync, paper_id)
        if paper is None:
            raise ResourceNotFoundError("论文不存在，无法执行全文提取。")
        active = await run_in_threadpool(self.store.active_job_for_paper_sync, paper_id)
        if active is not None:
            return {"job": active, "deduplicated": True, "already_processed": False, "message": "该论文已有正在排队或处理中的全文提取任务。"}

        source_hash = hash_source_url(source_url) if source_url else None
        if not force:
            existing = await run_in_threadpool(self.store.find_ready_fulltext_sync, paper_id, source_hash)
            if existing is not None:
                # Reuse existing extraction for this source (or the latest ready version when no
                # explicit source URL was provided) to avoid parsing the same version repeatedly.
                job = await run_in_threadpool(
                    self.store.create_job_sync,
                    paper_id,
                    source_url=source_url,
                    source_provider=source_provider,
                    pdf_version=pdf_version,
                    max_attempts=self.settings.fulltext_job_max_attempts,
                    message="该 PDF 版本已完成全文提取，复用已有索引结果（如需重新解析请使用 force=true）。",
                    status="succeeded",
                )
                job = await run_in_threadpool(
                    self.store.update_job_sync, job["id"],
                    fulltext_id=existing["id"], progress=100, log_message="命中已完成的解析版本，跳过重复解析。",
                )
                return {"job": job, "deduplicated": True, "already_processed": True, "message": "该 PDF 版本已完成全文提取，无需重复解析。"}

        job = await run_in_threadpool(
            self.store.create_job_sync,
            paper_id,
            source_url=source_url,
            source_provider=source_provider,
            pdf_version=pdf_version,
            max_attempts=self.settings.fulltext_job_max_attempts,
            message="全文提取任务已进入队列，等待后台 Worker 处理。",
        )
        return {"job": job, "deduplicated": False, "already_processed": False, "message": "全文提取任务已进入队列。"}

    # ------------------------------------------------------------------
    # Worker processing
    # ------------------------------------------------------------------
    async def process_next_job(self) -> bool:
        job = await run_in_threadpool(self.store.claim_next_job_sync, self.worker_id)
        if job is None:
            return False
        await self.process_job(job)
        return True

    async def process_job(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = int(job["id"])
        paper_id = int(job["paper_id"])
        try:
            await run_in_threadpool(
                self.store.update_job_sync, job_id,
                progress=25, message="正在确定并下载已验证的开放获取 PDF。",
                log_message="开始解析：确定 PDF 来源并校验文件。",
            )
            paper = await run_in_threadpool(self.store.get_paper_sync, paper_id)
            if paper is None:
                raise ValueError("论文记录不存在。")
            source_url = job.get("source_url")
            source_provider = job.get("source_provider")
            pdf_version = job.get("pdf_version")
            if not source_url:
                doi = paper.get("doi")
                if not doi:
                    raise ValueError("论文缺少 DOI，无法自动定位开放获取 PDF。")
                response = await self.search.search(doi)
                verified = next(
                    (c for c in (response.pdf_sources or []) if c.direct_access and c.pdf_url),
                    None,
                )
                if verified is None:
                    raise ValueError(
                        "未找到已验证可访问的合法开放获取 PDF，无法提取全文。"
                        "这不代表全球不存在免费版本；请通过出版社或机构图书馆等正规渠道获取。"
                    )
                source_url = verified.pdf_url
                source_provider = verified.provider
                pdf_version = verified.version

            await run_in_threadpool(
                self.store.update_job_sync, job_id,
                progress=40, message="正在下载 PDF 并校验文件头（不保存原始 PDF 文件）。",
                log_message=f"PDF 来源：{source_provider or '已验证来源'}；版本：{pdf_version or '未标注'}。",
            )
            pdf_bytes = await asyncio.wait_for(
                self.pdf_service.fetch_verified_bytes(
                    source_url,
                    max_bytes=self.settings.fulltext_max_pdf_bytes,
                ),
                timeout=self.settings.fulltext_job_timeout_seconds,
            )
            await run_in_threadpool(
                self.store.update_job_sync, job_id,
                progress=58, message="PDF 下载完成，正在提取文本、章节与页码。",
                log_message=f"PDF 文件校验通过，大小 {len(pdf_bytes)} 字节；开始 PyMuPDF 文本提取。",
            )
            result = await asyncio.wait_for(
                run_in_threadpool(
                    extract_pdf_document,
                    pdf_bytes,
                    max_pages=self.settings.fulltext_max_pages,
                    paper_meta=paper,
                ),
                timeout=self.settings.fulltext_job_timeout_seconds,
            )
            fulltext_id = await run_in_threadpool(
                self.store.save_fulltext_result_sync,
                paper_id,
                source_url=source_url,
                source_provider=source_provider,
                pdf_version=pdf_version,
                result=result,
            )
            if result.status == "ready":
                self.processed_count += 1
                message = (
                    f"全文提取完成：{result.page_count} 页，{result.char_count} 字符，"
                    f"{len(result.sections)} 个章节，{len(result.chunks)} 个检索分块。"
                )
                if result.warnings:
                    message += " " + " ".join(result.warnings[:2])
                finished = await run_in_threadpool(
                    self.store.update_job_sync, job_id,
                    status="succeeded", progress=100, message=message,
                    fulltext_id=fulltext_id, log_message=message, finished=True,
                )
                return finished or {}
            if result.status == "needs_ocr":
                self.processed_count += 1
                message = result.error_message or "PDF 没有可用的文本层，需要 OCR，未建立全文索引。"
                finished = await run_in_threadpool(
                    self.store.update_job_sync, job_id,
                    status="succeeded", progress=100, message=message,
                    fulltext_id=fulltext_id, log_level="warn",
                    log_message="识别为扫描版/无文本层 PDF，标记 needs_ocr；第一版不执行 OCR。",
                    finished=True,
                )
                return finished or {}
            raise ValueError(result.error_message or "PDF 文本提取失败。")
        except Exception as exc:  # noqa: BLE001
            message = str(exc) if isinstance(exc, (ValueError,)) else f"{type(exc).__name__}: {exc}"
            if isinstance(exc, asyncio.TimeoutError):
                message = f"全文提取超时（超过 {self.settings.fulltext_job_timeout_seconds} 秒）。"
            self.last_error = message
            logger.warning("Fulltext job %s failed: %s", job_id, message)
            try:
                latest = await run_in_threadpool(self.store.get_job_sync, job_id) or job
                attempts = int(latest.get("attempts", 1))
                max_attempts = int(latest.get("max_attempts", 3))
                if attempts >= max_attempts:
                    self.failed_count += 1
                    failed = await run_in_threadpool(
                        self.store.update_job_sync, job_id,
                        status="failed", progress=100, message="全文提取失败，已达到最大重试次数。",
                        error_message=message, log_level="error",
                        log_message=f"第 {attempts}/{max_attempts} 次尝试失败：{message}；达到最大重试次数，任务终止。",
                        finished=True,
                    )
                    return failed or {}
                requeued = await run_in_threadpool(
                    self.store.update_job_sync, job_id,
                    status="queued", progress=10, message=f"第 {attempts}/{max_attempts} 次尝试失败，已重新排队等待重试。",
                    error_message=message, log_level="warn",
                    log_message=f"第 {attempts}/{max_attempts} 次尝试失败：{message}；已重新排队。",
                )
                return requeued or {}
            except Exception:  # noqa: BLE001
                logger.exception("Failed to update failed fulltext job %s", job_id)
                return job