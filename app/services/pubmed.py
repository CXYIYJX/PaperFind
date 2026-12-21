from __future__ import annotations

import html
import re
from typing import Any

from app.errors import InvalidSearchQueryError, UpstreamError
from app.schemas import Author
from app.services.http_client import HttpClient
from app.services.records import MetadataRecord

API_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

_TAG_RE = re.compile(r"<[^>]+>")
_YEAR_RE = re.compile(r"(19|20)\d{2}")
_PMID_RE = re.compile(r"^\d{1,9}$")


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = html.unescape(value)
    text = _TAG_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _extract_year(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = _YEAR_RE.search(value)
    if not match:
        return None
    year = int(match.group(0))
    return year if 1400 <= year <= 2200 else None


def _extract_doi(item: dict[str, Any]) -> str | None:
    ids = item.get("articleids")
    if not isinstance(ids, list):
        return None
    for entry in ids:
        if not isinstance(entry, dict):
            continue
        id_type = str(entry.get("idtype") or "").strip().lower()
        value = entry.get("value")
        if id_type == "doi" and isinstance(value, str) and value.strip():
            return value.strip()
    return None


class PubMedService:
    name = "pubmed"
    provider_label = "NCBI PubMed"

    def __init__(self, http: HttpClient, email: str | None = None) -> None:
        self.http = http
        self.email = (email or "").strip() or None

    def _common_params(self) -> dict[str, str]:
        params = {"tool": "PaperFind"}
        if self.email:
            params["email"] = self.email
        return params

    def _build_term(self, mode: str, query: str) -> str:
        cleaned = " ".join(query.split())
        if mode == "pmid":
            if not _PMID_RE.fullmatch(cleaned):
                raise InvalidSearchQueryError("PMID 应为 1 到 9 位数字，请检查后重试。")
            return cleaned
        if mode == "title":
            return f"{cleaned}[Title]"
        if mode == "author":
            return f"{cleaned}[Author]"
        if mode == "journal":
            return f"{cleaned}[Journal]"
        if mode == "affiliation":
            return f"{cleaned}[Affiliation]"
        if mode == "doi":
            return f"{cleaned}[doi]"
        if mode == "orcid":
            return f"{cleaned}[Author - Identifier]"
        if mode == "issn":
            return f"{cleaned}[ISSN]"
        if mode == "pmid":
            return f"{cleaned}[PMID]"
        return cleaned

    async def _get_json(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        response = await self.http.get(
            f"{API_BASE}/{endpoint}",
            params=params,
            headers={"Accept": "application/json"},
        )
        if response.status_code != 200:
            raise UpstreamError(
                f"NCBI PubMed 返回异常状态（HTTP {response.status_code}）。",
                service="pubmed",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("NCBI PubMed 返回了无法解析的数据。", service="pubmed") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("NCBI PubMed 返回的数据结构不完整。", service="pubmed")
        return payload

    def _record_from_summary(self, uid: str, item: dict[str, Any]) -> MetadataRecord | None:
        title = _clean_text(item.get("title"))
        pmid = str(item.get("uid") or uid).strip()
        if not pmid:
            return None

        authors: list[Author] = []
        raw_authors = item.get("authors")
        if isinstance(raw_authors, list):
            for entry in raw_authors:
                if not isinstance(entry, dict):
                    continue
                name = _clean_text(entry.get("name"))
                if not name:
                    continue
                # Keep collective author names (e.g. study groups) as well as people.
                authors.append(Author(name=name))

        journal = _clean_text(item.get("fulljournalname")) or _clean_text(item.get("source"))
        year = _extract_year(item.get("pubdate"))
        doi = _extract_doi(item)
        pubmed_url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"

        raw_types = item.get("pubtype")
        doc_type: str | None = None
        if isinstance(raw_types, list) and raw_types:
            doc_type = str(raw_types[0])
        return MetadataRecord(
            source="PubMed",
            doi=doi,
            pmid=pmid,
            title=title,
            authors=authors,
            journal=journal,
            year=year,
            landing_page_url=pubmed_url,
            document_type=doc_type,
            first_author=authors[0].name if authors else None,
        )

    async def search(
        self,
        query: str,
        *,
        mode: str,
        limit: int = 40,
        offset: int = 0,
    ) -> tuple[list[MetadataRecord], int | None]:
        term = self._build_term(mode, query)
        params: dict[str, Any] = {
            **self._common_params(),
            "db": "pubmed",
            "term": term,
            "retmode": "json",
            "retmax": str(max(1, min(int(limit), 100))),
            "retstart": str(max(0, int(offset))),
            "sort": "relevance",
        }
        payload = await self._get_json("esearch.fcgi", params)
        result = payload.get("esearchresult")
        if not isinstance(result, dict):
            raise UpstreamError("NCBI PubMed 返回的数据结构不完整。", service="pubmed")

        raw_ids = result.get("idlist")
        pmids = [str(item) for item in raw_ids if str(item).strip()] if isinstance(raw_ids, list) else []
        raw_count = result.get("count")
        total: int | None = None
        if isinstance(raw_count, (int, str)) and str(raw_count).isdigit():
            total = int(raw_count)

        if not pmids:
            return [], total

        summary_params: dict[str, Any] = {
            **self._common_params(),
            "db": "pubmed",
            "id": ",".join(pmids[:200]),
            "retmode": "json",
        }
        summary_payload = await self._get_json("esummary.fcgi", summary_params)
        summary_result = summary_payload.get("result")
        if not isinstance(summary_result, dict):
            return [], total

        ordered_uids = summary_result.get("uids")
        uids = [str(uid) for uid in ordered_uids] if isinstance(ordered_uids, list) else pmids
        records: list[MetadataRecord] = []
        for uid in uids:
            item = summary_result.get(uid)
            if isinstance(item, dict):
                record = self._record_from_summary(uid, item)
                if record is not None:
                    records.append(record)
        return records, total