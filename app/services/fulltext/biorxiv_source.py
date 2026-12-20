from __future__ import annotations

from typing import Any
from urllib.parse import quote

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient

API_BASE = "https://api.biorxiv.org/details"


def _clean_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


class BiorxivSource:
    """bioRxiv / medRxiv details API. Only applies to 10.1101/* DOI records."""

    name = "biorxiv"
    provider_label = "bioRxiv / medRxiv"

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def collect(self, doi: str) -> list[RawLocation]:
        if not doi.lower().startswith("10.1101/"):
            return []

        locations: list[RawLocation] = []
        for server in ("biorxiv", "medrxiv"):
            endpoint = f"{API_BASE}/{server}/{quote(doi, safe='/')}/na/json"
            response = await self.http.get(
                endpoint,
                headers={"Accept": "application/json"},
            )
            if response.status_code == 404:
                continue
            if response.status_code != 200:
                raise UpstreamError(
                    f"{server} API 返回异常状态（HTTP {response.status_code}）。",
                    service=self.name,
                )
            try:
                payload = response.json()
            except ValueError as exc:
                raise UpstreamError(f"{server} API 返回了无法解析的数据。", service=self.name) from exc
            if not isinstance(payload, dict):
                continue
            collection = payload.get("collection")
            if not isinstance(collection, list):
                continue
            for item in collection:
                if not isinstance(item, dict):
                    continue
                item_doi = _clean_text(item.get("doi"))
                if not item_doi or item_doi.lower() != doi.lower():
                    continue
                version = item.get("version")
                version_text = str(version).strip() if version is not None else "1"
                label = "bioRxiv" if server == "biorxiv" else "medRxiv"
                pdf_url = f"https://www.{server}.org/content/{doi}v{version_text}.full.pdf"
                landing = f"https://www.{server}.org/content/{doi}v{version_text}"
                license_value = _clean_text(item.get("license"))
                published = _clean_text(item.get("published"))
                locations.append(
                    RawLocation(
                        provider=server,
                        provider_label=label,
                        host_name=label,
                        host_type="repository",
                        version="submittedVersion",
                        license=license_value,
                        pdf_url=pdf_url,
                        landing_page_url=landing,
                        is_best=True,
                        published_date=_clean_text(item.get("date")),
                    )
                )
                # Keep the published journal DOI in a non-breaking field if needed later.
                _ = published
                return locations
        return locations