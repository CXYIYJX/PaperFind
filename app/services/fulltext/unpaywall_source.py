from __future__ import annotations

from typing import Any

from app.services.fulltext.base import RawLocation
from app.services.urls import clean_http_url


def _normalize_host_type(value: Any) -> str:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"publisher", "repository"}:
            return normalized
    return "unknown"


class UnpaywallSource:
    name = "unpaywall"
    provider_label = "Unpaywall"

    def __init__(self, data: dict[str, Any] | None) -> None:
        self.data = data or {}

    async def collect(self, doi: str) -> list[RawLocation]:
        if not self.data:
            return []

        raw_locations: list[dict[str, Any]] = []
        best = self.data.get("best_oa_location")
        if isinstance(best, dict):
            raw_locations.append(best)
        locations = self.data.get("oa_locations")
        if isinstance(locations, list):
            raw_locations.extend(item for item in locations if isinstance(item, dict))

        journal_name = self.data.get("journal_name")
        journal_name = journal_name.strip() if isinstance(journal_name, str) and journal_name.strip() else None
        fallback_date = self.data.get("published_date") or self.data.get("oa_date")
        fallback_date = fallback_date.strip() if isinstance(fallback_date, str) and fallback_date.strip() else None

        results: list[RawLocation] = []
        for location in raw_locations:
            if location.get("is_oa") is False:
                continue

            pdf_url = clean_http_url(location.get("url_for_pdf"))
            landing_page_url = clean_http_url(location.get("url_for_landing_page")) or clean_http_url(
                location.get("url")
            )
            if not pdf_url and not landing_page_url:
                continue

            host_type = _normalize_host_type(location.get("host_type"))
            version = location.get("version")
            version = version.strip() if isinstance(version, str) and version.strip() else None
            license_value = location.get("license")
            license_value = (
                license_value.strip()
                if isinstance(license_value, str) and license_value.strip()
                else None
            )
            published_date = location.get("published_date") or location.get("oa_date") or fallback_date
            published_date = (
                published_date.strip()
                if isinstance(published_date, str) and published_date.strip()
                else None
            )

            results.append(
                RawLocation(
                    provider=self.name,
                    provider_label=self.provider_label,
                    host_name=journal_name if host_type == "publisher" else None,
                    host_type=host_type,
                    version=version,
                    license=license_value,
                    pdf_url=pdf_url,
                    landing_page_url=landing_page_url,
                    is_best=bool(location.get("is_best")),
                    published_date=published_date,
                )
            )
        return results