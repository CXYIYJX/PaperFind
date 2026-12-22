from __future__ import annotations

import html
import re
import time
from typing import Any
from urllib.parse import quote

from app.errors import UpstreamError
from app.schemas import Author
from app.services.doi import doi_url
from app.services.http_client import HttpClient
from app.services.records import MetadataRecord
from app.services.source_throttle import get_throttle

API_BASE = "https://api.crossref.org/works"


def _text(value: Any) -> str | None:
    if isinstance(value, list):
        for item in value:
            text = _text(item)
            if text:
                return text
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def _strip_markup(value: Any) -> str | None:
    text = _text(value)
    if not text:
        return None
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _year_from(container: Any) -> int | None:
    if not isinstance(container, dict):
        return None
    parts = container.get("date-parts")
    if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
        try:
            year = int(parts[0][0])
        except (TypeError, ValueError):
            return None
        if 1400 <= year <= 2200:
            return year
    return None


def _extract_year(message: dict[str, Any]) -> int | None:
    for key in ("published", "published-print", "published-online", "issued", "created"):
        year = _year_from(message.get(key))
        if year is not None:
            return year
    return None


def _extract_authors(message: dict[str, Any]) -> list[Author]:
    authors: list[Author] = []
    raw_authors = message.get("author")
    if not isinstance(raw_authors, list):
        return authors

    for item in raw_authors:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"))
        if not name:
            given = _text(item.get("given"))
            family = _text(item.get("family"))
            name = " ".join(part for part in (given, family) if part)
        if not name:
            continue

        affiliation: str | None = None
        raw_affiliations = item.get("affiliation")
        if isinstance(raw_affiliations, list):
            names: list[str] = []
            for aff in raw_affiliations:
                if isinstance(aff, dict):
                    aff_name = _text(aff.get("name"))
                    if aff_name:
                        names.append(aff_name)
            if names:
                affiliation = "; ".join(names[:2])

        authors.append(Author(name=name, affiliation=affiliation))

    return authors


class CrossrefService:
    name = "crossref"

    def __init__(self, http: HttpClient, mailto: str | None = None) -> None:
        self.http = http
        self.mailto = mailto
        self._cooldown_until = 0.0

    async def _before_request(self) -> None:
        remaining = self._cooldown_until - time.monotonic()
        if remaining > 0:
            raise UpstreamError(
                f"Crossref 请求频率受限（HTTP 429），处于退避冷却期，请约 {int(remaining) + 1} 秒后重试。",
                service="crossref",
            )
        await get_throttle().wait("crossref_metadata", 0.15)

    def _note_response(self, status_code: int) -> None:
        if status_code == 429:
            self._cooldown_until = max(self._cooldown_until, time.monotonic() + 15.0)

    def _record_from_message(self, message: dict[str, Any]) -> MetadataRecord | None:
        doi = _text(message.get("DOI"))
        if not doi:
            return None

        page = _text(message.get("page"))
        if not page:
            page = _text(message.get("article-number"))

        landing = _text(message.get("URL"))
        if not landing or not landing.lower().startswith(("http://", "https://")):
            landing = doi_url(doi)

        raw_subject = message.get("subject")
        keywords: list[str] = []
        if isinstance(raw_subject, list):
            for item in raw_subject:
                text = _text(item)
                if text and text not in keywords:
                    keywords.append(text)

        raw_cited = message.get("is-referenced-by-count")
        cited_by_count = raw_cited if isinstance(raw_cited, int) and raw_cited >= 0 else None
        authors = _extract_authors(message)

        return MetadataRecord(
            source="Crossref",
            doi=doi,
            title=_text(message.get("title")) or _text(message.get("original-title")),
            authors=authors,
            journal=_text(message.get("container-title"))
            or _text(message.get("short-container-title")),
            year=_extract_year(message),
            volume=_text(message.get("volume")),
            issue=_text(message.get("issue")),
            pages=page,
            publisher=_text(message.get("publisher")),
            abstract=_strip_markup(message.get("abstract")),
            landing_page_url=landing,
            keywords=keywords,
            subjects=list(keywords),
            cited_by_count=cited_by_count,
            cited_by_source="Crossref" if cited_by_count is not None else None,
            document_type=_text(message.get("type")),
            first_author=authors[0].name if authors else None,
            affiliations=[author.affiliation for author in authors if author.affiliation],
        )

    async def fetch_raw(self, doi: str) -> dict[str, Any] | None:
        """Return the raw Crossref `message` object for citation/reference parsing."""

        url = f"{API_BASE}/{quote(doi, safe='/')}"
        params = {"mailto": self.mailto} if self.mailto else None
        await self._before_request()
        response = await self.http.get(url, params=params, headers={"Accept": "application/json"}, retries=0)
        self._note_response(response.status_code)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise UpstreamError(
                f"Crossref 返回异常状态（HTTP {response.status_code}）。",
                service="crossref",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Crossref 返回了无法解析的数据。", service="crossref") from exc
        message = payload.get("message") if isinstance(payload, dict) else None
        if not isinstance(message, dict):
            raise UpstreamError("Crossref 返回的数据结构不完整。", service="crossref")
        return message

    async def fetch(self, doi: str) -> MetadataRecord | None:
        url = f"{API_BASE}/{quote(doi, safe='/')}"
        params = {"mailto": self.mailto} if self.mailto else None
        await self._before_request()
        response = await self.http.get(
            url,
            params=params,
            headers={"Accept": "application/json"},
            retries=0,
        )
        self._note_response(response.status_code)

        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise UpstreamError(
                f"Crossref 返回异常状态（HTTP {response.status_code}）。",
                service="crossref",
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Crossref 返回了无法解析的数据。", service="crossref") from exc

        message = payload.get("message") if isinstance(payload, dict) else None
        if not isinstance(message, dict):
            raise UpstreamError("Crossref 返回的数据结构不完整。", service="crossref")

        record = self._record_from_message(message)
        if record is None:
            record = MetadataRecord(source="Crossref", doi=doi)
        return record

    async def search_works(
        self,
        query: str,
        *,
        mode: str,
        rows: int = 40,
        offset: int = 0,
    ) -> tuple[list[MetadataRecord], int | None]:
        """Search Crossref works by title, keywords or author."""

        params: dict[str, Any] = {
            "rows": max(1, min(int(rows), 100)),
            "offset": max(0, int(offset)),
        }
        if self.mailto:
            params["mailto"] = self.mailto

        if mode == "author":
            params["query.author"] = query
        elif mode == "title":
            params["query.title"] = query
        elif mode == "journal":
            params["query.container-title"] = query
        elif mode == "affiliation":
            params["query.affiliation"] = query
        elif mode == "issn":
            params["filter"] = f"issn:{query}"
        else:
            params["query.bibliographic"] = query

        await self._before_request()
        response = await self.http.get(
            API_BASE,
            params=params,
            headers={"Accept": "application/json"},
            retries=0,
        )
        self._note_response(response.status_code)
        if response.status_code != 200:
            raise UpstreamError(
                f"Crossref 返回异常状态（HTTP {response.status_code}）。",
                service="crossref",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Crossref 返回了无法解析的数据。", service="crossref") from exc

        message = payload.get("message") if isinstance(payload, dict) else None
        if not isinstance(message, dict):
            raise UpstreamError("Crossref 返回的数据结构不完整。", service="crossref")

        items = message.get("items")
        records: list[MetadataRecord] = []
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    record = self._record_from_message(item)
                    if record is not None:
                        records.append(record)

        raw_total = message.get("total-results")
        parsed_total = int(raw_total) if isinstance(raw_total, int) and raw_total >= 0 else None
        return records, parsed_total