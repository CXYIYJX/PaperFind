from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.database import (
    AdminAuditLog,
    Database,
    FileAccessLog,
    PdfBlob,
    SharedPaper,
    SharedPaperFile,
    SharingRequest,
    SharingReview,
    SystemSetting,
    User,
    UserPdf,
    UserReport,
    UserSharedFavorite,
)
from app.errors import (
    ConflictError,
    DatabaseUnavailableError,
    InvalidSearchQueryError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from app.security import FileAccessSigner
from app.services.access_control import normalize_role, sanitize_version_type, version_label, ROLE_SUPER_ADMIN
from app.services.private_files import PrivateFileService, _iso, _utcnow, normalize_authors

DEFAULT_SETTINGS = {
    "site_notice": "",
    "shared_library_enabled": True,
    "shared_upload_enabled": True,
    "shared_download_enabled": True,
}

DISALLOWED_LICENSE_TERMS = (
    "unknown",
    "unlicensed",
    "all rights reserved",
    "保留所有权利",
    "版权所有",
    "不明",
    "未知",
    "未授权",
    "无许可",
    "禁止传播",
    "禁止分享",
    "禁止转载",
    "盗版",
    "sci-hub",
    "付费墙绕",
)
ALLOWED_LICENSE_TERMS = (
    "cc-",
    "cc by",
    "cc0",
    "creative commons",
    "public domain",
    "公共领域",
    "作者授权",
    "作者许可",
    "author permission",
    "author-permitted",
    "author owned",
    "institutional",
    "机构",
    "open access",
    "开放获取",
    "开放存取",
    "publisher open access",
    "出版社开放获取",
    "green oa",
    "gold oa",
    "preprint",
    "预印本",
)


def validate_sharing_submission(
    *,
    source_info: str | None,
    license_info: str | None,
    version_type: str | None,
    copyright_confirmed: bool,
) -> tuple[str, str, str]:
    source = " ".join((source_info or "").split()).strip()
    license_text = " ".join((license_info or "").split()).strip()
    if not copyright_confirmed:
        raise InvalidSearchQueryError("提交共享前必须确认你拥有该 PDF 的共享或传播权限。")
    if not source or len(source) > 1000:
        raise InvalidSearchQueryError("请填写明确的文件来源（不超过 1000 个字符），来源不明不得共享。")
    if not license_text or len(license_text) > 500:
        raise InvalidSearchQueryError("请填写明确的许可信息（不超过 500 个字符），许可不明不得共享。")
    haystack = f"{source} {license_text}".lower()
    if any(term in haystack for term in DISALLOWED_LICENSE_TERMS):
        raise InvalidSearchQueryError("来源或许可信息包含不明、保留版权或禁止传播等表述，不能进入共享文献库。")
    if not any(term in haystack for term in ALLOWED_LICENSE_TERMS):
        raise InvalidSearchQueryError("许可信息不明确。只允许 CC 许可、作者授权、机构开放获取或明确开放获取等允许共享的文件。")
    return source, license_text, sanitize_version_type(version_type)


class SharedLibraryService:
    """Shared-library requests, copyright gating, review workflow and authorized access."""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        signer: FileAccessSigner,
        private_files: PrivateFileService,
    ) -> None:
        self.database = database
        self.settings = settings
        self.signer = signer
        self.private_files = private_files

    @property
    def enabled(self) -> bool:
        return self.database.configured and self.database.engine is not None

    def require_database(self) -> None:
        if not self.enabled:
            raise DatabaseUnavailableError("数据库尚未配置，共享文献库暂不可用。")

    @staticmethod
    def _settings(session: Any) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        for row in session.scalars(select(SystemSetting)).all():
            if row.key in result:
                result[row.key] = row.value_json
        return result

    @staticmethod
    def _audit(
        session: Any,
        actor: dict[str, Any],
        action: str,
        target_type: str,
        target_id: str | int,
        detail: dict[str, Any] | None,
        ip_address: str | None,
        user_agent: str | None,
        result: str = "success",
    ) -> None:
        session.add(
            AdminAuditLog(
                actor_user_id=int(actor["id"]) if actor.get("id") else None,
                actor_role=str(actor.get("role") or "system"),
                action=action,
                target_type=target_type,
                target_id=str(target_id),
                result=result,
                detail=detail,
                ip_address=(ip_address or "")[:64] or None,
                user_agent=(user_agent or "")[:500] or None,
                created_at=_utcnow(),
            )
        )

    @staticmethod
    def _has_permission(actor: dict[str, Any], permission: str) -> bool:
        return permission in set(actor.get("permissions") or [])

    def _log(
        self,
        session: Any | None,
        *,
        file_type: str,
        file_id: int,
        user_id: int | None,
        owner_user_id: int | None,
        action: str,
        allowed: bool,
        reason: str | None,
        ip_address: str | None,
        user_agent: str | None,
    ) -> None:
        entry = FileAccessLog(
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
        if session is not None:
            session.add(entry)
        else:
            with self.database.session() as own_session:
                own_session.add(entry)
                own_session.flush()

    def signed_shared_path(self, viewer_id: int, shared_id: int, action: str) -> str:
        token = self.signer.sign(file_type="shared_pdf", file_id=shared_id, user_id=viewer_id, action=action)
        return f"/api/shared-library/{shared_id}/{action}?token={quote(token)}"

    def signed_review_preview_path(self, admin_id: int, request_id: int) -> str:
        token = self.signer.sign(file_type="sharing_request", file_id=request_id, user_id=admin_id, action="preview")
        return f"/api/admin/sharing/requests/{request_id}/preview?token={quote(token)}"

    # ------------------------------------------------------------------
    # Dict builders
    # ------------------------------------------------------------------
    def _request_dict(
        self,
        session: Any,
        request: SharingRequest,
        *,
        viewer_id: int | None,
        for_admin: bool = False,
    ) -> dict[str, Any]:
        owner = session.get(User, request.owner_user_id)
        pdf = session.get(UserPdf, request.user_pdf_id)
        shared = session.scalars(
            select(SharedPaper).where(SharedPaper.request_id == request.id).order_by(SharedPaper.id.desc()).limit(1)
        ).first()
        if shared is None:
            shared = session.scalars(
                select(SharedPaper).where(SharedPaper.user_pdf_id == request.user_pdf_id).order_by(SharedPaper.id.desc()).limit(1)
            ).first()
        data: dict[str, Any] = {
            "id": request.id,
            "user_pdf_id": request.user_pdf_id,
            "owner_user_id": request.owner_user_id,
            "owner_username": owner.username if owner else None,
            "title": pdf.title if pdf else None,
            "doi": pdf.doi if pdf else None,
            "authors": list(pdf.authors_json or []) if pdf else [],
            "year": pdf.year if pdf else None,
            "original_filename": pdf.original_filename if pdf else None,
            "file_size": pdf.file_size if pdf else None,
            "page_count": pdf.page_count if pdf else None,
            "source_info": request.source_info,
            "license_info": request.license_info,
            "version_type": request.version_type,
            "version_label": version_label(request.version_type),
            "copyright_confirmed": bool(request.copyright_confirmed),
            "note": request.note,
            "status": request.status,
            "review_note": request.review_note,
            "reviewed_by": request.reviewed_by,
            "reviewed_at": _iso(request.reviewed_at),
            "created_at": _iso(request.created_at),
            "updated_at": _iso(request.updated_at),
            "shared_paper_id": shared.id if shared is not None else None,
            "shared_status": shared.status if shared is not None else None,
        }
        if viewer_id is not None and owner is not None and owner.id == viewer_id and pdf is not None:
            data["preview_path"] = self.private_files.signed_user_pdf_path(viewer_id, pdf.id, "preview")
        if for_admin and viewer_id is not None:
            data["review_preview_path"] = self.signed_review_preview_path(viewer_id, request.id)
        return data

    def _shared_dict(self, session: Any, shared: SharedPaper, viewer_id: int) -> dict[str, Any]:
        settings = self._settings(session)
        owner = session.get(User, shared.owner_user_id)
        favorite = session.scalars(
            select(UserSharedFavorite.id).where(
                UserSharedFavorite.user_id == viewer_id,
                UserSharedFavorite.shared_paper_id == shared.id,
            ).limit(1)
        ).first() is not None
        data: dict[str, Any] = {
            "id": shared.id,
            "request_id": shared.request_id,
            "owner_username": owner.username if owner else None,
            "title": shared.title,
            "doi": shared.doi,
            "authors": list(shared.authors_json or []),
            "year": shared.year,
            "file_name": shared.file_name,
            "file_size": shared.file_size,
            "sha256": shared.sha256,
            "source_info": shared.source_info,
            "license_info": shared.license_info,
            "version_type": shared.version_type,
            "version_label": version_label(shared.version_type),
            "download_allowed": bool(shared.download_allowed),
            "status": shared.status,
            "reviewed_at": _iso(shared.reviewed_at),
            "shared_at": _iso(shared.shared_at),
            "created_at": _iso(shared.created_at),
            "updated_at": _iso(shared.updated_at),
            "favorite": favorite,
            "preview_path": None,
            "download_path": None,
        }
        if shared.status == "approved" and bool(settings.get("shared_library_enabled", True)):
            data["preview_path"] = self.signed_shared_path(viewer_id, shared.id, "preview")
            if shared.download_allowed and bool(settings.get("shared_download_enabled", True)):
                data["download_path"] = self.signed_shared_path(viewer_id, shared.id, "download")
        return data

    # ------------------------------------------------------------------
    # Sharing request lifecycle
    # ------------------------------------------------------------------
    def create_sharing_request_sync(
        self,
        *,
        owner_user_id: int,
        user_pdf_id: int,
        source_info: str | None,
        license_info: str | None,
        version_type: str | None,
        copyright_confirmed: bool,
        note: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        source, license_text, version = validate_sharing_submission(
            source_info=source_info,
            license_info=license_info,
            version_type=version_type,
            copyright_confirmed=copyright_confirmed,
        )
        clean_note = (note or "").strip()[:1000] or None
        now = _utcnow()
        with self.database.session() as session:
            settings = self._settings(session)
            if not settings.get("shared_upload_enabled", True) or not settings.get("shared_library_enabled", True):
                raise PermissionDeniedError("管理员已暂停共享文献申请，请稍后再试。")
            pdf = session.scalars(select(UserPdf).where(UserPdf.id == user_pdf_id).with_for_update()).first()
            if pdf is None:
                raise ResourceNotFoundError("PDF 不存在。")
            if pdf.user_id != owner_user_id:
                raise ResourceNotFoundError("PDF 不存在，或无权将其提交共享。")
            existing_shared = session.scalars(
                select(SharedPaper).where(SharedPaper.user_pdf_id == pdf.id).order_by(SharedPaper.id.desc()).limit(1)
            ).first()
            if existing_shared is not None and existing_shared.status in {"approved", "disabled"}:
                raise ConflictError("该 PDF 已共享或已被管理员暂停，不能重复申请。")
            pending = session.scalars(
                select(SharingRequest).where(
                    SharingRequest.user_pdf_id == pdf.id,
                    SharingRequest.status == "pending",
                ).limit(1)
            ).first()
            if pending is not None:
                raise ConflictError("该 PDF 已有待审核的共享申请，请等待管理员审核。")
            pdf.source_info = source
            pdf.license_info = license_text
            pdf.version_type = version
            pdf.updated_at = now
            request = SharingRequest(
                user_pdf_id=pdf.id,
                owner_user_id=owner_user_id,
                source_info=source,
                license_info=license_text,
                version_type=version,
                copyright_confirmed=True,
                note=clean_note,
                status="pending",
                created_at=now,
                updated_at=now,
            )
            session.add(request)
            session.flush()
            self._log(
                session, file_type="user_pdf", file_id=pdf.id, user_id=owner_user_id, owner_user_id=owner_user_id,
                action="share_request", allowed=True, reason="owner_submitted_request",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return self._request_dict(session, request, viewer_id=owner_user_id, for_admin=False)

    def list_sharing_requests_sync(
        self,
        *,
        requester: dict[str, Any],
        scope: str = "mine",
        status: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        scope_all = scope in {"all", "admin"} and self._has_permission(requester, "admin:sharing:review")
        if scope in {"all", "admin"} and not scope_all:
            raise PermissionDeniedError("当前账户没有查看全部共享申请的权限。")
        with self.database.session() as session:
            query = select(SharingRequest)
            if not scope_all:
                query = query.where(SharingRequest.owner_user_id == int(requester["id"]))
            if status:
                query = query.where(SharingRequest.status == status)
            rows = session.scalars(query.order_by(SharingRequest.created_at.desc(), SharingRequest.id.desc())).all()
            items = [
                self._request_dict(session, row, viewer_id=int(requester["id"]), for_admin=scope_all)
                for row in rows
            ]
            return {"items": items, "total": len(items), "scope": "all" if scope_all else "mine"}

    def withdraw_request_sync(
        self,
        *,
        owner_user_id: int,
        request_id: int,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            request = session.scalars(
                select(SharingRequest).where(SharingRequest.id == request_id).with_for_update()
            ).first()
            if request is None:
                raise ResourceNotFoundError("共享申请不存在。")
            if request.owner_user_id != owner_user_id:
                raise ResourceNotFoundError("共享申请不存在，或无权撤回。")
            now = _utcnow()
            if request.status == "pending":
                claim = session.execute(
                    update(SharingRequest)
                    .where(SharingRequest.id == request.id, SharingRequest.status == "pending")
                    .values(status="pending", updated_at=now)
                )
                if claim.rowcount != 1:
                    raise ConflictError("该共享申请已处理，不能重复审核。")
            elif request.status == "withdrawn":
                raise ConflictError("该共享申请已经撤回。")
            elif request.status == "approved":
                raise ConflictError("该申请已通过审核，请使用共享文献撤回接口。")
            elif request.status == "rejected":
                raise ConflictError("该申请已被驳回，无需再次撤回。")
            request.status = "withdrawn"
            request.updated_at = now
            session.add(
                SharingReview(
                    request_id=request.id,
                    shared_paper_id=None,
                    reviewer_id=owner_user_id,
                    decision="withdrawn",
                    note="上传者撤回了待审核的共享申请。",
                    created_at=now,
                )
            )
            self._log(
                session, file_type="user_pdf", file_id=request.user_pdf_id, user_id=owner_user_id,
                owner_user_id=owner_user_id, action="withdraw_request", allowed=True, reason="owner_withdraw_request",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return self._request_dict(session, request, viewer_id=owner_user_id, for_admin=False)

    def approve_request_sync(
        self,
        *,
        actor: dict[str, Any],
        request_id: int,
        download_allowed: bool = True,
        review_note: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if not self._has_permission(actor, "admin:sharing:review"):
            raise PermissionDeniedError("当前账户没有审核共享申请的权限。")
        note = (review_note or "").strip()[:500] or None
        now = _utcnow()
        with self.database.session() as session:
            request = session.scalars(
                select(SharingRequest).where(SharingRequest.id == request_id).with_for_update()
            ).first()
            if request is None:
                raise ResourceNotFoundError("共享申请不存在。")
            if request.status != "pending":
                raise ConflictError(f"该共享申请已处理（当前状态：{request.status}），不能重复审核。")
            # Atomic status claim guards against concurrent admin approvals on SQLite as well as PostgreSQL.
            claim = session.execute(
                update(SharingRequest)
                .where(SharingRequest.id == request.id, SharingRequest.status == "pending")
                .values(status="pending", updated_at=now)
            )
            if claim.rowcount != 1:
                raise ConflictError("该共享申请已处理，不能重复审核。")
            # Re-validation prevents approval of unknown-license files even if DB was tampered with.
            validate_sharing_submission(
                source_info=request.source_info,
                license_info=request.license_info,
                version_type=request.version_type,
                copyright_confirmed=bool(request.copyright_confirmed),
            )
            owner = session.get(User, request.owner_user_id)
            if owner is None or not owner.is_active:
                raise ConflictError("上传者账户已禁用或不存在，不能批准该共享申请。")
            pdf = session.get(UserPdf, request.user_pdf_id)
            if pdf is None:
                raise ResourceNotFoundError("对应的个人 PDF 已不存在，无法批准共享。")
            shared = session.scalars(
                select(SharedPaper).where(SharedPaper.user_pdf_id == pdf.id).order_by(SharedPaper.id.desc()).limit(1)
            ).first()
            if shared is None:
                shared = SharedPaper(
                    request_id=request.id,
                    owner_user_id=request.owner_user_id,
                    user_pdf_id=pdf.id,
                    title=pdf.title,
                    doi=pdf.doi,
                    authors_json=list(pdf.authors_json or []),
                    year=pdf.year,
                    storage_key=pdf.storage_key,
                    file_name=pdf.original_filename,
                    file_size=pdf.file_size,
                    sha256=pdf.sha256,
                    source_info=request.source_info,
                    license_info=request.license_info,
                    version_type=request.version_type,
                    download_allowed=bool(download_allowed),
                    status="approved",
                    reviewed_by=int(actor["id"]),
                    reviewed_at=now,
                    shared_at=now,
                    created_at=now,
                    updated_at=now,
                )
                session.add(shared)
                session.flush()
            else:
                shared.request_id = request.id
                shared.title = pdf.title
                shared.doi = pdf.doi
                shared.authors_json = list(pdf.authors_json or [])
                shared.year = pdf.year
                shared.storage_key = pdf.storage_key
                shared.file_name = pdf.original_filename
                shared.file_size = pdf.file_size
                shared.sha256 = pdf.sha256
                shared.source_info = request.source_info
                shared.license_info = request.license_info
                shared.version_type = request.version_type
                shared.download_allowed = bool(download_allowed)
                shared.status = "approved"
                shared.reviewed_by = int(actor["id"])
                shared.reviewed_at = now
                shared.shared_at = now
                shared.updated_at = now
                session.flush()
            file_row = session.scalars(
                select(SharedPaperFile).where(SharedPaperFile.shared_paper_id == shared.id)
            ).first()
            if file_row is None:
                file_row = SharedPaperFile(
                    shared_paper_id=shared.id,
                    storage_key=shared.storage_key,
                    file_name=shared.file_name,
                    file_size=shared.file_size,
                    sha256=shared.sha256,
                    mime_type="application/pdf",
                    created_at=now,
                )
                session.add(file_row)
            else:
                file_row.storage_key = shared.storage_key
                file_row.file_name = shared.file_name
                file_row.file_size = shared.file_size
                file_row.sha256 = shared.sha256
            request.status = "approved"
            request.review_note = note
            request.reviewed_by = int(actor["id"])
            request.reviewed_at = now
            request.updated_at = now
            session.add(
                SharingReview(
                    request_id=request.id,
                    shared_paper_id=shared.id,
                    reviewer_id=int(actor["id"]),
                    decision="approved",
                    note=note,
                    created_at=now,
                )
            )
            self._audit(
                session, actor, "sharing.approve", "shared_paper", shared.id,
                {"request_id": request.id, "download_allowed": bool(download_allowed), "owner_user_id": shared.owner_user_id},
                ip_address, user_agent,
            )
            self._log(
                session, file_type="user_pdf", file_id=pdf.id, user_id=int(actor["id"]),
                owner_user_id=shared.owner_user_id, action="review", allowed=True, reason="approved_share_request",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return self._shared_dict(session, shared, int(actor["id"]))

    def reject_request_sync(
        self,
        *,
        actor: dict[str, Any],
        request_id: int,
        review_note: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if not self._has_permission(actor, "admin:sharing:review"):
            raise PermissionDeniedError("当前账户没有审核共享申请的权限。")
        note = (review_note or "").strip()[:500]
        if not note:
            raise InvalidSearchQueryError("驳回共享申请时必须填写原因。")
        now = _utcnow()
        with self.database.session() as session:
            request = session.scalars(
                select(SharingRequest).where(SharingRequest.id == request_id).with_for_update()
            ).first()
            if request is None:
                raise ResourceNotFoundError("共享申请不存在。")
            if request.status != "pending":
                raise ConflictError(f"该共享申请已处理（当前状态：{request.status}），不能重复审核。")
            claim = session.execute(
                update(SharingRequest)
                .where(SharingRequest.id == request.id, SharingRequest.status == "pending")
                .values(status="pending", updated_at=now)
            )
            if claim.rowcount != 1:
                raise ConflictError("该共享申请已处理，不能重复审核。")
            request.status = "rejected"
            request.review_note = note
            request.reviewed_by = int(actor["id"])
            request.reviewed_at = now
            request.updated_at = now
            session.add(
                SharingReview(
                    request_id=request.id,
                    shared_paper_id=None,
                    reviewer_id=int(actor["id"]),
                    decision="rejected",
                    note=note,
                    created_at=now,
                )
            )
            self._audit(
                session, actor, "sharing.reject", "sharing_request", request.id,
                {"owner_user_id": request.owner_user_id, "reason": note},
                ip_address, user_agent,
            )
            self._log(
                session, file_type="user_pdf", file_id=request.user_pdf_id, user_id=int(actor["id"]),
                owner_user_id=request.owner_user_id, action="review", allowed=True, reason="rejected_share_request",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return self._request_dict(session, request, viewer_id=int(actor["id"]), for_admin=True)

    def withdraw_shared_sync(
        self,
        *,
        owner_user_id: int,
        shared_paper_id: int,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            shared = session.scalars(select(SharedPaper).where(SharedPaper.id == shared_paper_id).with_for_update()).first()
            if shared is None:
                raise ResourceNotFoundError("共享文献不存在。")
            if shared.owner_user_id != owner_user_id:
                raise ResourceNotFoundError("共享文献不存在，或无权撤回。")
            if shared.status == "withdrawn":
                raise ConflictError("该共享文献已经撤回。")
            now = _utcnow()
            shared.status = "withdrawn"
            shared.updated_at = now
            if shared.request_id:
                request = session.get(SharingRequest, shared.request_id)
                if request is not None and request.status == "approved":
                    request.status = "withdrawn"
                    request.updated_at = now
                request_id = shared.request_id
            else:
                request_id = None
            if request_id:
                session.add(
                    SharingReview(
                        request_id=request_id,
                        shared_paper_id=shared.id,
                        reviewer_id=owner_user_id,
                        decision="withdrawn",
                        note="上传者撤回了共享文献。",
                        created_at=now,
                    )
                )
            self._audit(
                session,
                {"id": owner_user_id, "role": "user"},
                "sharing.withdraw",
                "shared_paper",
                shared.id,
                {"owner_user_id": owner_user_id},
                ip_address,
                user_agent,
            )
            self._log(
                session, file_type="shared_pdf", file_id=shared.id, user_id=owner_user_id,
                owner_user_id=owner_user_id, action="withdraw", allowed=True, reason="owner_withdraw_shared",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return self._shared_dict(session, shared, owner_user_id)

    def set_shared_status_sync(
        self,
        *,
        actor: dict[str, Any],
        shared_paper_id: int,
        status: str,
        note: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if not self._has_permission(actor, "admin:shared:manage"):
            raise PermissionDeniedError("当前账户没有管理共享文献的权限。")
        if status not in {"approved", "disabled"}:
            raise InvalidSearchQueryError("共享文献状态仅支持 approved（恢复）或 disabled（暂停）。")
        clean_note = (note or "").strip()[:500] or None
        now = _utcnow()
        with self.database.session() as session:
            shared = session.scalars(select(SharedPaper).where(SharedPaper.id == shared_paper_id).with_for_update()).first()
            if shared is None:
                raise ResourceNotFoundError("共享文献不存在。")
            if shared.status == "withdrawn":
                raise ConflictError("已撤回的共享文献不能由管理员恢复；需要上传者重新提交申请。")
            if shared.status == status:
                return self._shared_dict(session, shared, int(actor["id"]))
            previous = shared.status
            shared.status = status
            shared.updated_at = now
            if status == "approved":
                shared.shared_at = shared.shared_at or now
            if shared.request_id:
                session.add(
                    SharingReview(
                        request_id=shared.request_id,
                        shared_paper_id=shared.id,
                        reviewer_id=int(actor["id"]),
                        decision="disabled" if status == "disabled" else "enabled",
                        note=clean_note,
                        created_at=now,
                    )
                )
            self._audit(
                session,
                actor,
                "sharing.disable" if status == "disabled" else "sharing.enable",
                "shared_paper",
                shared.id,
                {"from": previous, "to": status, "note": clean_note},
                ip_address,
                user_agent,
            )
            self._log(
                session, file_type="shared_pdf", file_id=shared.id, user_id=int(actor["id"]),
                owner_user_id=shared.owner_user_id, action="disable" if status == "disabled" else "enable",
                allowed=True, reason="admin_shared_status_change", ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return self._shared_dict(session, shared, int(actor["id"]))

    # ------------------------------------------------------------------
    # Read access
    # ------------------------------------------------------------------
    def list_shared_library_sync(
        self,
        *,
        viewer_id: int,
        q: str | None = None,
        year: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        self.require_database()
        page = max(1, page)
        page_size = max(1, min(100, page_size))
        with self.database.session() as session:
            settings = self._settings(session)
            if not settings.get("shared_library_enabled", True):
                raise PermissionDeniedError("共享文献库当前已由管理员暂停访问。")
            rows = session.scalars(
                select(SharedPaper).where(SharedPaper.status == "approved").order_by(SharedPaper.shared_at.desc(), SharedPaper.id.desc())
            ).all()
            needle = (q or "").strip().lower()
            filtered: list[SharedPaper] = []
            for row in rows:
                if year is not None and row.year != year:
                    continue
                if needle:
                    haystack = " ".join([row.title or "", row.doi or "", " ".join(row.authors_json or []), row.source_info or ""]).lower()
                    if needle not in haystack:
                        continue
                filtered.append(row)
            total = len(filtered)
            start = (page - 1) * page_size
            paged = filtered[start : start + page_size]
            total_pages = max(1, (total + page_size - 1) // page_size)
            return {
                "items": [self._shared_dict(session, row, viewer_id) for row in paged],
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "download_enabled": bool(settings.get("shared_download_enabled", True)),
                "notice": settings.get("site_notice") or "",
            }

    def list_admin_shared_sync(
        self,
        *,
        actor: dict[str, Any],
        status: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if not self._has_permission(actor, "admin:shared:manage") and not self._has_permission(actor, "admin:sharing:review"):
            raise PermissionDeniedError("当前账户没有查看共享文献管理列表的权限。")
        with self.database.session() as session:
            query = select(SharedPaper)
            if status:
                query = query.where(SharedPaper.status == status)
            rows = session.scalars(query.order_by(SharedPaper.updated_at.desc(), SharedPaper.id.desc())).all()
            items = [self._shared_dict(session, row, int(actor["id"])) for row in rows]
            return {"items": items, "total": len(items)}

    def read_shared_content_sync(
        self,
        *,
        viewer_id: int,
        shared_paper_id: int,
        action: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[bytes, str, str]:
        self.require_database()
        with self.database.session() as session:
            settings = self._settings(session)
            shared = session.get(SharedPaper, shared_paper_id)
            owner_id = shared.owner_user_id if shared is not None else None
            if not settings.get("shared_library_enabled", True):
                self._log(
                    session, file_type="shared_pdf", file_id=shared_paper_id, user_id=viewer_id,
                    owner_user_id=owner_id, action=action, allowed=False, reason="library_disabled",
                    ip_address=ip_address, user_agent=user_agent,
                )
                session.flush()
                raise PermissionDeniedError("共享文献库当前已由管理员暂停访问。")
            if shared is None or shared.status != "approved":
                self._log(
                    session, file_type="shared_pdf", file_id=shared_paper_id, user_id=viewer_id,
                    owner_user_id=owner_id, action=action, allowed=False, reason="not_approved_or_missing",
                    ip_address=ip_address, user_agent=user_agent,
                )
                session.flush()
                raise ResourceNotFoundError("共享文献不存在，或当前不可访问。")
            if action == "download":
                if not shared.download_allowed:
                    self._log(
                        session, file_type="shared_pdf", file_id=shared_paper_id, user_id=viewer_id,
                        owner_user_id=owner_id, action=action, allowed=False, reason="download_not_allowed",
                        ip_address=ip_address, user_agent=user_agent,
                    )
                    session.flush()
                    raise PermissionDeniedError("该共享文献仅允许在线预览，未开放下载。")
                if not settings.get("shared_download_enabled", True):
                    self._log(
                        session, file_type="shared_pdf", file_id=shared_paper_id, user_id=viewer_id,
                        owner_user_id=owner_id, action=action, allowed=False, reason="shared_download_disabled",
                        ip_address=ip_address, user_agent=user_agent,
                    )
                    session.flush()
                    raise PermissionDeniedError("管理员已暂停共享文献下载。")
            blob = session.scalars(select(PdfBlob).where(PdfBlob.storage_key == shared.storage_key)).first()
            if blob is None:
                raise ResourceNotFoundError("共享 PDF 文件内容不存在。")
            self._log(
                session, file_type="shared_pdf", file_id=shared.id, user_id=viewer_id,
                owner_user_id=shared.owner_user_id, action=action, allowed=True, reason="approved_shared_access",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return bytes(blob.content), shared.file_name, "application/pdf"

    def read_request_preview_content_sync(
        self,
        *,
        actor: dict[str, Any],
        request_id: int,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[bytes, str, str]:
        self.require_database()
        if not self._has_permission(actor, "admin:sharing:review"):
            raise PermissionDeniedError("当前账户没有查看共享申请文件的权限。")
        with self.database.session() as session:
            request = session.get(SharingRequest, request_id)
            if request is None:
                raise ResourceNotFoundError("共享申请不存在。")
            pdf = session.get(UserPdf, request.user_pdf_id)
            if pdf is None:
                raise ResourceNotFoundError("对应的 PDF 不存在。")
            blob = session.scalars(select(PdfBlob).where(PdfBlob.storage_key == pdf.storage_key)).first()
            if blob is None:
                raise ResourceNotFoundError("PDF 文件内容不存在。")
            self._log(
                session, file_type="user_pdf", file_id=pdf.id, user_id=int(actor["id"]),
                owner_user_id=pdf.user_id, action="review", allowed=True, reason="admin_review_submitted_request",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return bytes(blob.content), pdf.original_filename, "application/pdf"

    # ------------------------------------------------------------------
    # Shared favorites
    # ------------------------------------------------------------------
    def add_shared_favorite_sync(self, *, user_id: int, shared_paper_id: int) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            shared = session.get(SharedPaper, shared_paper_id)
            if shared is None or shared.status != "approved":
                raise ResourceNotFoundError("共享文献不存在，或当前不可收藏。")
            existing = session.scalars(
                select(UserSharedFavorite).where(
                    UserSharedFavorite.user_id == user_id,
                    UserSharedFavorite.shared_paper_id == shared_paper_id,
                )
            ).first()
            if existing is None:
                session.add(UserSharedFavorite(user_id=user_id, shared_paper_id=shared_paper_id, created_at=_utcnow()))
                try:
                    session.flush()
                except IntegrityError:
                    session.rollback()
            return {"ok": True, "favorite": True, "shared_paper_id": shared_paper_id}

    def remove_shared_favorite_sync(self, *, user_id: int, shared_paper_id: int) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            session.execute(
                delete(UserSharedFavorite).where(
                    UserSharedFavorite.user_id == user_id,
                    UserSharedFavorite.shared_paper_id == shared_paper_id,
                )
            )
            session.flush()
            return {"ok": True, "favorite": False, "shared_paper_id": shared_paper_id}

    def list_shared_favorites_sync(self, *, user_id: int) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            rows = session.execute(
                select(SharedPaper)
                .join(UserSharedFavorite, UserSharedFavorite.shared_paper_id == SharedPaper.id)
                .where(UserSharedFavorite.user_id == user_id, SharedPaper.status == "approved")
                .order_by(UserSharedFavorite.created_at.desc())
            ).scalars().all()
            items = [self._shared_dict(session, row, user_id) for row in rows]
            return {"items": items, "total": len(items)}

    # ------------------------------------------------------------------
    # Reports
    # ------------------------------------------------------------------
    def create_report_sync(
        self,
        *,
        reporter_user_id: int,
        shared_paper_id: int,
        reason: str,
        details: str | None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        clean_reason = " ".join((reason or "").split()).strip()[:64]
        if not clean_reason:
            raise InvalidSearchQueryError("请选择或填写举报原因。")
        clean_details = (details or "").strip()[:2000] or None
        now = _utcnow()
        with self.database.session() as session:
            shared = session.get(SharedPaper, shared_paper_id)
            if shared is None or shared.status != "approved":
                raise ResourceNotFoundError("共享文献不存在，或当前不可举报。")
            duplicate = session.scalars(
                select(UserReport).where(
                    UserReport.reporter_user_id == reporter_user_id,
                    UserReport.shared_paper_id == shared_paper_id,
                    UserReport.status == "open",
                ).limit(1)
            ).first()
            if duplicate is not None:
                raise ConflictError("你已举报过该共享文献，管理员正在处理中。")
            report = UserReport(
                reporter_user_id=reporter_user_id,
                shared_paper_id=shared_paper_id,
                reason=clean_reason,
                details=clean_details,
                status="open",
                created_at=now,
                updated_at=now,
            )
            session.add(report)
            session.flush()
            self._log(
                session, file_type="shared_pdf", file_id=shared.id, user_id=reporter_user_id,
                owner_user_id=shared.owner_user_id, action="report", allowed=True, reason="user_report",
                ip_address=ip_address, user_agent=user_agent,
            )
            session.flush()
            return self._report_dict(session, report)

    def _report_dict(self, session: Any, report: UserReport) -> dict[str, Any]:
        shared = session.get(SharedPaper, report.shared_paper_id)
        reporter = session.get(User, report.reporter_user_id) if report.reporter_user_id else None
        return {
            "id": report.id,
            "shared_paper_id": report.shared_paper_id,
            "shared_title": shared.title if shared else None,
            "shared_status": shared.status if shared else None,
            "reporter_user_id": report.reporter_user_id,
            "reporter_username": reporter.username if reporter else None,
            "reason": report.reason,
            "details": report.details,
            "status": report.status,
            "handled_by": report.handled_by,
            "handled_at": _iso(report.handled_at),
            "resolution_note": report.resolution_note,
            "created_at": _iso(report.created_at),
            "updated_at": _iso(report.updated_at),
        }

    def list_reports_sync(
        self,
        *,
        actor: dict[str, Any],
        status: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if not self._has_permission(actor, "admin:reports:manage"):
            raise PermissionDeniedError("当前账户没有处理举报的权限。")
        with self.database.session() as session:
            query = select(UserReport)
            if status:
                query = query.where(UserReport.status == status)
            rows = session.scalars(query.order_by(UserReport.created_at.desc(), UserReport.id.desc())).all()
            items = [self._report_dict(session, row) for row in rows]
            return {"items": items, "total": len(items)}

    def resolve_report_sync(
        self,
        *,
        actor: dict[str, Any],
        report_id: int,
        status: str,
        resolution_note: str | None = None,
        disable_paper: bool = False,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if not self._has_permission(actor, "admin:reports:manage"):
            raise PermissionDeniedError("当前账户没有处理举报的权限。")
        if status not in {"resolved", "dismissed"}:
            raise InvalidSearchQueryError("举报处理状态仅支持 resolved 或 dismissed。")
        note = (resolution_note or "").strip()[:500] or None
        now = _utcnow()
        with self.database.session() as session:
            report = session.scalars(select(UserReport).where(UserReport.id == report_id).with_for_update()).first()
            if report is None:
                raise ResourceNotFoundError("举报记录不存在。")
            if report.status != "open":
                raise ConflictError("该举报已经处理。")
            claim = session.execute(
                update(UserReport)
                .where(UserReport.id == report.id, UserReport.status == "open")
                .values(status="open", updated_at=now)
            )
            if claim.rowcount != 1:
                raise ConflictError("该举报已经处理。")
            report.status = status
            report.handled_by = int(actor["id"])
            report.handled_at = now
            report.resolution_note = note
            report.updated_at = now
            shared = session.scalars(
                select(SharedPaper).where(SharedPaper.id == report.shared_paper_id).with_for_update()
            ).first()
            shared_disabled = False
            if disable_paper and shared is not None and shared.status == "approved":
                shared.status = "disabled"
                shared.updated_at = now
                shared_disabled = True
                if shared.request_id:
                    session.add(
                        SharingReview(
                            request_id=shared.request_id,
                            shared_paper_id=shared.id,
                            reviewer_id=int(actor["id"]),
                            decision="disabled",
                            note=note or "举报处理：暂停共享",
                            created_at=now,
                        )
                    )
            self._audit(
                session,
                actor,
                "report.resolve",
                "user_report",
                report.id,
                {"status": status, "shared_paper_id": report.shared_paper_id, "disable_paper": shared_disabled, "note": note},
                ip_address,
                user_agent,
            )
            session.flush()
            return self._report_dict(session, report)

    # ------------------------------------------------------------------
    # Access logs for admins
    # ------------------------------------------------------------------
    def list_file_access_logs_sync(
        self,
        *,
        actor: dict[str, Any],
        page: int = 1,
        page_size: int = 50,
        action: str | None = None,
        file_type: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if not self._has_permission(actor, "admin:audit:view"):
            raise PermissionDeniedError("当前账户没有查看文件访问日志的权限。")
        page = max(1, page)
        page_size = max(1, min(200, page_size))
        is_super = normalize_role(actor.get("role")) == ROLE_SUPER_ADMIN
        with self.database.session() as session:
            query = select(FileAccessLog, User).outerjoin(User, User.id == FileAccessLog.user_id)
            count_query = select(func.count(FileAccessLog.id))
            if not is_super:
                # Ordinary admins may only see shared-library operational logs, not private PDF activity.
                shared_filter = (FileAccessLog.file_type == "shared_pdf") | (
                    (FileAccessLog.file_type == "user_pdf") & (FileAccessLog.action == "review")
                )
                query = query.where(shared_filter)
                count_query = count_query.where(shared_filter)
            if action:
                query = query.where(FileAccessLog.action == action)
                count_query = count_query.where(FileAccessLog.action == action)
            if file_type:
                query = query.where(FileAccessLog.file_type == file_type)
                count_query = count_query.where(FileAccessLog.file_type == file_type)
            total = int(session.scalar(count_query) or 0)
            rows = session.execute(
                query.order_by(FileAccessLog.created_at.desc(), FileAccessLog.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
            items = []
            for log, user in rows:
                owner = session.get(User, log.owner_user_id) if log.owner_user_id else None
                items.append(
                    {
                        "id": log.id,
                        "file_type": log.file_type,
                        "file_id": log.file_id,
                        "user_id": log.user_id,
                        "username": user.username if user else None,
                        "owner_user_id": log.owner_user_id,
                        "owner_username": owner.username if owner else None,
                        "action": log.action,
                        "allowed": bool(log.allowed),
                        "reason": log.reason,
                        "ip_address": log.ip_address,
                        "user_agent": log.user_agent,
                        "created_at": _iso(log.created_at),
                    }
                )
            return {"items": items, "total": total, "page": page, "page_size": page_size}