from __future__ import annotations

from typing import Any
from urllib.parse import quote

from app.errors import UpstreamError
from app.services.http_client import HttpClient

API_BASE = "https://api.unpaywall.org/v2"


class UnpaywallService:
    name = "unpaywall"

    def __init__(self, http: HttpClient, email: str | None = None) -> None:
        self.http = http
        self.email = (email or "").strip() or None

    @property
    def configured(self) -> bool:
        return bool(self.email)

    async def fetch(self, doi: str) -> dict[str, Any] | None:
        if not self.email:
            return None

        url = f"{API_BASE}/{quote(doi, safe='/')}"
        response = await self.http.get(
            url,
            params={"email": self.email},
            headers={"Accept": "application/json"},
        )

        if response.status_code == 404:
            return None
        if response.status_code == 422:
            raise UpstreamError(
                "Unpaywall 拒绝了请求，请检查 UNPAYWALL_EMAIL 是否为有效邮箱。",
                service="unpaywall",
            )
        if response.status_code != 200:
            raise UpstreamError(
                f"Unpaywall 返回异常状态（HTTP {response.status_code}）。",
                service="unpaywall",
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Unpaywall 返回了无法解析的数据。", service="unpaywall") from exc

        if not isinstance(payload, dict):
            raise UpstreamError("Unpaywall 返回的数据结构不完整。", service="unpaywall")
        return payload