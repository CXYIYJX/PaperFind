from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.database import (
    AdminAuditLog,
    Database,
    Invitation,
    InvitationUsage,
    Paper,
    PdfBlob,
    Permission,
    Role,
    RolePermission,
    SharedPaper,
    SharingRequest,
    SystemSetting,
    User,
    UserFavorite,
    UserPdf,
    UserReport,
    UserRole,
    UserSharedFavorite,
)
from app.errors import (
    ConflictError,
    DatabaseUnavailableError,
    EmailAlreadyExistsError,
    InvalidInvitationError,
    InvalidSearchQueryError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from app.services.access_control import (
    PERMISSION_DEFINITIONS,
    ROLE_ADMIN,
    ROLE_PERMISSIONS,
    ROLE_SUPER_ADMIN,
    ROLE_USER,
    ROLE_LABELS,
    ROLE_ORDER,
    generate_invitation_code,
    hash_invitation_code,
    mask_invitation_code,
    normalize_invitation_code,
    normalize_role,
    normalize_username,
    permissions_for_role,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    value = _as_utc(value)
    return value.isoformat() if value is not None else None


class CollaborationStore:
    """Persistent RBAC, invitation, admin user-management and audit operations."""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return self.database.configured and self.database.engine is not None

    def require_database(self) -> None:
        if not self.enabled:
            raise DatabaseUnavailableError("数据库尚未配置，协作管理功能暂不可用。")

    # ------------------------------------------------------------------
    # Roles / permissions seeding & user enrichment
    # ------------------------------------------------------------------
    @staticmethod
    def _seed_rbac(session: Any) -> dict[str, Role]:
        roles: dict[str, Role] = {}
        for role_name in (ROLE_USER, ROLE_ADMIN, ROLE_SUPER_ADMIN):
            role = session.scalars(select(Role).where(Role.name == role_name)).first()
            if role is None:
                role = Role(name=role_name, description=ROLE_LABELS.get(role_name, role_name))
                session.add(role)
                session.flush()
            roles[role_name] = role
        permissions: dict[str, Permission] = {}
        for perm_name, desc in PERMISSION_DEFINITIONS.items():
            perm = session.scalars(select(Permission).where(Permission.name == perm_name)).first()
            if perm is None:
                perm = Permission(name=perm_name, description=desc)
                session.add(perm)
                session.flush()
            permissions[perm_name] = perm
        for role_name, perm_names in ROLE_PERMISSIONS.items():
            role = roles[role_name]
            for perm_name in perm_names:
                permission = permissions[perm_name]
                existing = session.scalars(
                    select(RolePermission).where(
                        RolePermission.role_id == role.id,
                        RolePermission.permission_id == permission.id,
                    )
                ).first()
                if existing is None:
                    session.add(RolePermission(role_id=role.id, permission_id=permission.id))
        session.flush()
        return roles

    def ensure_ready_sync(self) -> dict[str, int]:
        """Seed RBAC rows and backfill roles/usernames for pre-Phase-6 accounts."""

        if not self.enabled:
            return {"seeded": 0, "roles_assigned": 0, "usernames_backfilled": 0}
        assigned = 0
        backfilled = 0
        with self.database.session() as session:
            roles = self._seed_rbac(session)
            user_role = roles[ROLE_USER]
            for user in session.scalars(select(User)).all():
                has_role = session.scalars(select(UserRole).where(UserRole.user_id == user.id)).first()
                if has_role is None:
                    session.add(UserRole(user_id=user.id, role_id=user_role.id, created_at=_utcnow(), updated_at=_utcnow()))
                    assigned += 1
                if not user.username:
                    candidate = f"user_{user.id}"
                    while session.scalars(select(User).where(func.lower(User.username) == candidate.lower())).first() is not None:
                        candidate = f"user_{user.id}_{secrets.token_hex(2)}"
                    user.username = candidate
                    backfilled += 1
            session.flush()
        return {"seeded": 1, "roles_assigned": assigned, "usernames_backfilled": backfilled}

    def _role_for_user(self, session: Any, user_id: int) -> str:
        row = session.execute(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user_id)
        ).first()
        return normalize_role(row[0] if row else ROLE_USER)

    @staticmethod
    def _user_dict(session: Any, user: User) -> dict[str, Any]:
        role_name = ROLE_USER
        row = session.execute(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user.id)
        ).first()
        if row and row[0] in ROLE_ORDER:
            role_name = row[0]
        permissions = sorted(permissions_for_role(role_name))
        return {
            "id": user.id,
            "email": user.email,
            "username": user.username,
            "display_name": user.display_name,
            "is_active": bool(user.is_active),
            "created_at": _iso(user.created_at),
            "role": role_name,
            "role_label": ROLE_LABELS.get(role_name, role_name),
            "roles": [role_name],
            "permissions": permissions,
        }

    def get_user_by_id_sync(self, user_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self.database.session() as session:
            user = session.get(User, user_id)
            return self._user_dict(session, user) if user is not None else None

    def get_user_by_email_sync(self, email: str) -> dict[str, Any] | None:
        self.require_database()
        normalized = (email or "").strip().lower()
        with self.database.session() as session:
            user = session.scalars(select(User).where(func.lower(User.email) == normalized)).first()
            if user is None:
                return None
            data = self._user_dict(session, user)
            data["password_hash"] = user.password_hash
            return data

    def get_user_by_username_sync(self, username: str) -> dict[str, Any] | None:
        self.require_database()
        with self.database.session() as session:
            user = session.scalars(select(User).where(func.lower(User.username) == username.strip().lower())).first()
            return self._user_dict(session, user) if user is not None else None

    def _set_role(self, session: Any, user_id: int, role_name: str, assigned_by: int | None = None) -> None:
        role = session.scalars(select(Role).where(Role.name == role_name)).first()
        if role is None:
            role = Role(name=role_name, description=ROLE_LABELS.get(role_name, role_name))
            session.add(role)
            session.flush()
        existing = session.scalars(select(UserRole).where(UserRole.user_id == user_id)).first()
        if existing is None:
            session.add(
                UserRole(
                    user_id=user_id,
                    role_id=role.id,
                    assigned_by=assigned_by,
                    created_at=_utcnow(),
                    updated_at=_utcnow(),
                )
            )
        else:
            existing.role_id = role.id
            existing.assigned_by = assigned_by
            existing.updated_at = _utcnow()
        session.flush()

    def has_super_admin_sync(self) -> bool:
        if not self.enabled:
            return False
        with self.database.session() as session:
            row = session.execute(
                select(UserRole.id).join(Role, Role.id == UserRole.role_id).where(Role.name == ROLE_SUPER_ADMIN).limit(1)
            ).first()
            return row is not None

    def set_user_role_unchecked_sync(self, user_id: int, role_name: str, assigned_by: int | None = None) -> dict[str, Any]:
        """Internal/bootstrap helper; API role changes always go through audited methods."""

        self.require_database()
        normalized = normalize_role(role_name)
        with self.database.session() as session:
            user = session.get(User, user_id)
            if user is None:
                raise ResourceNotFoundError("用户不存在。")
            self._seed_rbac(session)
            self._set_role(session, user_id, normalized, assigned_by)
            session.flush()
            return self._user_dict(session, user)

    def bootstrap_super_admin_sync(
        self,
        *,
        email: str,
        password_hash: str,
        username: str,
        display_name: str | None = None,
    ) -> dict[str, Any] | None:
        """Create the initial super admin only when no super admin exists.

        Credentials come exclusively from controlled environment variables or CLI script;
        there is no public default password or HTTP bootstrap endpoint.
        """

        if not self.enabled:
            return None
        normalized_email = email.strip().lower()
        normalized_username = normalize_username(username)
        with self.database.session() as session:
            roles = self._seed_rbac(session)
            super_role = roles[ROLE_SUPER_ADMIN]
            existing_super = session.execute(
                select(UserRole.id).where(UserRole.role_id == super_role.id).limit(1)
            ).first()
            if existing_super is not None:
                return None
            user = session.scalars(select(User).where(func.lower(User.email) == normalized_email)).first()
            if user is None:
                user = User(
                    email=normalized_email,
                    username=normalized_username,
                    password_hash=password_hash,
                    display_name=(display_name or normalized_username)[:80],
                    is_active=True,
                    created_at=_utcnow(),
                    updated_at=_utcnow(),
                )
                session.add(user)
                session.flush()
            else:
                # Upgrade a pre-provisioned account created via the controlled CLI.
                duplicate_username = session.scalars(
                    select(User).where(
                        func.lower(User.username) == normalized_username.lower(),
                        User.id != user.id,
                    )
                ).first()
                if duplicate_username is None:
                    user.username = normalized_username
                user.is_active = True
                user.updated_at = _utcnow()
                session.flush()
            self._set_role(session, user.id, ROLE_SUPER_ADMIN)
            session.add(
                AdminAuditLog(
                    actor_user_id=None,
                    actor_role="system",
                    action="bootstrap.super_admin",
                    target_type="user",
                    target_id=str(user.id),
                    result="success",
                    detail={"email": normalized_email, "source": "controlled_bootstrap"},
                    created_at=_utcnow(),
                )
            )
            session.flush()
            return self._user_dict(session, user)

    # ------------------------------------------------------------------
    # Invitation registration & management
    # ------------------------------------------------------------------
    def register_with_invitation_sync(
        self,
        *,
        email: str,
        password_hash: str,
        username: str,
        display_name: str | None,
        invitation_code: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        normalized_email = email.strip().lower()
        normalized_username = normalize_username(username)
        code_hash = hash_invitation_code(invitation_code)
        if not normalize_invitation_code(invitation_code):
            raise InvalidInvitationError("请输入有效的邀请码。")
        now = _utcnow()
        with self.database.session() as session:
            roles = self._seed_rbac(session)
            invitation = session.scalars(select(Invitation).where(Invitation.code_hash == code_hash)).first()
            if invitation is None:
                raise InvalidInvitationError("邀请码不存在，请检查后重试。")
            if invitation.status == "disabled":
                raise InvalidInvitationError("该邀请码已被禁用。")
            if invitation.status == "revoked":
                raise InvalidInvitationError("该邀请码已被撤销。")
            if invitation.expires_at is not None and _as_utc(invitation.expires_at) < now:
                raise InvalidInvitationError("该邀请码已过期。")
            if invitation.used_count >= invitation.max_uses:
                raise InvalidInvitationError("该邀请码已达到使用次数上限。")
            existing_email = session.scalars(select(User).where(func.lower(User.email) == normalized_email)).first()
            if existing_email is not None:
                raise EmailAlreadyExistsError("该邮箱已注册，请直接登录。")
            existing_username = session.scalars(
                select(User).where(func.lower(User.username) == normalized_username.lower())
            ).first()
            if existing_username is not None:
                raise ConflictError("该用户名已被使用，请更换一个用户名。")

            # Atomic conditional claim prevents concurrent over-use on both PostgreSQL and SQLite.
            claim = session.execute(
                update(Invitation)
                .where(
                    Invitation.id == invitation.id,
                    Invitation.status == "active",
                    Invitation.used_count < Invitation.max_uses,
                    or_(Invitation.expires_at.is_(None), Invitation.expires_at > now),
                )
                .values(used_count=Invitation.used_count + 1, updated_at=now)
            )
            if claim.rowcount != 1:
                raise InvalidInvitationError("该邀请码已失效或已达到使用次数上限。")

            user = User(
                email=normalized_email,
                username=normalized_username,
                password_hash=password_hash,
                display_name=(display_name or normalized_username).strip()[:80],
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            try:
                session.flush()
            except IntegrityError as exc:
                raise ConflictError("邮箱或用户名已存在，请更换后重试。") from exc
            self._set_role(session, user.id, ROLE_USER)
            session.add(
                InvitationUsage(
                    invitation_id=invitation.id,
                    user_id=user.id,
                    email=normalized_email,
                    ip_address=(ip_address or "")[:64] or None,
                    user_agent=(user_agent or "")[:500] or None,
                    used_at=now,
                )
            )
            session.flush()
            session.refresh(invitation)
            return self._user_dict(session, user)

    def _invitation_dict(self, invitation: Invitation, creator: User | None = None) -> dict[str, Any]:
        now = _utcnow()
        expires_at = _as_utc(invitation.expires_at)
        if invitation.status == "revoked":
            effective = "revoked"
        elif invitation.status == "disabled":
            effective = "disabled"
        elif expires_at is not None and expires_at < now:
            effective = "expired"
        elif invitation.used_count >= invitation.max_uses:
            effective = "exhausted"
        else:
            effective = "active"
        return {
            "id": invitation.id,
            "code_masked": mask_invitation_code(invitation.code_prefix),
            "code_prefix": invitation.code_prefix,
            "created_by": invitation.created_by,
            "created_by_username": creator.username if creator else None,
            "created_by_email": creator.email if creator else None,
            "created_at": _iso(invitation.created_at),
            "expires_at": _iso(invitation.expires_at),
            "max_uses": invitation.max_uses,
            "used_count": invitation.used_count,
            "remaining_uses": max(0, invitation.max_uses - invitation.used_count),
            "single_use": invitation.max_uses == 1,
            "status": effective,
            "raw_status": invitation.status,
            "note": invitation.note,
            "updated_at": _iso(invitation.updated_at),
        }

    def _audit(
        self,
        session: Any,
        actor: dict[str, Any] | None,
        action: str,
        target_type: str | None = None,
        target_id: str | None = None,
        result: str = "success",
        detail: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        actor_id = int(actor["id"]) if actor and actor.get("id") else None
        actor_role = str(actor.get("role") or "system") if actor else "system"
        session.add(
            AdminAuditLog(
                actor_user_id=actor_id,
                actor_role=actor_role,
                action=action,
                target_type=target_type,
                target_id=str(target_id) if target_id is not None else None,
                result=result,
                detail=detail,
                ip_address=(ip_address or "")[:64] or None,
                user_agent=(user_agent or "")[:500] or None,
                created_at=_utcnow(),
            )
        )

    def record_audit_sync(
        self,
        *,
        actor: dict[str, Any],
        action: str,
        target_type: str | None = None,
        target_id: str | None = None,
        result: str = "success",
        detail: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Persist a standalone audit entry (e.g. denied sensitive operation)."""

        self.require_database()
        with self.database.session() as session:
            self._audit(session, actor, action, target_type, target_id, result, detail, ip_address, user_agent)
            session.flush()

    def create_invitations_sync(
        self,
        *,
        actor: dict[str, Any],
        count: int = 1,
        max_uses: int = 1,
        expires_at: datetime | None = None,
        note: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> list[dict[str, Any]]:
        self.require_database()
        if count < 1 or count > 50:
            raise InvalidSearchQueryError("一次可生成 1–50 个邀请码。")
        if max_uses < 1 or max_uses > 1000:
            raise InvalidSearchQueryError("每个邀请码可使用次数需在 1–1000 之间。")
        now = _utcnow()
        if expires_at is not None:
            expires_at = _as_utc(expires_at)
            if expires_at is None or expires_at <= now:
                raise InvalidSearchQueryError("失效时间必须晚于当前时间。")
        clean_note = (note or "").strip()[:500] or None
        created: list[dict[str, Any]] = []
        with self.database.session() as session:
            self._seed_rbac(session)
            for _ in range(count):
                code = ""
                for _attempt in range(8):
                    candidate = generate_invitation_code()
                    code_hash = hash_invitation_code(candidate)
                    exists = session.scalars(select(Invitation.id).where(Invitation.code_hash == code_hash)).first()
                    if exists is None:
                        code = candidate
                        break
                if not code:
                    raise ConflictError("生成邀请码冲突，请重试。")
                invitation = Invitation(
                    code_hash=hash_invitation_code(code),
                    code_prefix=code[:8],
                    created_by=int(actor["id"]) if actor.get("id") else None,
                    created_at=now,
                    expires_at=expires_at,
                    max_uses=max_uses,
                    used_count=0,
                    status="active",
                    note=clean_note,
                    updated_at=now,
                )
                session.add(invitation)
                session.flush()
                self._audit(
                    session,
                    actor,
                    "invitation.create",
                    "invitation",
                    str(invitation.id),
                    detail={"max_uses": max_uses, "expires_at": _iso(expires_at), "single_use": max_uses == 1},
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
                data = self._invitation_dict(invitation)
                data["code"] = code
                data["code_content"] = code
                created.append(data)
            session.flush()
        return created

    def list_invitations_sync(self, *, status: str | None = None) -> list[dict[str, Any]]:
        self.require_database()
        with self.database.session() as session:
            rows = session.execute(
                select(Invitation, User).outerjoin(User, User.id == Invitation.created_by).order_by(Invitation.created_at.desc())
            ).all()
            items = [self._invitation_dict(inv, creator) for inv, creator in rows]
        if status:
            items = [item for item in items if item["status"] == status]
        return items

    def get_invitation_by_id_sync(self, invitation_id: int) -> Invitation | None:
        with self.database.session() as session:
            return session.get(Invitation, invitation_id)

    def update_invitation_status_sync(
        self,
        *,
        actor: dict[str, Any],
        invitation_id: int,
        status: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if status not in {"active", "disabled"}:
            raise InvalidSearchQueryError("邀请码状态仅支持 active 或 disabled。")
        with self.database.session() as session:
            invitation = session.scalars(
                select(Invitation).where(Invitation.id == invitation_id).with_for_update()
            ).first()
            if invitation is None:
                raise ResourceNotFoundError("邀请码不存在。")
            if invitation.status == "revoked":
                raise ConflictError("已撤销的邀请码不能重新启用。")
            previous = invitation.status
            invitation.status = status
            invitation.updated_at = _utcnow()
            self._audit(
                session,
                actor,
                "invitation.disable" if status == "disabled" else "invitation.enable",
                "invitation",
                str(invitation.id),
                detail={"from": previous, "to": status},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            session.flush()
            creator = session.get(User, invitation.created_by) if invitation.created_by else None
            return self._invitation_dict(invitation, creator)

    def revoke_invitation_sync(
        self,
        *,
        actor: dict[str, Any],
        invitation_id: int,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            invitation = session.scalars(
                select(Invitation).where(Invitation.id == invitation_id).with_for_update()
            ).first()
            if invitation is None:
                raise ResourceNotFoundError("邀请码不存在。")
            invitation.status = "revoked"
            invitation.updated_at = _utcnow()
            self._audit(
                session,
                actor,
                "invitation.revoke",
                "invitation",
                str(invitation.id),
                detail={"used_count": invitation.used_count, "was_unused": invitation.used_count == 0},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            session.flush()
            creator = session.get(User, invitation.created_by) if invitation.created_by else None
            return self._invitation_dict(invitation, creator)

    def list_invitation_usages_sync(self, invitation_id: int) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            invitation = session.get(Invitation, invitation_id)
            if invitation is None:
                raise ResourceNotFoundError("邀请码不存在。")
            creator = session.get(User, invitation.created_by) if invitation.created_by else None
            rows = session.execute(
                select(InvitationUsage, User)
                .outerjoin(User, User.id == InvitationUsage.user_id)
                .where(InvitationUsage.invitation_id == invitation_id)
                .order_by(InvitationUsage.used_at.desc())
            ).all()
            usages = [
                {
                    "id": usage.id,
                    "user_id": usage.user_id,
                    "email": usage.email or (user.email if user else None),
                    "username": user.username if user else None,
                    "ip_address": usage.ip_address,
                    "used_at": _iso(usage.used_at),
                }
                for usage, user in rows
            ]
            data = self._invitation_dict(invitation, creator)
            data["usages"] = usages
            data["usages_total"] = len(usages)
            return data

    # ------------------------------------------------------------------
    # Admin user management
    # ------------------------------------------------------------------
    def _admin_user_dict(self, session: Any, user: User) -> dict[str, Any]:
        data = self._user_dict(session, user)
        data["favorites_count"] = len(
            session.scalars(select(UserFavorite.id).where(UserFavorite.user_id == user.id)).all()
        )
        data["pdfs_count"] = len(session.scalars(select(UserPdf.id).where(UserPdf.user_id == user.id)).all())
        return data

    def create_user_direct_sync(
        self,
        *,
        actor: dict[str, Any],
        email: str,
        username: str,
        password_hash: str,
        display_name: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        """Super-admin controlled direct creation of an ordinary user (audited, never logs password)."""

        self.require_database()
        if normalize_role(actor.get("role")) != ROLE_SUPER_ADMIN:
            raise PermissionDeniedError("只有超级管理员可以直接创建普通用户。")
        normalized_email = email.strip().lower()
        normalized_username = normalize_username(username)
        now = _utcnow()
        with self.database.session() as session:
            roles = self._seed_rbac(session)
            if session.scalars(select(User).where(func.lower(User.email) == normalized_email)).first() is not None:
                raise EmailAlreadyExistsError("该邮箱已注册。")
            if session.scalars(select(User).where(func.lower(User.username) == normalized_username.lower())).first() is not None:
                raise ConflictError("该用户名已被使用，请更换一个用户名。")
            user = User(
                email=normalized_email,
                username=normalized_username,
                password_hash=password_hash,
                display_name=(display_name or normalized_username).strip()[:80],
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            try:
                session.flush()
            except IntegrityError as exc:
                raise ConflictError("邮箱或用户名已存在。") from exc
            self._set_role(session, user.id, ROLE_USER, assigned_by=int(actor["id"]))
            self._audit(
                session,
                actor,
                "user.create",
                "user",
                str(user.id),
                detail={"email": normalized_email, "username": normalized_username, "role": ROLE_USER},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            session.flush()
            return self._admin_user_dict(session, user)

    def list_users_sync(
        self,
        *,
        q: str | None = None,
        role: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        self.require_database()
        page = max(1, page)
        page_size = max(1, min(100, page_size))
        with self.database.session() as session:
            rows = session.execute(
                select(User, Role.name)
                .outerjoin(UserRole, UserRole.user_id == User.id)
                .outerjoin(Role, Role.id == UserRole.role_id)
                .order_by(User.created_at.desc(), User.id.desc())
            ).all()
            items: list[dict[str, Any]] = []
            needle = (q or "").strip().lower()
            for user, role_name in rows:
                effective_role = normalize_role(role_name)
                if role and effective_role != normalize_role(role):
                    continue
                if status == "active" and not user.is_active:
                    continue
                if status == "disabled" and user.is_active:
                    continue
                if needle:
                    haystack = " ".join(
                        [user.email or "", user.username or "", user.display_name or ""]
                    ).lower()
                    if needle not in haystack:
                        continue
                item = self._admin_user_dict(session, user)
                item["role"] = effective_role
                item["role_label"] = ROLE_LABELS.get(effective_role, effective_role)
                items.append(item)
            total = len(items)
            start = (page - 1) * page_size
            paged = items[start : start + page_size]
            return {"items": paged, "total": total, "page": page, "page_size": page_size}

    def _lock_target_user(self, session: Any, target_id: int) -> User:
        user = session.scalars(select(User).where(User.id == target_id).with_for_update()).first()
        if user is None:
            raise ResourceNotFoundError("用户不存在。")
        return user

    def update_user_status_sync(
        self,
        *,
        actor: dict[str, Any],
        target_id: int,
        is_active: bool,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        actor_role = normalize_role(actor.get("role"))
        if actor_role not in (ROLE_ADMIN, ROLE_SUPER_ADMIN):
            raise PermissionDeniedError("只有管理员可以禁用或启用用户。")
        if int(actor["id"]) == int(target_id):
            raise PermissionDeniedError("不能修改自己的账户状态。")
        with self.database.session() as session:
            target = self._lock_target_user(session, target_id)
            target_role = self._role_for_user(session, target.id)
            if target_role == ROLE_SUPER_ADMIN:
                raise PermissionDeniedError("任何管理员都不能修改或禁用超级管理员账号。")
            if target_role == ROLE_ADMIN and actor_role != ROLE_SUPER_ADMIN:
                raise PermissionDeniedError("普通管理员不能修改其他管理员账号。")
            previous = bool(target.is_active)
            target.is_active = bool(is_active)
            target.updated_at = _utcnow()
            self._audit(
                session,
                actor,
                "user.enable" if is_active else "user.disable",
                "user",
                str(target.id),
                detail={"from_active": previous, "to_active": bool(is_active), "target_role": target_role},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            session.flush()
            return self._admin_user_dict(session, target)

    def update_user_role_sync(
        self,
        *,
        actor: dict[str, Any],
        target_id: int,
        new_role: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        actor_role = normalize_role(actor.get("role"))
        if actor_role != ROLE_SUPER_ADMIN:
            raise PermissionDeniedError("只有超级管理员可以设置或撤销管理员权限。")
        requested_role = normalize_role(new_role)
        if requested_role not in (ROLE_USER, ROLE_ADMIN):
            raise PermissionDeniedError("只能设置普通用户或管理员；超级管理员只能通过受控引导创建或恢复。")
        if int(actor["id"]) == int(target_id):
            raise PermissionDeniedError("不能修改自己的超级管理员角色。")
        with self.database.session() as session:
            self._seed_rbac(session)
            target = self._lock_target_user(session, target_id)
            old_role = self._role_for_user(session, target.id)
            if old_role == ROLE_SUPER_ADMIN:
                raise PermissionDeniedError("不能降级或修改超级管理员。")
            if old_role == requested_role:
                return self._admin_user_dict(session, target)
            self._set_role(session, target.id, requested_role, assigned_by=int(actor["id"]))
            target.updated_at = _utcnow()
            self._audit(
                session,
                actor,
                "user.role_change",
                "user",
                str(target.id),
                detail={"from": old_role, "to": requested_role},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            session.flush()
            return self._admin_user_dict(session, target)

    def delete_user_sync(
        self,
        *,
        actor: dict[str, Any],
        target_id: int,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if normalize_role(actor.get("role")) != ROLE_SUPER_ADMIN:
            raise PermissionDeniedError("只有超级管理员可以删除普通用户。")
        if int(actor["id"]) == int(target_id):
            raise PermissionDeniedError("不能删除自己的账户。")
        with self.database.session() as session:
            target = self._lock_target_user(session, target_id)
            target_role = self._role_for_user(session, target.id)
            if target_role != ROLE_USER:
                raise PermissionDeniedError("只能删除普通用户；请先撤销管理员权限。")
            has_shared = session.scalars(
                select(SharedPaper.id).where(SharedPaper.owner_user_id == target.id).limit(1)
            ).first()
            if has_shared is not None:
                raise ConflictError("该用户拥有共享文献记录，请先处理共享文献后再删除用户。")
            deleted_email = target.email
            deleted_username = target.username
            # Collect storage keys for reference cleanup after deleting this user's PDFs.
            storage_keys = list(
                session.scalars(select(UserPdf.storage_key).where(UserPdf.user_id == target.id)).all()
            )
            session.delete(target)
            session.flush()
            for key in set(storage_keys):
                still_used_pdf = session.scalars(select(UserPdf.id).where(UserPdf.storage_key == key).limit(1)).first()
                still_used_shared = session.scalars(
                    select(SharedPaper.id).where(SharedPaper.storage_key == key).limit(1)
                ).first()
                if still_used_pdf is None and still_used_shared is None:
                    blob = session.scalars(select(PdfBlob).where(PdfBlob.storage_key == key)).first()
                    if blob is not None:
                        session.delete(blob)
            self._audit(
                session,
                actor,
                "user.delete",
                "user",
                str(target_id),
                detail={"deleted_email": deleted_email, "deleted_username": deleted_username},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            session.flush()
            return {"ok": True, "deleted_user_id": target_id}

    # ------------------------------------------------------------------
    # Audit log queries & admin overview
    # ------------------------------------------------------------------
    @staticmethod
    def _audit_dict(log: AdminAuditLog, actor: User | None) -> dict[str, Any]:
        return {
            "id": log.id,
            "actor_user_id": log.actor_user_id,
            "actor_username": actor.username if actor else None,
            "actor_email": actor.email if actor else None,
            "actor_role": log.actor_role,
            "action": log.action,
            "target_type": log.target_type,
            "target_id": log.target_id,
            "result": log.result,
            "detail": log.detail,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent,
            "created_at": _iso(log.created_at),
        }

    def list_audit_logs_sync(
        self,
        *,
        action: str | None = None,
        actor_user_id: int | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        self.require_database()
        page = max(1, page)
        page_size = max(1, min(200, page_size))
        with self.database.session() as session:
            query = select(AdminAuditLog, User).outerjoin(User, User.id == AdminAuditLog.actor_user_id)
            count_query = select(func.count(AdminAuditLog.id))
            if action:
                query = query.where(AdminAuditLog.action == action)
                count_query = count_query.where(AdminAuditLog.action == action)
            if actor_user_id:
                query = query.where(AdminAuditLog.actor_user_id == actor_user_id)
                count_query = count_query.where(AdminAuditLog.actor_user_id == actor_user_id)
            total = int(session.scalar(count_query) or 0)
            rows = session.execute(
                query.order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
            items = [self._audit_dict(log, actor) for log, actor in rows]
            return {"items": items, "total": total, "page": page, "page_size": page_size}

    def admin_overview_sync(self, *, actor: dict[str, Any]) -> dict[str, Any]:
        self.require_database()
        actor_role = normalize_role(actor.get("role"))
        with self.database.session() as session:
            users_total = int(session.scalar(select(func.count(User.id))) or 0)
            users_active = int(session.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0)
            role_counts = {role: 0 for role in (ROLE_USER, ROLE_ADMIN, ROLE_SUPER_ADMIN)}
            rows = session.execute(
                select(Role.name, func.count(UserRole.id)).join(UserRole, UserRole.role_id == Role.id).group_by(Role.name)
            ).all()
            for role_name, count in rows:
                if role_name in role_counts:
                    role_counts[role_name] = int(count)
            invitations_total = int(session.scalar(select(func.count(Invitation.id))) or 0)
            now = _utcnow()
            invitations_active = int(
                session.scalar(
                    select(func.count(Invitation.id)).where(
                        Invitation.status == "active",
                        Invitation.used_count < Invitation.max_uses,
                        or_(Invitation.expires_at.is_(None), Invitation.expires_at > now),
                    )
                )
                or 0
            )
            papers_total = int(session.scalar(select(func.count(Paper.id))) or 0)
            pdf_files_total = int(session.scalar(select(func.count(UserPdf.id))) or 0)
            storage_bytes = int(session.scalar(select(func.coalesce(func.sum(PdfBlob.file_size), 0))) or 0)
            shared_total = int(session.scalar(select(func.count(SharedPaper.id))) or 0)
            shared_approved = int(
                session.scalar(select(func.count(SharedPaper.id)).where(SharedPaper.status == "approved")) or 0
            )
            pending_requests = int(
                session.scalar(select(func.count(SharingRequest.id)).where(SharingRequest.status == "pending")) or 0
            )
            open_reports = int(session.scalar(select(func.count(UserReport.id)).where(UserReport.status == "open")) or 0)
            shared_favorites = int(session.scalar(select(func.count(UserSharedFavorite.id))) or 0)
            return {
                "users": {
                    "total": users_total,
                    "active": users_active,
                    "disabled": users_total - users_active,
                    "roles": role_counts,
                },
                "invitations": {"total": invitations_total, "active": invitations_active},
                "papers": {"total": papers_total},
                "storage": {"private_pdf_count": pdf_files_total, "private_pdf_bytes": storage_bytes},
                "shared_library": {
                    "total": shared_total,
                    "approved": shared_approved,
                    "pending_requests": pending_requests,
                    "open_reports": open_reports,
                    "favorites": shared_favorites,
                },
                "viewer_role": actor_role,
            }

    # ------------------------------------------------------------------
    # System-level settings (super admin only for writes)
    # ------------------------------------------------------------------
    DEFAULT_SYSTEM_SETTINGS: dict[str, Any] = {
        "site_notice": "",
        "shared_library_enabled": True,
        "shared_upload_enabled": True,
        "shared_download_enabled": True,
    }

    def get_settings_sync(self) -> dict[str, Any]:
        self.require_database()
        result = dict(self.DEFAULT_SYSTEM_SETTINGS)
        with self.database.session() as session:
            rows = session.scalars(select(SystemSetting)).all()
            for row in rows:
                if row.key in result:
                    result[row.key] = row.value_json
        return result

    def update_settings_sync(
        self,
        *,
        actor: dict[str, Any],
        updates: dict[str, Any],
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        if normalize_role(actor.get("role")) != ROLE_SUPER_ADMIN:
            raise PermissionDeniedError("只有超级管理员可以修改系统级设置。")
        allowed = set(self.DEFAULT_SYSTEM_SETTINGS.keys())
        unknown = [key for key in updates if key not in allowed]
        if unknown:
            raise InvalidSearchQueryError(f"不支持的设置项：{', '.join(unknown)}")
        cleaned: dict[str, Any] = {}
        for key, value in updates.items():
            if key == "site_notice":
                text = str(value or "").strip()
                if len(text) > 500:
                    raise InvalidSearchQueryError("站点公告不能超过 500 个字符。")
                cleaned[key] = text
            else:
                if not isinstance(value, bool):
                    raise InvalidSearchQueryError(f"设置项 {key} 必须是布尔值。")
                cleaned[key] = value
        now = _utcnow()
        with self.database.session() as session:
            before = dict(self.DEFAULT_SYSTEM_SETTINGS)
            for row in session.scalars(select(SystemSetting)).all():
                if row.key in before:
                    before[row.key] = row.value_json
            for key, value in cleaned.items():
                row = session.get(SystemSetting, key)
                if row is None:
                    row = SystemSetting(key=key, value_json=value, updated_by=int(actor["id"]), updated_at=now)
                    session.add(row)
                else:
                    row.value_json = value
                    row.updated_by = int(actor["id"])
                    row.updated_at = now
            self._audit(
                session,
                actor,
                "system.settings_update",
                "system_settings",
                "global",
                detail={"changed_keys": sorted(cleaned.keys()), "before": {k: before.get(k) for k in cleaned}, "after": cleaned},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            session.flush()
        result = dict(self.DEFAULT_SYSTEM_SETTINGS)
        result.update(cleaned)
        return result

    # ------------------------------------------------------------------
    # Profile / password helpers
    # ------------------------------------------------------------------
    def update_profile_sync(
        self,
        user_id: int,
        *,
        username: str | None = None,
        display_name: str | None = None,
    ) -> dict[str, Any]:
        self.require_database()
        with self.database.session() as session:
            user = session.get(User, user_id)
            if user is None:
                raise ResourceNotFoundError("用户不存在。")
            if username is not None:
                cleaned_username = normalize_username(username)
                duplicate = session.scalars(
                    select(User).where(
                        func.lower(User.username) == cleaned_username.lower(),
                        User.id != user_id,
                    )
                ).first()
                if duplicate is not None:
                    raise ConflictError("该用户名已被使用，请更换一个用户名。")
                user.username = cleaned_username
            if display_name is not None:
                value = display_name.strip()
                if len(value) > 80:
                    raise InvalidSearchQueryError("昵称不能超过 80 个字符。")
                user.display_name = value or None
            user.updated_at = _utcnow()
            session.flush()
            return self._user_dict(session, user)

    def update_password_hash_sync(self, user_id: int, password_hash: str) -> bool:
        self.require_database()
        with self.database.session() as session:
            user = session.get(User, user_id)
            if user is None:
                return False
            user.password_hash = password_hash
            user.updated_at = _utcnow()
            session.flush()
            return True