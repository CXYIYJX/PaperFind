from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from app.errors import UpstreamError
from app.schemas import Author
from app.services.doi import doi_url
from app.services.http_client import HttpClient
from app.services.records import MetadataRecord
from app.services.urls import clean_http_url

API_BASE = "https://api.openalex.org/works"


def _clean(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def _reconstruct_abstract(inverted_index: Any) -> str | None:
    if not isinstance(inverted_index, dict) or not inverted_index:
        return None

    positioned: dict[int, str] = {}
    max_position = -1
    for word, positions in inverted_index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            continue
        for position in positions:
            if isinstance(position, int) and position >= 0:
                positioned[position] = word
                max_position = max(max_position, position)

    if max_position < 0:
        return None

    words = [positioned.get(index, "") for index in range(max_position + 1)]
    abstract = " ".join(word for word in words if word).strip()
    return abstract or None


def _extract_authors(work: dict[str, Any]) -> list[Author]:
    authors: list[Author] = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author")
        name = _clean(author.get("display_name")) if isinstance(author, dict) else None
        if not name:
            continue

        affiliation: str | None = None
        institutions = authorship.get("institutions")
        if isinstance(institutions, list):
            for institution in institutions:
                if isinstance(institution, dict):
                    affiliation = _clean(institution.get("display_name"))
                    if affiliation:
                        break
        if not affiliation:
            raw_strings = authorship.get("raw_affiliation_strings")
            if isinstance(raw_strings, list):
                for raw in raw_strings:
                    affiliation = _clean(raw)
                    if affiliation:
                        break

        authors.append(Author(name=name, affiliation=affiliation))
    return authors


def _extract_journal(work: dict[str, Any]) -> str | None:
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        source = primary.get("source")
        if isinstance(source, dict):
            name = _clean(source.get("display_name"))
            if name:
                return name
    host_venue = work.get("host_venue")
    if isinstance(host_venue, dict):
        return _clean(host_venue.get("display_name"))
    return None


def _extract_publisher(work: dict[str, Any]) -> str | None:
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        source = primary.get("source")
        if isinstance(source, dict):
            name = _clean(source.get("host_organization_name"))
            if name:
                return name
    return _clean(work.get("publisher"))


def _extract_pmid(work: dict[str, Any]) -> str | None:
    ids = work.get("ids")
    if not isinstance(ids, dict):
        return None
    raw = ids.get("pmid")
    if not isinstance(raw, str):
        return None
    match = re.search(r"(\d+)\s*/?$", raw.strip())
    return match.group(1) if match else None


def _extract_keywords(work: dict[str, Any]) -> list[str]:
    keywords: list[str] = []
    raw_keywords = work.get("keywords")
    if isinstance(raw_keywords, list):
        for item in raw_keywords:
            value: Any = item
            if isinstance(item, dict):
                value = item.get("display_name") or item.get("keyword")
            text = _clean(value)
            if text and text not in keywords:
                keywords.append(text)
    return keywords


def _extract_oa_pdf_url(work: dict[str, Any]) -> str | None:
    best = work.get("best_oa_location")
    if isinstance(best, dict):
        pdf_url = clean_http_url(best.get("pdf_url"))
        if pdf_url:
            return pdf_url
    locations = work.get("locations")
    if isinstance(locations, list):
        for location in locations:
            if not isinstance(location, dict) or location.get("is_oa") is False:
                continue
            pdf_url = clean_http_url(location.get("pdf_url"))
            if pdf_url:
                return pdf_url
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        return clean_http_url(primary.get("pdf_url"))
    return None


def _extract_pages(work: dict[str, Any]) -> str | None:
    biblio = work.get("biblio")
    if not isinstance(biblio, dict):
        return None
    first = _clean(biblio.get("first_page"))
    last = _clean(biblio.get("last_page"))
    if first and last and first != last:
        return f"{first}-{last}"
    return first or last


class OpenAlexService:
    name = "openalex"

    def __init__(self, http: HttpClient, mailto: str | None = None) -> None:
        self.http = http
        self.mailto = mailto

    async def fetch_work(self, doi: str) -> dict[str, Any] | None:
        encoded = quote(f"https://doi.org/{doi}", safe=":/")
        url = f"{API_BASE}/{encoded}"
        params = {"mailto": self.mailto} if self.mailto else None
        response = await self.http.get(
            url,
            params=params,
            headers={"Accept": "application/json"},
        )

        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise UpstreamError(
                f"OpenAlex 返回异常状态（HTTP {response.status_code}）。",
                service="openalex",
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("OpenAlex 返回了无法解析的数据。", service="openalex") from exc

        if not isinstance(payload, dict):
            raise UpstreamError("OpenAlex 返回的数据结构不完整。", service="openalex")
        return payload

    async def search_works(
        self,
        query: str,
        *,
        mode: str,
        per_page: int = 40,
        page: int = 1,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """Search OpenAlex works by title/keywords or author name."""

        params: dict[str, Any] = {
            "per-page": max(1, min(int(per_page), 200)),
            "page": max(1, int(page)),
        }
        if self.mailto:
            params["mailto"] = self.mailto

        if mode == "author":
            params["filter"] = f"raw_author_name.search:{query}"
        elif mode == "title":
            # Use OpenAlex relevance search without the strict title filter:
            # the filter excludes valid partial/translated titles and titles
            # with punctuation before our local title relevance filter runs.
            params["search"] = query
        else:
            params["search"] = query

        response = await self.http.get(
            API_BASE,
            params=params,
            headers={"Accept": "application/json"},
        )
        if response.status_code != 200:
            raise UpstreamError(
                f"OpenAlex 返回异常状态（HTTP {response.status_code}）。",
                service="openalex",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("OpenAlex 返回了无法解析的数据。", service="openalex") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("OpenAlex 返回的数据结构不完整。", service="openalex")

        raw_results = payload.get("results")
        results = [item for item in raw_results if isinstance(item, dict)] if isinstance(raw_results, list) else []
        meta = payload.get("meta")
        raw_count = meta.get("count") if isinstance(meta, dict) else None
        total = int(raw_count) if isinstance(raw_count, int) and raw_count >= 0 else None
        return results, total

    def parse_metadata(self, doi: str, work: dict[str, Any]) -> MetadataRecord:
        primary = work.get("primary_location")
        landing: str | None = None
        if isinstance(primary, dict):
            landing = _clean(primary.get("landing_page_url"))
        if not landing or not landing.lower().startswith(("http://", "https://")):
            landing = doi_url(doi)

        open_access = work.get("open_access")
        is_oa: bool | None = None
        oa_status: str | None = None
        oa_url: str | None = None
        if isinstance(open_access, dict):
            raw_is_oa = open_access.get("is_oa")
            if isinstance(raw_is_oa, bool):
                is_oa = raw_is_oa
            oa_status = _clean(open_access.get("oa_status"))
            candidate_url = _clean(open_access.get("oa_url"))
            if candidate_url and candidate_url.lower().startswith(("http://", "https://")):
                oa_url = candidate_url

        title = _clean(work.get("display_name")) or _clean(work.get("title"))

        year: int | None = None
        raw_year = work.get("publication_year")
        if isinstance(raw_year, int) and 1400 <= raw_year <= 2200:
            year = raw_year

        biblio = work.get("biblio")
        volume = _clean(biblio.get("volume")) if isinstance(biblio, dict) else None
        issue = _clean(biblio.get("issue")) if isinstance(biblio, dict) else None

        oa_version: str | None = None
        oa_license: str | None = None
        best_location = work.get("best_oa_location")
        if isinstance(best_location, dict):
            oa_version = _clean(best_location.get("version"))
            oa_license = _clean(best_location.get("license"))
        if not oa_version and isinstance(primary, dict):
            oa_version = _clean(primary.get("version"))
        if not oa_license and isinstance(primary, dict):
            oa_license = _clean(primary.get("license"))

        return MetadataRecord(
            source="OpenAlex",
            doi=doi,
            pmid=_extract_pmid(work),
            title=title,
            authors=_extract_authors(work),
            journal=_extract_journal(work),
            year=year,
            volume=volume,
            issue=issue,
            pages=_extract_pages(work),
            publisher=_extract_publisher(work),
            abstract=_reconstruct_abstract(work.get("abstract_inverted_index")),
            landing_page_url=landing,
            is_oa=is_oa,
            oa_status=oa_status,
            oa_url=oa_url,
            keywords=_extract_keywords(work),
            oa_pdf_url=_extract_oa_pdf_url(work),
            oa_version=oa_version,
            oa_license=oa_license,
            oa_source="OpenAlex" if (is_oa is not None or oa_status) else None,
        )