from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import time
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.errors import (
    DatabaseUnavailableError,
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    InvalidSearchQueryError,
)
from app.services.access_control import normalize_invitation_code, normalize_username
from app.services.collaboration_store import CollaborationStore
from app.services.persistence import PersistenceService

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "paperfind_session"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


class SessionSigner:
    """HMAC-SHA256 signed session token stored in an HttpOnly cookie."""

    def __init__(self, secret: str, ttl_seconds: int = 7 * 24 * 3600) -> None:
        if not secret:
            raise ValueError("secret must not be empty")
        self._secret = secret.encode("utf-8")
        self.ttl_seconds = max(300, int(ttl_seconds))

    def _signature(self, payload_b64: str) -> str:
        digest = hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return _b64encode(digest)

    def sign(self, user_id: int, *, now: float | None = None) -> str:
        issued_at = time.time() if now is None else now
        payload = {"sub": int(user_id), "iat": int(issued_at), "exp": int(issued_at + self.ttl_seconds)}
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        payload_b64 = _b64encode(raw)
        return f"{payload_b64}.{self._signature(payload_b64)}"

    def verify(self, token: str | None, *, now: float | None = None) -> int | None:
        if not token or token.count(".") != 1:
            return None
        payload_b64, signature = token.split(".", 1)
        expected = self._signature(payload_b64)
        if not hmac.compare_digest(signature, expected):
            return None
        try:
            payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
            user_id = int(payload["sub"])
            expires_at = int(payload["exp"])
        except Exception:
            return None
        current = time.time() if now is None else now
        if expires_at < current or user_id <= 0:
            return None
        return user_id


class AuthService:
    def __init__(
        self,
        persistence: PersistenceService,
        settings: Settings,
        secret: str,
        collaboration: CollaborationStore | None = None,
    ) -> None:
        self.persistence = persistence
        self.settings = settings
        self.collaboration = collaboration
        self.password_hasher = PasswordHasher(
            time_cost=2,
            memory_cost=65536,
            parallelism=2,
            hash_len=32,
            salt_len=16,
        )
        self.signer = SessionSigner(secret, ttl_seconds=settings.session_ttl_seconds)
        # Used to keep login timing similar for unknown emails.
        self._dummy_hash = self.password_hasher.hash("PaperFind-dummy-password-for-timing")

    @staticmethod
    def _normalize_email(email: str) -> str:
        value = (email or "").strip().lower()
        if not value or len(value) > 254 or not EMAIL_RE.fullmatch(value):
            raise InvalidSearchQueryError("请输入有效的邮箱地址。")
        return value

    @staticmethod
    def _validate_password(password: str) -> str:
        value = password or ""
        if len(value) < 8:
            raise InvalidSearchQueryError("密码长度至少为 8 个字符。")
        if len(value) > 128:
            raise InvalidSearchQueryError("密码长度不能超过 128 个字符。")
        return value

    @staticmethod
    def _validate_username(username: str | None) -> str:
        try:
            return normalize_username(username)
        except ValueError as exc:
            raise InvalidSearchQueryError(str(exc)) from exc

    def hash_password(self, password: str) -> str:
        return self.password_hasher.hash(password)

    def verify_password(self, password_hash: str, password: str) -> bool:
        try:
            return self.password_hasher.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False
        except Exception:
            return False

    async def register(
        self,
        email: str,
        password: str,
        username: str | None = None,
        invitation_code: str | None = None,
        display_name: str | None = None,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        if not self.persistence.enabled or self.collaboration is None:
            raise DatabaseUnavailableError("数据库尚未配置，暂时无法注册账户。")
        normalized = self._normalize_email(email)
        pwd = self._validate_password(password)
        clean_username = self._validate_username(username)
        clean_code = normalize_invitation_code(invitation_code)
        if not clean_code:
            raise InvalidSearchQueryError("请输入邀请码后再注册。")
        name = (display_name or "").strip()[:80] or None
        password_hash = await run_in_threadpool(self.hash_password, pwd)
        user = await run_in_threadpool(
            self.collaboration.register_with_invitation_sync,
            email=normalized,
            password_hash=password_hash,
            username=clean_username,
            display_name=name,
            invitation_code=clean_code,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return user

    async def bootstrap_super_admin_from_env(self) -> dict[str, Any] | None:
        """Create the initial super admin from Railway/local environment variables only."""

        if self.collaboration is None:
            return None
        email = (self.settings.bootstrap_super_admin_email or "").strip().lower()
        password = self.settings.bootstrap_super_admin_password or ""
        username = (self.settings.bootstrap_super_admin_username or "").strip()
        if not email or not password or not username:
            return None
        normalized_email = self._normalize_email(email)
        if len(password) < 12:
            logger.warning("Bootstrap super admin skipped: password must be at least 12 characters.")
            return None
        try:
            normalized_username = normalize_username(username)
        except ValueError as exc:
            logger.warning("Bootstrap super admin skipped: %s", exc)
            return None
        if await run_in_threadpool(self.collaboration.has_super_admin_sync):
            return None
        password_hash = await run_in_threadpool(self.hash_password, password)
        created = await run_in_threadpool(
            self.collaboration.bootstrap_super_admin_sync,
            email=normalized_email,
            password_hash=password_hash,
            username=normalized_username,
            display_name=self.settings.bootstrap_super_admin_name,
        )
        if created is not None:
            logger.info("Bootstrap super admin ready (user_id=%s).", created.get("id"))
        return created

    async def login(self, email: str, password: str) -> dict[str, Any]:
        if not self.persistence.enabled:
            raise DatabaseUnavailableError("数据库尚未配置，暂时无法登录。")
        normalized = (email or "").strip().lower()
        if self.collaboration is not None:
            user = await run_in_threadpool(self.collaboration.get_user_by_email_sync, normalized) if normalized else None
        else:
            user = await run_in_threadpool(self.persistence.get_user_by_email_sync, normalized) if normalized else None
        if user is None:
            # Equalize hashing cost for unknown email addresses.
            await run_in_threadpool(self.verify_password, self._dummy_hash, password or "")
            raise InvalidCredentialsError("邮箱或密码不正确。")
        ok = await run_in_threadpool(self.verify_password, user.get("password_hash", ""), password or "")
        if not ok or not user.get("is_active", True):
            raise InvalidCredentialsError("邮箱或密码不正确。")
        return {k: v for k, v in user.items() if k != "password_hash"}

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        if not self.persistence.enabled:
            return None
        if self.collaboration is not None:
            return await run_in_threadpool(self.collaboration.get_user_by_id_sync, user_id)
        return await run_in_threadpool(self.persistence.get_user_by_id_sync, user_id)

    async def update_profile(
        self,
        user_id: int,
        display_name: str | None = None,
        *,
        username: str | None = None,
        update_username: bool = False,
        update_display_name: bool = False,
    ) -> dict[str, Any] | None:
        if not self.persistence.enabled:
            raise DatabaseUnavailableError("数据库尚未配置。")
        if self.collaboration is not None:
            return await run_in_threadpool(
                self.collaboration.update_profile_sync,
                user_id,
                username=username if update_username else None,
                display_name=display_name if update_display_name else None,
            )
        return await run_in_threadpool(self.persistence.update_user_profile_sync, user_id, display_name)

    async def change_password(self, user_id: int, current_password: str, new_password: str) -> dict[str, Any]:
        if not self.persistence.enabled or self.collaboration is None:
            raise DatabaseUnavailableError("数据库尚未配置。")
        user = await run_in_threadpool(self.collaboration.get_user_by_id_sync, user_id)
        if user is None:
            raise InvalidCredentialsError("登录状态已失效，请重新登录。")
        email_user = await run_in_threadpool(self.collaboration.get_user_by_email_sync, user["email"])
        if email_user is None:
            raise InvalidCredentialsError("邮箱或密码不正确。")
        ok = await run_in_threadpool(self.verify_password, email_user.get("password_hash", ""), current_password or "")
        if not ok:
            raise InvalidCredentialsError("当前密码不正确。")
        new_valid = self._validate_password(new_password)
        new_hash = await run_in_threadpool(self.hash_password, new_valid)
        updated = await run_in_threadpool(self.collaboration.update_password_hash_sync, user_id, new_hash)
        if not updated:
            raise InvalidCredentialsError("账户不存在或已失效。")
        return {"ok": True}

    def create_session_token(self, user_id: int) -> str:
        return self.signer.sign(user_id)

    def verify_session_token(self, token: str | None) -> int | None:
        return self.signer.verify(token)