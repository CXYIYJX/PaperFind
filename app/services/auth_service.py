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
    def __init__(self, persistence: PersistenceService, settings: Settings, secret: str) -> None:
        self.persistence = persistence
        self.settings = settings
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

    def hash_password(self, password: str) -> str:
        return self.password_hasher.hash(password)

    def verify_password(self, password_hash: str, password: str) -> bool:
        try:
            return self.password_hasher.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False
        except Exception:
            return False

    async def register(self, email: str, password: str, display_name: str | None = None) -> dict[str, Any]:
        if not self.persistence.enabled:
            raise DatabaseUnavailableError("数据库尚未配置，暂时无法注册账户。")
        normalized = self._normalize_email(email)
        pwd = self._validate_password(password)
        name = (display_name or "").strip()[:80] or None
        password_hash = await run_in_threadpool(self.hash_password, pwd)
        user = await run_in_threadpool(self.persistence.create_user_sync, normalized, password_hash, name)
        if user is None:
            raise EmailAlreadyExistsError("该邮箱已注册，请直接登录。")
        return user

    async def login(self, email: str, password: str) -> dict[str, Any]:
        if not self.persistence.enabled:
            raise DatabaseUnavailableError("数据库尚未配置，暂时无法登录。")
        normalized = (email or "").strip().lower()
        user = await run_in_threadpool(self.persistence.get_user_by_email_sync, normalized) if normalized else None
        if user is None:
            # Equalize hashing cost for unknown email addresses.
            await run_in_threadpool(self.verify_password, self._dummy_hash, password or "")
            raise InvalidCredentialsError("邮箱或密码不正确。")
        ok = await run_in_threadpool(self.verify_password, user.get("password_hash", ""), password or "")
        if not ok or not user.get("is_active", True):
            raise InvalidCredentialsError("邮箱或密码不正确。")
        safe_user = {k: v for k, v in user.items() if k != "password_hash"}
        return safe_user

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        if not self.persistence.enabled:
            return None
        return await run_in_threadpool(self.persistence.get_user_by_id_sync, user_id)

    async def update_profile(self, user_id: int, display_name: str | None) -> dict[str, Any] | None:
        if not self.persistence.enabled:
            raise DatabaseUnavailableError("数据库尚未配置。")
        return await run_in_threadpool(self.persistence.update_user_profile_sync, user_id, display_name)

    def create_session_token(self, user_id: int) -> str:
        return self.signer.sign(user_id)

    def verify_session_token(self, token: str | None) -> int | None:
        return self.signer.verify(token)