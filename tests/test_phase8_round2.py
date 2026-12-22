from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest

from app.services.fulltext.aggregator import FullTextAggregator
from app.services.fulltext.base import RawLocation
from app.services.fulltext.matching import normalize_doi
from app.services.fulltext.osf_preprints_source import OsfPreprintsSource
from app.services.fulltext.openaire_graph_source import OpenAireGraphSource
from app.services.http_client import HttpClient
from app.services.labels import verification_status_from_check
from app.services.openalex import OpenAlexService
from app.services.pdf_identity import extract_pdf_first_pages, identify_pdf_identity
from app.services.pdf_service import PdfService
from app.services.search_service import SearchService
from tests.helpers import SAMPLE_DOI, SAMPLE_TITLE, make_settings

TARGET_DOI = SAMPLE_DOI
TARGET_TITLE = SAMPLE_TITLE


def make_pdf(lines: list[str], *, pages: int = 1) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(36, 36, 560, 806), "\n".join(lines), fontsize=9)
    for index in range(1, pages):
        extra = doc.new_page()
        extra.insert_text((50, 72), f"Page {index + 1} filler text for structure.", fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


def make_pdf_service(handler: Any, *, timeout: float = 1.5, cache: Any | None = None) -> tuple[PdfService, HttpClient]:
    http = HttpClient(timeout=timeout, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    service = PdfService(
        http,
        check_timeout=timeout,
        resolve_dns=False,
        check_cache_ttl_seconds=300,
        cache=cache,
    )
    return service, http


def test_pdf_identity_extracts_title_doi_authors_year_and_journal() -> None:
    data = make_pdf(
        [
            TARGET_TITLE,
            "Alice Zhang, Bob Li",
            "Journal of Information Sciences, 2021",
            f"DOI: {TARGET_DOI}",
            "Abstract",
            "We study webpage layout aesthetics.",
        ]
    )
    extraction = extract_pdf_first_pages(data)
    assert extraction.status == "ready" and extraction.text_available
    result = identify_pdf_identity(
        extraction=extraction,
        expected_doi=TARGET_DOI,
        expected_title=TARGET_TITLE,
        expected_authors=["Alice Zhang", "Bob Li"],
        expected_year=2021,
        expected_journal="Journal of Information Sciences",
    )
    assert result.status == "match"
    assert result.confidence in {"high", "medium"}
    assert result.extracted_doi == normalize_doi(TARGET_DOI)
    assert result.extracted_title == TARGET_TITLE
    assert "Alice Zhang" in result.extracted_authors
    assert result.extracted_year == 2021
    assert result.extracted_journal == "Journal of Information Sciences"
    assert any("DOI" in item for item in result.evidence)


def test_pdf_identity_title_author_match_without_target_doi() -> None:
    data = make_pdf(
        [
            TARGET_TITLE,
            "Alice Zhang, Bob Li",
            "2021",
            "Preprint manuscript",
        ]
    )
    extraction = extract_pdf_first_pages(data)
    result = identify_pdf_identity(
        extraction=extraction,
        expected_doi="10.9999/journal.version",
        expected_title=TARGET_TITLE,
        expected_authors=["Alice Zhang"],
        expected_year=2021,
    )
    assert result.status == "match"
    assert result.basis in {"pdf_text_title_exact+author", "pdf_text_title+year"}
    assert result.extracted_doi is None


def test_pdf_identity_marks_insufficient_evidence_unverified_not_verified() -> None:
    data = make_pdf(["An unrelated engineering report", "Prepared by John Doe", "2023", "No matching metadata here"])
    extraction = extract_pdf_first_pages(data)
    result = identify_pdf_identity(
        extraction=extraction,
        expected_doi=TARGET_DOI,
        expected_title=TARGET_TITLE,
        expected_authors=["Alice Zhang", "Bob Li"],
        expected_year=2021,
    )
    assert result.status == "unverified"
    assert result.confidence == "low"
    assert verification_status_from_check("unverified_pdf", verified=False, identity_status="unverified") == "unverified"


def test_pdf_identity_detects_conflicting_doi_as_mismatch() -> None:
    data = make_pdf(
        [
            "A completely different paper title about databases",
            "John Doe",
            "2020",
            "DOI: 10.9999/other-paper.123",
            "Abstract " + ("x " * 160),
        ]
    )
    extraction = extract_pdf_first_pages(data)
    result = identify_pdf_identity(
        extraction=extraction,
        expected_doi=TARGET_DOI,
        expected_title=TARGET_TITLE,
        expected_authors=["Alice Zhang"],
        expected_year=2021,
    )
    assert result.status == "mismatch"
    assert result.basis == "pdf_text_doi_conflict"


def test_pdf_identity_scanned_pdf_without_text_layer_is_unverified() -> None:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    extraction = extract_pdf_first_pages(data)
    assert extraction.status == "no_text_layer" and not extraction.text_available
    result = identify_pdf_identity(extraction=extraction, expected_doi=TARGET_DOI, expected_title=TARGET_TITLE)
    assert result.status == "unverified"
    assert result.text_extraction_status == "no_text_layer"


@pytest.mark.anyio
async def test_pdf_service_requires_identity_evidence_for_verified() -> None:
    weak_pdf = make_pdf(["Unrelated manuscript", "John Doe", "2022", "Nothing matching the target paper"])
    strong_pdf = make_pdf(
        [
            TARGET_TITLE,
            "Alice Zhang, Bob Li",
            "2021",
            f"DOI: {TARGET_DOI}",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = strong_pdf if "strong" in str(request.url) else weak_pdf
        return httpx.Response(200, headers={"content-type": "application/pdf", "content-length": str(len(body))}, content=body)

    service, http = make_pdf_service(handler)
    try:
        strong = await service.check_pdf(
            "https://example.org/strong.pdf",
            expected_doi=TARGET_DOI,
            expected_title=TARGET_TITLE,
            expected_authors=["Alice Zhang", "Bob Li"],
            expected_year=2021,
        )
        weak = await service.check_pdf(
            "https://example.org/weak.pdf",
            expected_doi=TARGET_DOI,
            expected_title=TARGET_TITLE,
            expected_authors=["Alice Zhang", "Bob Li"],
            expected_year=2021,
        )
    finally:
        await http.aclose()

    assert strong.status == "verified_pdf" and strong.verified is True
    assert strong.verification_status == "verified" and strong.identity_status == "match"
    assert strong.pdf_text_extracted is True and strong.extracted_doi == TARGET_DOI
    assert weak.status == "unverified_pdf" and weak.verified is False
    assert weak.is_pdf is True and weak.direct_access is False
    assert weak.verification_status == "unverified" and weak.identity_status == "unverified"
    assert "论文身份" in weak.message


@pytest.mark.anyio
async def test_pdf_service_cache_key_includes_author_year_and_upgrades_version() -> None:
    calls = {"count": 0}
    pdf = make_pdf([TARGET_TITLE, "Alice Zhang", "2021"])

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf)

    service, http = make_pdf_service(handler)
    try:
        key_a = PdfService._cache_key("https://example.org/a.pdf", TARGET_DOI, TARGET_TITLE, ["Alice Zhang"], 2021)
        key_b = PdfService._cache_key("https://example.org/a.pdf", TARGET_DOI, TARGET_TITLE, ["Bob Li"], 2021)
        key_c = PdfService._cache_key("https://example.org/a.pdf", TARGET_DOI, TARGET_TITLE, ["Alice Zhang"], 2020)
        assert key_a.startswith("pdf:check:v10:")
        assert len({key_a, key_b, key_c}) == 3
        first = await service.check_pdf(
            "https://example.org/a.pdf",
            expected_doi=TARGET_DOI,
            expected_title=TARGET_TITLE,
            expected_authors=["Alice Zhang"],
            expected_year=2021,
        )
        second = await service.check_pdf(
            "https://example.org/a.pdf",
            expected_doi=TARGET_DOI,
            expected_title=TARGET_TITLE,
            expected_authors=["Alice Zhang"],
            expected_year=2021,
        )
    finally:
        await http.aclose()
    assert first.verified is True and second.cached is True
    assert calls["count"] >= 2  # header range + bounded identity download, cached on second call


@pytest.mark.anyio
async def test_aggregator_does_not_count_identity_unverified_pdf_as_verified() -> None:
    weak_pdf = make_pdf(["Unrelated manuscript", "John Doe", "2022", "Nothing matching target"])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=weak_pdf)

    service, http = make_pdf_service(handler)
    try:
        class Source:
            name = "example"
            provider_label = "Example"

            async def collect(self, doi: str) -> list[RawLocation]:
                return [
                    RawLocation(
                        provider="example",
                        provider_label="Example",
                        host_name="Example Repository",
                        host_type="repository",
                        version="submittedVersion",
                        pdf_url="https://example.org/weak.pdf",
                    )
                ]

        aggregator = FullTextAggregator(service, max_candidates=4, sync_verify_limit=4)
        result = await aggregator.search(TARGET_DOI, [Source()], oa_status="green", title=TARGET_TITLE)
    finally:
        await http.aclose()

    assert result.verified_count == 0
    assert result.candidates[0].check_status == "unverified_pdf"
    assert result.candidates[0].is_verified_pdf is False
    assert result.candidates[0].is_downloadable is False
    assert result.candidates[0].verification_status == "unverified"
    assert SearchService._classify_result_state(0, result.candidates, result.source_statuses) == "pdf_unverified"


@pytest.mark.anyio
async def test_osf_preprints_source_parses_official_api_and_rejects_mismatch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.url.path == "/v2/preprints/":
            title_q = request.url.params.get("filter[title]", "")
            if "Meaningful Peer" in title_q:
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "gu4pv_v1",
                                "attributes": {
                                    "title": "Meaningful Peer Social Interactions and Momentary Well-Being in Context",
                                    "date_published": "2023-02-03T08:03:21.179972",
                                },
                                "links": {
                                    "html": "https://osf.io/preprints/psyarxiv/gu4pv_v1/",
                                    "preprint_doi": "https://doi.org/10.31234/osf.io/gu4pv",
                                },
                                "relationships": {
                                    "provider": {"data": {"id": "psyarxiv"}},
                                    "primary_file": {"data": {"id": "file123"}},
                                    "license": {"data": {"id": "lic1"}},
                                },
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"data": []})
        if request.url.path == "/v2/files/file123/":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {"name": "manuscript.pdf"},
                        "links": {"download": "https://osf.io/download/zjupa/"},
                    }
                },
            )
        if request.url.path == "/v2/licenses/lic1/":
            return httpx.Response(200, json={"data": {"attributes": {"name": "CC-By Attribution 4.0 International"}}})
        return httpx.Response(404)

    http = HttpClient(timeout=2.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    try:
        source = OsfPreprintsSource(
            http,
            title="Meaningful Peer Social Interactions and Momentary Well-Being in Context",
            authors=["Mahnaz Roshanaei"],
            year=2024,
        )
        locations = await source.collect("10.1177/19485506241248271")
        mismatch = await OsfPreprintsSource(
            http,
            title="A completely different paper title",
            year=2024,
        ).collect("10.1177/19485506241248271")
    finally:
        await http.aclose()

    assert len(locations) == 1
    loc = locations[0]
    assert loc.provider == "osf_preprints" and loc.host_name == "PsyArXiv (OSF Preprints)"
    assert loc.version == "submittedVersion" and loc.license == "CC-By Attribution 4.0 International"
    assert loc.pdf_url == "https://osf.io/download/zjupa/"
    assert loc.landing_page_url == "https://osf.io/preprints/psyarxiv/gu4pv_v1/"
    assert loc.match_basis == "osf_title_match"
    assert mismatch == []


@pytest.mark.anyio
async def test_openaire_graph_source_extracts_only_open_instances_for_exact_doi() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.openaire.eu":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "pids": [{"scheme": "doi", "value": TARGET_DOI}],
                            "sources": ["Information Sciences"],
                            "instances": [
                                {
                                    "type": "Article",
                                    "accessRight": {"label": "CLOSED", "openAccessRoute": None},
                                    "urls": ["https://publisher.example.org/closed.pdf"],
                                    "hostedBy": {"value": "Elsevier"},
                                    "license": "https://www.elsevier.com/tdm/userlicense/1.0/",
                                },
                                {
                                    "type": "Article",
                                    "accessRight": {"label": "OPEN", "openAccessRoute": "green"},
                                    "urls": ["https://hal.science/hal-123456/document"],
                                    "hostedBy": {"value": "HAL AMU"},
                                    "publicationDate": "2021-01-01",
                                    "license": "https://creativecommons.org/licenses/by/4.0/",
                                },
                                {
                                    "type": "Preprint",
                                    "accessRight": {"label": "OPEN", "openAccessRoute": "green"},
                                    "urls": ["https://ora.ox.ac.uk/objects/uuid:abc"],
                                    "hostedBy": {"value": "Oxford University Research Archive"},
                                    "publicationDate": "2020-01-01",
                                },
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    http = HttpClient(timeout=2.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    try:
        locations = await OpenAireGraphSource(http).collect(TARGET_DOI.upper())
        non_exact = await OpenAireGraphSource(http).collect("10.9999/not-this-paper")
    finally:
        await http.aclose()

    assert len(locations) == 2
    assert all(loc.provider == "openaire_graph" for loc in locations)
    assert all(loc.license != "https://www.elsevier.com/tdm/userlicense/1.0/" for loc in locations)
    assert locations[0].pdf_url == "https://hal.science/hal-123456/document"
    assert locations[0].host_type == "repository" and locations[0].version == "acceptedVersion"
    assert locations[0].license == "cc-by"
    assert locations[1].pdf_url is None and locations[1].landing_page_url == "https://ora.ox.ac.uk/objects/uuid:abc"
    assert non_exact == []


@pytest.mark.anyio
async def test_openalex_uses_auth_header_cache_and_classifies_budget_429() -> None:
    state = {"requests": 0, "auth": None}

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"] += 1
        state["auth"] = request.headers.get("authorization")
        assert "api_key" not in str(request.url)
        return httpx.Response(200, json={"id": "W1", "display_name": "Cached work", "publication_year": 2021})

    http = HttpClient(timeout=2.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    fake_cache = _FakeJsonCache()
    try:
        service = OpenAlexService(http, mailto="researcher@example.org", api_key="secret-key", cache=fake_cache)
        first = await service.fetch_work(TARGET_DOI)
        second = await service.fetch_work(TARGET_DOI)
        assert first and second and first["id"] == "W1"
        assert state["auth"] == "Bearer secret-key"
        assert state["requests"] == 1
        assert any("openalex:work:" in key for key in fake_cache.data)
    finally:
        await http.aclose()

    budget = httpx.Response(
        429,
        json={"error": {"message": "Insufficient budget for this request", "type": "insufficient_budget"}},
    )
    http2 = HttpClient(timeout=2.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(lambda request: budget))
    try:
        service2 = OpenAlexService(http2, mailto="researcher@example.org", api_key="secret-key")
        with pytest.raises(Exception) as exc_info:
            await service2.fetch_work(TARGET_DOI)
        assert "预算耗尽" in str(exc_info.value)
        assert getattr(exc_info.value, "error_category", None) == "budget"
    finally:
        await http2.aclose()


class _FakeJsonCache:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def get_json(self, key: str) -> Any:
        return self.data.get(key)

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> None:
        self.data[key] = value