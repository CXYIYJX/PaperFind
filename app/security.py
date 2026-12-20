from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from app.errors import PDFTokenError


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


class PdfTokenSigner:
    """Signs PDF URLs so the preview/download endpoints never proxy arbitrary URLs."""

    def __init__(self, secret: str, ttl_seconds: int = 6 * 60 * 60) -> None:
        if not secret:
            raise ValueError("secret must not be empty")
        self._secret = secret.encode("utf-8")
        self.ttl_seconds = max(60, int(ttl_seconds))

    def _signature(self, payload_b64: str) -> str:
        digest = hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return _b64encode(digest)

    def sign(self, url: str, *, now: float | None = None) -> str:
        issued_at = time.time() if now is None else now
        payload = {"u": url, "e": int(issued_at + self.ttl_seconds)}
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        payload_b64 = _b64encode(raw)
        return f"{payload_b64}.{self._signature(payload_b64)}"

    def verify(self, token: str, *, now: float | None = None) -> str:
        if not token or token.count(".") != 1:
            raise PDFTokenError("PDF 访问链接无效，请重新检索。")

        payload_b64, signature = token.split(".", 1)
        expected = self._signature(payload_b64)
        if not hmac.compare_digest(signature, expected):
            raise PDFTokenError("PDF 访问链接校验失败，请重新检索。")

        try:
            payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
            url = payload["u"]
            expires_at = int(payload["e"])
        except Exception as exc:  # malformed payload
            raise PDFTokenError("PDF 访问链接无效，请重新检索。") from exc

        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            raise PDFTokenError("PDF 访问链接无效，请重新检索。")

        current = time.time() if now is None else now
        if expires_at < current:
            raise PDFTokenError("PDF 预览/下载链接已过期，请重新检索。")

        return url