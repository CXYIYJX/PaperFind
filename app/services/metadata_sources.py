from __future__ import annotations

import asyncio
import hashlib
import html
import re
import time
from typing import Any
from urllib.parse import quote

from app.errors import UpstreamError
from app.schemas import Author
from app.services.http_client import HttpClient
from app.services.records import MetadataRecord
from app.services.urls import clean_http_url

_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.IGNORECASE)


def _clean_text(value: Any) -> str | None:
    """Extract text from plain strings and common JSON-LD/OpenAIRE ``$`` wrappers."""

    if isinstance(value, dict):
        for key in ("$", "value", "name", "title", "url"):
            if key in value:
                text = _clean_text(value.get(key))
                if text:
                    return text
        return None
    if isinstance(value, list):
        for item in value:
            text = _clean_text(item)
            if text:
                return text
        return None
    if isinstance(value, str):
        cleaned = html.unescape(value)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned or None
    if isinstance(value, (int, float)):
        return str(value)
    return None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def clean_doi(value: Any) -> str | None:
    text = _clean_text(value)
    if not text:
        return None
    match = _DOI_RE.search(text)
    if not match:
        return None
    doi = match.group(0).rstrip(".,;)]}>\"'")
    return doi or None


def _year(value: Any) -> int | None:
    text = _clean_text(value)
    if not text:
        return None
    match = re.search(r"(1[4-9]\d{2}|20\d{2}|21\d{2}|22\d{2})", text)
    if not match:
        return None
    try:
        year = int(match.group(1))
    except ValueError:
        return None
    return year if 1400 <= year <= 2200 else None


def _http_error(service: str, status_code: int) -> UpstreamError:
    labels = {
        403: "拒绝访问（HTTP 403）",
        429: "请求频率受限（HTTP 429）",
        500: "上游服务错误（HTTP 500）",
        502: "上游网关错误（HTTP 502）",
        503: "上游服务暂时不可用（HTTP 503）",
        504: "上游网关超时（HTTP 504）",
    }
    detail = labels.get(status_code, f"返回异常状态（HTTP {status_code}）")
    return UpstreamError(f"{service} {detail}。", service=service.lower().replace(" ", "_"))


class SemanticScholarSearchService:
    """Semantic Scholar Academic Graph search.

    Works without an API key (shared anonymous quota). A configured key raises the
    rate limit and is sent only through the ``x-api-key`` request header.
    """

    name = "semantic_scholar"
    label = "Semantic Scholar"
    API_BASE = "https://api.semanticscholar.org/graph/v1/paper/search"
    FIELDS = (
        "title,abstract,authors,venue,year,externalIds,citationCount,"
        "openAccessPdf,publicationTypes,journal,publicationVenue,publicationDate"
    )

    def __init__(
        self,
        http: HttpClient,
        api_key: str | None = None,
        *,
        cache: Any | None = None,
        min_interval_seconds: float = 0.0,
        max_retries: int = 1,
        backoff_seconds: float = 2.0,
        timeout_seconds: float = 8.0,
        cache_ttl_seconds: int = 6 * 3600,
    ) -> None:
        self.http = http
        self.api_key = api_key
        self.cache = cache
        # Official guidance: API-key requests get a dedicated rate limit; anonymous
        # requests share a crowded pool. Use a slower default spacing without a key
        # and a conservative 1 request/second spacing with a key.
        self.min_interval_seconds = (
            max(0.05, float(min_interval_seconds))
            if min_interval_seconds and min_interval_seconds > 0
            else (1.05 if self.api_key else 3.0)
        )
        self.max_retries = max(0, int(max_retries))
        self.backoff_seconds = max(0.0, float(backoff_seconds))
        self.timeout_seconds = max(2.0, float(timeout_seconds))
        self.cache_ttl_seconds = max(60, int(cache_ttl_seconds))
        self._lock = asyncio.Lock()
        self._last_request = 0.0
        self._cooldown_until = 0.0
        self.cooldown_count = 0
        self.rate_limit_count = 0
        self.cache_hits = 0

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def api_key_configured(self) -> bool:
        return bool(self.api_key)

    def _cache_key(self, query: str, mode: str, limit: int, offset: int) -> str:
        digest = hashlib.sha256(f"{mode}|{query}|{limit}|{offset}".encode("utf-8")).hexdigest()
        return f"semantic_scholar:search:{digest}"

    @staticmethod
    def _retry_after_seconds(response: Any) -> float | None:
        raw = None
        try:
            raw = response.headers.get("Retry-After")
        except Exception:
            raw = None
        if not raw:
            return None
        try:
            return max(0.0, float(str(raw).strip()))
        except (TypeError, ValueError):
            return None

    async def _throttle(self) -> None:
        now = time.monotonic()
        if now < self._cooldown_until:
            remaining = max(1, int(self._cooldown_until - now + 0.999))
            raise UpstreamError(
                f"Semantic Scholar 请求频率受限（HTTP 429），处于退避冷却期，请约 {remaining} 秒后重试。",
                service="semantic_scholar",
            )
        async with self._lock:
            now = time.monotonic()
            if now < self._cooldown_until:
                remaining = max(1, int(self._cooldown_until - now + 0.999))
                raise UpstreamError(
                    f"Semantic Scholar 请求频率受限（HTTP 429），处于退避冷却期，请约 {remaining} 秒后重试。",
                    service="semantic_scholar",
                )
            wait = self.min_interval_seconds - (now - self._last_request)
            if wait > 0:
                await asyncio.sleep(min(wait, 4.0))
            self._last_request = time.monotonic()

    def _parse_payload(self, payload: dict[str, Any]) -> tuple[list[MetadataRecord], int | None]:
        raw_data = payload.get("data")
        records: list[MetadataRecord] = []
        if isinstance(raw_data, list):
            for item in raw_data:
                if isinstance(item, dict):
                    record = self._record(item)
                    if record is not None:
                        records.append(record)
        total_raw = payload.get("total")
        total = int(total_raw) if isinstance(total_raw, int) and total_raw >= 0 else None
        return records, total

    def _record(self, item: dict[str, Any]) -> MetadataRecord | None:
        title = _clean_text(item.get("title"))
        if not title:
            return None
        external = item.get("externalIds") if isinstance(item.get("externalIds"), dict) else {}
        doi = clean_doi(external.get("DOI"))
        arxiv_id = _clean_text(external.get("ArXiv"))
        pmid_raw = _clean_text(external.get("PubMed"))
        pmid = pmid_raw if pmid_raw and pmid_raw.isdigit() else None
        authors: list[Author] = []
        for raw_author in item.get("authors") or []:
            if not isinstance(raw_author, dict):
                continue
            name = _clean_text(raw_author.get("name"))
            if name:
                authors.append(Author(name=name))
        journal = _clean_text(item.get("venue"))
        raw_journal = item.get("journal")
        if isinstance(raw_journal, dict) and raw_journal.get("name"):
            journal = _clean_text(raw_journal.get("name")) or journal
        open_pdf = item.get("openAccessPdf") if isinstance(item.get("openAccessPdf"), dict) else {}
        pdf_url = clean_http_url(open_pdf.get("url"))
        if pdf_url and not pdf_url.lower().split("?", 1)[0].endswith(".pdf"):
            # Semantic Scholar sometimes returns repository landing URLs in openAccessPdf.
            oa_url = pdf_url
            pdf_url = None
        else:
            oa_url = None
        landing = None
        paper_id = _clean_text(item.get("paperId"))
        if paper_id:
            landing = f"https://www.semanticscholar.org/paper/{paper_id}"
        if not landing and doi:
            landing = f"https://doi.org/{doi}"
        pub_types = item.get("publicationTypes") if isinstance(item.get("publicationTypes"), list) else []
        doc_type = _clean_text(pub_types[0]) if pub_types else None
        cited = item.get("citationCount")
        return MetadataRecord(
            source="Semantic Scholar",
            title=title,
            authors=authors,
            journal=journal,
            year=_year(item.get("year")),
            abstract=_clean_text(item.get("abstract")),
            landing_page_url=landing,
            is_oa=bool(oa_url or pdf_url) if (oa_url or pdf_url) else None,
            oa_status="gold" if pdf_url else ("green" if oa_url else None),
            oa_url=oa_url or pdf_url,
            doi=doi,
            pmid=pmid,
            arxiv_id=arxiv_id,
            oa_pdf_url=pdf_url,
            oa_pdf_urls=[pdf_url] if pdf_url else [],
            oa_source="Semantic Scholar" if (oa_url or pdf_url) else None,
            cited_by_count=cited if isinstance(cited, int) and cited >= 0 else None,
            cited_by_source="Semantic Scholar" if isinstance(cited, int) else None,
            document_type=doc_type,
            first_author=authors[0].name if authors else None,
            affiliations=[author.affiliation for author in authors if author.affiliation],
        )

    async def search_works(
        self,
        query: str,
        *,
        mode: str,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[MetadataRecord], int | None]:
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        cache_key = self._cache_key(query, mode, limit, offset)
        cached_payload: Any | None = None
        if self.cache is not None:
            try:
                cached_payload = await self.cache.get_json(cache_key)
            except Exception:
                cached_payload = None
        if isinstance(cached_payload, dict):
            self.cache_hits += 1
            return self._parse_payload(cached_payload)

        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        params = {
            "query": query,
            "limit": limit,
            "offset": offset,
            "fields": self.FIELDS,
        }
        attempts = self.max_retries + 1
        last_rate_limit_message = "Semantic Scholar 请求频率受限（HTTP 429）。"
        for attempt in range(attempts):
            await self._throttle()
            response = await self.http.get(
                self.API_BASE,
                params=params,
                headers=headers,
                retries=0,
                timeout=self.timeout_seconds,
            )
            if response.status_code == 404:
                return [], 0
            if response.status_code == 429:
                self.rate_limit_count += 1
                retry_after = self._retry_after_seconds(response)
                delay = retry_after if retry_after is not None else self.backoff_seconds * (2**attempt)
                cooldown = min(max(float(delay), 1.0), 60.0)
                self._cooldown_until = max(self._cooldown_until, time.monotonic() + cooldown)
                self.cooldown_count += 1
                last_rate_limit_message = (
                    f"Semantic Scholar 请求频率受限（HTTP 429），已退避冷却约 {int(round(cooldown))} 秒。"
                )
                # Only retry once when the server asks for a short wait; a long
                # Retry-After should fail fast and leave the circuit breaker open.
                can_retry = attempt + 1 < attempts and cooldown <= 4.0
                if can_retry:
                    await asyncio.sleep(cooldown)
                    self._cooldown_until = 0.0
                    continue
                raise UpstreamError(last_rate_limit_message, service="semantic_scholar")
            if response.status_code != 200:
                raise _http_error("Semantic Scholar", response.status_code)
            try:
                payload = response.json()
            except ValueError as exc:
                raise UpstreamError("Semantic Scholar 返回了无法解析的数据。", service="semantic_scholar") from exc
            if not isinstance(payload, dict):
                raise UpstreamError("Semantic Scholar 返回的数据结构不完整。", service="semantic_scholar")
            self._cooldown_until = 0.0
            records, total = self._parse_payload(payload)
            if self.cache is not None:
                try:
                    await self.cache.set_json(cache_key, payload, self.cache_ttl_seconds)
                except Exception:
                    pass
            return records, total
        raise UpstreamError(last_rate_limit_message, service="semantic_scholar")


class OpenAireSearchService:
    """OpenAIRE public publication search.

    The Graph ``/graph/v1/researchProducts`` path returned HTTP 405 during Phase 8
    verification, so metadata search uses the official public JSON search endpoint.
    """

    name = "openaire"
    label = "OpenAIRE"
    API_BASE = "https://api.openaire.eu/search/publications"

    def __init__(self, http: HttpClient, mailto: str | None = None) -> None:
        self.http = http
        self.mailto = mailto

    @staticmethod
    def _record(item: dict[str, Any]) -> MetadataRecord | None:
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        entity = metadata.get("oaf:entity") if isinstance(metadata.get("oaf:entity"), dict) else {}
        result = entity.get("oaf:result") if isinstance(entity.get("oaf:result"), dict) else {}
        title = _clean_text(result.get("title"))
        if not title:
            return None

        authors: list[Author] = []
        for raw_creator in _as_list(result.get("creator")):
            name = _clean_text(raw_creator)
            if name and name not in [author.name for author in authors]:
                authors.append(Author(name=name))

        raw_pids = _as_list(result.get("pid"))
        doi = None
        for pid in raw_pids:
            if isinstance(pid, dict):
                class_id = str(pid.get("@classid") or "").lower()
                if class_id == "doi" or clean_doi(pid.get("$")):
                    doi = clean_doi(pid.get("$"))
                    if doi:
                        break
            else:
                doi = clean_doi(pid)
                if doi:
                    break
        if not doi:
            for raw_pid in raw_pids:
                doi = clean_doi(raw_pid)
                if doi:
                    break

        journal = _clean_text(result.get("journal"))
        year = _year(result.get("dateofacceptance"))
        subjects = [text for item_value in _as_list(result.get("subject")) if (text := _clean_text(item_value))]

        instances = _as_list(result.get("children", {}).get("instance") if isinstance(result.get("children"), dict) else None)
        is_oa: bool | None = None
        oa_url: str | None = None
        pdf_url: str | None = None
        landing: str | None = None
        best_right = result.get("bestaccessright") if isinstance(result.get("bestaccessright"), dict) else {}
        best_class = str(best_right.get("@classid") or "").upper()
        if best_class:
            is_oa = best_class in {"OPEN", "OUNBOX", "OA"}
        for instance in instances:
            if not isinstance(instance, dict):
                continue
            access = instance.get("accessright") if isinstance(instance.get("accessright"), dict) else {}
            access_class = str(access.get("@classid") or "").upper()
            instance_open = access_class in {"OPEN", "OUNBOX", "OA"}
            urls: list[str] = []
            raw_url = instance.get("url")
            candidate = clean_http_url(_clean_text(raw_url))
            if candidate:
                urls.append(candidate)
            for web in _as_list(instance.get("webresource")):
                if isinstance(web, dict):
                    candidate = clean_http_url(_clean_text(web.get("url") or web.get("$")))
                else:
                    candidate = clean_http_url(_clean_text(web))
                if candidate and candidate not in urls:
                    urls.append(candidate)
            for candidate in urls:
                if not landing:
                    landing = candidate
                if instance_open:
                    is_oa = True
                    if not oa_url:
                        oa_url = candidate
                    cleaned_path = candidate.split("?", 1)[0].lower()
                    if not pdf_url and (cleaned_path.endswith(".pdf") or "/bitstream/" in cleaned_path or "/download" in cleaned_path):
                        pdf_url = candidate
        if not landing and doi:
            landing = f"https://doi.org/{doi}"

        return MetadataRecord(
            source="OpenAIRE",
            title=title,
            authors=authors,
            journal=journal,
            year=year,
            publisher=_clean_text(result.get("publisher")),
            abstract=_clean_text(result.get("description")),
            landing_page_url=landing,
            is_oa=is_oa,
            oa_status="gold" if is_oa and (pdf_url or oa_url) else None,
            oa_url=oa_url or pdf_url,
            doi=doi,
            oa_pdf_url=pdf_url,
            oa_pdf_urls=[pdf_url] if pdf_url else [],
            oa_source="OpenAIRE" if is_oa else None,
            document_type=_clean_text(result.get("resulttype")),
            language=_clean_text(result.get("language")),
            subjects=subjects[:12],
            keywords=list(subjects[:12]),
            first_author=authors[0].name if authors else None,
            affiliations=[author.affiliation for author in authors if author.affiliation],
        )

    async def search_works(
        self,
        query: str,
        *,
        mode: str,
        limit: int = 30,
        page: int = 1,
    ) -> tuple[list[MetadataRecord], int | None]:
        params: dict[str, Any] = {
            "format": "json",
            "size": max(1, min(int(limit), 100)),
            "page": max(1, int(page)),
        }
        if mode == "title":
            params["title"] = query
        elif mode == "author":
            params["author"] = query
        else:
            params["keywords"] = query
        response = await self.http.get(
            self.API_BASE,
            params=params,
            headers={"Accept": "application/json"},
        )
        if response.status_code == 404:
            return [], 0
        if response.status_code != 200:
            raise _http_error("OpenAIRE", response.status_code)
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("OpenAIRE 返回了无法解析的数据。", service="openaire") from exc
        response_obj = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(response_obj, dict):
            raise UpstreamError("OpenAIRE 返回的数据结构不完整。", service="openaire")
        header = response_obj.get("header") if isinstance(response_obj.get("header"), dict) else {}
        total_obj = header.get("total")
        total_raw = total_obj.get("$") if isinstance(total_obj, dict) else total_obj
        try:
            total = int(total_raw) if total_raw is not None else None
        except (TypeError, ValueError):
            total = None
        results_wrapper = response_obj.get("results")
        raw_results = results_wrapper.get("result") if isinstance(results_wrapper, dict) else None
        records: list[MetadataRecord] = []
        for item in _as_list(raw_results):
            if not isinstance(item, dict):
                continue
            record = self._record(item)
            if record is not None:
                records.append(record)
        return records, total


class EuropePmcSearchService:
    name = "europepmc"
    label = "Europe PMC"
    API_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"

    def __init__(self, http: HttpClient, email: str | None = None) -> None:
        self.http = http
        self.email = email

    @staticmethod
    def _query(query: str, mode: str) -> str:
        escaped = query.replace('"', " ").strip()
        if mode == "title":
            return f'TITLE:"{escaped}"'
        if mode == "author":
            return f'AUTH:"{escaped}"'
        if mode == "pmid":
            return f"EXT_ID:{escaped} AND SRC:MED"
        if mode == "doi":
            return f'DOI:"{escaped}"'
        return query

    @staticmethod
    def _record(item: dict[str, Any]) -> MetadataRecord | None:
        title = _clean_text(item.get("title"))
        if not title:
            return None
        authors: list[Author] = []
        raw_authors = item.get("authorList")
        author_items = raw_authors.get("author") if isinstance(raw_authors, dict) else None
        for raw_author in _as_list(author_items):
            if not isinstance(raw_author, dict):
                continue
            name = _clean_text(raw_author.get("fullName")) or " ".join(
                part for part in (_clean_text(raw_author.get("firstName")), _clean_text(raw_author.get("lastName"))) if part
            )
            if not name:
                continue
            aff = _clean_text(raw_author.get("authorAffiliationDetailsList") or raw_author.get("affiliation"))
            authors.append(Author(name=name, affiliation=aff))
        if not authors:
            author_string = _clean_text(item.get("authorString"))
            if author_string:
                for piece in author_string.rstrip(".").split(","):
                    name = piece.strip()
                    if name:
                        authors.append(Author(name=name))
        journal_info = item.get("journalInfo") if isinstance(item.get("journalInfo"), dict) else {}
        journal_obj = journal_info.get("journal") if isinstance(journal_info.get("journal"), dict) else {}
        journal = _clean_text(item.get("journalTitle")) or _clean_text(journal_obj.get("title"))
        year = _year(journal_info.get("yearOfPublication") or item.get("pubYear"))
        pmid = _clean_text(item.get("pmid"))
        doi = clean_doi(item.get("doi"))
        pmcid = _clean_text(item.get("pmcid"))
        is_oa = item.get("isOpenAccess") == "Y"
        pdf_url: str | None = None
        oa_url: str | None = None
        full_text = item.get("fullTextUrlList")
        url_items = full_text.get("fullTextUrl") if isinstance(full_text, dict) else None
        for url_item in _as_list(url_items):
            if not isinstance(url_item, dict):
                continue
            candidate = clean_http_url(url_item.get("url"))
            if not candidate:
                continue
            style = str(url_item.get("documentStyle") or "").lower()
            availability = str(url_item.get("availabilityCode") or "").upper()
            if style == "pdf" or candidate.lower().split("?", 1)[0].endswith(".pdf"):
                if availability in {"OA", "F"} and not pdf_url:
                    pdf_url = candidate
                if not oa_url:
                    oa_url = candidate
            elif availability in {"OA", "F"} and not oa_url:
                oa_url = candidate
        if pmcid and not oa_url:
            oa_url = f"https://europepmc.org/article/PMC/{pmcid}"
        if not pdf_url and pmcid and is_oa:
            pdf_url = f"https://europepmc.org/articles/PMC{pmcid.replace('PMC', '')}?pdf=render"
        landing = (
            f"https://europepmc.org/article/MED/{pmid}" if pmid else f"https://europepmc.org/article/PMC/{pmcid}"
            if pmcid else (f"https://doi.org/{doi}" if doi else None)
        )
        raw_types = item.get("pubTypeList", {}).get("pubType") if isinstance(item.get("pubTypeList"), dict) else None
        doc_type = _clean_text(raw_types[0]) if isinstance(raw_types, list) and raw_types else _clean_text(raw_types)
        cited = item.get("citedByCount")
        keywords_raw = item.get("keywordList", {}).get("keyword") if isinstance(item.get("keywordList"), dict) else None
        keywords = [_clean_text(value) for value in _as_list(keywords_raw) if _clean_text(value)]
        subjects_raw = item.get("meshHeadingList") if isinstance(item.get("meshHeadingList"), dict) else {}
        subjects = []
        for mesh in _as_list(subjects_raw.get("meshHeading")):
            if isinstance(mesh, dict):
                descriptor = mesh.get("descriptorName")
                text = _clean_text(descriptor.get("@Name") if isinstance(descriptor, dict) else descriptor)
                if text:
                    subjects.append(text)
        abstract = _clean_text(item.get("abstractText"))
        return MetadataRecord(
            source="Europe PMC",
            title=title,
            authors=authors,
            journal=journal,
            year=year,
            volume=_clean_text(journal_info.get("volume")),
            issue=_clean_text(journal_info.get("issue")),
            pages=_clean_text(item.get("pageInfo")),
            abstract=abstract,
            landing_page_url=landing,
            is_oa=True if is_oa else (False if (pmid or doi or pmcid) else None),
            oa_status="gold" if is_oa and pdf_url else ("green" if is_oa else None),
            oa_url=oa_url or pdf_url,
            doi=doi,
            pmid=pmid,
            oa_pdf_url=pdf_url,
            oa_pdf_urls=[pdf_url] if pdf_url else [],
            oa_source="Europe PMC" if (is_oa or pdf_url) else None,
            cited_by_count=cited if isinstance(cited, int) and cited >= 0 else None,
            cited_by_source="Europe PMC" if isinstance(cited, int) else None,
            document_type=doc_type,
            keywords=keywords[:12],
            subjects=subjects[:10] or keywords[:10],
            first_author=authors[0].name if authors else None,
            affiliations=[author.affiliation for author in authors if author.affiliation],
        )

    async def search_works(
        self,
        query: str,
        *,
        mode: str,
        limit: int = 30,
        page: int = 1,
    ) -> tuple[list[MetadataRecord], int | None]:
        page_size = max(1, min(int(limit), 100))
        target_page = max(1, int(page))
        cursor = "*"
        payload: dict[str, Any] | None = None
        for current_page in range(1, target_page + 1):
            params: dict[str, Any] = {
                "query": self._query(query, mode),
                "format": "json",
                "pageSize": page_size,
                "resultType": "core",
                "cursorMark": cursor,
            }
            if self.email:
                params["email"] = self.email
            response = await self.http.get(
                self.API_BASE,
                params=params,
                headers={"Accept": "application/json"},
            )
            if response.status_code == 404:
                return [], 0
            if response.status_code != 200:
                raise _http_error("Europe PMC", response.status_code)
            try:
                payload = response.json()
            except ValueError as exc:
                raise UpstreamError("Europe PMC 返回了无法解析的数据。", service="europepmc") from exc
            if not isinstance(payload, dict):
                raise UpstreamError("Europe PMC 返回的数据结构不完整。", service="europepmc")
            next_cursor = _clean_text(payload.get("nextCursorMark"))
            if current_page < target_page:
                if not next_cursor or next_cursor == cursor:
                    payload = {"hitCount": payload.get("hitCount"), "resultList": {"result": []}}
                    break
                cursor = next_cursor
        payload = payload or {}
        raw_total = payload.get("hitCount")
        total = int(raw_total) if isinstance(raw_total, int) and raw_total >= 0 else None
        result_list = payload.get("resultList") if isinstance(payload.get("resultList"), dict) else {}
        items = result_list.get("result") if isinstance(result_list.get("result"), list) else []
        records = [record for item in items if isinstance(item, dict) and (record := self._record(item)) is not None]
        return records, total


class DoajSearchService:
    name = "doaj"
    label = "DOAJ"
    API_BASE = "https://doaj.org/api/search/articles"

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    @staticmethod
    def _query(query: str, mode: str) -> str:
        escaped = query.replace('"', " ").strip()
        if mode == "title":
            return f'bibjson.title:"{escaped}"'
        if mode == "author":
            return f'bibjson.author.name:"{escaped}"'
        return query

    @staticmethod
    def _record(item: dict[str, Any]) -> MetadataRecord | None:
        bib = item.get("bibjson") if isinstance(item.get("bibjson"), dict) else {}
        title = _clean_text(bib.get("title"))
        if not title:
            return None
        authors: list[Author] = []
        for author in _as_list(bib.get("author")):
            if not isinstance(author, dict):
                continue
            name = _clean_text(author.get("name"))
            if name:
                authors.append(Author(name=name, affiliation=_clean_text(author.get("affiliation"))))
        journal_obj = bib.get("journal") if isinstance(bib.get("journal"), dict) else {}
        journal = _clean_text(journal_obj.get("title"))
        year = _year(bib.get("year"))
        doi = None
        issns: list[str] = []
        for identifier in _as_list(bib.get("identifier")):
            if not isinstance(identifier, dict):
                continue
            id_type = str(identifier.get("type") or "").lower()
            value = _clean_text(identifier.get("id"))
            if id_type == "doi" and value:
                doi = clean_doi(value)
            elif id_type in {"pissn", "eissn"} and value and value not in issns:
                issns.append(value)
        for raw_issn in _as_list(journal_obj.get("issns")):
            text = _clean_text(raw_issn)
            if text and text not in issns:
                issns.append(text)
        links = _as_list(bib.get("link"))
        landing = None
        oa_url = None
        pdf_url = None
        for link in links:
            if not isinstance(link, dict):
                continue
            url = clean_http_url(link.get("url"))
            if not url:
                continue
            if not landing:
                landing = url
            link_type = str(link.get("type") or "").lower()
            if link_type == "fulltext" and not oa_url:
                oa_url = url
            path = url.split("?", 1)[0].lower()
            if not pdf_url and (path.endswith(".pdf") or "download" in path or link_type == "fulltext"):
                pdf_url = url if (path.endswith(".pdf") or "download" in path) else pdf_url
        if not landing and doi:
            landing = f"https://doi.org/{doi}"
        keywords_raw = bib.get("keywords")
        keywords = [text for value in _as_list(keywords_raw) if (text := _clean_text(value))]
        subjects_raw = bib.get("subject")
        subjects: list[str] = []
        for subject in _as_list(subjects_raw):
            if isinstance(subject, dict):
                term = _clean_text(subject.get("term"))
                if term:
                    subjects.append(term)
            else:
                term = _clean_text(subject)
                if term:
                    subjects.append(term)
        license_value = None
        licenses = _as_list(bib.get("license"))
        if licenses and isinstance(licenses[0], dict):
            license_value = _clean_text(licenses[0].get("title") or licenses[0].get("type"))
        return MetadataRecord(
            source="DOAJ",
            title=title,
            authors=authors,
            journal=journal,
            year=year,
            publisher=_clean_text(bib.get("publisher")),
            abstract=_clean_text(bib.get("abstract")),
            landing_page_url=landing,
            is_oa=True,
            oa_status="gold",
            oa_url=oa_url or landing,
            doi=doi,
            oa_pdf_url=pdf_url,
            oa_pdf_urls=[pdf_url] if pdf_url else [],
            oa_license=license_value,
            oa_source="DOAJ",
            document_type="journal",
            keywords=keywords[:12],
            subjects=subjects[:12] or keywords[:12],
            first_author=authors[0].name if authors else None,
            affiliations=[author.affiliation for author in authors if author.affiliation],
        )

    async def search_works(
        self,
        query: str,
        *,
        mode: str,
        limit: int = 30,
        page: int = 1,
    ) -> tuple[list[MetadataRecord], int | None]:
        query_value = self._query(query, mode)
        url = f"{self.API_BASE}/{quote(query_value, safe=':/')}"
        params = {"pageSize": max(1, min(int(limit), 100)), "page": max(1, int(page))}
        response = await self.http.get(url, params=params, headers={"Accept": "application/json"})
        if response.status_code == 404:
            return [], 0
        if response.status_code != 200:
            raise _http_error("DOAJ", response.status_code)
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("DOAJ 返回了无法解析的数据。", service="doaj") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("DOAJ 返回的数据结构不完整。", service="doaj")
        raw_total = payload.get("total")
        total = int(raw_total) if isinstance(raw_total, int) and raw_total >= 0 else None
        records = [record for item in payload.get("results") or [] if isinstance(item, dict) and (record := self._record(item)) is not None]
        return records, total


class CoreSearchService:
    name = "core"
    label = "CORE"
    API_BASE = "https://api.core.ac.uk/v3/search/works"

    def __init__(self, http: HttpClient, api_key: str | None = None) -> None:
        self.http = http
        self.api_key = api_key

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @staticmethod
    def _query(query: str, mode: str) -> str:
        escaped = query.replace('"', " ").strip()
        if mode == "title":
            return f'title:"{escaped}"'
        if mode == "author":
            return f'authors.name:"{escaped}"'
        if mode == "doi":
            return f'doi:"{escaped}"'
        return query

    @staticmethod
    def _record(item: dict[str, Any]) -> MetadataRecord | None:
        title = _clean_text(item.get("title"))
        if not title:
            return None
        doi = clean_doi(item.get("doi"))
        authors: list[Author] = []
        for raw_author in _as_list(item.get("authors")):
            if isinstance(raw_author, dict):
                name = _clean_text(raw_author.get("name"))
                affiliation = _clean_text(raw_author.get("affiliation"))
            else:
                name = _clean_text(raw_author)
                affiliation = None
            if name:
                authors.append(Author(name=name, affiliation=affiliation))
        links = _as_list(item.get("links"))
        pdf_urls: list[str] = []
        for raw_url in [item.get("downloadUrl"), item.get("fullText"), *(_as_list(item.get("sourceFulltextUrls"))), *links]:
            if isinstance(raw_url, dict):
                raw_url = raw_url.get("url") or raw_url.get("href")
            cleaned = clean_http_url(_clean_text(raw_url))
            if cleaned and cleaned not in pdf_urls:
                pdf_urls.append(cleaned)
        pdf_url = next((url for url in pdf_urls if url.lower().split("?", 1)[0].endswith(".pdf") or "download" in url.lower()), None)
        core_id = _clean_text(item.get("id"))
        landing = f"https://core.ac.uk/works/{core_id}" if core_id and core_id.isdigit() else (f"https://doi.org/{doi}" if doi else None)
        language_obj = item.get("language")
        language = _clean_text(language_obj.get("code") if isinstance(language_obj, dict) else language_obj)
        raw_year = item.get("yearPublished")
        year = raw_year if isinstance(raw_year, int) and 1400 <= raw_year <= 2200 else _year(raw_year)
        doc_type = _clean_text(item.get("documentType"))
        subjects = [text for subject in _as_list(item.get("subjects")) if (text := _clean_text(subject))]
        return MetadataRecord(
            source="CORE",
            title=title,
            authors=authors,
            journal=_clean_text(item.get("journals")) or _clean_text(item.get("publisher")),
            year=year,
            publisher=_clean_text(item.get("publisher")),
            abstract=_clean_text(item.get("abstract")),
            landing_page_url=landing,
            is_oa=True if pdf_urls else None,
            oa_status="green" if pdf_urls else None,
            oa_url=pdf_urls[0] if pdf_urls else None,
            doi=doi,
            oa_pdf_url=pdf_url,
            oa_pdf_urls=pdf_urls,
            oa_source="CORE" if pdf_urls else None,
            document_type=doc_type,
            language=language,
            keywords=subjects[:12],
            subjects=subjects[:12],
            first_author=authors[0].name if authors else None,
            affiliations=[author.affiliation for author in authors if author.affiliation],
        )

    async def search_works(
        self,
        query: str,
        *,
        mode: str,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[MetadataRecord], int | None]:
        if not self.api_key:
            raise UpstreamError("CORE_API_KEY 未配置，CORE 检索已跳过。", service="core")
        params = {
            "q": self._query(query, mode),
            "limit": max(1, min(int(limit), 100)),
            "offset": max(0, int(offset)),
        }
        response = await self.http.get(
            self.API_BASE,
            params=params,
            headers={"Accept": "application/json", "Authorization": f"Bearer {self.api_key}"},
        )
        if response.status_code == 404:
            return [], 0
        if response.status_code != 200:
            raise _http_error("CORE", response.status_code)
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("CORE 返回了无法解析的数据。", service="core") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("CORE 返回的数据结构不完整。", service="core")
        raw_total = payload.get("totalHits")
        total = int(raw_total) if isinstance(raw_total, int) and raw_total >= 0 else None
        records = [record for item in payload.get("results") or [] if isinstance(item, dict) and (record := self._record(item)) is not None]
        return records, total