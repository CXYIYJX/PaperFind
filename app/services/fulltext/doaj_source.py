from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlsplit

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

API_BASE = "https://doaj.org/api/search/articles/"


def _clean_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _year(value: Any) -> str | None:
    text = _clean_text(value)
    if not text:
        return None
    text = text[:4]
    return text if text.isdigit() else None


class DoajSource:
    """Directory of Open Access Journals public API (metadata and source links)."""

    name = "doaj"
    provider_label = "DOAJ"

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def collect(self, doi: str) -> list[RawLocation]:
        query = quote(f"doi:{doi}", safe="")
        response = await self.http.get(
            f"{API_BASE}{query}",
            headers={"Accept": "application/json"},
        )
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise UpstreamError(
                f"DOAJ 返回异常状态（HTTP {response.status_code}）。",
                service="doaj",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("DOAJ 返回了无法解析的数据。", service="doaj") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("DOAJ 返回的数据结构不完整。", service="doaj")

        results = payload.get("results")
        if not isinstance(results, list):
            return []

        locations: list[RawLocation] = []
        for item in results[:3]:
            if not isinstance(item, dict):
                continue
            bibjson = item.get("bibjson")
            if not isinstance(bibjson, dict):
                continue

            identifiers = bibjson.get("identifier")
            matched = False
            if isinstance(identifiers, list):
                for identifier in identifiers:
                    if not isinstance(identifier, dict):
                        continue
                    if (
                        str(identifier.get("type") or "").strip().lower() == "doi"
                        and str(identifier.get("id") or "").strip().lower() == doi.lower()
                    ):
                        matched = True
                        break
            if not matched:
                continue

            journal = bibjson.get("journal") if isinstance(bibjson.get("journal"), dict) else {}
            journal_title = _clean_text(journal.get("title"))
            published_date = _year(bibjson.get("year"))
            links = bibjson.get("link") if isinstance(bibjson.get("link"), list) else []
            fulltext_urls: list[str] = []
            for link in links:
                if not isinstance(link, dict):
                    continue
                if str(link.get("type") or "").strip().lower() != "fulltext":
                    continue
                cleaned = clean_http_url(link.get("url"))
                if cleaned and cleaned not in fulltext_urls:
                    fulltext_urls.append(cleaned)

            for url in fulltext_urls:
                path = urlsplit(url).path.lower()
                is_pdf = path.endswith(".pdf")
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name=journal_title,
                        host_type="publisher",
                        version="publishedVersion",
                        pdf_url=url if is_pdf else None,
                        landing_page_url=None if is_pdf else url,
                        is_best=True,
                        published_date=published_date,
                    )
                )
        return locations