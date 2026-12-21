from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from app.errors import UpstreamError
from app.services.doi import normalize_doi as normalize_doi_input
from app.services.fulltext.base import RawLocation
from app.services.fulltext.matching import normalize_doi
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

API_URL = "https://api.openaire.eu/graph/v2/researchProducts"

_REPOSITORY_HINTS = (
    "repository",
    "archive",
    "university",
    "universit",
    "institution",
    "institutional",
    "eprint",
    "dspace",
    "hal",
    "escholarship",
    "ora",
    "pure",
    "repositorio",
    "biblioteca",
    "knowledge",
    "open access",
    "zenodo",
    "figshare",
)


def _license_short(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    lowered = text.lower()
    if "creativecommons.org/licenses/by-nc-nd" in lowered:
        return "cc-by-nc-nd"
    if "creativecommons.org/licenses/by-nc-sa" in lowered:
        return "cc-by-nc-sa"
    if "creativecommons.org/licenses/by-nc" in lowered:
        return "cc-by-nc"
    if "creativecommons.org/licenses/by-nd" in lowered:
        return "cc-by-nd"
    if "creativecommons.org/licenses/by-sa" in lowered:
        return "cc-by-sa"
    if "creativecommons.org/licenses/by/" in lowered or "creativecommons.org/licenses/by/4" in lowered:
        return "cc-by"
    if "creativecommons.org/publicdomain" in lowered:
        return "cc0"
    if "creativecommons.org" in lowered:
        return "open_license_other"
    return text[:120]


def _host_type(host_name: str | None, record_sources: list[Any]) -> str:
    host = (host_name or "").lower()
    if any(hint in host for hint in _REPOSITORY_HINTS):
        return "repository"
    source_names = {str(item).strip().lower() for item in record_sources if isinstance(item, str)}
    if host and host in source_names:
        return "publisher"
    return "repository" if host else "unknown"


def _version_for_instance(instance_type: str | None, host_type: str) -> str:
    value = (instance_type or "").strip().lower()
    if value in {"preprint", "preprint (author)"}:
        return "submittedVersion"
    if host_type == "repository":
        return "acceptedVersion"
    return "publishedVersion" if value in {"article", "conference object", "book", "book part"} else "unknown"


def _looks_like_direct_pdf(url: str) -> bool:
    path = urlsplit(url).path.lower()
    if path.endswith(".pdf"):
        return True
    if "/document" in path and ("hal." in url.lower() or "archives-ouvertes" in url.lower()):
        return True
    if "/bitstream/" in path or "/content/" in path and ".pdf" in path:
        return True
    if "/files/" in path and "download" in path and "zenodo.org" not in url.lower():
        return True
    return False


class OpenAireGraphSource:
    """OpenAIRE Graph v2 official API source.

    OpenAIRE aggregates European institutional repositories (HAL, eScholarship, ORA,
    Cambridge Apollo, etc.) and exposes public instances with access-right labels and
    original URLs. Only explicitly OPEN instances are returned; each candidate URL is
    later verified by ``PdfService`` against the target paper's actual PDF text.
    """

    name = "openaire_graph"
    provider_label = "OpenAIRE Graph v2"
    configured = True

    def __init__(self, http: HttpClient, *, limit: int = 2) -> None:
        self.http = http
        self.limit = max(1, min(4, int(limit)))

    async def collect(self, doi: str) -> list[RawLocation]:
        target_doi = normalize_doi(doi) or normalize_doi_input(doi)
        if not target_doi:
            return []
        try:
            response = await self.http.get(
                API_URL,
                params={"search": target_doi, "pageSize": "3"},
                headers={"Accept": "application/json"},
                retries=0,
                timeout=15.0,
            )
        except Exception as exc:  # propagate timeouts as Upstream errors
            if isinstance(exc, UpstreamError):
                raise
            raise UpstreamError("OpenAIRE Graph v2 请求失败。", service="openaire_graph") from exc
        if response.status_code == 404:
            return []
        if response.status_code in (401, 403):
            raise UpstreamError("OpenAIRE Graph v2 拒绝访问。", service="openaire_graph")
        if response.status_code == 429:
            raise UpstreamError("OpenAIRE Graph v2 请求频率受限（HTTP 429）。", service="openaire_graph")
        if response.status_code != 200:
            raise UpstreamError(
                f"OpenAIRE Graph v2 返回异常状态（HTTP {response.status_code}）。",
                service="openaire_graph",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("OpenAIRE Graph v2 返回了无法解析的数据。", service="openaire_graph") from exc
        if not isinstance(payload, dict):
            return []
        raw_results = payload.get("results")
        results = [item for item in raw_results if isinstance(item, dict)] if isinstance(raw_results, list) else []
        record = self._pick_exact_doi(results, target_doi)
        if not record:
            return []

        record_sources = record.get("sources") if isinstance(record.get("sources"), list) else []
        instances = record.get("instances") if isinstance(record.get("instances"), list) else []
        direct_locations: list[RawLocation] = []
        landing_locations: list[RawLocation] = []
        seen: set[str] = set()

        for instance in instances:
            if not isinstance(instance, dict):
                continue
            access = instance.get("accessRight") if isinstance(instance.get("accessRight"), dict) else {}
            label = str(access.get("label") or "").strip().upper()
            route = access.get("openAccessRoute")
            if label != "OPEN" and not route:
                continue
            urls = instance.get("urls") if isinstance(instance.get("urls"), list) else []
            hosted_by = instance.get("hostedBy") if isinstance(instance.get("hostedBy"), dict) else {}
            host_name = str(hosted_by.get("value") or "").strip() or "OpenAIRE Graph v2"
            htype = _host_type(host_name, record_sources)
            version = _version_for_instance(str(instance.get("type") or ""), htype)
            license_value = _license_short(instance.get("license"))
            published_date = str(instance.get("publicationDate") or "").strip()[:10] or None
            instance_type = str(instance.get("type") or "unknown")
            for raw_url in urls:
                url = clean_http_url(raw_url)
                if not url or url in seen:
                    continue
                host = (urlsplit(url).hostname or "").lower()
                if host in {"doi.org", "dx.doi.org", "www.doi.org"}:
                    continue
                seen.add(url)
                direct = _looks_like_direct_pdf(url)
                basis = (
                    f"OpenAIRE Graph v2 DOI 精确匹配；instance type={instance_type}，"
                    f"accessRight={label or 'OPEN'}，hostedBy={host_name}"
                )
                location = RawLocation(
                    provider=self.name,
                    provider_label=self.provider_label,
                    host_name=host_name,
                    host_type=htype,
                    version=version,
                    license=license_value,
                    pdf_url=url if direct else None,
                    landing_page_url=None if direct else url,
                    source_url=url,
                    is_best=False,
                    published_date=published_date,
                    is_open_access=True,
                    version_evidence=basis,
                    repository_name=host_name,
                    institution_name=host_name if htype == "repository" else None,
                    match_basis="openaire_graph_doi_exact",
                    identity_status="source_match",
                )
                if direct:
                    direct_locations.append(location)
                else:
                    landing_locations.append(location)
                if len(direct_locations) + len(landing_locations) >= self.limit + 2:
                    break
            if len(direct_locations) + len(landing_locations) >= self.limit + 2:
                break

        chosen = (direct_locations + landing_locations)[: self.limit]
        return chosen

    @staticmethod
    def _pick_exact_doi(results: list[dict[str, Any]], target_doi: str) -> dict[str, Any] | None:
        for record in results:
            pids = record.get("pids") if isinstance(record.get("pids"), list) else []
            for pid in pids:
                if isinstance(pid, dict) and str(pid.get("scheme") or "").lower() == "doi":
                    if normalize_doi(str(pid.get("value") or "")) == target_doi:
                        return record
            original_ids = record.get("originalIds") if isinstance(record.get("originalIds"), list) else []
            for original in original_ids:
                if normalize_doi(str(original or "")) == target_doi:
                    return record
        return None