from __future__ import annotations

from typing import Any

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

API_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def _clean_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


class EuropePmcSource:
    """Europe PMC REST API (biology and medicine open-access full text)."""

    name = "europepmc"
    provider_label = "Europe PMC"

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def collect(self, doi: str) -> list[RawLocation]:
        response = await self.http.get(
            API_URL,
            params={
                "query": f'DOI:"{doi}"',
                "format": "json",
                "resultType": "core",
                "pageSize": "3",
            },
            headers={"Accept": "application/json"},
        )
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise UpstreamError(
                f"Europe PMC 返回异常状态（HTTP {response.status_code}）。",
                service="europepmc",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Europe PMC 返回了无法解析的数据。", service="europepmc") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("Europe PMC 返回的数据结构不完整。", service="europepmc")

        result_list = payload.get("resultList")
        results = result_list.get("result") if isinstance(result_list, dict) else None
        if not isinstance(results, list):
            return []

        locations: list[RawLocation] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            item_doi = _clean_text(item.get("doi"))
            if not item_doi or item_doi.lower() != doi.lower():
                continue

            pmcid = _clean_text(item.get("pmcid"))
            pmid = _clean_text(item.get("pmid"))
            landing = (
                f"https://europepmc.org/articles/{pmcid}"
                if pmcid
                else f"https://europepmc.org/article/MED/{pmid}"
                if pmid
                else None
            )
            is_oa = str(item.get("isOpenAccess") or "").strip().upper() == "Y"
            license_value = _clean_text(item.get("license"))
            published_date = _clean_text(item.get("firstPublicationDate"))
            version = "publishedVersion" if is_oa else None
            host_type = "repository"
            host_name = "Europe PMC"

            pdf_urls: list[tuple[str, str]] = []
            url_list = item.get("fullTextUrlList")
            entries = url_list.get("fullTextUrl") if isinstance(url_list, dict) else None
            if isinstance(entries, list):
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    url = clean_http_url(entry.get("url"))
                    if not url:
                        continue
                    availability = str(entry.get("availabilityCode") or "").strip().upper()
                    style = str(entry.get("documentStyle") or "").strip().lower()
                    site = _clean_text(entry.get("site")) or "Europe PMC"
                    if availability == "OA" and style == "pdf":
                        pdf_urls.append((url, site))

            added = False
            for url, site in pdf_urls:
                url_lower = url.lower()
                is_preprint_url = any(
                    marker in url_lower
                    for marker in ("arxiv.org/", "biorxiv.org/", "medrxiv.org/", "ssrn.com/", "preprint")
                ) or "preprint" in str(item.get("pubType") or "").lower()
                location_version = "submittedVersion" if is_preprint_url else version
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name=site,
                        host_type=host_type,
                        version=location_version,
                        license=license_value,
                        pdf_url=url,
                        landing_page_url=landing,
                        is_best=not added,
                        published_date=published_date,
                    )
                )
                added = True

            if is_oa and landing and not added:
                locations.append(
                    RawLocation(
                        provider=self.name,
                        provider_label=self.provider_label,
                        host_name=host_name,
                        host_type=host_type,
                        version=version,
                        license=license_value,
                        landing_page_url=landing,
                        published_date=published_date,
                    )
                )
        return locations