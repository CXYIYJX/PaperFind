from __future__ import annotations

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
        author_data = author if isinstance(author, dict) else {}
        name = _clean(author_data.get("display_name"))
        if not name:
            continue
        author_id = _clean(author_data.get("id"))
        openalex_id = author_id.rsplit("/", 1)[-1] if author_id else None
        raw_orcid = _clean(author_data.get("orcid"))
        orcid = raw_orcid.replace("https://orcid.org/", "").replace("http://orcid.org/", "") if raw_orcid else None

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

        authors.append(Author(name=name, affiliation=affiliation, openalex_id=openalex_id, orcid=orcid))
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


def _extract_oa_pdf_urls(work: dict[str, Any]) -> list[str]:
    urls: list[str] = []

    def add(raw_url: Any) -> None:
        cleaned = clean_http_url(raw_url)
        if cleaned and cleaned not in urls:
            urls.append(cleaned)

    best = work.get("best_oa_location")
    if isinstance(best, dict):
        add(best.get("pdf_url"))
    locations = work.get("locations")
    if isinstance(locations, list):
        for location in locations:
            if isinstance(location, dict) and location.get("is_oa") is not False:
                add(location.get("pdf_url"))
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        add(primary.get("pdf_url"))
    return urls


def _extract_oa_pdf_url(work: dict[str, Any]) -> str | None:
    urls = _extract_oa_pdf_urls(work)
    return urls[0] if urls else None


def _extract_pages(work: dict[str, Any]) -> str | None:
    biblio = work.get("biblio")
    if not isinstance(biblio, dict):
        return None
    first = _clean(biblio.get("first_page"))
    last = _clean(biblio.get("last_page"))
    if first and last and first != last:
        return f"{first}-{last}"
    return first or last


def _extract_corresponding_authors(work: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict) or not authorship.get("is_corresponding"):
            continue
        author = authorship.get("author")
        name = _clean(author.get("display_name")) if isinstance(author, dict) else None
        if name and name not in names:
            names.append(name)
    return names


def _extract_affiliations(work: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        for institution in authorship.get("institutions") or []:
            if isinstance(institution, dict):
                name = _clean(institution.get("display_name"))
                if name and name not in values:
                    values.append(name)
        for raw in authorship.get("raw_affiliation_strings") or []:
            name = _clean(raw)
            if name and name not in values:
                values.append(name)
    return values[:10]


def _extract_countries(work: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        for institution in authorship.get("institutions") or []:
            if not isinstance(institution, dict):
                continue
            code = _clean(institution.get("country_code"))
            if code and code.upper() not in values:
                values.append(code.upper())
        for raw in authorship.get("countries") or []:
            code = _clean(raw)
            if code and code.upper() not in values:
                values.append(code.upper())
    return values[:10]


def _extract_subjects(work: dict[str, Any]) -> list[str]:
    values: list[str] = []

    def add(raw: Any) -> None:
        name = _clean(raw)
        if name and name not in values:
            values.append(name)

    primary_topic = work.get("primary_topic")
    if isinstance(primary_topic, dict):
        add(primary_topic.get("display_name"))
        for key in ("subfield", "field", "domain"):
            item = primary_topic.get(key)
            if isinstance(item, dict):
                add(item.get("display_name"))
    for topic in work.get("topics") or []:
        if isinstance(topic, dict):
            add(topic.get("display_name"))
    for concept in work.get("concepts") or []:
        if isinstance(concept, dict):
            add(concept.get("display_name"))
    return values[:12]


def _extract_language(work: dict[str, Any]) -> str | None:
    raw = _clean(work.get("language"))
    if not raw:
        return None
    value = raw.lower()
    if value.startswith(("zh", "chi", "zho")):
        return "zh"
    if value.startswith(("en", "eng")):
        return "en"
    return value


class OpenAlexService:
    name = "openalex"

    def __init__(
        self,
        http: HttpClient,
        mailto: str | None = None,
        api_key: str | None = None,
        cache: Any | None = None,
        cache_ttl_seconds: int = 12 * 3600,
    ) -> None:
        self.http = http
        self.mailto = mailto
        self.api_key = (api_key or "").strip() or None
        self.cache = cache
        self.cache_ttl_seconds = max(60, int(cache_ttl_seconds))
        self._cooldown_until = 0.0

    async def _before_request(self) -> None:
        remaining = self._cooldown_until - time.monotonic()
        if remaining > 0:
            error = UpstreamError(
                f"OpenAlex API 处于退避冷却期，请约 {int(remaining) + 1} 秒后重试。",
                service="openalex",
            )
            error.error_category = "rate_limit"
            raise error
        await get_throttle().wait("openalex_metadata", 0.12)

    def _note_response(self, status_code: int) -> None:
        if status_code == 429:
            self._cooldown_until = max(self._cooldown_until, time.monotonic() + 120.0)

    def _common_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.mailto:
            params["mailto"] = self.mailto
        # API Key is sent via Authorization header, never placed in the URL/query
        # string so it cannot leak into access logs or error URLs.
        return params

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    @staticmethod
    def _raise_for_response(response: Any) -> None:
        status = int(getattr(response, "status_code", 0) or 0)
        if status == 200:
            return
        body = ""
        try:
            body = str(getattr(response, "text", "") or "")[:1000].lower()
        except Exception:
            body = ""
        if status in (401, 403):
            error = UpstreamError(
                f"OpenAlex 认证失败或 API Key 无访问权限（HTTP {status}）。",
                service="openalex",
            )
            error.error_category = "forbidden"
            raise error
        if status == 429:
            budget_markers = (
                "insufficient budget",
                "budget exhausted",
                "daily budget",
                "spending limit",
                "budget limit",
                "out of budget",
            )
            if any(marker in body for marker in budget_markers):
                error = UpstreamError(
                    "OpenAlex 每日 API 预算耗尽（HTTP 429，Insufficient budget），请稍后重试或检查账户预算。",
                    service="openalex",
                )
                error.error_category = "budget"
                raise error
            error = UpstreamError("OpenAlex 请求频率受限（HTTP 429）。", service="openalex")
            error.error_category = "rate_limit"
            raise error
        raise UpstreamError(f"OpenAlex 返回异常状态（HTTP {status}）。", service="openalex")

    async def fetch_work(self, doi: str) -> dict[str, Any] | None:
        cache_key = f"openalex:work:{str(doi).lower()}:v1"
        if self.cache is not None:
            try:
                cached = await self.cache.get_json(cache_key)
                if isinstance(cached, dict) and isinstance(cached.get("work"), dict):
                    return cached["work"]
            except Exception:
                pass
        encoded = quote(f"https://doi.org/{doi}", safe=":/")
        url = f"{API_BASE}/{encoded}"
        params = self._common_params() or None
        await self._before_request()
        response = await self.http.get(
            url,
            params=params,
            headers=self._headers(),
            retries=0,
        )
        self._note_response(response.status_code)

        if response.status_code == 404:
            return None
        self._raise_for_response(response)

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("OpenAlex 返回了无法解析的数据。", service="openalex") from exc

        if not isinstance(payload, dict):
            raise UpstreamError("OpenAlex 返回的数据结构不完整。", service="openalex")
        if self.cache is not None:
            try:
                await self.cache.set_json(cache_key, {"work": payload}, self.cache_ttl_seconds)
            except Exception:
                pass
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

        cache_key = f"openalex:search:v1:{mode}:{per_page}:{page}:{query.strip().lower()[:300]}"
        if self.cache is not None:
            try:
                cached = await self.cache.get_json(cache_key)
                if isinstance(cached, dict) and isinstance(cached.get("results"), list):
                    return cached["results"], cached.get("total")
            except Exception:
                pass
        params: dict[str, Any] = {
            "per-page": max(1, min(int(per_page), 200)),
            "page": max(1, int(page)),
            **self._common_params(),
        }

        if mode == "author":
            params["filter"] = f"raw_author_name.search:{query}"
        elif mode == "orcid":
            normalized = query.strip().replace("https://orcid.org/", "").replace("http://orcid.org/", "")
            params["filter"] = f"authorships.author.orcid:https://orcid.org/{normalized}"
        elif mode == "issn":
            params["filter"] = f"primary_location.source.issn:{query.strip()}"
        elif mode == "journal":
            params["filter"] = f"primary_location.source.display_name.search:{query}"
        elif mode == "affiliation":
            params["filter"] = f"raw_affiliation_strings.search:{query}"
        elif mode == "title":
            # Use OpenAlex relevance search without the strict title filter:
            # the filter excludes valid partial/translated titles and titles
            # with punctuation before our local title relevance filter runs.
            params["search"] = query
        else:
            params["search"] = query

        await self._before_request()
        response = await self.http.get(
            API_BASE,
            params=params,
            headers=self._headers(),
            retries=0,
        )
        self._note_response(response.status_code)
        self._raise_for_response(response)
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
        if self.cache is not None:
            try:
                await self.cache.set_json(
                    cache_key,
                    {"results": results, "total": total},
                    min(self.cache_ttl_seconds, 6 * 3600),
                )
            except Exception:
                pass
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

        raw_cited = work.get("cited_by_count")
        cited_by_count = raw_cited if isinstance(raw_cited, int) and raw_cited >= 0 else None
        authors = _extract_authors(work)
        first_author = authors[0].name if authors else None

        return MetadataRecord(
            source="OpenAlex",
            doi=doi,
            pmid=_extract_pmid(work),
            title=title,
            authors=authors,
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
            oa_pdf_urls=_extract_oa_pdf_urls(work),
            oa_version=oa_version,
            oa_license=oa_license,
            oa_source="OpenAlex" if (is_oa is not None or oa_status) else None,
            cited_by_count=cited_by_count,
            cited_by_source="OpenAlex" if cited_by_count is not None else None,
            document_type=_clean(work.get("type")),
            language=_extract_language(work),
            subjects=_extract_subjects(work),
            affiliations=_extract_affiliations(work),
            countries=_extract_countries(work),
            first_author=first_author,
            corresponding_authors=_extract_corresponding_authors(work),
        )