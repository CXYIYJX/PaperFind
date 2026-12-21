from __future__ import annotations

import asyncio
import time
from typing import Any

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

API_URL = "https://api.archives-ouvertes.fr/search/"


def _clean(value: Any) -> str | None:
    if isinstance(value, list):
        return _clean(value[0]) if value else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


class HalSource:
    """HAL open archive official Solr API (French national repository)."""

    name = "hal"
    provider_label = "HAL"
    _lock = asyncio.Lock()
    _last_request_at = 0.0
    min_interval_seconds = 0.2

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    configured = True

    async def collect(self, doi: str) -> list[RawLocation]:
        params = {
            "q": f'doiId_s:"{doi}"',
            "fl": "title_s,uri_s,fileMain_s,filePdf_s,licence_s,version_i,producedDateY_i,docType_s,submitType_s,structName_s,labStructName_s",
            "wt": "json",
            "rows": "5",
        }
        async with HalSource._lock:
            wait = HalSource.min_interval_seconds - (time.monotonic() - HalSource._last_request_at)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                response = await self.http.get(API_URL, params=params, headers={"Accept": "application/json"}, retries=0, timeout=5.0)
            finally:
                HalSource._last_request_at = time.monotonic()
        if response.status_code == 404:
            return []
        if response.status_code == 429:
            raise UpstreamError("HAL API 请求频率受限（HTTP 429）。", service="hal")
        if response.status_code != 200:
            raise UpstreamError(f"HAL API 返回异常状态（HTTP {response.status_code}）。", service="hal")
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("HAL API 返回了无法解析的数据。", service="hal") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("HAL API 返回的数据结构不完整。", service="hal")
        docs = (payload.get("response") or {}).get("docs") if isinstance(payload.get("response"), dict) else None
        if not isinstance(docs, list):
            return []
        locations: list[RawLocation] = []
        for doc in docs[:5]:
            if not isinstance(doc, dict):
                continue
            pdf_url = clean_http_url(_clean(doc.get("fileMain_s"))) or clean_http_url(_clean(doc.get("filePdf_s")))
            landing = clean_http_url(_clean(doc.get("uri_s")))
            if not pdf_url and not landing:
                continue
            doc_type = (_clean(doc.get("docType_s")) or "").upper()
            submit_type = _clean(doc.get("submitType_s"))
            version = "submittedVersion" if "PREPRINT" in doc_type else "unknown"
            institution = _clean(doc.get("structName_s")) or _clean(doc.get("labStructName_s"))
            year = _clean(doc.get("producedDateY_i"))
            locations.append(
                RawLocation(
                    provider=self.name,
                    provider_label=self.provider_label,
                    host_name="HAL",
                    host_type="repository",
                    version=version,
                    license=_clean(doc.get("licence_s")),
                    pdf_url=pdf_url,
                    landing_page_url=landing,
                    source_url=landing or pdf_url,
                    is_best=bool(pdf_url),
                    published_date=str(year) if year else None,
                    is_open_access=True,
                    version_evidence=f"HAL docType={doc_type or '未标注'}；submitType={submit_type or '未标注'}（无法确认时标记 Unknown Version）",
                    repository_name="HAL",
                    institution_name=institution,
                    match_basis="hal_doi_exact",
                    identity_status="source_match",
                )
            )
        return locations