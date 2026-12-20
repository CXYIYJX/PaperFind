from __future__ import annotations

import httpx
import pytest

from app.services.fulltext.aggregator import FullTextAggregator
from app.services.fulltext.base import RawLocation
from app.services.fulltext.openalex_source import OpenAlexSource
from app.services.fulltext.unpaywall_source import UnpaywallSource
from app.services.http_client import HttpClient
from app.services.pdf_service import PdfService
from tests.helpers import (
    PDF_BYTES,
    SAMPLE_DOI,
    openalex_location,
    openalex_work,
    unpaywall_location,
    unpaywall_payload,
)

GOOD_A = "https://oa.example.org/a.pdf"
GOOD_B = "https://oa.example.org/b.pdf"
DEAD_C = "https://oa.example.org/dead.pdf"
LAND_1 = "https://landing.example.org/article-1"
LAND_2 = "https://landing.example.org/article-2"


def make_pdf_service(handler) -> tuple[PdfService, HttpClient]:
    http = HttpClient(
        timeout=1.0,
        max_retries=0,
        retry_backoff=0,
        transport=httpx.MockTransport(handler),
    )
    service = PdfService(http, check_timeout=1.0, resolve_dns=False)
    return service, http


def pdf_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url in {GOOD_A, GOOD_B, "https://oa.example.org/c.pdf"}:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
    if url == DEAD_C:
        return httpx.Response(404)
    raise AssertionError(f"unexpected URL {url}")


class FakeSource:
    def __init__(self, name: str, label: str, locations=None, error: Exception | None = None) -> None:
        self.name = name
        self.provider_label = label
        self.locations = locations or []
        self.error = error

    async def collect(self, doi: str) -> list[RawLocation]:
        if self.error:
            raise self.error
        return self.locations


@pytest.mark.anyio
async def test_openalex_and_unpaywall_sources_normalize_locations() -> None:
    best = openalex_location(
        pdf_url=GOOD_A,
        landing_page_url="https://doi.org/10.1371/journal.pone.0261234",
        version="publishedVersion",
        host_name="PLoS ONE",
        host_type="journal",
    )
    repository = openalex_location(
        pdf_url=None,
        landing_page_url="https://repository.example.org/handle/1",
        version="acceptedVersion",
        host_name="University Repository",
        host_type="repository",
    )
    closed = openalex_location(pdf_url=None, landing_page_url="https://closed.example.org/x", is_oa=False)
    work = openalex_work(locations=[best, repository, closed], best_oa_location=best, is_oa=True, oa_status="gold")

    openalex_locations = await OpenAlexSource(work).collect(SAMPLE_DOI)
    assert len(openalex_locations) == 3  # best appears in locations and as best_oa_location
    first = openalex_locations[0]
    assert first.provider == "openalex"
    assert first.host_name == "PLoS ONE"
    assert first.host_type == "publisher"
    assert first.version == "publishedVersion"
    assert first.pdf_url == GOOD_A
    assert first.is_best is True
    assert openalex_locations[1].host_type == "repository"
    assert openalex_locations[1].is_best is False

    unpaywall_data = unpaywall_payload(
        is_oa=True,
        oa_status="gold",
        journal="PLoS ONE",
        best_oa_location=unpaywall_location(
            url_for_pdf=GOOD_A,
            url_for_landing_page="https://doi.org/10.1371/journal.pone.0261234",
            host_type="publisher",
            version="publishedVersion",
        ),
        locations=[
            unpaywall_location(
                url_for_pdf=GOOD_A,
                url_for_landing_page="https://doi.org/10.1371/journal.pone.0261234",
                host_type="publisher",
                version="publishedVersion",
                is_best=True,
            ),
            unpaywall_location(
                url_for_pdf=None,
                url_for_landing_page="https://repo.example.org/item/1",
                host_type="repository",
                version="acceptedVersion",
                is_best=False,
            ),
        ],
    )
    unpaywall_locations = await UnpaywallSource(unpaywall_data).collect(SAMPLE_DOI)
    assert len(unpaywall_locations) == 3
    assert {item.provider for item in unpaywall_locations} == {"unpaywall"}
    assert unpaywall_locations[0].host_type == "publisher"
    assert unpaywall_locations[0].host_name == "PLoS ONE"
    assert unpaywall_locations[0].is_best is True
    assert unpaywall_locations[2].host_type == "repository"
    assert unpaywall_locations[2].host_name is None
    assert unpaywall_locations[2].version == "acceptedVersion"


@pytest.mark.anyio
async def test_aggregator_deduplicates_verifies_and_ranks() -> None:
    pdf_service, http = make_pdf_service(pdf_handler)
    try:
        aggregator = FullTextAggregator(pdf_service)
        openalex = FakeSource(
            "openalex",
            "OpenAlex",
            [
                RawLocation(
                    provider="openalex",
                    provider_label="OpenAlex",
                    host_name="PLoS ONE",
                    host_type="publisher",
                    version="publishedVersion",
                    license="https://creativecommons.org/licenses/by/4.0/",
                    pdf_url=GOOD_A,
                    landing_page_url="https://doi.org/10.1371/journal.pone.0261234",
                    is_best=True,
                ),
                RawLocation(
                    provider="openalex",
                    provider_label="OpenAlex",
                    host_name="Broken Repository",
                    host_type="repository",
                    version="submittedVersion",
                    pdf_url=DEAD_C,
                    landing_page_url="https://repo.example.org/dead",
                ),
            ],
        )
        unpaywall = FakeSource(
            "unpaywall",
            "Unpaywall",
            [
                RawLocation(
                    provider="unpaywall",
                    provider_label="Unpaywall",
                    host_name="PLoS ONE",
                    host_type="publisher",
                    version="publishedVersion",
                    pdf_url=GOOD_A,
                    landing_page_url="https://doi.org/10.1371/journal.pone.0261234",
                    is_best=True,
                ),
                RawLocation(
                    provider="unpaywall",
                    provider_label="Unpaywall",
                    host_name=None,
                    host_type="repository",
                    version="acceptedVersion",
                    pdf_url=GOOD_B,
                    landing_page_url="https://repo.example.org/good",
                ),
            ],
        )
        result = await aggregator.search(SAMPLE_DOI, [openalex, unpaywall], oa_status="gold")
    finally:
        await http.aclose()

    assert result.candidate_count == 3  # unique locations after deduplication
    assert len(result.candidates) == 3  # duplicate GOOD_A merged
    assert result.verified_count == 2
    assert result.broken_links == 1
    assert sum(result.source_verified_hits.values()) == 2
    assert result.errors == []

    verified = [c for c in result.candidates if c.check_status == "verified_pdf"]
    assert len(verified) == 2
    assert all(c.direct_access for c in verified)
    assert verified[0].is_recommended is True
    assert verified[1].is_recommended is False
    assert verified[0].oa_status == "gold"
    assert verified[0].version_label == "出版社正式版"
    assert verified[0].check_message == "已通过 PDF 可靠性检查。"
    assert verified[0].last_checked_at.endswith("Z")

    failed = next(c for c in result.candidates if c.check_status == "unreachable")
    assert failed.direct_access is False
    assert "404" in failed.check_message
    assert failed.is_recommended is False


@pytest.mark.anyio
async def test_aggregator_resolves_landing_pages_and_retries_after_dead_direct_link() -> None:
    landing_one_html = b"""<html><head><meta name="citation_pdf_url" content="/files/good-a.pdf"></head></html>"""
    landing_two_html = b"""<html><body><a href="/download/paper-b">Download PDF</a></body></html>"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == LAND_1:
            return httpx.Response(200, headers={"content-type": "text/html"}, content=landing_one_html)
        if url == LAND_2:
            return httpx.Response(200, headers={"content-type": "text/html"}, content=landing_two_html)
        if url in {GOOD_A, GOOD_B, "https://landing.example.org/files/good-a.pdf", "https://landing.example.org/download/paper-b"}:
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        if url == DEAD_C:
            return httpx.Response(404)
        raise AssertionError(f"unexpected URL {url}")

    pdf_service, http = make_pdf_service(handler)
    try:
        aggregator = FullTextAggregator(pdf_service)
        source = FakeSource(
            "openalex",
            "OpenAlex",
            [
                RawLocation(
                    provider="openalex",
                    provider_label="OpenAlex",
                    host_name="Journal A",
                    host_type="publisher",
                    version="publishedVersion",
                    pdf_url=DEAD_C,
                    landing_page_url=LAND_1,
                    is_best=True,
                ),
                RawLocation(
                    provider="openalex",
                    provider_label="OpenAlex",
                    host_name="Repository B",
                    host_type="repository",
                    version="acceptedVersion",
                    pdf_url=None,
                    landing_page_url=LAND_2,
                ),
            ],
        )
        result = await aggregator.search(SAMPLE_DOI, [source], oa_status="green")
    finally:
        await http.aclose()

    assert result.verified_count == 2
    assert result.broken_links == 0
    verified = [c for c in result.candidates if c.check_status == "verified_pdf"]
    assert {c.pdf_url for c in verified} == {
        "https://landing.example.org/files/good-a.pdf",
        "https://landing.example.org/download/paper-b",
    }
    assert any("重新定位" in c.check_message for c in verified)
    assert any("来源页面定位" in c.check_message for c in verified)


@pytest.mark.anyio
async def test_aggregator_handles_landing_page_only_and_source_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html><body>No PDF here</body></html>")

    pdf_service, http = make_pdf_service(handler)
    try:
        aggregator = FullTextAggregator(pdf_service)
        failing = FakeSource("unpaywall", "Unpaywall", error=RuntimeError("boom"))
        landing_only = FakeSource(
            "openalex",
            "OpenAlex",
            [
                RawLocation(
                    provider="openalex",
                    provider_label="OpenAlex",
                    host_name="Repository",
                    host_type="repository",
                    version="acceptedVersion",
                    landing_page_url="https://landing.example.org/only-page",
                )
            ],
        )
        result = await aggregator.search(SAMPLE_DOI, [failing, landing_only], oa_status="green")
    finally:
        await http.aclose()

    assert result.verified_count == 0
    assert result.broken_links == 0
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.check_status == "landing_page_only"
    assert candidate.direct_access is False
    assert candidate.landing_page_url == "https://landing.example.org/only-page"
    assert len(result.errors) == 1
    assert "Unpaywall" in result.errors[0]


@pytest.mark.anyio
async def test_aggregator_without_locations_returns_empty_result() -> None:
    pdf_service, http = make_pdf_service(pdf_handler)
    try:
        result = await FullTextAggregator(pdf_service).search(SAMPLE_DOI, [], oa_status="closed")
    finally:
        await http.aclose()

    assert result.candidates == []
    assert result.verified_count == 0
    assert result.broken_links == 0
    assert result.errors == []