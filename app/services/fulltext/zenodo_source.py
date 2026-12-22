from __future__ import annotations

import time
from typing import Any

from app.errors import UpstreamError, UpstreamTimeoutError
from app.services.fulltext.base import RawLocation
from app.services.fulltext.matching import normalize_doi
from app.services.http_client import HttpClient
from app.services.source_throttle import get_throttle
from app.services.urls import clean_http_url

API_URL = "https://zenodo.org/api/records"


class ZenodoSource:
    """Zenodo open repository official REST API."""

    name = "zenodo"
    provider_label = "Zenodo"
    _consecutive_timeouts = 0
    _skip_until = 0.0

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    configured = True

    async def collect(self, doi: str) -> list[RawLocation]:
        target_doi = normalize_doi(doi)
        if not target_doi:
            return []
        now = time.monotonic()
        if now < ZenodoSource._skip_until:
            raise UpstreamError("Zenodo 连续超时，已启用短期熔断，稍后自动恢复。", service="zenodo")
        await get_throttle().wait("zenodo", 0.25)
        try:
            response = await self.http.get(
                API_URL,
                params={"q": f'doi:"{target_doi}"', "size": "3"},
                headers={"Accept": "application/json"},
                retries=0,
                timeout=12.0,
            )
        except UpstreamTimeoutError:
            ZenodoSource._consecutive_timeouts += 1
            if ZenodoSource._consecutive_timeouts >= 8:
                ZenodoSource._skip_until = time.monotonic() + 120.0
                ZenodoSource._consecutive_timeouts = 0
            raise
        ZenodoSource._consecutive_timeouts = 0
        if response.status_code == 429:
            get_throttle().set_cooldown("zenodo", 30.0)
        if response.status_code == 404:
            return []
        if response.status_code in (401, 403):
            raise UpstreamError("Zenodo API 拒绝访问。", service="zenodo")
        if response.status_code == 429:
            raise UpstreamError("Zenodo API 请求频率受限（HTTP 429）。", service="zenodo")
        if response.status_code != 200:
            raise UpstreamError(f"Zenodo API 返回异常状态（HTTP {response.status_code}）。", service="zenodo")
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Zenodo API 返回了无法解析的数据。", service="zenodo") from exc
        if not isinstance(payload, dict):
            return []
        hits = payload.get("hits") if isinstance(payload.get("hits"), dict) else {}
        records = hits.get("hits")
        if not isinstance(records, list):
            return []
        locations: list[RawLocation] = []
        for record in records[:3]:
            if not isinstance(record, dict):
                continue
            metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
            record_doi = normalize_doi(str(metadata.get("doi") or record.get("doi") or ""))
            if record_doi and record_doi != target_doi:
                continue
            links = record.get("links") if isinstance(record.get("links"), dict) else {}
            landing = clean_http_url(links.get("self_html")) or clean_http_url(links.get("html")) or clean_http_url(links.get("self"))
            license_obj = metadata.get("license") if isinstance(metadata.get("license"), dict) else {}
            license_value = str(license_obj.get("id") or license_obj.get("title") or "").strip() or None
            resource_type = metadata.get("resource_type") if isinstance(metadata.get("resource_type"), dict) else {}
            subtype = str(resource_type.get("subtype") or "").lower()
            version = "submittedVersion" if subtype == "preprint" else "unknown"
            published_date = str(metadata.get("publication_date") or "").strip() or None
            files = record.get("files") if isinstance(record.get("files"), list) else []
            pdf_urls: list[str] = []
            for file_item in files:
                if not isinstance(file_item, dict):
                    continue
                file_links = file_item.get("links") if isinstance(file_item.get("links"), dict) else {}
                url = clean_http_url(file_links.get("self") or file_links.get("download"))
                key = str(file_item.get("key") or "").lower()
                mimetype = str(file_item.get("mimetype") or "").lower()
                if url and (key.endswith(".pdf") or mimetype == "application/pdf"):
                    if url not in pdf_urls:
                        pdf_urls.append(url)
            if pdf_urls:
                for url in pdf_urls[:2]:
                    locations.append(
                        RawLocation(
                            provider=self.name,
                            provider_label=self.provider_label,
                            host_name="Zenodo",
                            host_type="repository",
                            version=version,
                            license=license_value,
                            pdf_url=url,
                            landing_page_url=landing,
                            source_url=landing or url,
                            is_best=False,
                            published_date=published_date,
                            is_open_access=True,
                            version_evidence=f"Zenodo resource_type={resource_type.get('type') or '未标注'}/{subtype or '未标注'}",
                            repository_name="Zenodo",
                            match_basis="zenodo_doi_exact",
                            identity_status="source_match",
                        )
                    )
            elif landing:
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name="Zenodo",
                        host_type="repository",
                        version=version,
                        license=license_value,
                        landing_page_url=landing,
                        source_url=landing,
                        published_date=published_date,
                        is_open_access=True,
                        version_evidence=f"Zenodo resource_type={resource_type.get('type') or '未标注'}/{subtype or '未标注'}",
                        repository_name="Zenodo",
                        match_basis="zenodo_doi_exact",
                        identity_status="source_match",
                    )
                )
        return locations