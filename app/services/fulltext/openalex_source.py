from __future__ import annotations

from typing import Any

from app.services.fulltext.base import RawLocation
from app.services.urls import clean_http_url

_PUBLISHER_SOURCE_TYPES = {
    "journal",
    "conference",
    "ebook platform",
    "book series",
    "book",
    "report",
}


def _map_host_type(source_type: Any) -> str:
    if not isinstance(source_type, str):
        return "unknown"
    normalized = source_type.strip().lower()
    if normalized == "repository":
        return "repository"
    if normalized in _PUBLISHER_SOURCE_TYPES:
        return "publisher"
    return "unknown"


def _location_key(location: dict[str, Any] | None) -> tuple[str | None, str | None]:
    if not isinstance(location, dict):
        return (None, None)
    return (
        clean_http_url(location.get("pdf_url")),
        clean_http_url(location.get("landing_page_url")),
    )


class OpenAlexSource:
    name = "openalex"
    provider_label = "OpenAlex"

    def __init__(self, work: dict[str, Any] | None) -> None:
        self.work = work or {}
        raw_date = self.work.get("publication_date")
        self.published_date = raw_date.strip() if isinstance(raw_date, str) and raw_date.strip() else None

    async def collect(self, doi: str) -> list[RawLocation]:
        if not self.work:
            return []

        best = self.work.get("best_oa_location")
        best_key = _location_key(best if isinstance(best, dict) else None)

        raw_locations: list[dict[str, Any]] = []
        locations = self.work.get("locations")
        if isinstance(locations, list):
            raw_locations.extend(item for item in locations if isinstance(item, dict))
        if isinstance(best, dict):
            raw_locations.append(best)

        results: list[RawLocation] = []
        for location in raw_locations:
            if location.get("is_oa") is False:
                continue

            pdf_url = clean_http_url(location.get("pdf_url"))
            landing_page_url = clean_http_url(location.get("landing_page_url"))
            if not pdf_url and not landing_page_url:
                continue

            source = location.get("source")
            source = source if isinstance(source, dict) else {}
            host_name = source.get("display_name")
            if not isinstance(host_name, str) or not host_name.strip():
                host_name = None
            else:
                host_name = host_name.strip()

            version = location.get("version")
            version = version.strip() if isinstance(version, str) and version.strip() else None
            license_value = location.get("license")
            license_value = (
                license_value.strip()
                if isinstance(license_value, str) and license_value.strip()
                else None
            )

            results.append(
                RawLocation(
                    provider=self.name,
                    provider_label=self.provider_label,
                    host_name=host_name,
                    host_type=_map_host_type(source.get("type")),
                    version=version,
                    license=license_value,
                    pdf_url=pdf_url,
                    landing_page_url=landing_page_url,
                    is_best=best_key != (None, None)
                    and _location_key(location) == best_key,
                    published_date=location.get("published_date") or self.published_date,
                )
            )
        return results