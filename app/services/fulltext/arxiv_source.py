from __future__ import annotations

import asyncio
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from urllib.parse import quote

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient
from app.services.source_throttle import arxiv_min_interval_seconds, get_throttle
from app.services.urls import clean_http_url

API_URL = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"


def _norm(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).lower()
    text = re.sub(r"[^\w]+", " ", text)
    return " ".join(text.split())


def _text(node: ET.Element, path: str) -> str | None:
    child = node.find(path)
    if child is None or child.text is None:
        return None
    text = " ".join(child.text.split())
    return text or None


class ArxivSource:
    """arXiv API (Atom XML), matching by arXiv ID, DOI or title + author."""

    name = "arxiv"
    provider_label = "arXiv"
    _lock = asyncio.Lock()
    _last_request_at = 0.0
    min_interval_seconds = 0.1

    def __init__(self, http: HttpClient, *, title: str | None = None) -> None:
        self.http = http
        self.title = (title or "").strip() or None

    async def _get(self, params: dict[str, str]):
        throttle = get_throttle()
        remaining = throttle.remaining_cooldown("arxiv")
        if remaining > 0:
            raise UpstreamError(
                f"arXiv API 请求频率受限（HTTP 429），处于退避冷却期，请约 {int(remaining) + 1} 秒后重试。",
                service="arxiv",
            )
        await throttle.wait("arxiv", arxiv_min_interval_seconds())
        response = await self.http.get(
            API_URL,
            params=params,
            headers={"Accept": "application/atom+xml"},
            retries=0,
            timeout=15.0,
        )
        if response.status_code == 429:
            retry_after = response.headers.get("retry-after")
            try:
                delay = float(str(retry_after).strip()) if retry_after else 30.0
            except ValueError:
                delay = 30.0
            delay = min(max(delay, 10.0), 120.0)
            throttle.set_cooldown("arxiv", delay)
            raise UpstreamError(
                f"arXiv API 请求频率受限（HTTP 429），已退避冷却约 {int(delay)} 秒。",
                service="arxiv",
            )
        return response

    async def collect(self, doi: str) -> list[RawLocation]:
        params: dict[str, str]
        doi_lower = doi.lower()
        expected_id: str | None = None
        if doi_lower.startswith("10.48550/arxiv."):
            expected_id = doi_lower.split("arxiv.", 1)[1].strip()
            params = {"id_list": expected_id, "max_results": "3"}
        elif self.title:
            params = {"search_query": f'ti:"{self.title}"', "max_results": "5"}
        else:
            params = {"search_query": f'all:"{doi}"', "max_results": "3"}

        response = await self._get(params)
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise UpstreamError(
                f"arXiv API 返回异常状态（HTTP {response.status_code}）。",
                service="arxiv",
            )
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError as exc:
            raise UpstreamError("arXiv API 返回了无法解析的数据。", service="arxiv") from exc

        entries = root.findall(f"{ATOM}entry")
        if not entries:
            return []

        target_title = _norm(self.title)
        locations: list[RawLocation] = []
        for entry in entries:
            entry_title = _text(entry, f"{ATOM}title")
            entry_id_url = _text(entry, f"{ATOM}id") or ""
            entry_doi = _text(entry, f"{ARXIV}doi")
            is_id_match = expected_id is not None and expected_id.lower() in entry_id_url.lower()
            if not is_id_match:
                title_norm = _norm(entry_title)
                doi_match = bool(entry_doi and entry_doi.lower() == doi_lower)
                title_match = bool(target_title and title_norm and (target_title == title_norm or target_title in title_norm or title_norm in target_title))
                if not (doi_match or title_match):
                    continue

            entry_id = entry_id_url.rstrip("/").rsplit("/", 1)[-1] if entry_id_url else ""
            abs_url = clean_http_url(entry_id_url)
            pdf_url: str | None = None
            license_value: str | None = None
            for link in entry.findall(f"{ATOM}link"):
                href = clean_http_url(link.get("href"))
                title_attr = (link.get("title") or "").lower()
                rel = (link.get("rel") or "").lower()
                if not pdf_url and (title_attr == "pdf" or (href and href.lower().endswith(".pdf"))):
                    pdf_url = href
                if not license_value and rel == "license":
                    license_value = href
            if not pdf_url and entry_id:
                pdf_url = clean_http_url(f"https://arxiv.org/pdf/{quote(entry_id, safe='/')}")
            if not abs_url and entry_id:
                abs_url = clean_http_url(f"https://arxiv.org/abs/{quote(entry_id, safe='/')}")

            published = _text(entry, f"{ATOM}published")
            locations.append(
                RawLocation(
                    provider=self.name,
                    provider_label=self.provider_label,
                    host_name="arXiv",
                    host_type="repository",
                    version="submittedVersion",
                    license=license_value,
                    published_date=published[:10] if published else None,
                    pdf_url=pdf_url,
                    landing_page_url=abs_url,
                    is_best=True,
                )
            )
            if len(locations) >= 3:
                break
        return locations