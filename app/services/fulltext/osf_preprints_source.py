from __future__ import annotations

from typing import Any

from app.errors import UpstreamError
from app.services.fulltext.base import RawLocation
from app.services.fulltext.matching import normalize_doi, title_similarity
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

API_BASE = "https://api.osf.io/v2"
_PROVIDER_NAMES = {
    "psyarxiv": "PsyArXiv",
    "socarxiv": "SocArXiv",
    "edarxiv": "EdArXiv",
    "medarxiv": "MedArXiv",
    "engrxiv": "EngrXiv",
    "lawarxiv": "LawArXiv",
    "sportrxiv": "SportRxiv",
    "arabixiv": "Arabixiv",
    "frenxiv": "Frenxiv",
    "biohackrxiv": "BioHackrXiv",
}


class OsfPreprintsSource:
    """OSF Preprints official public API source.

    OSF hosts PsyArXiv, SocArXiv, EdArXiv and other community preprint servers.
    The public API supports ``filter[title]`` for preprint discovery and exposes the
    primary file download link, which is then verified against the target paper by
    ``PdfService`` using actual PDF text (never by filename alone).
    """

    name = "osf_preprints"
    provider_label = "OSF Preprints"
    configured = True

    def __init__(
        self,
        http: HttpClient,
        *,
        title: str | None = None,
        authors: list[str] | None = None,
        year: int | None = None,
        limit: int = 2,
    ) -> None:
        self.http = http
        self.title = (title or "").strip()
        self.authors = [str(a).strip() for a in (authors or []) if str(a or "").strip()]
        self.year = int(year) if isinstance(year, int) or (isinstance(year, str) and year.isdigit()) else None
        self.limit = max(1, min(5, int(limit)))
        self._license_cache: dict[str, str | None] = {}

    async def _get_json(self, url: str, *, params: dict[str, Any] | None = None, timeout: float = 8.0) -> dict[str, Any] | None:
        response = await self.http.get(
            url,
            params=params,
            headers={"Accept": "application/json"},
            retries=0,
            timeout=timeout,
        )
        if response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            raise UpstreamError("OSF Preprints API 拒绝访问。", service="osf_preprints")
        if response.status_code == 429:
            raise UpstreamError("OSF Preprints API 请求频率受限（HTTP 429）。", service="osf_preprints")
        if response.status_code != 200:
            raise UpstreamError(
                f"OSF Preprints API 返回异常状态（HTTP {response.status_code}）。",
                service="osf_preprints",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("OSF Preprints API 返回了无法解析的数据。", service="osf_preprints") from exc
        return payload if isinstance(payload, dict) else None

    async def _license_name(self, license_id: str | None) -> str | None:
        if not license_id:
            return None
        if license_id in self._license_cache:
            return self._license_cache[license_id]
        name: str | None = None
        try:
            payload = await self._get_json(f"{API_BASE}/licenses/{license_id}/", timeout=5.0)
            data = payload.get("data") if isinstance(payload, dict) else None
            attrs = data.get("attributes") if isinstance(data, dict) else None
            if isinstance(attrs, dict):
                text = attrs.get("name") or attrs.get("text")
                if isinstance(text, str) and text.strip():
                    name = text.strip()[:120]
        except Exception:
            name = None
        self._license_cache[license_id] = name
        return name

    async def _file_download(self, file_id: str | None) -> tuple[str | None, str | None]:
        if not file_id:
            return None, None
        try:
            payload = await self._get_json(f"{API_BASE}/files/{file_id}/", timeout=6.0)
        except Exception:
            return None, None
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return None, None
        attrs = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
        links = data.get("links") if isinstance(data.get("links"), dict) else {}
        name = str(attrs.get("name") or "").strip() or None
        download = clean_http_url(links.get("download"))
        return download, name

    @staticmethod
    def _preprint_id_from_doi(doi: str) -> str | None:
        lowered = (doi or "").lower()
        marker = "/osf.io/"
        if marker not in lowered:
            return None
        suffix = lowered.split(marker, 1)[1].strip("/")
        suffix = suffix.split("/", 1)[0].split("?", 1)[0].strip()
        return suffix if suffix and all(ch.isalnum() or ch in "-_" for ch in suffix) else None

    async def collect(self, doi: str) -> list[RawLocation]:
        target_doi = normalize_doi(doi)
        items: list[dict[str, Any]] = []
        match_mode = "title"
        osf_id = self._preprint_id_from_doi(target_doi or "")
        if osf_id:
            payload = await self._get_json(f"{API_BASE}/preprints/{osf_id}/")
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, dict):
                items.append(data)
                match_mode = "doi"
        elif self.title:
            payload = await self._get_json(
                f"{API_BASE}/preprints/",
                params={"filter[title]": self.title[:180], "page[size]": "5"},
            )
            raw_items = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(raw_items, list):
                items.extend(item for item in raw_items if isinstance(item, dict))
        else:
            return []

        locations: list[RawLocation] = []
        seen_urls: set[str] = set()
        for item in items:
            attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
            links = item.get("links") if isinstance(item.get("links"), dict) else {}
            relationships = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}
            candidate_title = str(attrs.get("title") or "").strip()
            candidate_doi = normalize_doi(links.get("preprint_doi"))
            sim = title_similarity(self.title, candidate_title) if self.title else 1.0
            if match_mode != "doi":
                if not candidate_title or sim < 0.88:
                    continue
                published_raw = str(attrs.get("date_published") or "").strip()
                candidate_year = int(published_raw[:4]) if published_raw[:4].isdigit() else None
                if self.year and candidate_year and abs(self.year - candidate_year) > 5:
                    continue
            else:
                if target_doi and candidate_doi and candidate_doi != target_doi:
                    continue
            provider_rel = relationships.get("provider") if isinstance(relationships.get("provider"), dict) else {}
            provider_data = provider_rel.get("data") if isinstance(provider_rel.get("data"), dict) else {}
            provider_id = str(provider_data.get("id") or "").strip().lower()
            provider_name = _PROVIDER_NAMES.get(provider_id) or (provider_id.capitalize() if provider_id else "OSF Preprints")
            host_name = f"{provider_name} (OSF Preprints)"
            primary_rel = relationships.get("primary_file") if isinstance(relationships.get("primary_file"), dict) else {}
            primary_data = primary_rel.get("data") if isinstance(primary_rel.get("data"), dict) else {}
            file_id = str(primary_data.get("id") or "").strip() or None
            download_url, file_name = await self._file_download(file_id)
            if not download_url:
                continue
            if file_name and not file_name.lower().endswith(".pdf"):
                continue
            if download_url in seen_urls:
                continue
            seen_urls.add(download_url)
            license_rel = relationships.get("license") if isinstance(relationships.get("license"), dict) else {}
            license_data = license_rel.get("data") if isinstance(license_rel.get("data"), dict) else {}
            license_name = await self._license_name(str(license_data.get("id") or "").strip() or None)
            landing = clean_http_url(links.get("html")) or clean_http_url(links.get("iri")) or clean_http_url(links.get("self"))
            published_raw = str(attrs.get("date_published") or "").strip()
            published_date = published_raw[:10] if len(published_raw) >= 10 else None
            basis = "osf_doi_exact" if (target_doi and candidate_doi and target_doi == candidate_doi) else "osf_title_match"
            evidence = (
                f"OSF Preprints 官方 API 记录 {item.get('id') or ''}；"
                f"标题相似度 {sim:.2f}；"
                + (f"预印本 DOI {candidate_doi}" if candidate_doi else "官方记录未返回预印本 DOI")
            )
            locations.append(
                RawLocation(
                    provider=self.name,
                    provider_label=self.provider_label,
                    host_name=host_name,
                    host_type="repository",
                    version="submittedVersion",
                    license=license_name,
                    pdf_url=download_url,
                    landing_page_url=landing,
                    source_url=landing or download_url,
                    is_best=False,
                    published_date=published_date,
                    is_cached=False,
                    is_open_access=True,
                    version_evidence=evidence,
                    repository_name=host_name,
                    institution_name="Center for Open Science (OSF)",
                    match_basis=basis,
                    identity_status="source_match",
                )
            )
            if len(locations) >= self.limit:
                break
        return locations