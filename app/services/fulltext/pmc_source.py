from __future__ import annotations

from typing import Any

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient

ID_CONVERTER_URL = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"


class PmcSource:
    """PubMed Central identifier converter + public article landing page.

    PDF discovery is left to the existing landing-page resolver so only
    explicitly exposed PDF links are followed and verified.
    """

    name = "pmc"
    provider_label = "PubMed Central"

    def __init__(self, http: HttpClient, *, email: str | None = None) -> None:
        self.http = http
        self.email = (email or "").strip() or None

    async def collect(self, doi: str) -> list[RawLocation]:
        params: dict[str, str] = {"ids": doi, "format": "json", "tool": "PaperFind"}
        if self.email:
            params["email"] = self.email
        response = await self.http.get(
            ID_CONVERTER_URL,
            params=params,
            headers={"Accept": "application/json"},
        )
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise UpstreamError(
                f"PubMed Central ID 转换服务返回异常状态（HTTP {response.status_code}）。",
                service="pmc",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("PubMed Central 返回了无法解析的数据。", service="pmc") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("PubMed Central 返回的数据结构不完整。", service="pmc")

        records: list[dict[str, Any]] = []
        raw_records = payload.get("records")
        if isinstance(raw_records, list):
            records = [item for item in raw_records if isinstance(item, dict)]

        locations: list[RawLocation] = []
        for record in records:
            record_doi = str(record.get("doi") or "").strip().lower()
            if record_doi and record_doi != doi.lower():
                continue
            pmcid = str(record.get("pmcid") or "").strip()
            if not pmcid:
                continue
            locations.append(
                RawLocation(
                    provider=self.name,
                    provider_label=self.provider_label,
                    host_name="PubMed Central",
                    host_type="repository",
                    landing_page_url=f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
                    is_best=True,
                )
            )
        return locations