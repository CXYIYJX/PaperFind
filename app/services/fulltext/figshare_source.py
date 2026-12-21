from __future__ import annotations

from typing import Any

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.fulltext.matching import normalize_doi
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

SEARCH_URL = "https://api.figshare.com/v2/articles/search"
ARTICLE_URL = "https://api.figshare.com/v2/articles"


class FigshareSource:
    """Figshare official public API v2 (search + file list)."""

    name = "figshare"
    provider_label = "Figshare"

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    configured = True

    async def collect(self, doi: str) -> list[RawLocation]:
        target_doi = normalize_doi(doi)
        if not target_doi:
            return []
        response = await self.http.post(
            SEARCH_URL,
            json={"search_for": target_doi, "limit": 3},
            headers={"Accept": "application/json"},
            retries=0,
            timeout=4.5,
        )
        if response.status_code == 404:
            return []
        if response.status_code in (401, 403):
            raise UpstreamError("Figshare API 拒绝访问（HTTP 403/401，可能受网络或访问策略限制）。", service="figshare")
        if response.status_code == 429:
            raise UpstreamError("Figshare API 请求频率受限（HTTP 429）。", service="figshare")
        if response.status_code != 200:
            raise UpstreamError(f"Figshare API 返回异常状态（HTTP {response.status_code}）。", service="figshare")
        try:
            items = response.json()
        except ValueError as exc:
            raise UpstreamError("Figshare API 返回了无法解析的数据。", service="figshare") from exc
        if not isinstance(items, list):
            return []
        locations: list[RawLocation] = []
        for item in items[:3]:
            if not isinstance(item, dict):
                continue
            item_doi = str(item.get("doi") or "").strip()
            if item_doi and normalize_doi(item_doi) != target_doi:
                continue
            article_id = item.get("id")
            landing = clean_http_url(item.get("url_public_html"))
            if not article_id or not landing:
                continue
            detail_resp = await self.http.get(f"{ARTICLE_URL}/{article_id}", headers={"Accept": "application/json"}, retries=0, timeout=4.5)
            license_value = None
            published_date = str(item.get("published_date") or "").strip() or None
            if detail_resp.status_code == 200:
                try:
                    detail = detail_resp.json()
                    lic = detail.get("license") if isinstance(detail, dict) else None
                    if isinstance(lic, dict):
                        license_value = str(lic.get("name") or lic.get("url") or "").strip() or None
                    if detail.get("published_date"):
                        published_date = str(detail.get("published_date"))
                except ValueError:
                    pass
            files_resp = await self.http.get(f"{ARTICLE_URL}/{article_id}/files", headers={"Accept": "application/json"}, retries=0, timeout=4.5)
            if files_resp.status_code != 200:
                continue
            try:
                files = files_resp.json()
            except ValueError:
                continue
            if not isinstance(files, list):
                continue
            pdf_added = False
            for file_item in files:
                if not isinstance(file_item, dict):
                    continue
                url = clean_http_url(file_item.get("download_url"))
                name = str(file_item.get("name") or "").lower()
                mimetype = str(file_item.get("mimetype") or "").lower()
                if url and (name.endswith(".pdf") or mimetype == "application/pdf"):
                    pdf_added = True
                    locations.append(
                        RawLocation(
                            provider=self.name,
                            provider_label=self.provider_label,
                            host_name="Figshare",
                            host_type="repository",
                            version="unknown",
                            license=license_value,
                            pdf_url=url,
                            landing_page_url=landing,
                            source_url=landing,
                            published_date=published_date,
                            is_open_access=True,
                            version_evidence="Figshare 条目文件（未标注具体论文版本，保守标记 Unknown Version）",
                            repository_name="Figshare",
                            match_basis="figshare_doi_exact",
                            identity_status="source_match",
                        )
                    )
                    break
            if not pdf_added:
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name="Figshare",
                        host_type="repository",
                        version="unknown",
                        license=license_value,
                        landing_page_url=landing,
                        source_url=landing,
                        published_date=published_date,
                        is_open_access=True,
                        version_evidence="Figshare 条目（未发现 PDF 文件）",
                        repository_name="Figshare",
                        match_basis="figshare_doi_exact",
                        identity_status="source_match",
                    )
                )
        return locations