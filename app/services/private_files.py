from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.database import (
    Database,
    FileAccessLog,
    PdfBlob,
    SharedPaper,
    SharingRequest,
    UserPdf,
)
from app.errors import (
    ConflictError,
    DatabaseUnavailableError,
    InvalidSearchQueryError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    UnsupportedFileError,
)
from app.security import FileAccessSigner
from app.services.access_control import sanitize_version_type
from app.services.doi import normalize_doi

ALLOWED_PDF_MIMES = {"application/pdf", "application/x-pdf"}
DANGEROUS_PDF_PATTERN = re.compile(rb"/(JavaScript|JS|Launch|EmbeddedFile|OpenAction)\b")
READING_STATUSES = {"unread", "reading", "read", "key"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def sanitize_filename(raw: str | None) -> str:
    name = (raw or "upload.pdf").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ord(ch) >= 32 and ch not in {'"', "'", ";", "\r", "\n"})
    name = name.strip().strip(".") or "upload.pdf"
    if len(name) > 180:
        stem, dot, ext = name.rpartition(".")
        name = (stem[:170] + dot + ext[:10]) if dot else name[:180]
    return name


def normalize_authors(raw: list[str] | str | None) -> list[str]:
    if raw is None:
        return []
    tokens: list[str]
    if isinstance(raw, str):
        tokens = re.split(r"[,;\n]+", raw)
    else:
        tokens = [str(item) for item in raw]
    cleaned: list[str] = []
    for token in tokens:
        name = " ".join(token.split()).strip()[:160]
        if name and name not in cleaned:
            cleaned.append(name)
        if len(cleaned) >= 50:
            break
    return cleaned


class PrivateFileService:
    """Private PDF storage backed by PostgreSQL blobs with strict owner authorization."""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        signer: FileAccessSigner,
    ) -> None:
        self.database = database
        self.settings = settings
        self.signer = signer

    @property
    def enabled(self) -> bool:
        return self.database.configured and self.database.engine is not None

    def require_database(self) -> None:
        if not self.enabled:
            raise DatabaseUnavailableError("数据库尚未配置，私人 PDF 功能暂不可用。")

    # ------------------------------------------------------------------
    # Signed links / logging
    # ------------------------------------------------------------------
    def signed_user_pdf_path(self, user_id: int, pdf_id: int, action: str) -> str:
        token = self.signer.sign(file_type="user_pdf", file_id=pdf_id, user_id=user_id, action=action)
        return f"/api/files/{pdf_id}/{action}?token={quote(token)}"

    def log_access(
        self,
        *,
        file_type: str,
        file_id: int,
        user_id: int | None,
        owner_user_id: int | None,
        action: str,
        allowed: bool,
        reason: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        if not self.enabled:
            return
        with self.database.session() as session:
            session.add(
                FileAccessLog(
                    file_type=file_type,
                    file_id=int(file_id),
                    user_id=user_id,
                    owner_user_id=owner_user_id,
                    action=action,
                    allowed=allowed,
                    reason=(reason or "")[:128] or None,
                    ip_address=(ip_address or "")[:64] or None,
                    user_agent=(user_agent or "")[:500] or None,
                    created_at=_utcnow(),
                )
            )
            session.flush()

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def validate_pdf_bytes(self, data: bytes, filename: str, content_type: str | None) -> dict[str, Any]:
        if len(data) == 0:
            raise UnsupportedFileError("上传的文件为空。")
        if len(data) > self.settings.private_pdf_max_bytes:
            max_mb = self.settings.private_pdf_max_bytes // (1024 * 1024)
            raise PayloadTooLargeError(f"PDF 文件超过大小限制（最大 {max_mb} MB）。")
        safe_name = sanitize_filename(filename)
        if not safe_name.lower().endswith(".pdf"):
            raise UnsupportedFileError("只允许上传扩展名为 .pdf 的文件。")
        mime = (content_type or "").split(";", 1)[0].strip().lower()
        if mime not in ALLOWED_PDF_MIMES:
            raise UnsupportedFileError("只允许上传 MIME 类型为 application/pdf 的 PDF 文件。")
        if not data.startswith(b"%PDF-"):
            raise UnsupportedFileError("文件头不是 %PDF-，不能把其他格式伪装成 PDF 上传。")
        if b"%%EOF" not in data[-4096:]:
            raise UnsupportedFileError("PDF 文件缺少 %%EOF 结束标记，文件可能已损坏。")
        if DANGEROUS_PDF_PATTERN.search(data[: min(len(data), 2_000_000)]):
            raise UnsupportedFileError("PDF 包含脚本、启动动作或嵌入文件等高风险内容，已拒绝上传。")
        try:
            import pymupdf

            doc = pymupdf.open(stream=data, filetype="pdf")
            try:
                if getattr(doc, "needs_pass", False) or getattr(doc, "is_encrypted", False):
                    raise UnsupportedFileError("暂不支持上传加密或带密码保护的 PDF。")
                page_count = int(doc.page_count or 0)
                if page_count <= 0:
                    raise UnsupportedFileError("PDF 文件没有可读取的页面。")
                # Confirm the page tree is parseable (rejects trivial malformed payloads).
                _ = doc.load_page(0).rect
            finally:
                doc.close()
        except UnsupportedFileError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise UnsupportedFileError("PDF 文件损坏或无法解析，请检查文件是否完整。") from exc
        return {
            "filename": safe_name,
            "mime_type": "application/pdf",
            "sha256": hashlib.sha256(data).hexdigest(),
            "file_size": len(data),
            "page_count": page_count,
        }

    # ------------------------------------------------------------------
    # Dict helpers
    # ------------------------------------------------------------------
    def _share_state(self, session: Any, pdf_id: int) -> dict[str, Any]:
        shared = session.scalars(
            select(SharedPaper).where(SharedPaper.user_pdf_id == pdf_id).order_by(SharedPaper.id.desc()).limit(1)
        ).first()
        latest_request = session.scalars(
            select(SharingRequest).where(SharingRequest.user_pdf_id == pdf_id).order_by(SharingRequest.id.desc()).limit(1)
        ).first()
        if shared is not None and shared.status in {"approved", "disabled"}:
            status = shared.status
            shared_paper_id = shared.id
            shared_allowed = bool(shared.download_allowed)
        elif shared is not None and shared.status == "withdrawn":
            status = "withdrawn"
            shared_paper_id = shared.id
            shared_allowed = False
        elif latest_request is not None:
            status = latest_request.status
            shared_paper_id = None
            shared_allowed = False
        else:
            status = "not_shared"
            shared_paper_id = None
            shared_allowed = False
        return {
            "share_status": status,
            "shared_paper_id": shared_paper_id,
            "shared_download_allowed": shared_allowed,
            "latest_sharing_request_id": latest_request.id if latest_request is not None else None,
            "sharing_review_note": latest_request.review_note if latest_request is not None else None,
        }

    def _user_pdf_dict(self, session: Any, row: UserPdf, user_id: int) -> dict[str, Any]:
        share = self._share_state(session, row.id)
        return {
            "id": row.id,
            "user_id": row.user_id,
            "title": row.title,
            "doi": row.doi,
            "authors": list(row.authors_json or []),
            "year": row.year,
            "original_filename": row.original_filename,
            "file_size": row.file_size,
            "page_count": row.page_count,
            "mime_type": row.mime_type,
            "sha256": row.sha256,
            "source_info": row.source_info,
            "license_info": row.license_info,
            "version_type": row.version_type,
            "reading_status": row.reading_status,
            "private_note": row.private_note,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
            "preview_path": self.signed_user_pdf_path(user_id, row.id, "preview"),
            "download_path": self.signed_user_pdf_path(user_id, row.id, "download"),
            **share,
        }

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def create_user_pdf_sync(
        self,
        user_id: int,
        *,
        title: str,
        filename: str,
        data: bytes,
        content_type: str | None,
        doi: str | None = None,
        authors: list[str] | str | None = None,
        year: int | None = None,
        source_info: str | None = None,
        license_info: str | None = None,
        version_type: str | None = None,
        reading_status: str = "unread",
        private_note: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        validated = self.validate_pdf_bytes(data, filename, content_type)
        clean_title = " ".join((title or "").split()).strip()[:500]
        if not clean_title:
            clean_title = validated["filename"].rsplit(".", 1)[0][:500] or "未命名文献"
        clean_doi: str | None = None
        if doi and str(doi).strip():
            try:
                clean_doi = normalize_doi(str(doi))
            except Exception as exc:  # noqa: BLE001
                raise InvalidSearchQueryError("DOI 格式不正确，请检查后重试。") from exc
        if year is not None and not (1000 <= int(year) <= 2100):
            raise InvalidSearchQueryError("发表年份需在 1000–2100 之间。")
        if reading_status not in READING_STATUSES:
            raise InvalidSearchQueryError("阅读状态仅支持 unread / reading / read / key。")
        clean_source = (source_info or "").strip()[:1000] or None
        clean_license = (license_info or "").strip()[:500] or None
        clean_note = (private_note or "").strip()[:10000]
        version = sanitize_version_type(version_type)
        author_list = normalize_authors(authors)
        now = _utcnow()
        with self.database.session() as session:
            blob = session.scalars(select(PdfBlob).where(PdfBlob.storage_key == validated["sha256"])).first()
            if blob is None:
                blob = PdfBlob(
                    storage_key=validated["sha256"],
                    sha256=validated["sha256"],
                    file_size=validated["file_size"],
                    mime_type="application/pdf",
                    content=data,
                    created_at=now,
                )
                session.add(blob)
                try:
                    session.flush()
                except IntegrityError as exc:
                    raise ConflictError("PDF 存储发生并发冲突，请重新上传。") from exc
            duplicate = session.scalars(
                select(UserPdf).where(UserPdf.user_id == user_id, UserPdf.sha256 == validated["sha256"])
            ).first()
            if duplicate is not None:
                raise ConflictError("你的个人文献库中已存在相同内容的 PDF（SHA-256 重复），请勿重复上传。")
            row = UserPdf(
                user_id=user_id,
                title=clean_title,
                doi=clean_doi,
                authors_json=author_list,
                year=int(year) if year is not None else None,
                original_filename=validated["filename"],
                storage_key=validated["sha256"],
                sha256=validated["sha256"],
                file_size=validated["file_size"],
                page_count=validated["page_count"],
                mime_type="application/pdf",
                source_info=clean_source,
                license_info=clean_license,
                version_type=version,
                reading_status=reading_status,
                private_note=clean_note,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError as exc:
                raise ConflictError("你的个人文献库中已存在相同内容的 PDF（SHA-256 重复）。") from exc
            session.add(
                FileAccessLog(
                    file_type="user_pdf",
                    file_id=row.id,
                    user_id=user_id,
                    owner_user_id=user_id,
                    action="upload",
                    allowed=True,
                    reason="owner_upload",
                    ip_address=(ip_address or "")[:64] or None,
                    user_agent=(user_agent or "")[:500] or None,
                    created_at=now,
                )
            )
            session.flush()
            return self._user_pdf_dict(session, row, user_id)

    def list_user_pdfs_sync(self, user_id: int) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            rows = session.scalars(
                select(UserPdf).where(UserPdf.user_id == user_id).order_by(UserPdf.created_at.desc(), UserPdf.id.desc())
            ).all()
            return [self._user_pdf_dict(session, row, user_id) for row in rows]

    def get_user_pdf_sync(self, user_id: int, pdf_id: int) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            row = session.scalars(select(UserPdf).where(UserPdf.id == pdf_id, UserPdf.user_id == user_id)).first()
            if row is None:
                raise ResourceNotFoundError("PDF 不存在，或无权访问该文件。")
            return self._user_pdf_dict(session, row, user_id)

    def update_user_pdf_sync(
        self,
        user_id: int,
        pdf_id: int,
        *,
        title: str | None = None,
        doi: Any = "__unset__",
        authors: list[str] | str | None = None,
        year: Any = "__unset__",
        source_info: Any = "__unset__",
        license_info: Any = "__unset__",
        version_type: str | None = None,
        reading_status: str | None = None,
        private_note: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            row = session.scalars(select(UserPdf).where(UserPdf.id == pdf_id, UserPdf.user_id == user_id)).first()
            if row is None:
                raise ResourceNotFoundError("PDF 不存在，或无权修改该文件。")
            share = self._share_state(session, row.id)
            metadata_locked = share["share_status"] in {"pending", "approved", "disabled"}
            metadata_changed = any(value not in ("__unset__", None) for value in (title, authors, version_type)) or doi != "__unset__" or year != "__unset__" or source_info != "__unset__" or license_info != "__unset__"
            if metadata_locked and metadata_changed:
                raise ConflictError("该 PDF 正在共享审核或已共享，不能修改来源、许可或文献元数据；请先撤回共享。")
            if title is not None:
                clean_title = " ".join(title.split()).strip()[:500]
                if not clean_title:
                    raise InvalidSearchQueryError("标题不能为空。")
                row.title = clean_title
            if doi != "__unset__":
                if doi in (None, ""):
                    row.doi = None
                else:
                    try:
                        row.doi = normalize_doi(str(doi))
                    except Exception as exc:  # noqa: BLE001
                        raise InvalidSearchQueryError("DOI 格式不正确。") from exc
            if authors is not None:
                row.authors_json = normalize_authors(authors)
            if year != "__unset__":
                if year in (None, ""):
                    row.year = None
                elif not (1000 <= int(year) <= 2100):
                    raise InvalidSearchQueryError("发表年份需在 1000–2100 之间。")
                else:
                    row.year = int(year)
            if source_info != "__unset__":
                row.source_info = (str(source_info or "")).strip()[:1000] or None
            if license_info != "__unset__":
                row.license_info = (str(license_info or "")).strip()[:500] or None
            if version_type is not None:
                row.version_type = sanitize_version_type(version_type)
            if reading_status is not None:
                if reading_status not in READING_STATUSES:
                    raise InvalidSearchQueryError("阅读状态仅支持 unread / reading / read / key。")
                row.reading_status = reading_status
            if private_note is not None:
                row.private_note = private_note.strip()[:10000]
            row.updated_at = _utcnow()
            session.flush()
            return self._user_pdf_dict(session, row, user_id)

    def delete_user_pdf_sync(
        self,
        user_id: int,
        pdf_id: int,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            row = session.scalars(select(UserPdf).where(UserPdf.id == pdf_id, UserPdf.user_id == user_id)).first()
            if row is None:
                raise ResourceNotFoundError("PDF 不存在，或无权删除该文件。")
            has_request = session.scalars(select(SharingRequest.id).where(SharingRequest.user_pdf_id == row.id).limit(1)).first()
            has_shared = session.scalars(select(SharedPaper.id).where(SharedPaper.user_pdf_id == row.id).limit(1)).first()
            if has_request is not None or has_shared is not None:
                raise ConflictError("该 PDF 存在共享申请或共享记录，不能直接删除；请先撤回共享。")
            storage_key = row.storage_key
            session.delete(row)
            session.flush()
            other_private = session.scalars(select(UserPdf.id).where(UserPdf.storage_key == storage_key).limit(1)).first()
            other_shared = session.scalars(select(SharedPaper.id).where(SharedPaper.storage_key == storage_key).limit(1)).first()
            if other_private is None and other_shared is None:
                blob = session.scalars(select(PdfBlob).where(PdfBlob.storage_key == storage_key)).first()
                if blob is not None:
                    session.delete(blob)
            session.add(
                FileAccessLog(
                    file_type="user_pdf",
                    file_id=pdf_id,
                    user_id=user_id,
                    owner_user_id=user_id,
                    action="delete",
                    allowed=True,
                    reason="owner_delete",
                    ip_address=(ip_address or "")[:64] or None,
                    user_agent=(user_agent or "")[:500] or None,
                    created_at=_utcnow(),
                )
            )
            session.flush()
            return {"ok": True, "deleted_pdf_id": pdf_id}

    def read_user_pdf_content_sync(
        self,
        user_id: int,
        pdf_id: int,
        action: str,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[bytes, str, str]:
        self.require_database()
        with self.database.session() as session:
            row = session.scalars(select(UserPdf).where(UserPdf.id == pdf_id)).first()
            if row is None:
                self.log_access(
                    file_type="user_pdf", file_id=pdf_id, user_id=user_id, owner_user_id=None,
                    action=action, allowed=False, reason="not_found", ip_address=ip_address, user_agent=user_agent,
                )
                raise ResourceNotFoundError("PDF 不存在，或无权访问该文件。")
            if row.user_id != user_id:
                self.log_access(
                    file_type="user_pdf", file_id=pdf_id, user_id=user_id, owner_user_id=row.user_id,
                    action=action, allowed=False, reason="not_owner", ip_address=ip_address, user_agent=user_agent,
                )
                raise ResourceNotFoundError("PDF 不存在，或无权访问该文件。")
            blob = session.scalars(select(PdfBlob).where(PdfBlob.storage_key == row.storage_key)).first()
            if blob is None:
                raise ResourceNotFoundError("PDF 文件内容不存在。")
            session.add(
                FileAccessLog(
                    file_type="user_pdf", file_id=row.id, user_id=user_id, owner_user_id=row.user_id,
                    action=action, allowed=True, reason="owner_access",
                    ip_address=(ip_address or "")[:64] or None, user_agent=(user_agent or "")[:500] or None,
                    created_at=_utcnow(),
                )
            )
            session.flush()
            return bytes(blob.content), row.original_filename, "application/pdf"

    def storage_stats_sync(self) -> dict[str, int]:
        self.require_database()
        with self.database.session() as session:
            blobs = int(session.scalar(select(func.count(PdfBlob.id))) or 0)
            blob_bytes = int(session.scalar(select(func.coalesce(func.sum(PdfBlob.file_size), 0))) or 0)
            private_files = int(session.scalar(select(func.count(UserPdf.id))) or 0)
            return {"blobs": blobs, "blob_bytes": blob_bytes, "private_files": private_files}