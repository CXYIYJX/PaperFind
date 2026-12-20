from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

API_URL = "https://api.core.ac.uk/v3/search/works"


def _clean_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


class CoreSource:
    """CORE API v3. Requires CORE_API_KEY; skipped safely when it is absent."""

    name = "core"
    provider_label = "CORE"

    def __init__(self, http: HttpClient, *, api_key: str | None = None) -> None:
        self.http = http
        self.api_key = (api_key or "").strip() or None

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def skip_message(self) -> str:
        return "未配置 CORE_API_KEY，已跳过 CORE 来源。"

    async def collect(self, doi: str) -> list[RawLocation]:
        if not self.api_key:
            return []
        response = await self.http.get(
            API_URL,
            params={"q": f'doi:"{doi}"', "limit": "3"},
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        if response.status_code == 404:
            return []
        if response.status_code in (401, 403):
            raise UpstreamError("CORE API Key 无效或没有访问权限。", service="core")
        if response.status_code == 429:
            raise UpstreamError("CORE 请求频率受限，请稍后重试。", service="core")
        if response.status_code != 200:
            raise UpstreamError(
                f"CORE 返回异常状态（HTTP {response.status_code}）。",
                service="core",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("CORE 返回了无法解析的数据。", service="core") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("CORE 返回的数据结构不完整。", service="core")

        results = payload.get("results")
        if not isinstance(results, list):
            return []

        locations: list[RawLocation] = []
        for item in results[:3]:
            if not isinstance(item, dict):
                continue
            item_doi = _clean_text(item.get("doi"))
            if item_doi:
                item_doi = item_doi.lower().removeprefix("https://doi.org/").removeprefix("http://doi.org/")
                if item_doi != doi.lower():
                    continue

            title = _clean_text(item.get("title"))
            year = item.get("yearPublished") or item.get("year")
            published_date = str(year) if isinstance(year, (int, str)) and str(year).strip() else None
            license_value = _clean_text(item.get("license"))
            host_name = _clean_text(item.get("source")) or "CORE"
            landing = clean_http_url(item.get("sourceUrl")) or clean_http_url(item.get("url"))

            urls: list[str] = []
            download_url = clean_http_url(item.get("downloadUrl"))
            if download_url:
                urls.append(download_url)
            source_urls = item.get("sourceFulltextUrls")
            if isinstance(source_urls, list):
                for raw in source_urls:
                    cleaned = clean_http_url(raw)
                    if cleaned and cleaned not in urls:
                        urls.append(cleaned)
            links = item.get("links")
            if isinstance(links, list):
                for link in links:
                    if not isinstance(link, dict):
                        continue
                    cleaned = clean_http_url(link.get("url"))
                    if not cleaned:
                        continue
                    ltype = str(link.get("type") or "").lower()
                    if "pdf" in ltype or ltype in {"download", "fulltext"}:
                        if cleaned not in urls:
                            urls.append(cleaned)

            if not urls and landing:
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name=host_name,
                        host_type="repository",
                        license=license_value,
                        landing_page_url=landing,
                        published_date=published_date,
                    )
                )
                continue

            for url in urls:
                path = urlsplit(url).path.lower()
                is_pdf = path.endswith(".pdf") or url == download_url
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name=host_name,
                        host_type="repository",
                        license=license_value,
                        pdf_url=url if is_pdf else None,
                        landing_page_url=landing if landing and landing != url else (None if is_pdf else url),
                        is_best=bool(title),
                        published_date=published_date,
                    )
                )
        return locations