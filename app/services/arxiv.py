from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote

from app.errors import InvalidSearchQueryError, UpstreamError
from app.schemas import Author
from app.services.http_client import HttpClient
from app.services.records import MetadataRecord
from app.services.source_throttle import arxiv_min_interval_seconds, get_throttle

API_URL = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"

_ARXIV_PREFIX_RE = re.compile(
    r"^(?:https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/|arxiv:\s*|10\.48550/arxiv\.)",
    re.IGNORECASE,
)
_ARXIV_ID_RE = re.compile(
    r"^(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?$",
    re.IGNORECASE,
)


def normalize_arxiv_id(raw: str) -> str:
    """Normalize user input such as arXiv:1706.03762, abs links or bare IDs."""

    if not isinstance(raw, str):
        raise InvalidSearchQueryError("请输入 arXiv ID，例如 1706.03762。")
    text = raw.strip()
    if not text:
        raise InvalidSearchQueryError("请输入 arXiv ID，例如 1706.03762。")
    text = _ARXIV_PREFIX_RE.sub("", text).strip().strip("/")
    text = re.sub(r"\.pdf$", "", text, flags=re.IGNORECASE)
    if not text or len(text) > 80 or not _ARXIV_ID_RE.fullmatch(text):
        raise InvalidSearchQueryError(
            "arXiv ID 格式不正确，请输入类似 1706.03762、1706.03762v7 或 arXiv:1706.03762 的编号。"
        )
    return text


def _clean(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _text(entry: ET.Element, path: str) -> str | None:
    child = entry.find(path)
    if child is None or child.text is None:
        return None
    return _clean(child.text)


class ArxivService:
    """Official arXiv API client for arXiv ID lookup and general metadata search."""

    name = "arxiv"
    provider_label = "arXiv"

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def _get_entries(self, params: dict[str, str]) -> tuple[list[ET.Element], int | None]:
        throttle = get_throttle()
        remaining = throttle.remaining_cooldown("arxiv")
        if remaining > 0:
            raise UpstreamError(
                f"arXiv API 请求频率受限（HTTP 429），处于退避冷却期，请约 {int(remaining) + 1} 秒后重试。",
                service="arxiv",
            )
        # Official arXiv API guidance: at most one request every 3 seconds
        # across metadata and fulltext clients.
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
        if response.status_code == 404:
            return [], 0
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
        raw_total = root.findtext(f"{OPENSEARCH}totalResults")
        total = int(raw_total) if isinstance(raw_total, str) and raw_total.strip().isdigit() else None
        return entries, total

    @staticmethod
    def _record_from_entry(entry: ET.Element) -> MetadataRecord | None:
        title = _text(entry, f"{ATOM}title")
        if not title:
            return None
        id_url = _text(entry, f"{ATOM}id") or ""
        arxiv_id = id_url.rstrip("/").rsplit("/", 1)[-1] if id_url else None
        authors: list[Author] = []
        for author in entry.findall(f"{ATOM}author"):
            name = _text(author, f"{ATOM}name")
            if name:
                authors.append(Author(name=name))

        published = _text(entry, f"{ATOM}published")
        year: int | None = None
        if published and len(published) >= 4 and published[:4].isdigit():
            year = int(published[:4])

        doi = _text(entry, f"{ARXIV}doi")
        if not doi and arxiv_id:
            # arXiv assigns every preprint a DataCite DOI; it lets the existing
            # DOI verification/preview/download flow handle arXiv-only records.
            base_id = re.sub(r"v\d+$", "", arxiv_id, flags=re.IGNORECASE)
            doi = f"10.48550/arXiv.{base_id}"
        journal_ref = _text(entry, f"{ARXIV}journal_ref")
        pdf_url: str | None = None
        license_value: str | None = None
        for link in entry.findall(f"{ATOM}link"):
            href = link.get("href")
            if not isinstance(href, str) or not href.strip():
                continue
            title_attr = (link.get("title") or "").lower()
            rel = (link.get("rel") or "").lower()
            if not pdf_url and (title_attr == "pdf" or href.lower().endswith(".pdf")):
                pdf_url = href.strip()
            if not license_value and rel == "license":
                license_value = href.strip()
        if not pdf_url and arxiv_id:
            pdf_url = f"https://arxiv.org/pdf/{quote(arxiv_id, safe='/')}"
        abs_url = f"https://arxiv.org/abs/{quote(arxiv_id, safe='/')}" if arxiv_id else (id_url or None)
        abstract = _text(entry, f"{ATOM}summary")

        categories: list[str] = []
        for category in entry.findall(f"{ATOM}category"):
            term = category.get("term")
            if isinstance(term, str) and term and term not in categories:
                categories.append(term)

        return MetadataRecord(
            source="arXiv",
            title=title,
            authors=authors,
            journal=journal_ref or "arXiv",
            year=year,
            abstract=abstract,
            landing_page_url=abs_url,
            is_oa=True,
            oa_status="green",
            oa_url=abs_url,
            doi=doi,
            arxiv_id=arxiv_id,
            keywords=categories,
            oa_pdf_url=pdf_url,
            oa_pdf_urls=[pdf_url] if pdf_url else [],
            oa_version="submittedVersion",
            oa_license=license_value,
            oa_source="arXiv",
            document_type="preprint",
            subjects=list(categories),
            first_author=authors[0].name if authors else None,
        )

    async def fetch(self, arxiv_id: str) -> MetadataRecord | None:
        entries, _total = await self._get_entries({"id_list": arxiv_id, "max_results": "1"})
        if not entries:
            return None
        return self._record_from_entry(entries[0])

    async def search(
        self,
        query: str,
        *,
        mode: str,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[MetadataRecord], int | None]:
        cleaned = " ".join(query.split())
        if not cleaned:
            return [], 0
        if mode == "title":
            term = f'ti:"{cleaned}"'
        elif mode == "author":
            term = f'au:"{cleaned}"'
        else:
            term = f"all:{cleaned}"
        entries, total = await self._get_entries(
            {
                "search_query": term,
                "start": str(max(0, int(offset))),
                "max_results": str(max(1, min(int(limit), 100))),
            }
        )
        records: list[MetadataRecord] = []
        for entry in entries:
            record = self._record_from_entry(entry)
            if record is not None:
                records.append(record)
        return records, total