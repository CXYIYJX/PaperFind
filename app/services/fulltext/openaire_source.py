from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from urllib.parse import urlsplit

from app.errors import UpstreamError, UpstreamTimeoutError
from app.services.fulltext.base import RawLocation
from app.services.fulltext.matching import normalize_doi
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

API_URL = "https://api.openaire.eu/search/publications"


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _scalar(value: Any) -> Any:
    if isinstance(value, dict):
        return value.get("$")
    return value


def _text(value: Any) -> str | None:
    raw = _scalar(value)
    if isinstance(raw, (str, int, float)) and str(raw).strip():
        return str(raw).strip()
    return None


def _urls_from_instance(instance: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    candidates = [instance.get("url"), instance.get("webresource")]
    for item in candidates:
        if isinstance(item, list):
            for sub in item:
                raw = sub.get("url") if isinstance(sub, dict) else sub
                cleaned = clean_http_url(_text(raw))
                if cleaned and cleaned not in urls:
                    urls.append(cleaned)
        elif isinstance(item, dict):
            raw = item.get("url") if "url" in item else item
            if isinstance(raw, list):
                for sub in raw:
                    cleaned = clean_http_url(_text(sub.get("$") if isinstance(sub, dict) else sub))
                    if cleaned and cleaned not in urls:
                        urls.append(cleaned)
            else:
                cleaned = clean_http_url(_text(raw))
                if cleaned and cleaned not in urls:
                    urls.append(cleaned)
        else:
            cleaned = clean_http_url(_text(item))
            if cleaned and cleaned not in urls:
                urls.append(cleaned)
    return urls


class OpenAireSource:
    """OpenAIRE Public Search API (official JSON endpoint)."""

    name = "openaire"
    provider_label = "OpenAIRE"
    _lock = asyncio.Lock()
    _last_request_at = 0.0
    min_interval_seconds = 0.2

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    configured = True

    async def _get(self, doi: str):
        async with OpenAireSource._lock:
            wait = OpenAireSource.min_interval_seconds - (time.monotonic() - OpenAireSource._last_request_at)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                return await self.http.get(
                    API_URL,
                    params={"doi": doi, "format": "json", "size": "5"},
                    headers={"Accept": "application/json"},
                    retries=0,
                    timeout=6.0,
                )
            finally:
                OpenAireSource._last_request_at = time.monotonic()

    async def collect(self, doi: str) -> list[RawLocation]:
        target_doi = normalize_doi(doi)
        if not target_doi:
            return []
        response = await self._get(target_doi)
        if response.status_code == 404:
            return []
        if response.status_code == 429:
            raise UpstreamError("OpenAIRE 请求频率受限（HTTP 429）。", service="openaire")
        if response.status_code in (401, 403):
            raise UpstreamError("OpenAIRE 拒绝访问或接口条款受限。", service="openaire")
        if response.status_code != 200:
            raise UpstreamError(f"OpenAIRE 返回异常状态（HTTP {response.status_code}）。", service="openaire")
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("OpenAIRE 返回了无法解析的数据。", service="openaire") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("OpenAIRE 返回的数据结构不完整。", service="openaire")
        response_body = payload.get("response") if isinstance(payload.get("response"), dict) else {}
        results_block = response_body.get("results") if isinstance(response_body.get("results"), dict) else {}
        results = _as_list(results_block.get("result"))

        locations: list[RawLocation] = []
        seen_urls: set[str] = set()
        for item in results[:5]:
            if not isinstance(item, dict):
                continue
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            entity = metadata.get("oaf:entity") if isinstance(metadata.get("oaf:entity"), dict) else {}
            rr = entity.get("oaf:result") if isinstance(entity.get("oaf:result"), dict) else {}
            if not rr:
                continue
            # Require positive DOI evidence in the record (avoid merging unrelated works).
            doi_values = []
            for pid in _as_list(rr.get("pid")):
                if isinstance(pid, dict) and str(pid.get("@classid") or "").lower() == "doi":
                    doi_values.append(normalize_doi(_text(pid)))
            if doi_values and target_doi not in doi_values:
                continue
            if not doi_values and target_doi not in json.dumps(rr, ensure_ascii=False).lower():
                continue
            title = _text(rr.get("title"))
            published_date = _text(rr.get("dateofacceptance"))
            journal = _text((rr.get("journal") or {}).get("$")) if isinstance(rr.get("journal"), dict) else None
            _ = journal
            children = rr.get("children") if isinstance(rr.get("children"), dict) else {}
            for instance in _as_list(children.get("instance")):
                if not isinstance(instance, dict):
                    continue
                access = instance.get("accessright") if isinstance(instance.get("accessright"), dict) else {}
                access_class = str(access.get("@classid") or "").upper()
                if access_class and access_class != "OPEN":
                    continue
                hosted = instance.get("hostedby") if isinstance(instance.get("hostedby"), dict) else {}
                collected = instance.get("collectedfrom") if isinstance(instance.get("collectedfrom"), dict) else {}
                host_name = _text(hosted.get("@name")) or "OpenAIRE"
                collected_name = _text(collected.get("@name"))
                repo_name = host_name
                institution_name = host_name if "university" in host_name.lower() or "institut" in host_name.lower() else None
                license_value = _text(instance.get("license"))
                type_obj = instance.get("instancetype") if isinstance(instance.get("instancetype"), dict) else {}
                type_name = str(type_obj.get("@classname") or "").lower()
                version = "submittedVersion" if "preprint" in type_name else "unknown"
                for url in _urls_from_instance(instance):
                    if url in seen_urls:
                        continue
                    seen_urls.add(url)
                    path = urlsplit(url).path.lower()
                    looks_pdf = path.endswith(".pdf")
                    locations.append(
                        RawLocation(
                            provider=self.name,
                            provider_label=self.provider_label,
                            host_name=host_name,
                            host_type="repository",
                            version=version,
                            license=license_value,
                            pdf_url=url if looks_pdf else None,
                            landing_page_url=None if looks_pdf else url,
                            source_url=url,
                            is_best=False,
                            published_date=published_date,
                            is_open_access=True,
                            version_evidence=f"OpenAIRE 实例：hostedby={host_name}；collectedfrom={collected_name or '未标注'}",
                            repository_name=repo_name,
                            institution_name=institution_name,
                            match_basis="openaire_doi_exact",
                            identity_status="source_match",
                        )
                    )
                    if len(locations) >= 8:
                        return locations
        return locations