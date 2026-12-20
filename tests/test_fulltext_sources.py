from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest

from app.services.access_assistant import ABLESCI_HOME, build_access_options
from app.services.fulltext.aggregator import FullTextAggregator
from app.services.fulltext.arxiv_source import ArxivSource
from app.services.fulltext.biorxiv_source import BiorxivSource
from app.services.fulltext.core_source import CoreSource
from app.services.fulltext.doaj_source import DoajSource
from app.services.fulltext.europepmc_source import EuropePmcSource
from app.services.fulltext.openalex_content_source import OpenAlexContentSource
from app.services.fulltext.pmc_source import PmcSource
from app.services.http_client import HttpClient
from app.services.pdf_service import PdfService
from tests.helpers import OA_DOI, PDF_BYTES, SAMPLE_DOI, SAMPLE_TITLE, json_response, make_test_client


def make_http(handler: Callable[[httpx.Request], httpx.Response]) -> HttpClient:
    return HttpClient(
        timeout=1.0,
        max_retries=0,
        retry_backoff=0,
        transport=httpx.MockTransport(handler),
    )


def openalex_content_work() -> dict[str, Any]:
    return {
        "id": "https://openalex.org/W4224992201",
        "doi": f"https://doi.org/{OA_DOI}",
        "publication_date": "2022-04-13",
        "has_content": {"pdf": True, "grobid_xml": True},
        "content_urls": {
            "pdf": "https://content.openalex.org/works/W4224992201.pdf",
            "grobid_xml": "https://content.openalex.org/works/W4224992201.grobid-xml",
        },
        "best_oa_location": {
            "landing_page_url": f"https://doi.org/{OA_DOI}",
            "version": "publishedVersion",
            "license": "cc-by",
        },
    }


def test_openalex_content_source_requires_enable_flag() -> None:
    work = openalex_content_work()
    disabled = OpenAlexContentSource(work, enabled=False)
    assert disabled.configured is False
    assert "OPENALEX_API_KEY" in disabled.skip_message

    enabled = OpenAlexContentSource(work, enabled=True)
    assert enabled.configured is True
    import asyncio

    locations = asyncio.run(enabled.collect(OA_DOI))
    assert len(locations) == 1
    item = locations[0]
    assert item.provider == "openalex_content"
    assert item.provider_label == "OpenAlex 全文存档"
    assert item.pdf_url == "https://content.openalex.org/works/W4224992201.pdf"
    assert item.version == "publishedVersion"
    assert item.license == "cc-by"
    assert item.published_date == "2022-04-13"
    assert item.is_cached is True
    assert item.has_tei is True


@pytest.mark.anyio
async def test_europe_pmc_source_filters_to_oa_pdf() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.ebi.ac.uk"
        return json_response(
            {
                "resultList": {
                    "result": [
                        {
                            "doi": OA_DOI,
                            "pmid": "35472205",
                            "pmcid": "PMC9041854",
                            "isOpenAccess": "Y",
                            "license": "cc by",
                            "hasPDF": "Y",
                            "firstPublicationDate": "2022-04-13",
                            "fullTextUrlList": {
                                "fullTextUrl": [
                                    {
                                        "availabilityCode": "OA",
                                        "documentStyle": "pdf",
                                        "site": "Europe_PMC",
                                        "url": "https://europepmc.org/articles/PMC9041854?pdf=render",
                                    },
                                    {
                                        "availabilityCode": "S",
                                        "documentStyle": "doi",
                                        "site": "DOI",
                                        "url": f"https://doi.org/{OA_DOI}",
                                    },
                                ]
                            },
                        }
                    ]
                }
            }
        )

    http = make_http(handler)
    try:
        locations = await EuropePmcSource(http).collect(OA_DOI)
    finally:
        await http.aclose()
    assert len(locations) == 1
    item = locations[0]
    assert item.provider == "europepmc"
    assert item.pdf_url == "https://europepmc.org/articles/PMC9041854?pdf=render"
    assert item.landing_page_url == "https://europepmc.org/articles/PMC9041854"
    assert item.license == "cc by"
    assert item.version == "publishedVersion"
    assert item.published_date == "2022-04-13"


@pytest.mark.anyio
async def test_pmc_source_returns_public_landing_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "pmc.ncbi.nlm.nih.gov"
        return json_response(
            {
                "records": [
                    {
                        "doi": OA_DOI,
                        "pmcid": "PMC9041854",
                        "pmid": 35472205,
                    }
                ]
            }
        )

    http = make_http(handler)
    try:
        locations = await PmcSource(http, email="researcher@example.org").collect(OA_DOI)
    finally:
        await http.aclose()
    assert len(locations) == 1
    assert locations[0].landing_page_url == "https://pmc.ncbi.nlm.nih.gov/articles/PMC9041854/"
    assert locations[0].provider == "pmc"


@pytest.mark.anyio
async def test_doaj_source_returns_source_link_not_fake_pdf() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "doaj.org"
        return json_response(
            {
                "total": 1,
                "results": [
                    {
                        "bibjson": {
                            "title": "Sample OA article",
                            "year": "2022",
                            "identifier": [{"id": OA_DOI, "type": "doi"}],
                            "journal": {"title": "PLoS ONE"},
                            "link": [{"type": "fulltext", "url": f"https://doi.org/{OA_DOI}"}],
                        }
                    }
                ],
            }
        )

    http = make_http(handler)
    try:
        locations = await DoajSource(http).collect(OA_DOI)
    finally:
        await http.aclose()
    assert len(locations) == 1
    item = locations[0]
    assert item.provider == "doaj"
    assert item.pdf_url is None
    assert item.landing_page_url == f"https://doi.org/{OA_DOI}"
    assert item.host_name == "PLoS ONE"
    assert item.published_date == "2022"


@pytest.mark.anyio
async def test_core_source_skips_without_key_and_parses_with_key() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        assert request.url.host == "api.core.ac.uk"
        assert request.headers.get("authorization") == "Bearer test-core-key"
        return json_response(
            {
                "results": [
                    {
                        "doi": OA_DOI,
                        "title": "Sample OA article",
                        "yearPublished": 2022,
                        "downloadUrl": "https://core.ac.uk/download/pdf/123.pdf",
                        "sourceFulltextUrls": ["https://repository.example.org/handle/1"],
                        "license": "cc-by",
                        "source": "Repository",
                    }
                ]
            }
        )

    http = make_http(handler)
    try:
        no_key = CoreSource(http, api_key=None)
        assert no_key.configured is False
        assert await no_key.collect(OA_DOI) == []
        assert called is False

        with_key = CoreSource(http, api_key="test-core-key")
        locations = await with_key.collect(OA_DOI)
    finally:
        await http.aclose()
    assert called is True
    assert len(locations) >= 1
    pdfs = [item for item in locations if item.pdf_url]
    assert pdfs and pdfs[0].pdf_url == "https://core.ac.uk/download/pdf/123.pdf"
    assert pdfs[0].license == "cc-by"
    assert pdfs[0].published_date == "2022"


@pytest.mark.anyio
async def test_arxiv_source_matches_title_and_returns_preprint() -> None:
    atom = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/1234.5678v1</id>
    <title>{SAMPLE_TITLE}</title>
    <published>2021-01-02T00:00:00Z</published>
    <link rel="alternate" href="http://arxiv.org/abs/1234.5678v1"/>
    <link title="pdf" href="http://arxiv.org/pdf/1234.5678v1"/>
    <arxiv:doi>{SAMPLE_DOI}</arxiv:doi>
  </entry>
</feed>"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "export.arxiv.org"
        return httpx.Response(200, content=atom.encode("utf-8"), headers={"content-type": "application/atom+xml"})

    http = make_http(handler)
    try:
        locations = await ArxivSource(http, title=SAMPLE_TITLE).collect(SAMPLE_DOI)
    finally:
        await http.aclose()
    assert len(locations) == 1
    item = locations[0]
    assert item.provider == "arxiv"
    assert item.version == "submittedVersion"
    assert item.pdf_url == "http://arxiv.org/pdf/1234.5678v1"
    assert item.landing_page_url == "http://arxiv.org/abs/1234.5678v1"
    assert item.published_date == "2021-01-02"


@pytest.mark.anyio
async def test_biorxiv_source_parses_preprint_details() -> None:
    preprint_doi = "10.1101/2020.05.21.108308"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.biorxiv.org"
        return json_response(
            {
                "messages": [{"status": "ok"}],
                "collection": [
                    {
                        "doi": preprint_doi,
                        "title": "Sample bioRxiv preprint",
                        "version": "2",
                        "date": "2020-05-21",
                        "license": "CC-BY-ND 4.0",
                        "published": "10.1016/j.jaci.2020.10.040",
                    }
                ],
            }
        )

    http = make_http(handler)
    try:
        locations = await BiorxivSource(http).collect(preprint_doi)
        other = await BiorxivSource(http).collect(OA_DOI)
    finally:
        await http.aclose()
    assert other == []
    assert len(locations) == 1
    item = locations[0]
    assert item.provider == "biorxiv"
    assert item.version == "submittedVersion"
    assert item.pdf_url == f"https://www.biorxiv.org/content/{preprint_doi}v2.full.pdf"
    assert item.license == "CC-BY-ND 4.0"
    assert item.published_date == "2020-05-21"


@pytest.mark.anyio
async def test_pdf_service_adds_openalex_key_server_side_only() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.host == "content.openalex.org":
            assert request.url.params.get("api_key") == "secret-openalex-key"
            return httpx.Response(
                302,
                headers={"location": "https://r2.example.org/signed/file.pdf?sig=abc"},
            )
        if request.url.host == "r2.example.org":
            assert "api_key" not in str(request.url)
            return httpx.Response(206, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        raise AssertionError(f"unexpected url {request.url}")

    http = make_http(handler)
    try:
        service = PdfService(
            http,
            check_timeout=1.0,
            resolve_dns=False,
            openalex_api_key="secret-openalex-key",
            check_cache_ttl_seconds=0,
        )
        result = await service.check_pdf("https://content.openalex.org/works/W4224992201.pdf")
    finally:
        await http.aclose()
    assert result.verified is True
    assert result.final_url == "https://r2.example.org/signed/file.pdf?sig=abc"
    assert len(seen_urls) == 2
    assert "api_key" in seen_urls[0]
    assert "api_key" not in seen_urls[1]


def test_access_assistant_builds_copy_ready_request() -> None:
    options = build_access_options(
        doi=SAMPLE_DOI,
        title=SAMPLE_TITLE,
        authors=["Hongyan Wan", "Wanting Ji"],
        journal="Information Sciences",
        year=2021,
        publisher_url=f"https://doi.org/{SAMPLE_DOI}",
    )
    assert options.entry_url == ABLESCI_HOME
    assert "科研通" in options.provider
    for expected in [SAMPLE_TITLE, "Hongyan Wan", "Information Sciences", "2021", SAMPLE_DOI, f"https://doi.org/{SAMPLE_DOI}"]:
        assert expected in options.help_text
    assert len(options.fields) == 6


def test_search_response_exposes_source_status_and_access_options(tmp_path) -> None:
    from tests.helpers import crossref_payload, openalex_work, unpaywall_payload

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.crossref.org":
            return json_response(crossref_payload())
        if host == "api.openalex.org":
            return json_response(openalex_work(is_oa=False, oa_status="closed", locations=[]))
        if host == "api.unpaywall.org":
            return json_response(unpaywall_payload(is_oa=False, oa_status="closed", locations=[]))
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert response.status_code == 200
        payload = response.json()
    assert payload["version_groups"] == []
    assert payload["access_options"]["entry_url"] == ABLESCI_HOME
    assert SAMPLE_DOI in payload["access_options"]["help_text"]
    statuses = {item["provider"]: item for item in payload["source_statuses"]}
    assert "openalex_content" in statuses
    assert statuses["openalex_content"]["status"] == "skipped"
    assert "core" in statuses and statuses["core"]["status"] == "skipped"
    assert "europepmc" in statuses and statuses["europepmc"]["status"] == "empty"

def test_cjk_title_tokenization_uses_bigrams() -> None:
    from app.services.multi_search import tokenize

    tokens = tokenize("基于深度学习的图像识别研究")
    assert "深度" in tokens
    assert "学习" in tokens
    assert "图像" in tokens
    assert len(tokens) >= 6
    # Latin tokenization stays word-based.
    assert tokenize("Deep Learning") == ["deep", "learning"]


@pytest.mark.anyio
async def test_landing_page_ignores_cross_host_pdf_anchors() -> None:
    page = b"""<html><head><meta name="citation_pdf_url" content="/article.pdf"></head>
    <body><a href="/article.pdf">PDF</a>
    <a href="https://unrelated.example.net/cited-paper.pdf">Cited PDF</a></body></html>"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=page)

    http = make_http(handler)
    try:
        service = PdfService(http, check_timeout=1.0, resolve_dns=False, check_cache_ttl_seconds=0)
        candidates = await service.resolve_pdf_candidates("https://repository.example.org/article")
    finally:
        await http.aclose()
    assert "https://repository.example.org/article.pdf" in candidates
    assert all("unrelated.example.net" not in item for item in candidates)
