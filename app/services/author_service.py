from __future__ import annotations

import asyncio
import copy
import logging
import re
import time
from typing import Any
from urllib.parse import quote

from app.config import Settings
from app.errors import AuthorNotFoundError, InvalidSearchQueryError, PaperFindError, UpstreamError, UpstreamTimeoutError
from app.schemas import (
    AuthorAffiliationItem,
    AuthorDetailResponse,
    AuthorSearchItem,
    AuthorSearchResponse,
    AuthorWorkItem,
    CoauthorItem,
    Phase3SourceStatus,
)
from app.services.cache import TTLCache
from app.services.clock import utc_now_iso
from app.services.http_client import HttpClient
from app.services.labels import document_type_label, normalize_document_type

logger = logging.getLogger(__name__)

OPENALEX_BASE = "https://api.openalex.org"
ORCID_BASE = "https://pub.orcid.org/v3.0"
ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$", re.IGNORECASE)
OPENALEX_AUTHOR_RE = re.compile(r"^A\d+$", re.IGNORECASE)

DISAMBIGUATION_NOTE = (
    "作者结果来自 OpenAlex 与 ORCID 公开记录，优先使用 OpenAlex Author ID 与 ORCID 区分同名作者；"
    "不会仅凭姓名合并不同作者。同名作者请结合机构、研究领域、代表论文和公开主页进一步核对。"
)


def normalize_orcid(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip()
    text = text.replace("https://orcid.org/", "").replace("http://orcid.org/", "")
    text = re.sub(r"^orcid:\s*", "", text, flags=re.IGNORECASE).strip().strip("/")
    if not text:
        return None
    if not ORCID_RE.fullmatch(text):
        raise InvalidSearchQueryError("ORCID 格式不正确，应为 0000-0000-0000-0000 形式。")
    return text.upper()


def _short_id(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.rstrip("/").rsplit("/", 1)[-1]


def _clean(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = " ".join(value.split())
        return cleaned or None
    return None


def _year(value: Any) -> int | None:
    if isinstance(value, int) and 1400 <= value <= 2200:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        if 1400 <= parsed <= 2200:
            return parsed
    return None


class AuthorService:
    """OpenAlex + ORCID author search and detail service with real IDs and caching."""

    def __init__(self, http: HttpClient, settings: Settings, cache: Any | None = None) -> None:
        self.http = http
        self.settings = settings
        self.redis_cache = cache
        self._cache = TTLCache(ttl_seconds=max(60.0, float(settings.source_cache_ttl_seconds or 300)), max_items=256)

    async def _load_cached(self, cache_key: str, model_cls: Any) -> Any | None:
        cached = self._cache.get(cache_key)
        if isinstance(cached, model_cls):
            return cached.model_copy(deep=True)
        if self.redis_cache is not None:
            data = await self.redis_cache.get_json(cache_key)
            if isinstance(data, dict):
                try:
                    restored = model_cls.model_validate(data)
                    self._cache.set(cache_key, restored)
                    return restored.model_copy(deep=True)
                except Exception:
                    pass
        return None

    async def _store_cached(self, cache_key: str, response: Any, ttl_seconds: int) -> None:
        self._cache.set(cache_key, response)
        if self.redis_cache is not None:
            try:
                await self.redis_cache.set_json(cache_key, response.model_dump(mode="json"), ttl_seconds)
            except Exception:
                pass

    def _oa_params(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if extra:
            params.update(extra)
        if self.settings.openalex_mailto:
            params["mailto"] = self.settings.openalex_mailto
        if self.settings.openalex_api_key:
            params["api_key"] = self.settings.openalex_api_key
        return params

    async def _get_json(self, url: str, *, params: dict[str, Any] | None = None, accept: str = "application/json") -> Any:
        response = await self.http.get(url, params=params, headers={"Accept": accept})
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise UpstreamError(f"上游服务返回 HTTP {response.status_code}。")
        try:
            return response.json()
        except ValueError as exc:
            raise UpstreamError("上游服务返回了无法解析的数据。") from exc

    async def _oa_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self._get_json(f"{OPENALEX_BASE}/{path.lstrip('/')}", params=self._oa_params(params))

    async def _orcid_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self._get_json(
            f"{ORCID_BASE}/{path.lstrip('/')}",
            params=params,
            accept="application/json",
        )

    # ------------------------------------------------------------------
    # Author search
    # ------------------------------------------------------------------
    async def _resolve_institution(self, affiliation: str) -> str | None:
        payload = await self._oa_get("institutions", {"search": affiliation, "per-page": 1})
        results = payload.get("results") if isinstance(payload, dict) else None
        if isinstance(results, list) and results and isinstance(results[0], dict):
            return _short_id(results[0].get("id"))
        return None

    async def _resolve_field(self, field: str) -> str | None:
        """Resolve a research-field keyword to the best matching OpenAlex topic ID.

        OpenAlex's field catalog is coarse (e.g. Medicine / Computer Science), so
        using the most relevant topic gives much more precise author filtering.
        """

        payload = await self._oa_get("topics", {"search": field, "per-page": 1})
        results = payload.get("results") if isinstance(payload, dict) else None
        if isinstance(results, list) and results and isinstance(results[0], dict):
            return _short_id(results[0].get("id"))
        return None

    @staticmethod
    def _parse_oa_author(item: dict[str, Any]) -> AuthorSearchItem:
        oid = _short_id(item.get("id")) or ""
        orcid_raw = item.get("orcid")
        try:
            orcid = normalize_orcid(orcid_raw) if isinstance(orcid_raw, str) else None
        except InvalidSearchQueryError:
            orcid = None
        institutions: list[str] = []
        for inst in item.get("last_known_institutions") or []:
            if isinstance(inst, dict):
                name = _clean(inst.get("display_name"))
                if name and name not in institutions:
                    institutions.append(name)
        if not institutions:
            for aff in item.get("affiliations") or []:
                if isinstance(aff, dict):
                    inst = aff.get("institution")
                    name = _clean(inst.get("display_name")) if isinstance(inst, dict) else None
                    if name and name not in institutions:
                        institutions.append(name)
        topics: list[str] = []
        for topic in item.get("topics") or []:
            if isinstance(topic, dict):
                name = _clean(topic.get("display_name"))
                if name and name not in topics:
                    topics.append(name)
        works_count = item.get("works_count") if isinstance(item.get("works_count"), int) else None
        cited = item.get("cited_by_count") if isinstance(item.get("cited_by_count"), int) else None
        return AuthorSearchItem(
            id=oid or (orcid or ""),
            openalex_id=oid or None,
            orcid=orcid,
            name=_clean(item.get("display_name")) or "姓名未知",
            institutions=institutions[:6],
            topics=topics[:8],
            works_count=works_count,
            cited_by_count=cited,
            cited_by_source="OpenAlex" if cited is not None else None,
            homepage_url=None,
            profile_url=f"https://openalex.org/{oid}" if oid else None,
            source="OpenAlex",
            sources=["OpenAlex"],
            updated_at=_clean(item.get("updated_date")),
            same_name_possible=not bool(orcid),
        )

    @staticmethod
    def _parse_orcid_author(item: dict[str, Any]) -> AuthorSearchItem:
        oid = _clean(item.get("orcid-id")) or ""
        given = _clean(item.get("given-names")) or ""
        family = _clean(item.get("family-names")) or ""
        name = _clean(item.get("credit-name")) or " ".join(p for p in (given, family) if p) or oid
        institutions = []
        raw_inst = item.get("institution-name")
        if isinstance(raw_inst, list):
            for value in raw_inst:
                cleaned = _clean(value)
                if cleaned and cleaned not in institutions:
                    institutions.append(cleaned)
        return AuthorSearchItem(
            id=oid,
            openalex_id=None,
            orcid=oid or None,
            name=name,
            institutions=institutions[:6],
            topics=[],
            works_count=None,
            cited_by_count=None,
            cited_by_source=None,
            homepage_url=None,
            profile_url=f"/authors/{oid}" if oid else None,
            source="ORCID",
            sources=["ORCID"],
            updated_at=None,
            same_name_possible=False,
        )

    def _orcid_query(
        self,
        q: str | None,
        affiliation: str | None,
        field: str | None,
        orcid: str | None = None,
    ) -> str | None:
        clauses: list[str] = []
        if orcid:
            clauses.append(f"orcid:{orcid}")
        if q:
            tokens = [t for t in re.split(r"\s+", q.strip()) if t]
            if len(tokens) >= 2:
                clauses.append(f'given-names:"{tokens[0]}"')
                clauses.append(f'family-name:"{tokens[-1]}"')
            elif tokens:
                clauses.append(f'family-name:"{tokens[0]}"')
        if affiliation:
            clauses.append(f'affiliation-org-name:"{affiliation}"')
        if field:
            clauses.append(f'keyword:"{field}"')
        return " AND ".join(clauses) if clauses else None

    async def search(
        self,
        *,
        q: str | None = None,
        orcid: str | None = None,
        affiliation: str | None = None,
        field: str | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> AuthorSearchResponse:
        query = _clean(q)
        aff = _clean(affiliation)
        field_name = _clean(field)
        norm_orcid = normalize_orcid(orcid)
        if not any([query, norm_orcid, aff, field_name]):
            raise InvalidSearchQueryError("请至少填写作者姓名、ORCID、作者机构或研究领域之一。")
        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size or 10), 25))
        cache_key = f"author-search:{query}:{norm_orcid}:{aff}:{field_name}:{page}:{page_size}"
        cached = await self._load_cached(cache_key, AuthorSearchResponse)
        if cached is not None:
            return cached

        warnings: list[str] = []
        statuses: list[Phase3SourceStatus] = []
        oa_results: list[AuthorSearchItem] = []
        oa_total: int | None = None
        orcid_results: list[AuthorSearchItem] = []
        orcid_total: int | None = None

        inst_id: str | None = None
        field_id: str | None = None
        if aff:
            try:
                inst_id = await self._resolve_institution(aff)
                if not inst_id:
                    warnings.append(f"OpenAlex 未找到机构“{aff}”，OpenAlex 作者检索未应用机构过滤，仅尝试 ORCID 机构检索。")
            except Exception:
                warnings.append("OpenAlex 机构解析暂时不可用，未应用机构过滤。")
        if field_name:
            try:
                field_id = await self._resolve_field(field_name)
                if not field_id:
                    warnings.append(f"OpenAlex 未解析到研究领域“{field_name}”，未应用领域过滤。")
            except Exception:
                warnings.append("OpenAlex 研究领域解析暂时不可用，未应用领域过滤。")

        async def run_openalex() -> tuple[list[AuthorSearchItem], int | None, Phase3SourceStatus]:
            started = time.perf_counter()
            try:
                filters: list[str] = []
                if norm_orcid:
                    filters.append(f"orcid:https://orcid.org/{norm_orcid}")
                if inst_id:
                    filters.append(f"affiliations.institution.id:{inst_id}")
                if field_id:
                    filters.append(f"topics.id:{field_id}")
                params: dict[str, Any] = {"per-page": page_size, "page": page}
                if query:
                    params["search"] = query
                if filters:
                    params["filter"] = ",".join(filters)
                payload = await self._oa_get("authors", params)
                results = payload.get("results") if isinstance(payload, dict) else []
                meta = payload.get("meta") if isinstance(payload, dict) else {}
                items = [
                    self._parse_oa_author(item)
                    for item in (results or [])
                    if isinstance(item, dict)
                ]
                total = meta.get("count") if isinstance(meta, dict) and isinstance(meta.get("count"), int) else None
                return items, total, Phase3SourceStatus(
                    source="OpenAlex",
                    status="ok" if items else "empty",
                    message="返回 OpenAlex 作者记录。" if items else "OpenAlex 未返回作者记录。",
                    fetched=len(items),
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            except Exception as exc:
                logger.warning("OpenAlex author search failed: %s", exc)
                message = "OpenAlex 响应超时。" if isinstance(exc, UpstreamTimeoutError) else (
                    f"OpenAlex 暂时不可用：{exc.message}" if isinstance(exc, PaperFindError) else "OpenAlex 作者检索暂时不可用。"
                )
                return [], None, Phase3SourceStatus(
                    source="OpenAlex",
                    status="timeout" if isinstance(exc, UpstreamTimeoutError) else "error",
                    message=message,
                    fetched=0,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )

        async def run_orcid() -> tuple[list[AuthorSearchItem], int | None, Phase3SourceStatus]:
            started = time.perf_counter()
            orcid_query = self._orcid_query(query, aff, field_name, norm_orcid)
            if not orcid_query:
                return [], 0, Phase3SourceStatus(
                    source="ORCID",
                    status="not_queried",
                    message="ORCID 检索需要姓名、ORCID、机构或研究领域关键词。",
                    fetched=0,
                    duration_ms=0,
                )
            try:
                payload = await self._orcid_get(
                    "expanded-search/",
                    {"q": orcid_query, "rows": min(page_size, 20), "start": (page - 1) * page_size},
                )
                raw_results = payload.get("expanded-result") if isinstance(payload, dict) else []
                items = [self._parse_orcid_author(item) for item in (raw_results or []) if isinstance(item, dict)]
                total = payload.get("num-found") if isinstance(payload, dict) and isinstance(payload.get("num-found"), int) else None
                return items, total, Phase3SourceStatus(
                    source="ORCID",
                    status="ok" if items else "empty",
                    message="返回 ORCID 公开检索记录。" if items else "ORCID 未返回公开作者记录。",
                    fetched=len(items),
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            except Exception as exc:
                logger.warning("ORCID author search failed: %s", exc)
                return [], 0, Phase3SourceStatus(
                    source="ORCID",
                    status="timeout" if isinstance(exc, UpstreamTimeoutError) else "error",
                    message="ORCID 暂时不可用。",
                    fetched=0,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )

        outcomes = await asyncio.gather(run_openalex(), run_orcid())
        oa_results, oa_total, oa_status = outcomes[0]
        orcid_results, orcid_total, orcid_status = outcomes[1]
        statuses.extend([oa_status, orcid_status])
        if oa_status.status in {"error", "timeout"}:
            warnings.append(oa_status.message or "OpenAlex 作者检索暂时不可用。")
        if orcid_status.status in {"error", "timeout"}:
            warnings.append(orcid_status.message or "ORCID 暂时不可用。")

        merged: list[AuthorSearchItem] = []
        by_orcid: dict[str, AuthorSearchItem] = {}
        for item in oa_results:
            merged.append(item)
            if item.orcid:
                by_orcid[item.orcid.upper()] = item
        orcid_only_count = 0
        for item in orcid_results:
            if norm_orcid and item.orcid and item.orcid.upper() != norm_orcid:
                continue
            if item.orcid and item.orcid.upper() in by_orcid:
                existing = by_orcid[item.orcid.upper()]
                if "ORCID" not in existing.sources:
                    existing.sources.append("ORCID")
                    existing.source = "OpenAlex + ORCID"
                if not existing.institutions and item.institutions:
                    existing.institutions = item.institutions
                continue
            # Never merge by name; ORCID-only records stay separate.
            merged.append(item)
            orcid_only_count += 1

        base_total = oa_total if oa_total is not None else len(oa_results)
        total = base_total + orcid_only_count
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        response = AuthorSearchResponse(
            query=query,
            orcid=norm_orcid,
            affiliation=aff,
            field=field_name,
            page=page,
            page_size=page_size,
            total=total,
            total_pages=total_pages,
            results=merged[:page_size],
            warnings=warnings,
            source_statuses=statuses,
            disambiguation_note=DISAMBIGUATION_NOTE,
            coverage_note=(
                "作者候选来自 OpenAlex Authors API 与 ORCID 公共检索 API；"
                "结果按 OpenAlex Author ID / ORCID 区分，同名作者不会被仅凭姓名合并。"
                "研究领域检索通过 OpenAlex Topics 解析为最相关的研究主题后过滤作者；"
                "机构与领域过滤依赖 OpenAlex 解析，解析失败时会在 warnings 中说明。"
            ),
            updated_at=utc_now_iso(),
        )
        await self._store_cached(cache_key, response, self.settings.cache_ttl_author_search_seconds)
        return response.model_copy(deep=True)

    # ------------------------------------------------------------------
    # Author detail
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_author_identifier(author_id: str) -> tuple[str | None, str | None]:
        raw = (author_id or "").strip()
        if not raw:
            raise InvalidSearchQueryError("缺少作者标识符。")
        if "openalex.org/" in raw:
            raw = raw.rstrip("/").rsplit("/", 1)[-1]
        if raw.lower().startswith("orcid:") or "orcid.org/" in raw:
            try:
                return None, normalize_orcid(raw)
            except InvalidSearchQueryError:
                pass
        try:
            normalized_orcid = normalize_orcid(raw)
            if normalized_orcid:
                return None, normalized_orcid
        except InvalidSearchQueryError:
            pass
        if OPENALEX_AUTHOR_RE.fullmatch(raw):
            return raw.upper(), None
        raise InvalidSearchQueryError("作者标识符格式不正确，请使用 OpenAlex 作者 ID（如 A5108093963）或 ORCID。")

    @staticmethod
    def _parse_orcid_person(person: dict[str, Any]) -> dict[str, Any]:
        name_obj = person.get("name") if isinstance(person.get("name"), dict) else {}
        credit = _clean((name_obj.get("credit-name") or {}).get("value") if isinstance(name_obj.get("credit-name"), dict) else None)
        given = _clean((name_obj.get("given-names") or {}).get("value") if isinstance(name_obj.get("given-names"), dict) else None)
        family = _clean((name_obj.get("family-name") or {}).get("value") if isinstance(name_obj.get("family-name"), dict) else None)
        name = credit or " ".join(p for p in (given, family) if p) or None
        biography_obj = person.get("biography")
        biography = _clean(biography_obj.get("content")) if isinstance(biography_obj, dict) else None
        keywords: list[str] = []
        raw_keywords = (person.get("keywords") or {}).get("keyword") if isinstance(person.get("keywords"), dict) else []
        if isinstance(raw_keywords, list):
            for kw in raw_keywords:
                if isinstance(kw, dict):
                    text = _clean(kw.get("content"))
                    if text and text not in keywords:
                        keywords.append(text)
        urls: list[str] = []
        raw_urls = (person.get("researcher-urls") or {}).get("researcher-url") if isinstance(person.get("researcher-urls"), dict) else []
        if isinstance(raw_urls, list):
            for item in raw_urls:
                if isinstance(item, dict):
                    url = _clean((item.get("url") or {}).get("value") if isinstance(item.get("url"), dict) else item.get("url"))
                    if url and url.lower().startswith(("http://", "https://")) and url not in urls:
                        urls.append(url)
        last_mod = person.get("last-modified-date")
        updated = None
        if isinstance(last_mod, dict) and isinstance(last_mod.get("value"), int):
            from datetime import datetime, timezone

            updated = datetime.fromtimestamp(last_mod["value"] / 1000, tz=timezone.utc).isoformat(timespec="seconds")
        return {
            "name": name,
            "biography": biography,
            "keywords": keywords,
            "researcher_urls": urls,
            "homepage_url": urls[0] if urls else None,
            "updated_at": updated,
        }

    @staticmethod
    def _parse_orcid_works(payload: dict[str, Any] | None) -> list[AuthorWorkItem]:
        if not isinstance(payload, dict):
            return []
        works: list[AuthorWorkItem] = []
        for group in payload.get("group") or []:
            if not isinstance(group, dict):
                continue
            summaries = group.get("work-summary")
            if not isinstance(summaries, list) or not summaries:
                continue
            summary = summaries[0]
            if not isinstance(summary, dict):
                continue
            title_obj = summary.get("title")
            title = None
            if isinstance(title_obj, dict) and isinstance(title_obj.get("title"), dict):
                title = _clean(title_obj["title"].get("value"))
            title = title or "标题暂缺"
            pub_date = summary.get("publication-date")
            year = None
            if isinstance(pub_date, dict):
                year_obj = pub_date.get("year")
                if isinstance(year_obj, dict):
                    year = _year(year_obj.get("value"))
            journal_obj = summary.get("journal-title")
            journal = _clean(journal_obj.get("value")) if isinstance(journal_obj, dict) else None
            doi = None
            ext = summary.get("external-ids")
            if isinstance(ext, dict):
                for item in ext.get("external-id") or []:
                    if not isinstance(item, dict):
                        continue
                    if str(item.get("external-id-type", "")).lower() == "doi":
                        doi = _clean(item.get("external-id-value"))
                        if doi:
                            break
            url = None
            url_obj = summary.get("url")
            if isinstance(url_obj, dict):
                raw_url = _clean(url_obj.get("value"))
                if raw_url and raw_url.lower().startswith(("http://", "https://")):
                    url = raw_url
            work = AuthorWorkItem(
                openalex_id=None,
                title=title,
                authors=[],
                journal=journal,
                year=year,
                doi=doi,
                cited_by_count=None,
                cited_by_source=None,
                document_type=_clean(summary.get("type")),
                document_type_label=document_type_label(summary.get("type")) if summary.get("type") else None,
                is_oa=None,
                url=url,
            )
            works.append(work)
        return works

    @staticmethod
    def _parse_oa_work(work: dict[str, Any]) -> AuthorWorkItem:
        authorships = work.get("authorships") or []
        authors: list[str] = []
        for authorship in authorships:
            if isinstance(authorship, dict):
                author = authorship.get("author")
                name = _clean(author.get("display_name")) if isinstance(author, dict) else None
                if name:
                    authors.append(name)
        primary = work.get("primary_location") if isinstance(work.get("primary_location"), dict) else {}
        source_obj = primary.get("source") if isinstance(primary.get("source"), dict) else {}
        doi = _clean(work.get("doi"))
        if doi:
            doi = doi.replace("https://doi.org/", "").replace("http://doi.org/", "")
        oa = work.get("open_access") if isinstance(work.get("open_access"), dict) else {}
        year = work.get("publication_year")
        cited = work.get("cited_by_count")
        work_id = _short_id(work.get("id"))
        raw_type = _clean(work.get("type"))
        return AuthorWorkItem(
            openalex_id=work_id,
            title=_clean(work.get("display_name")) or "标题暂缺",
            authors=authors[:12],
            journal=_clean(source_obj.get("display_name")),
            year=year if isinstance(year, int) else None,
            doi=doi,
            cited_by_count=cited if isinstance(cited, int) else None,
            cited_by_source="OpenAlex" if isinstance(cited, int) else None,
            document_type=raw_type,
            document_type_label=document_type_label(raw_type) if raw_type else None,
            is_oa=oa.get("is_oa") if isinstance(oa.get("is_oa"), bool) else None,
            url=_clean(work.get("id")),
        )

    @staticmethod
    def _parse_oa_affiliations(item: dict[str, Any]) -> tuple[list[str], list[AuthorAffiliationItem]]:
        names: list[str] = []
        affiliations: list[AuthorAffiliationItem] = []
        for aff in item.get("affiliations") or []:
            if not isinstance(aff, dict):
                continue
            inst = aff.get("institution") if isinstance(aff.get("institution"), dict) else {}
            name = _clean(inst.get("display_name"))
            if not name:
                continue
            if name not in names:
                names.append(name)
            years = [int(y) for y in (aff.get("years") or []) if isinstance(y, int)]
            affiliations.append(
                AuthorAffiliationItem(
                    name=name,
                    years=sorted(years, reverse=True)[:12],
                    country_code=_clean(inst.get("country_code")),
                    ror=_clean(inst.get("ror")),
                )
            )
        last_known: list[str] = []
        for inst in item.get("last_known_institutions") or []:
            if isinstance(inst, dict):
                name = _clean(inst.get("display_name"))
                if name and name not in last_known:
                    last_known.append(name)
        if last_known:
            names = last_known + [n for n in names if n not in last_known]
        # Deduplicate affiliations by name.
        seen: set[str] = set()
        unique_affs: list[AuthorAffiliationItem] = []
        for aff in affiliations:
            if aff.name in seen:
                continue
            seen.add(aff.name)
            unique_affs.append(aff)
        return names[:10], unique_affs[:10]

    async def _fetch_orcid_person(self, orcid: str) -> tuple[dict[str, Any] | None, Phase3SourceStatus]:
        started = time.perf_counter()
        try:
            payload = await self._orcid_get(f"{quote(orcid)}/person")
            if not isinstance(payload, dict):
                return None, Phase3SourceStatus(
                    source="ORCID",
                    status="empty",
                    message="ORCID 未返回该记录。",
                    fetched=0,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            return self._parse_orcid_person(payload), Phase3SourceStatus(
                source="ORCID",
                status="ok",
                message="返回 ORCID 公共作者记录。",
                fetched=1,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:
            logger.warning("ORCID person fetch failed: %s", exc)
            return None, Phase3SourceStatus(
                source="ORCID",
                status="timeout" if isinstance(exc, UpstreamTimeoutError) else "error",
                message="ORCID 暂时不可用。",
                fetched=0,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    async def get_author(self, author_id: str) -> AuthorDetailResponse:
        oa_id, orcid = self._normalize_author_identifier(author_id)
        canonical_id = oa_id or orcid or author_id
        cache_key = f"author-detail:{canonical_id.upper()}"
        cached = await self._load_cached(cache_key, AuthorDetailResponse)
        if cached is not None:
            return cached

        warnings: list[str] = []
        statuses: list[Phase3SourceStatus] = []
        retrieved_at = utc_now_iso()

        if oa_id is None and orcid:
            # Resolve ORCID to an OpenAlex author ID when possible.
            started = time.perf_counter()
            try:
                payload = await self._oa_get(
                    "authors",
                    {"filter": f"orcid:https://orcid.org/{orcid}", "per-page": 1},
                )
                results = payload.get("results") if isinstance(payload, dict) else []
                if isinstance(results, list) and results and isinstance(results[0], dict):
                    oa_id = _short_id(results[0].get("id"))
                statuses.append(
                    Phase3SourceStatus(
                        source="OpenAlex",
                        status="ok" if oa_id else "empty",
                        message="已按 ORCID 匹配 OpenAlex 作者记录。" if oa_id else "OpenAlex 未匹配到该 ORCID，将仅展示 ORCID 公开记录。",
                        fetched=1 if oa_id else 0,
                        duration_ms=int((time.perf_counter() - started) * 1000),
                    )
                )
            except Exception as exc:
                logger.warning("OpenAlex ORCID lookup failed: %s", exc)
                statuses.append(
                    Phase3SourceStatus(
                        source="OpenAlex",
                        status="timeout" if isinstance(exc, UpstreamTimeoutError) else "error",
                        message="OpenAlex 暂时不可用，将尝试 ORCID 公开记录。",
                        fetched=0,
                        duration_ms=int((time.perf_counter() - started) * 1000),
                    )
                )
                warnings.append("OpenAlex 暂时不可用，将尝试 ORCID 公开记录。")

        if oa_id:
            return await self._get_openalex_author_detail(
                oa_id,
                requested_orcid=orcid,
                statuses=statuses,
                warnings=warnings,
                retrieved_at=retrieved_at,
                cache_key=cache_key,
            )
        return await self._get_orcid_only_author_detail(
            orcid or author_id,
            statuses=statuses,
            warnings=warnings,
            retrieved_at=retrieved_at,
            cache_key=cache_key,
        )

    async def _get_openalex_author_detail(
        self,
        oa_id: str,
        *,
        requested_orcid: str | None,
        statuses: list[Phase3SourceStatus],
        warnings: list[str],
        retrieved_at: str,
        cache_key: str,
    ) -> AuthorDetailResponse:
        author_started = time.perf_counter()
        try:
            author_payload = await self._oa_get(f"authors/{quote(oa_id)}")
        except Exception as exc:
            if isinstance(exc, UpstreamTimeoutError):
                raise UpstreamTimeoutError("OpenAlex 作者信息响应超时，请稍后重试。") from exc
            if isinstance(exc, PaperFindError):
                raise UpstreamError(f"OpenAlex 暂时不可用：{exc.message}") from exc
            raise UpstreamError("OpenAlex 作者信息暂时不可用，请稍后重试。") from exc
        if not isinstance(author_payload, dict):
            raise AuthorNotFoundError(f"未查询到作者「{oa_id}」。")
        statuses.insert(
            0,
            Phase3SourceStatus(
                source="OpenAlex",
                status="ok",
                message="返回 OpenAlex 作者详情。",
                fetched=1,
                duration_ms=int((time.perf_counter() - author_started) * 1000),
            ),
        )

        orcid_raw = author_payload.get("orcid")
        try:
            orcid = normalize_orcid(orcid_raw) if isinstance(orcid_raw, str) else requested_orcid
        except InvalidSearchQueryError:
            orcid = requested_orcid

        works_status: Phase3SourceStatus | None = None
        works_raw: list[dict[str, Any]] = []
        works_total = 0
        works_started = time.perf_counter()
        try:
            works_payload = await self._oa_get(
                "works",
                {
                    "filter": f"author.id:{oa_id}",
                    "sort": "cited_by_count:desc",
                    "per-page": 50,
                    "page": 1,
                },
            )
            works_results = works_payload.get("results") if isinstance(works_payload, dict) else []
            works_raw = [w for w in (works_results or []) if isinstance(w, dict)]
            meta = works_payload.get("meta") if isinstance(works_payload, dict) else {}
            works_total = meta.get("count") if isinstance(meta, dict) and isinstance(meta.get("count"), int) else len(works_raw)
            works_status = Phase3SourceStatus(
                source="OpenAlex Works",
                status="ok" if works_raw else "empty",
                message="返回该作者按被引次数排序的作品列表。" if works_raw else "OpenAlex 未返回该作者作品。",
                fetched=len(works_raw),
                duration_ms=int((time.perf_counter() - works_started) * 1000),
            )
        except Exception as exc:
            logger.warning("OpenAlex author works failed: %s", exc)
            works_status = Phase3SourceStatus(
                source="OpenAlex Works",
                status="timeout" if isinstance(exc, UpstreamTimeoutError) else "error",
                message="OpenAlex 作者作品列表暂时不可用。",
                fetched=0,
                duration_ms=int((time.perf_counter() - works_started) * 1000),
            )
            warnings.append("OpenAlex 作者作品列表暂时不可用，作者论文列表暂缺。")
        statuses.append(works_status)

        orcid_person: dict[str, Any] | None = None
        if orcid:
            orcid_person, orcid_status = await self._fetch_orcid_person(orcid)
            statuses.append(orcid_status)
            if orcid_status.status in {"error", "timeout"}:
                warnings.append("ORCID 公开记录暂时不可用，作者详情仍展示 OpenAlex 数据。")

        institutions, affiliations = self._parse_oa_affiliations(author_payload)
        topics = []
        for topic in author_payload.get("topics") or []:
            if isinstance(topic, dict):
                name = _clean(topic.get("display_name"))
                if name and name not in topics:
                    topics.append(name)
        summary_stats = author_payload.get("summary_stats") if isinstance(author_payload.get("summary_stats"), dict) else {}
        h_index = summary_stats.get("h_index") if isinstance(summary_stats.get("h_index"), int) else None
        i10_index = summary_stats.get("i10_index") if isinstance(summary_stats.get("i10_index"), int) else None
        counts_by_year = []
        for row in author_payload.get("counts_by_year") or []:
            if isinstance(row, dict):
                counts_by_year.append(
                    {
                        "year": row.get("year"),
                        "works_count": row.get("works_count"),
                        "cited_by_count": row.get("cited_by_count"),
                    }
                )
        name = (
            (orcid_person or {}).get("name")
            or _clean(author_payload.get("display_name"))
            or "姓名未知"
        )

        # Coauthors aggregated from the top 50 works (real OpenAlex authorships).
        coauthor_map: dict[str, dict[str, Any]] = {}
        for work in works_raw:
            for authorship in work.get("authorships") or []:
                if not isinstance(authorship, dict):
                    continue
                author_obj = authorship.get("author") if isinstance(authorship.get("author"), dict) else {}
                co_id = _short_id(author_obj.get("id"))
                co_name = _clean(author_obj.get("display_name"))
                if not co_name:
                    continue
                if co_id == oa_id:
                    continue
                key = co_id or f"name:{co_name.lower()}"
                entry = coauthor_map.setdefault(
                    key,
                    {
                        "openalex_id": co_id,
                        "orcid": normalize_orcid(author_obj.get("orcid")) if author_obj.get("orcid") else None,
                        "name": co_name,
                        "works_together": 0,
                        "institutions": [],
                        "profile_url": f"/authors/{co_id}" if co_id else None,
                    },
                )
                entry["works_together"] += 1
                for institution in authorship.get("institutions") or []:
                    if isinstance(institution, dict):
                        inst_name = _clean(institution.get("display_name"))
                        if inst_name and inst_name not in entry["institutions"]:
                            entry["institutions"].append(inst_name)
        coauthors = sorted(coauthor_map.values(), key=lambda item: (-item["works_together"], item["name"].lower()))[:20]
        coauthor_items = [CoauthorItem(**item) for item in coauthors]
        works = [self._parse_oa_work(work) for work in works_raw[:20]]
        keywords = (orcid_person or {}).get("keywords") or []
        homepage = (orcid_person or {}).get("homepage_url")
        biography = (orcid_person or {}).get("biography")
        cited = author_payload.get("cited_by_count") if isinstance(author_payload.get("cited_by_count"), int) else None
        works_count = author_payload.get("works_count") if isinstance(author_payload.get("works_count"), int) else None
        updated_parts = [_clean(author_payload.get("updated_date")), (orcid_person or {}).get("updated_at")]
        updated_at = max((p for p in updated_parts if p), default=None)
        data_sources = ["OpenAlex"] + (["ORCID"] if orcid_person is not None else [])
        same_name_warning = None
        if not orcid:
            same_name_warning = "该 OpenAlex 作者未关联 ORCID，存在同名作者风险；请结合机构、研究领域、代表论文和 OpenAlex 作者 ID 判断。"
        response = AuthorDetailResponse(
            id=oa_id,
            openalex_id=oa_id,
            orcid=orcid,
            name=name,
            biography=biography,
            institutions=institutions,
            affiliations=affiliations,
            topics=topics[:12],
            keywords=keywords,
            homepage_url=homepage,
            profile_url=f"https://openalex.org/{oa_id}",
            orcid_url=f"https://orcid.org/{orcid}" if orcid else None,
            works_count=works_count,
            cited_by_count=cited,
            cited_by_source="OpenAlex" if cited is not None else None,
            h_index=h_index,
            i10_index=i10_index,
            works=works,
            works_total=works_total,
            coauthors=coauthor_items,
            coauthors_coverage_note=(
                f"共同作者基于该作者被引次数最高的前 {len(works_raw)} 篇 OpenAlex 作品真实作者关系统计，"
                "并非该作者全部合作者。"
            ),
            counts_by_year=counts_by_year,
            data_sources=data_sources,
            source_statuses=statuses,
            updated_at=updated_at,
            retrieved_at=retrieved_at,
            warnings=warnings,
            same_name_warning=same_name_warning,
        )
        await self._store_cached(cache_key, response, self.settings.cache_ttl_author_detail_seconds)
        return response.model_copy(deep=True)

    async def _get_orcid_only_author_detail(
        self,
        orcid: str,
        *,
        statuses: list[Phase3SourceStatus],
        warnings: list[str],
        retrieved_at: str,
        cache_key: str,
    ) -> AuthorDetailResponse:
        started = time.perf_counter()
        try:
            person_payload = await self._orcid_get(f"{quote(orcid)}/person")
        except Exception as exc:
            if isinstance(exc, UpstreamTimeoutError):
                raise UpstreamTimeoutError("ORCID 响应超时，请稍后重试。") from exc
            raise UpstreamError("ORCID 公共记录暂时不可用，请稍后重试。") from exc
        if not isinstance(person_payload, dict):
            raise AuthorNotFoundError(f"未查询到 ORCID 作者「{orcid}」。")

        person = self._parse_orcid_person(person_payload)
        works_started = time.perf_counter()
        works_payload = None
        works_status = Phase3SourceStatus(
            source="ORCID Works",
            status="empty",
            message="ORCID 未返回公开作品记录。",
            fetched=0,
            duration_ms=0,
        )
        try:
            works_payload = await self._orcid_get(f"{quote(orcid)}/works")
            parsed_works = self._parse_orcid_works(works_payload if isinstance(works_payload, dict) else None)
            works_status = Phase3SourceStatus(
                source="ORCID Works",
                status="ok" if parsed_works else "empty",
                message="返回 ORCID 公开作品记录。" if parsed_works else "ORCID 未返回公开作品记录。",
                fetched=len(parsed_works),
                duration_ms=int((time.perf_counter() - works_started) * 1000),
            )
        except Exception as exc:
            logger.warning("ORCID works failed: %s", exc)
            parsed_works = []
            works_status = Phase3SourceStatus(
                source="ORCID Works",
                status="timeout" if isinstance(exc, UpstreamTimeoutError) else "error",
                message="ORCID 作品列表暂时不可用。",
                fetched=0,
                duration_ms=int((time.perf_counter() - works_started) * 1000),
            )
            warnings.append("ORCID 作品列表暂时不可用，论文列表暂缺。")
        statuses.append(
            Phase3SourceStatus(
                source="ORCID",
                status="ok",
                message="返回 ORCID 公共作者记录。",
                fetched=1,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        )
        statuses.append(works_status)
        response = AuthorDetailResponse(
            id=orcid,
            openalex_id=None,
            orcid=orcid,
            name=person.get("name") or orcid,
            biography=person.get("biography"),
            institutions=[],
            affiliations=[],
            topics=[],
            keywords=person.get("keywords") or [],
            homepage_url=person.get("homepage_url"),
            profile_url=f"https://orcid.org/{orcid}",
            orcid_url=f"https://orcid.org/{orcid}",
            works_count=len(parsed_works) if parsed_works else None,
            cited_by_count=None,
            cited_by_source=None,
            h_index=None,
            i10_index=None,
            works=parsed_works[:20],
            works_total=len(parsed_works),
            coauthors=[],
            coauthors_coverage_note="仅使用 ORCID 公开记录，未匹配到 OpenAlex 作者，无法统计合作者与被引数据。",
            counts_by_year=[],
            data_sources=["ORCID"],
            source_statuses=statuses,
            updated_at=person.get("updated_at"),
            retrieved_at=retrieved_at,
            warnings=warnings,
            same_name_warning="当前仅使用 ORCID 公共记录，未匹配到 OpenAlex 作者；被引、合作者、机构和代表论文信息可能缺失。",
        )
        await self._store_cached(cache_key, response, self.settings.cache_ttl_author_detail_seconds)
        return response.model_copy(deep=True)