from __future__ import annotations

import asyncio
import re
import time
from typing import Any
from urllib.parse import quote, urlsplit

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient
from app.services.urls import canonicalize_url, clean_http_url

API_BASE = "https://api.semanticscholar.org/graph/v1/paper"


class SemanticScholarSource:
    """Semantic Scholar Academic Graph API (official DOI lookup).

    Works without a key under the shared public rate limit; an optional
    SEMANTIC_SCHOLAR_API_KEY raises limits. On 429/403 it fails isolated.
    """

    name = "semantic_scholar"
    provider_label = "Semantic Scholar"
    _lock = asyncio.Lock()
    _last_request_at = 0.0
    _cooldown_until = 0.0

    def __init__(self, http: HttpClient, *, api_key: str | None = None) -> None:
        self.http = http
        self.api_key = (api_key or "").strip() or None

    configured = True

    @property
    def min_interval_seconds(self) -> float:
        # Official API Key tier starts at roughly 1 request/second; stay just above it.
        return 1.05 if self.api_key else 1.1

    @staticmethod
    def _retry_after_seconds(response: Any) -> float | None:
        raw = response.headers.get("retry-after") if response is not None else None
        try:
            value = float(str(raw).strip()) if raw is not None else None
        except (TypeError, ValueError):
            value = None
        return value if value is not None and value >= 0 else None

    async def collect(self, doi: str) -> list[RawLocation]:
        fields = "title,year,venue,externalIds,isOpenAccess,openAccessPdf,publicationTypes,authors"
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        async with SemanticScholarSource._lock:
            now = time.monotonic()
            if SemanticScholarSource._cooldown_until > now:
                remaining = int(SemanticScholarSource._cooldown_until - now) + 1
                raise UpstreamError(
                    f"Semantic Scholar 请求频率受限（HTTP 429），已退避冷却约 {remaining} 秒。",
                    service="semantic_scholar",
                )
            wait = self.min_interval_seconds - (time.monotonic() - SemanticScholarSource._last_request_at)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                response = await self.http.get(
                    f"{API_BASE}/DOI:{quote(doi, safe='/:;()._-')}",
                    params={"fields": fields},
                    headers=headers,
                    retries=0,
                    timeout=8.0,
                )
            finally:
                SemanticScholarSource._last_request_at = time.monotonic()

        if response.status_code == 404:
            return []
        if response.status_code == 429:
            retry_after = self._retry_after_seconds(response)
            delay = min(max(retry_after if retry_after is not None else 5.0, 2.0), 60.0)
            SemanticScholarSource._cooldown_until = max(SemanticScholarSource._cooldown_until, time.monotonic() + delay)
            raise UpstreamError(
                f"Semantic Scholar 请求频率受限（HTTP 429），已退避冷却约 {int(delay)} 秒；"
                "请稍后重试或配置 SEMANTIC_SCHOLAR_API_KEY。",
                service="semantic_scholar",
            )
        if response.status_code in (503, 504):
            raise UpstreamError(
                f"Semantic Scholar 服务暂时不可用（HTTP {response.status_code}）。",
                service="semantic_scholar",
            )
        if response.status_code in (401, 403):
            raise UpstreamError("Semantic Scholar 拒绝访问（HTTP 401/403）。", service="semantic_scholar")
        if response.status_code != 200:
            raise UpstreamError(f"Semantic Scholar 返回异常状态（HTTP {response.status_code}）。", service="semantic_scholar")
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Semantic Scholar 返回了无法解析的数据。", service="semantic_scholar") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("Semantic Scholar 返回的数据结构不完整。", service="semantic_scholar")

        external_ids = payload.get("externalIds") if isinstance(payload.get("externalIds"), dict) else {}
        returned_doi = str(external_ids.get("DOI") or "").lower()
        if returned_doi and returned_doi != doi.lower():
            return []

        oa_pdf = payload.get("openAccessPdf") if isinstance(payload.get("openAccessPdf"), dict) else {}
        pdf_url = clean_http_url(oa_pdf.get("url"))
        paper_id = str(payload.get("paperId") or "").strip()
        landing = clean_http_url(f"https://www.semanticscholar.org/paper/{paper_id}") if paper_id else None
        if not pdf_url and not landing:
            return []
        path = urlsplit(pdf_url).path.lower() if pdf_url else ""
        if pdf_url and not path.endswith(".pdf"):
            # openAccessPdf.url is normally a direct PDF; keep landing separately if not obvious.
            pass
        license_value = str(oa_pdf.get("license") or "").strip() or None
        published_date = str(payload.get("year")) if payload.get("year") else None
        locations: list[RawLocation] = [
            RawLocation(
                provider=self.name,
                provider_label=self.provider_label,
                host_name="Semantic Scholar",
                host_type="repository",
                version="unknown",
                license=license_value,
                pdf_url=pdf_url,
                landing_page_url=landing,
                source_url=landing or pdf_url,
                is_best=bool(pdf_url),
                published_date=published_date,
                is_open_access=payload.get("isOpenAccess") if isinstance(payload.get("isOpenAccess"), bool) else True,
                version_evidence="Semantic Scholar openAccessPdf（未标注具体版本，保守标记为 Unknown Version）",
                repository_name="Semantic Scholar",
                match_basis="semantic_scholar_doi_exact",
                identity_status="source_match",
            )
        ]

        # externalIds.ArXiv is an official Semantic Scholar identifier. When a
        # public arXiv PDF is exposed there, add it as an explicit arXiv
        # preprint candidate; PdfService still verifies the PDF text identity.
        arxiv_id = str(external_ids.get("ArXiv") or "").strip()
        if arxiv_id and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./-]{3,79}", arxiv_id):
            arxiv_pdf = clean_http_url(f"https://arxiv.org/pdf/{quote(arxiv_id, safe='/')}")
            if arxiv_pdf and (not pdf_url or canonicalize_url(arxiv_pdf) != canonicalize_url(pdf_url)):
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name="arXiv（Semantic Scholar externalIds）",
                        host_type="repository",
                        version="submittedVersion",
                        license=license_value,
                        pdf_url=arxiv_pdf,
                        landing_page_url=clean_http_url(f"https://arxiv.org/abs/{quote(arxiv_id, safe='/')}"),
                        source_url=clean_http_url(f"https://arxiv.org/abs/{quote(arxiv_id, safe='/')}") or arxiv_pdf,
                        is_best=False,
                        published_date=published_date,
                        is_open_access=True,
                        version_evidence="Semantic Scholar externalIds 提供 arXiv ID；公开预印本版本",
                        repository_name="arXiv",
                        match_basis="semantic_scholar_external_arxiv",
                        identity_status="source_match",
                    )
                )
        return locations