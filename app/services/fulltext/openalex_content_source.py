from __future__ import annotations

from typing import Any

from app.services.doi import doi_url
from app.services.fulltext.base import RawLocation
from app.services.urls import clean_http_url


def _work_id(work: dict[str, Any]) -> str | None:
    raw = work.get("id")
    if isinstance(raw, str) and "/" in raw:
        value = raw.rsplit("/", 1)[-1].strip()
        return value or None
    return None


class OpenAlexContentSource:
    """OpenAlex cached full-text content (PDF / TEI XML).

    Requires an OpenAlex API key for the actual content download. Without a
    key this source is marked as skipped and does not make a request.
    """

    name = "openalex_content"
    provider_label = "OpenAlex 全文存档"

    def __init__(self, work: dict[str, Any] | None, *, enabled: bool = False) -> None:
        self.work = work or {}
        self.enabled = bool(enabled)

    @property
    def configured(self) -> bool:
        if not self.enabled:
            return False
        return self._content_url("pdf") is not None

    @property
    def skip_message(self) -> str:
        if not self.enabled:
            return "未配置 OPENALEX_API_KEY，已跳过 OpenAlex 全文存档（PDF / TEI XML）下载。"
        return "当前论文在 OpenAlex 中没有可下载的存档全文。"

    def _content_url(self, kind: str) -> str | None:
        urls = self.work.get("content_urls")
        if isinstance(urls, dict):
            url = clean_http_url(urls.get(kind))
            if url:
                return url
        base = clean_http_url(self.work.get("content_url"))
        if base:
            suffix = ".pdf" if kind == "pdf" else ".grobid-xml"
            if not base.lower().endswith(suffix):
                return clean_http_url(base + suffix)
            return base
        return None

    async def collect(self, doi: str) -> list[RawLocation]:
        if not self.enabled:
            return []
        pdf_url = self._content_url("pdf")
        if not pdf_url:
            return []

        has_content = self.work.get("has_content")
        if isinstance(has_content, dict) and has_content.get("pdf") is False:
            return []

        best = self.work.get("best_oa_location")
        best = best if isinstance(best, dict) else {}
        version = best.get("version")
        version = version.strip() if isinstance(version, str) and version.strip() else None
        license_value = best.get("license")
        license_value = (
            license_value.strip()
            if isinstance(license_value, str) and license_value.strip()
            else None
        )
        landing = clean_http_url(best.get("landing_page_url")) or doi_url(doi)
        raw_date = self.work.get("publication_date")
        published_date = raw_date.strip() if isinstance(raw_date, str) and raw_date.strip() else None

        has_tei = False
        if isinstance(has_content, dict):
            has_tei = has_content.get("grobid_xml") is True
        if not has_tei:
            has_tei = self._content_url("grobid_xml") is not None

        return [
            RawLocation(
                provider=self.name,
                provider_label=self.provider_label,
                host_name="OpenAlex",
                host_type="repository",
                version=version,
                license=license_value,
                pdf_url=pdf_url,
                landing_page_url=landing,
                is_best=True,
                published_date=published_date,
                is_cached=True,
                has_tei=has_tei,
            )
        ]