from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any

from app.config import Settings
from app.errors import DOINotFoundError, InvalidSearchQueryError, PaperFindError, UpstreamError, UpstreamTimeoutError
from app.schemas import (
    CitationCoauthorItem,
    CitationCount,
    CitationGraphEdge,
    CitationGraphNode,
    CitationGraphResponse,
    CitationReferenceItem,
    CitationTrendPoint,
    CitationWorkItem,
    Phase3SourceStatus,
)
from app.services.cache import TTLCache
from app.services.clock import utc_now_iso
from app.services.crossref import CrossrefService
from app.services.doi import normalize_doi
from app.services.http_client import HttpClient
from app.services.openalex import OpenAlexService

logger = logging.getLogger(__name__)

OPENALEX_BASE = "https://api.openalex.org"
MAX_REFERENCE_DETAILS = 20
MAX_SIMILAR_DETAILS = 10
MAX_CROSSREF_REFERENCES = 30


def _short_id(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.rstrip("/").rsplit("/", 1)[-1]


def _clean(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = " ".join(value.split())
        return cleaned or None
    if isinstance(value, (int, float)):
        return str(value)
    return None


def _year(value: Any) -> int | None:
    if isinstance(value, int) and 1400 <= value <= 2200:
        return value
    if isinstance(value, str):
        digits = value.strip()[:4]
        if digits.isdigit():
            parsed = int(digits)
            if 1400 <= parsed <= 2200:
                return parsed
    return None


def _clean_doi(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    text = text.replace("https://doi.org/", "").replace("http://doi.org/", "")
    text = text.replace("doi:", "").strip()
    return text or None


class CitationService:
    """OpenAlex + Crossref citation-network service with isolated failures and caching."""

    def __init__(
        self,
        http: HttpClient,
        openalex: OpenAlexService,
        crossref: CrossrefService,
        settings: Settings,
        cache: Any | None = None,
    ) -> None:
        self.http = http
        self.openalex = openalex
        self.crossref = crossref
        self.settings = settings
        self.redis_cache = cache
        self._cache = TTLCache(
            ttl_seconds=max(60.0, float(settings.source_cache_ttl_seconds or 300)),
            max_items=256,
        )

    def _oa_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.settings.openalex_mailto:
            params["mailto"] = self.settings.openalex_mailto
        if self.settings.openalex_api_key:
            params["api_key"] = self.settings.openalex_api_key
        return params

    async def _oa_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        merged = self._oa_params()
        if params:
            merged.update(params)
        response = await self.http.get(
            f"{OPENALEX_BASE}/{path.lstrip('/')}",
            params=merged,
            headers={"Accept": "application/json"},
        )
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise UpstreamError(f"OpenAlex 返回 HTTP {response.status_code}。", service="openalex")
        try:
            return response.json()
        except ValueError as exc:
            raise UpstreamError("OpenAlex 返回了无法解析的数据。", service="openalex") from exc

    @staticmethod
    def _parse_oa_work_item(work: dict[str, Any], *, source: str = "OpenAlex") -> CitationWorkItem:
        authors: list[str] = []
        for authorship in work.get("authorships") or []:
            if isinstance(authorship, dict):
                author = authorship.get("author")
                name = _clean(author.get("display_name")) if isinstance(author, dict) else None
                if name:
                    authors.append(name)
        primary = work.get("primary_location") if isinstance(work.get("primary_location"), dict) else {}
        journal_obj = primary.get("source") if isinstance(primary.get("source"), dict) else {}
        cited = work.get("cited_by_count")
        year = work.get("publication_year")
        doi = _clean_doi(work.get("doi"))
        wid = _short_id(work.get("id"))
        return CitationWorkItem(
            title=_clean(work.get("display_name")) or "标题暂缺",
            authors=authors[:10],
            journal=_clean(journal_obj.get("display_name")),
            year=year if isinstance(year, int) else None,
            doi=doi,
            openalex_id=wid,
            cited_by_count=cited if isinstance(cited, int) else None,
            cited_by_source="OpenAlex" if isinstance(cited, int) else None,
            source=source,
            url=f"https://openalex.org/{wid}" if wid else (f"https://doi.org/{doi}" if doi else None),
        )

    @staticmethod
    def _parse_oa_reference(work: dict[str, Any]) -> CitationReferenceItem:
        item = CitationService._parse_oa_work_item(work)
        return CitationReferenceItem(
            source="OpenAlex",
            title=item.title,
            authors=item.authors,
            journal=item.journal,
            year=item.year,
            doi=item.doi,
            openalex_id=item.openalex_id,
            url=item.url,
        )

    @staticmethod
    def _parse_crossref_reference(item: dict[str, Any]) -> CitationReferenceItem:
        doi = _clean_doi(item.get("DOI"))
        title = _clean(item.get("article-title")) or _clean(item.get("volume-title")) or _clean(item.get("series-title"))
        unstructured = _clean(item.get("unstructured"))
        journal = _clean(item.get("journal-title"))
        year = _year(item.get("year"))
        author_raw = item.get("author")
        authors: list[str] = []
        if isinstance(author_raw, str) and author_raw.strip():
            authors = [author_raw.strip()]
        elif isinstance(author_raw, list):
            authors = [_clean(a) for a in author_raw if _clean(a)]
        url = f"https://doi.org/{doi}" if doi else None
        return CitationReferenceItem(
            source="Crossref",
            title=title,
            authors=[a for a in authors if a],
            journal=journal,
            year=year,
            doi=doi,
            unstructured=unstructured,
            url=url,
        )

    @staticmethod
    def _parse_coauthors(work: dict[str, Any]) -> list[CitationCoauthorItem]:
        result: list[CitationCoauthorItem] = []
        seen: set[str] = set()
        for authorship in work.get("authorships") or []:
            if not isinstance(authorship, dict):
                continue
            author_obj = authorship.get("author") if isinstance(authorship.get("author"), dict) else {}
            name = _clean(author_obj.get("display_name"))
            if not name:
                continue
            aid = _short_id(author_obj.get("id"))
            key = aid or f"name:{name.lower()}"
            if key in seen:
                continue
            seen.add(key)
            orcid = _clean(author_obj.get("orcid"))
            if orcid:
                orcid = orcid.replace("https://orcid.org/", "").replace("http://orcid.org/", "")
            institutions: list[str] = []
            for inst in authorship.get("institutions") or []:
                if isinstance(inst, dict):
                    inst_name = _clean(inst.get("display_name"))
                    if inst_name and inst_name not in institutions:
                        institutions.append(inst_name)
            result.append(
                CitationCoauthorItem(
                    openalex_id=aid,
                    orcid=orcid,
                    name=name,
                    institutions=institutions[:3],
                    profile_url=f"/authors/{aid}" if aid else (f"/authors/{orcid}" if orcid else None),
                )
            )
        return result

    async def _fetch_works_by_ids(self, ids: list[str]) -> list[dict[str, Any]]:
        if not ids:
            return []
        filters = "|".join(ids)
        payload = await self._oa_get(
            "works",
            {"filter": f"openalex_id:{filters}", "per-page": min(50, max(1, len(ids)))},
        )
        results = payload.get("results") if isinstance(payload, dict) else []
        return [w for w in (results or []) if isinstance(w, dict)]

    def _ordered_works_by_ids(self, ids: list[str], works: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_id = {_short_id(w.get("id")): w for w in works}
        ordered: list[dict[str, Any]] = []
        for wid in ids:
            work = by_id.get(wid)
            if work:
                ordered.append(work)
        return ordered

    async def _fetch_cited_by(
        self,
        wid: str,
        *,
        year_from: int | None,
        year_to: int | None,
        page: int,
        page_size: int,
    ) -> tuple[list[CitationWorkItem], int, int | None, Phase3SourceStatus]:
        started = time.perf_counter()
        filters = [f"cites:{wid}"]
        if year_from is not None and year_to is not None:
            filters.append(f"publication_year:{year_from}-{year_to}")
        elif year_from is not None:
            filters.append(f"from_publication_date:{year_from}-01-01")
        elif year_to is not None:
            filters.append(f"to_publication_date:{year_to}-12-31")
        try:
            payload = await self._oa_get(
                "works",
                {
                    "filter": ",".join(filters),
                    "sort": "publication_year:desc",
                    "page": page,
                    "per-page": min(page_size, 25),
                },
            )
            results = payload.get("results") if isinstance(payload, dict) else []
            meta = payload.get("meta") if isinstance(payload, dict) else {}
            total = meta.get("count") if isinstance(meta, dict) and isinstance(meta.get("count"), int) else 0
            items = [self._parse_oa_work_item(w) for w in (results or []) if isinstance(w, dict)]
            return items, total, None, Phase3SourceStatus(
                source="OpenAlex Cited-by",
                status="ok" if items else "empty",
                message="返回 OpenAlex 引用该论文的作品。",
                fetched=len(items),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:
            logger.warning("OpenAlex cited-by failed: %s", exc)
            return [], 0, total_error(exc), Phase3SourceStatus(
                source="OpenAlex Cited-by",
                status=status_for_error(exc),
                message="OpenAlex 被引论文暂时不可用。",
                fetched=0,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    async def _fetch_citation_trend(
        self,
        wid: str,
        *,
        year_from: int | None,
        year_to: int | None,
    ) -> tuple[list[CitationTrendPoint], Phase3SourceStatus]:
        started = time.perf_counter()
        filters = [f"cites:{wid}"]
        if year_from is not None and year_to is not None:
            filters.append(f"publication_year:{year_from}-{year_to}")
        elif year_from is not None:
            filters.append(f"from_publication_date:{year_from}-01-01")
        elif year_to is not None:
            filters.append(f"to_publication_date:{year_to}-12-31")
        try:
            payload = await self._oa_get(
                "works",
                {"filter": ",".join(filters), "group_by": "publication_year"},
            )
            groups = payload.get("group_by") if isinstance(payload, dict) else []
            points: list[CitationTrendPoint] = []
            for group in groups or []:
                if not isinstance(group, dict):
                    continue
                y = _year(group.get("key") or group.get("key_display_name"))
                count = group.get("count")
                if y is not None and isinstance(count, int):
                    points.append(CitationTrendPoint(year=y, count=count))
            points.sort(key=lambda p: p.year)
            return points, Phase3SourceStatus(
                source="OpenAlex Trend",
                status="ok" if points else "empty",
                message="返回 OpenAlex 按发表年份分组的被引趋势。",
                fetched=len(points),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:
            logger.warning("OpenAlex citation trend failed: %s", exc)
            return [], Phase3SourceStatus(
                source="OpenAlex Trend",
                status=status_for_error(exc),
                message="引用趋势暂时不可用。",
                fetched=0,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    async def get_citation_graph(
        self,
        raw_doi: str,
        *,
        year_from: int | None = None,
        year_to: int | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> CitationGraphResponse:
        doi = normalize_doi(raw_doi)
        if year_from is not None and not 1400 <= year_from <= 2200:
            raise InvalidSearchQueryError("起始年份应在 1400 到 2200 之间。")
        if year_to is not None and not 1400 <= year_to <= 2200:
            raise InvalidSearchQueryError("结束年份应在 1400 到 2200 之间。")
        if year_from is not None and year_to is not None and year_from > year_to:
            raise InvalidSearchQueryError("起始年份不能大于结束年份。")
        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size or 10), 25))
        cache_key = f"citation:{doi.lower()}:{year_from}:{year_to}:{page}:{page_size}"
        cached = self._cache.get(cache_key)
        if isinstance(cached, CitationGraphResponse):
            return cached.model_copy(deep=True)
        if self.redis_cache is not None:
            cached_data = await self.redis_cache.get_json(cache_key)
            if isinstance(cached_data, dict):
                try:
                    restored = CitationGraphResponse.model_validate(cached_data)
                    self._cache.set(cache_key, restored)
                    return restored.model_copy(deep=True)
                except Exception:
                    pass

        warnings: list[str] = []
        statuses: list[Phase3SourceStatus] = []
        retrieved_at = utc_now_iso()

        async def fetch_openalex() -> tuple[dict[str, Any] | None, Exception | None, int]:
            started = time.perf_counter()
            try:
                work = await self.openalex.fetch_work(doi)
                return work if isinstance(work, dict) else None, None, int((time.perf_counter() - started) * 1000)
            except Exception as exc:
                return None, exc, int((time.perf_counter() - started) * 1000)

        async def fetch_crossref() -> tuple[dict[str, Any] | None, Exception | None, int]:
            started = time.perf_counter()
            try:
                message = await self.crossref.fetch_raw(doi)
                return message if isinstance(message, dict) else None, None, int((time.perf_counter() - started) * 1000)
            except Exception as exc:
                return None, exc, int((time.perf_counter() - started) * 1000)

        (oa_work, oa_error, oa_ms), (cr_message, cr_error, cr_ms) = await asyncio.gather(
            fetch_openalex(), fetch_crossref()
        )

        if oa_work is None and cr_message is None:
            if oa_error is not None or cr_error is not None:
                errors = [e for e in (oa_error, cr_error) if isinstance(e, Exception)]
                if errors and all(isinstance(e, UpstreamTimeoutError) for e in errors):
                    raise UpstreamTimeoutError("引文服务响应超时，请稍后重试。")
                raise UpstreamError("引文数据源暂时不可用，请稍后重试。")
            raise DOINotFoundError(f"未查询到 DOI「{doi}」对应的论文。")

        if oa_work is not None:
            statuses.append(
                Phase3SourceStatus(
                    source="OpenAlex",
                    status="ok",
                    message="返回 OpenAlex 论文、参考文献、被引与相似关系。",
                    fetched=1,
                    duration_ms=oa_ms,
                )
            )
        else:
            statuses.append(
                Phase3SourceStatus(
                    source="OpenAlex",
                    status=status_for_error(oa_error) if oa_error else "empty",
                    message="OpenAlex 未收录该论文，仅展示 Crossref 数据。" if not oa_error else "OpenAlex 暂时不可用，仅展示 Crossref 数据。",
                    fetched=0,
                    duration_ms=oa_ms,
                )
            )
            warnings.append("OpenAlex 未返回该论文记录，被引论文、相似论文和引用趋势无法展示。" if not oa_error else "OpenAlex 暂时不可用，被引论文、相似论文和引用趋势可能缺失。")

        if cr_message is not None:
            statuses.append(
                Phase3SourceStatus(
                    source="Crossref",
                    status="ok",
                    message="返回 Crossref 元数据、被引次数和参考文献列表。",
                    fetched=1,
                    duration_ms=cr_ms,
                )
            )
        else:
            statuses.append(
                Phase3SourceStatus(
                    source="Crossref",
                    status=status_for_error(cr_error) if cr_error else "empty",
                    message="Crossref 未返回记录或暂时不可用。",
                    fetched=0,
                    duration_ms=cr_ms,
                )
            )
            warnings.append("Crossref 暂时不可用，Crossref 引文计数与参考文献可能缺失。")

        oa_wid = _short_id(oa_work.get("id")) if oa_work else None
        cr_title = _clean((cr_message.get("title") or [None])[0]) if cr_message else None
        cr_year = self._cr_year(cr_message) if cr_message else None
        cr_journal = _clean((cr_message.get("container-title") or [None])[0]) if cr_message else None
        cr_authors = self._cr_authors(cr_message) if cr_message else []
        oa_authors = []
        if oa_work:
            for authorship in oa_work.get("authorships") or []:
                if isinstance(authorship, dict):
                    author = authorship.get("author")
                    name = _clean(author.get("display_name")) if isinstance(author, dict) else None
                    if name:
                        oa_authors.append(name)
        title = _clean(oa_work.get("display_name")) if oa_work else cr_title
        year = (oa_work.get("publication_year") if oa_work and isinstance(oa_work.get("publication_year"), int) else cr_year)
        journal_obj = (
            (oa_work.get("primary_location") or {}).get("source")
            if oa_work and isinstance(oa_work.get("primary_location"), dict)
            else {}
        )
        journal = _clean(journal_obj.get("display_name")) if isinstance(journal_obj, dict) else cr_journal
        authors = oa_authors or cr_authors
        oa_updated = _clean(oa_work.get("updated_date")) if oa_work else None

        # Crossref references
        cr_refs: list[CitationReferenceItem] = []
        cr_ref_count: int | None = None
        if cr_message:
            raw_refs = cr_message.get("reference")
            if isinstance(raw_refs, list):
                for raw in raw_refs[:MAX_CROSSREF_REFERENCES]:
                    if isinstance(raw, dict):
                        cr_refs.append(self._parse_crossref_reference(raw))
            raw_count = cr_message.get("reference-count")
            if isinstance(raw_count, int) and raw_count >= 0:
                cr_ref_count = raw_count
            else:
                cr_ref_count = len(raw_refs) if isinstance(raw_refs, list) else 0
        cr_updated = None
        if cr_message:
            deposited = cr_message.get("deposited") if isinstance(cr_message.get("deposited"), dict) else {}
            created = cr_message.get("created") if isinstance(cr_message.get("created"), dict) else {}
            cr_updated = _clean(deposited.get("date-time")) or _clean(created.get("date-time"))

        references: list[CitationReferenceItem] = []
        similar: list[CitationWorkItem] = []
        cited_by: list[CitationWorkItem] = []
        cited_by_total = 0
        cited_by_unfiltered = oa_work.get("cited_by_count") if oa_work and isinstance(oa_work.get("cited_by_count"), int) else None
        trend: list[CitationTrendPoint] = []
        coauthors: list[CitationCoauthorItem] = []
        ref_count_oa = 0

        if oa_work and oa_wid:
            coauthors = self._parse_coauthors(oa_work)
            raw_ref_ids = [_short_id(x) for x in (oa_work.get("referenced_works") or []) if _short_id(x)]
            ref_ids = [x for x in raw_ref_ids if x]
            ref_count_oa = len(ref_ids)
            if len(ref_ids) > MAX_REFERENCE_DETAILS:
                warnings.append(f"OpenAlex 参考文献共 {len(ref_ids)} 条，本次仅展示前 {MAX_REFERENCE_DETAILS} 条真实记录。")
            ref_ids_limited = ref_ids[:MAX_REFERENCE_DETAILS]
            raw_sim_ids = [_short_id(x) for x in (oa_work.get("related_works") or []) if _short_id(x)]
            sim_ids = [x for x in raw_sim_ids if x][:MAX_SIMILAR_DETAILS]

            ref_task = self._fetch_works_by_ids(ref_ids_limited)
            sim_task = self._fetch_works_by_ids(sim_ids)
            cited_task = self._fetch_cited_by(
                oa_wid,
                year_from=year_from,
                year_to=year_to,
                page=page,
                page_size=page_size,
            )
            trend_task = self._fetch_citation_trend(oa_wid, year_from=year_from, year_to=year_to)
            ref_out, sim_out, cited_out, trend_out = await asyncio.gather(
                ref_task, sim_task, cited_task, trend_task, return_exceptions=True
            )

            if isinstance(ref_out, Exception):
                warnings.append("OpenAlex 参考文献详情暂时不可用，仅保留参考文献 ID。")
                references.extend(
                    CitationReferenceItem(
                        source="OpenAlex",
                        openalex_id=wid,
                        url=f"https://openalex.org/{wid}",
                    )
                    for wid in ref_ids_limited
                )
                statuses.append(
                    Phase3SourceStatus(
                        source="OpenAlex References",
                        status=status_for_error(ref_out),
                        message="OpenAlex 参考文献详情暂时不可用。",
                        fetched=0,
                    )
                )
            else:
                ordered_refs = self._ordered_works_by_ids(ref_ids_limited, ref_out)
                references.extend(self._parse_oa_reference(w) for w in ordered_refs)
                found_ids = {_short_id(w.get("id")) for w in ordered_refs}
                for wid in ref_ids_limited:
                    if wid not in found_ids:
                        references.append(
                            CitationReferenceItem(
                                source="OpenAlex",
                                openalex_id=wid,
                                url=f"https://openalex.org/{wid}",
                            )
                        )
                statuses.append(
                    Phase3SourceStatus(
                        source="OpenAlex References",
                        status="ok" if ordered_refs else "empty",
                        message="返回 OpenAlex 参考文献详情。",
                        fetched=len(ordered_refs),
                    )
                )

            if isinstance(sim_out, Exception):
                warnings.append("OpenAlex 相似论文暂时不可用。")
                statuses.append(
                    Phase3SourceStatus(
                        source="OpenAlex Similar",
                        status=status_for_error(sim_out),
                        message="OpenAlex 相似论文暂时不可用。",
                        fetched=0,
                    )
                )
            else:
                similar = [self._parse_oa_work_item(w) for w in self._ordered_works_by_ids(sim_ids, sim_out)]
                statuses.append(
                    Phase3SourceStatus(
                        source="OpenAlex Similar",
                        status="ok" if similar else "empty",
                        message="返回 OpenAlex related_works 相似论文。",
                        fetched=len(similar),
                    )
                )

            if isinstance(cited_out, Exception):
                warnings.append("OpenAlex 被引论文暂时不可用。")
                statuses.append(
                    Phase3SourceStatus(
                        source="OpenAlex Cited-by",
                        status=status_for_error(cited_out),
                        message="OpenAlex 被引论文暂时不可用。",
                        fetched=0,
                    )
                )
            else:
                cited_by, cited_by_total, cited_err, cited_status = cited_out
                statuses.append(cited_status)
                if cited_err:
                    warnings.append("OpenAlex 被引论文请求失败。")

            if isinstance(trend_out, Exception):
                warnings.append("OpenAlex 引用趋势暂时不可用。")
            else:
                trend, trend_status = trend_out
                statuses.append(trend_status)

        references_count_by_source = {
            "OpenAlex": ref_count_oa,
            "Crossref": cr_ref_count if cr_ref_count is not None else 0,
        }
        # Crossref references are independent of OpenAlex availability and must still
        # be shown when OpenAlex is missing or unavailable.
        references.extend(cr_refs)
        citation_counts = [
            CitationCount(
                source="OpenAlex",
                label="OpenAlex 被引次数",
                count=oa_work.get("cited_by_count") if oa_work and isinstance(oa_work.get("cited_by_count"), int) else None,
                updated_at=oa_updated,
                note="OpenAlex 统计口径；与 Crossref 被引次数不可直接相加。"
                if oa_work
                else "OpenAlex 未返回该论文记录或请求失败。",
            ),
            CitationCount(
                source="Crossref",
                label="Crossref 被引次数",
                count=cr_message.get("is-referenced-by-count")
                if cr_message and isinstance(cr_message.get("is-referenced-by-count"), int)
                else None,
                updated_at=cr_updated,
                note="Crossref 统计口径；与 OpenAlex 被引次数不可直接相加。"
                if cr_message
                else "Crossref 未返回该论文记录或请求失败。",
            ),
        ]

        total_pages = max(1, math.ceil(cited_by_total / page_size)) if cited_by_total else 1
        graph_nodes, graph_edges = self._build_graph(
            doi=doi,
            title=title,
            year=year,
            references=references,
            cited_by=cited_by,
            similar=similar,
            coauthors=coauthors,
        )

        data_sources = []
        if oa_work:
            data_sources.append("OpenAlex")
        if cr_message:
            data_sources.append("Crossref")

        response = CitationGraphResponse(
            doi=doi,
            title=title,
            year=year,
            journal=journal,
            openalex_id=oa_wid,
            authors=authors[:15],
            citation_counts=citation_counts,
            references=references,
            references_count_by_source=references_count_by_source,
            cited_by=cited_by,
            cited_by_total=cited_by_total,
            cited_by_total_unfiltered=cited_by_unfiltered,
            cited_by_page=page,
            cited_by_page_size=page_size,
            cited_by_total_pages=total_pages,
            year_from=year_from,
            year_to=year_to,
            similar=similar,
            coauthors=coauthors,
            citation_trend=trend,
            graph_nodes=graph_nodes,
            graph_edges=graph_edges,
            source_statuses=statuses,
            data_sources=data_sources,
            retrieved_at=retrieved_at,
            updated_at={"OpenAlex": oa_updated, "Crossref": cr_updated},
            warnings=warnings,
        )
        self._cache.set(cache_key, response)
        if self.redis_cache is not None:
            try:
                await self.redis_cache.set_json(
                    cache_key, response.model_dump(mode="json"), self.settings.cache_ttl_citation_seconds
                )
            except Exception:
                pass
        return response.model_copy(deep=True)

    @staticmethod
    def _build_graph(
        *,
        doi: str,
        title: str | None,
        year: int | None,
        references: list[CitationReferenceItem],
        cited_by: list[CitationWorkItem],
        similar: list[CitationWorkItem],
        coauthors: list[CitationCoauthorItem],
    ) -> tuple[list[CitationGraphNode], list[CitationGraphEdge]]:
        center_id = f"paper:{doi.lower()}"
        nodes: list[CitationGraphNode] = [
            CitationGraphNode(
                id=center_id,
                label=title or doi,
                type="paper",
                year=year,
                doi=doi,
                url=f"https://doi.org/{doi}",
            )
        ]
        edges: list[CitationGraphEdge] = []
        seen: set[str] = {center_id}

        def add_node(node: CitationGraphNode) -> None:
            if node.id in seen:
                return
            seen.add(node.id)
            nodes.append(node)

        for index, ref in enumerate(references[:5]):
            if ref.source != "OpenAlex":
                continue
            node_id = f"reference:{ref.openalex_id or index}"
            add_node(
                CitationGraphNode(
                    id=node_id,
                    label=ref.title or ref.doi or ref.openalex_id or "参考文献",
                    type="reference",
                    year=ref.year,
                    doi=ref.doi,
                    url=ref.url,
                )
            )
            edges.append(CitationGraphEdge(source=center_id, target=node_id, relation="references", label="参考文献"))

        for index, citing in enumerate(cited_by[:5]):
            node_id = f"citing:{citing.openalex_id or index}"
            add_node(
                CitationGraphNode(
                    id=node_id,
                    label=citing.title,
                    type="citing",
                    year=citing.year,
                    doi=citing.doi,
                    url=citing.url,
                )
            )
            edges.append(CitationGraphEdge(source=node_id, target=center_id, relation="cites", label="引用本文"))

        for index, sim in enumerate(similar[:5]):
            node_id = f"similar:{sim.openalex_id or index}"
            add_node(
                CitationGraphNode(
                    id=node_id,
                    label=sim.title,
                    type="similar",
                    year=sim.year,
                    doi=sim.doi,
                    url=sim.url,
                )
            )
            edges.append(CitationGraphEdge(source=center_id, target=node_id, relation="related", label="相似论文"))

        for index, coauthor in enumerate(coauthors[:8]):
            node_id = f"author:{coauthor.openalex_id or coauthor.orcid or index}"
            add_node(
                CitationGraphNode(
                    id=node_id,
                    label=coauthor.name,
                    type="author",
                    url=coauthor.profile_url,
                )
            )
            edges.append(CitationGraphEdge(source=center_id, target=node_id, relation="authored", label="作者"))

        return nodes, edges

    @staticmethod
    def _cr_year(message: dict[str, Any] | None) -> int | None:
        if not isinstance(message, dict):
            return None
        for key in ("published", "published-print", "published-online", "issued", "created"):
            container = message.get(key)
            if not isinstance(container, dict):
                continue
            parts = container.get("date-parts")
            if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
                parsed = _year(parts[0][0])
                if parsed is not None:
                    return parsed
        return None

    @staticmethod
    def _cr_authors(message: dict[str, Any] | None) -> list[str]:
        if not isinstance(message, dict):
            return []
        authors: list[str] = []
        for item in message.get("author") or []:
            if not isinstance(item, dict):
                continue
            name = _clean(item.get("name"))
            if not name:
                given = _clean(item.get("given"))
                family = _clean(item.get("family"))
                name = " ".join(p for p in (given, family) if p)
            if name:
                authors.append(name)
        return authors


def status_for_error(error: Any) -> str:
    return "timeout" if isinstance(error, UpstreamTimeoutError) else "error"


def total_error(error: Any) -> Any:
    return error if isinstance(error, Exception) else None