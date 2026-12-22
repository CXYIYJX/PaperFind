from __future__ import annotations

import json

import httpx
import pytest

from app.services.fulltext.openaire_graph_source import OpenAireGraphSource
from app.services.fulltext.semantic_scholar_source import SemanticScholarSource
from app.services.pdf_identity import PdfTextExtraction, identify_pdf_identity
from app.services.pdf_service import PdfService, _normalize_pdf_payload
from app.services.urls import looks_like_direct_pdf_url
from tests.helpers import PDF_BYTES, SAMPLE_DOI, SAMPLE_TITLE


@pytest.mark.parametrize(
    "url",
    [
        "https://hal.science/hal-05004168v1/document",
        "https://inria.hal.science/hal-01229656/document",
        "https://journals.vgtu.lt/index.php/JCEM/article/download/16013/10928",
        "https://www.repository.cam.ac.uk/bitstreams/41300b02/download",
        "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/sec.559",
        "https://pubs.rsc.org/en/content/articlepdf/2017/sc/c7sc03542j",
        "https://docs.lib.purdue.edu/cgi/viewcontent.cgi?article=1235&context=jpeer",
        "https://www.jstage.jst.go.jp/article/transinf/E99.D/8/E99.D_2015EDP7493/_pdf",
        "https://journals.vgtu.lt/index.php/JCEM/article/download/16013/10928?foo=1",
    ],
)
def test_looks_like_direct_pdf_url_recognizes_repository_and_publisher_pdf(url: str) -> None:
    assert looks_like_direct_pdf_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://doi.org/10.1000/example",
        "https://example.org/articles/12345",
        "https://example.org/landing.html",
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC1234567/",
    ],
)
def test_looks_like_direct_pdf_url_does_not_treat_landing_pages_as_pdf(url: str) -> None:
    assert looks_like_direct_pdf_url(url) is False


def test_normalize_pdf_payload_strips_mime_multipart_wrapper_only() -> None:
    wrapped = (
        b"--boundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"x.pdf\"\r\n"
        b"Content-Type: application/pdf\r\n\r\n" + PDF_BYTES + b"\r\n--boundary--\r\n"
    )
    normalized = _normalize_pdf_payload(wrapped)
    assert normalized.startswith(b"%PDF-")
    assert normalized.startswith(PDF_BYTES[:200])
    html_with_pdf_word = b"<!doctype html><html><body>%PDF- not a real file</body></html>"
    assert _normalize_pdf_payload(html_with_pdf_word) == html_with_pdf_word


@pytest.mark.anyio
async def test_pdf_check_accepts_repository_multipart_pdf_with_identity_evidence() -> None:
    wrapped = (
        b"--055nJpSCn6UZfl\r\nContent-Disposition: form-data; name=\"file\"; filename=\"x.pdf\"\r\n"
        b"Content-Type: application/pdf\r\n\r\n" + PDF_BYTES + b"\r\n--055nJpSCn6UZfl--\r\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("range"):
            return httpx.Response(
                206,
                headers={
                    "content-type": "application/pdf",
                    "content-range": f"bytes 0-2047/{len(wrapped)}",
                },
                content=wrapped[:2048],
            )
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=wrapped)

    transport = httpx.MockTransport(handler)
    from app.services.http_client import HttpClient

    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=transport)
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    try:
        result = await pdf.check_pdf(
            "https://repository.example.org/bitstreams/2ce/download",
            expected_doi=SAMPLE_DOI,
            expected_title=SAMPLE_TITLE,
            expected_authors=["Alice Zhang"],
            expected_year=2021,
            source_metadata_match=True,
        )
    finally:
        await http.aclose()
    assert result.verified is True
    assert result.identity_status == "match"
    assert result.doi_match is True
    assert result.source_metadata_match is True
    assert result.verification_evidence


def test_identity_result_exposes_explicit_evidence_fields() -> None:
    extraction = PdfTextExtraction(
        status="ready",
        text_pages=[f"{SAMPLE_TITLE}\nAlice Zhang\n2021\nDOI: {SAMPLE_DOI}"],
        page_count=1,
    )
    result = identify_pdf_identity(
        extraction=extraction,
        expected_doi=SAMPLE_DOI,
        expected_title=SAMPLE_TITLE,
        expected_authors=["Alice Zhang"],
        expected_year=2021,
        source_metadata_match=True,
    )
    assert result.status == "match"
    assert result.doi_match is True
    assert result.title_match is True
    assert result.author_match is True
    assert result.year_match is True
    assert result.source_metadata_match is True
    assert result.confidence in {"high", "medium"}
    assert result.verification_evidence


class _FakeHttp:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    async def get(self, *args, **kwargs) -> httpx.Response:
        return httpx.Response(
            200,
            content=json.dumps(self.payload).encode("utf-8"),
            headers={"content-type": "application/json"},
        )


@pytest.mark.anyio
async def test_openaire_graph_picks_direct_hal_pdf_beyond_old_two_candidate_limit() -> None:
    payload = {
        "results": [
            {
                "pids": [{"scheme": "doi", "value": "10.1000/graph.direct"}],
                "instances": [
                    {
                        "type": "Article",
                        "accessRight": {"label": "OPEN"},
                        "hostedBy": {"value": "Repository Landing A"},
                        "urls": ["https://repo-a.example.org/handle/123"],
                    },
                    {
                        "type": "Article",
                        "accessRight": {"label": "OPEN"},
                        "hostedBy": {"value": "Repository Landing B"},
                        "urls": ["https://repo-b.example.org/handle/456"],
                    },
                    {
                        "type": "Article",
                        "accessRight": {"label": "OPEN"},
                        "hostedBy": {"value": "HAL"},
                        "urls": ["https://hal.science/hal-05004168v1/document"],
                    },
                ],
            }
        ]
    }
    source = OpenAireGraphSource(_FakeHttp(payload))
    locations = await source.collect("10.1000/graph.direct")
    direct = [item for item in locations if item.pdf_url]
    assert direct and direct[0].pdf_url == "https://hal.science/hal-05004168v1/document"
    assert direct[0].landing_page_url is None


@pytest.mark.anyio
async def test_semantic_scholar_external_arxiv_id_adds_arxiv_pdf_candidate() -> None:
    SemanticScholarSource._cooldown_until = 0.0
    SemanticScholarSource._last_request_at = 0.0
    payload = {
        "title": "Example Paper",
        "year": 2024,
        "externalIds": {"DOI": "10.1000/s2.arxiv", "ArXiv": "1107.5638"},
        "isOpenAccess": True,
        "openAccessPdf": None,
        "paperId": "abc123",
    }
    source = SemanticScholarSource(_FakeHttp(payload))
    locations = await source.collect("10.1000/s2.arxiv")
    arxiv = [item for item in locations if item.pdf_url and "arxiv.org/pdf/1107.5638" in item.pdf_url]
    assert len(arxiv) == 1
    assert arxiv[0].match_basis == "semantic_scholar_external_arxiv"
    assert arxiv[0].host_type == "repository"


@pytest.mark.anyio
async def test_resolver_extracts_repository_bitstream_download_and_skips_internal_host() -> None:
    html = """
    <!doctype html><html><body>
      <a href="https://repo.example.org/bitstreams/41300b02/download">Download</a>
      <a href="https://dd-x-0-fe-01.fe.cpd.local:4000/bitstreams/abc/download">Internal</a>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html.encode())

    transport = httpx.MockTransport(handler)
    from app.services.http_client import HttpClient

    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=transport)
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    try:
        candidates = await pdf.resolve_pdf_candidates("https://repo.example.org/handle/1810/294816")
    finally:
        await http.aclose()
    assert "https://repo.example.org/bitstreams/41300b02/download" in candidates
    assert all(".local" not in item for item in candidates)


@pytest.mark.anyio
async def test_resolver_uses_elife_api_fallback_for_blocked_article_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "doi.org":
            return httpx.Response(302, headers={"location": "https://elifesciences.org/articles/33144"})
        if request.url.host == "elifesciences.org":
            return httpx.Response(406, headers={"content-type": "text/html"}, content="<html>not acceptable</html>")
        if request.url.host == "api.elifesciences.org":
            return httpx.Response(200, headers={"content-type": "application/json"}, content=b'{"id":"33144","version":1}')
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    from app.services.http_client import HttpClient

    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=transport)
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    try:
        candidates = await pdf.resolve_pdf_candidates("https://doi.org/10.7554/eLife.33144")
    finally:
        await http.aclose()
    assert candidates == ["https://cdn.elifesciences.org/articles/33144/elife-33144-v1.pdf"]


@pytest.mark.anyio
async def test_resolver_uses_elife_api_fallback_when_article_page_is_html_200() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "elifesciences.org":
            return httpx.Response(200, headers={"content-type": "text/html"}, content="<html>no pdf links</html>")
        if request.url.host == "api.elifesciences.org":
            return httpx.Response(200, headers={"content-type": "application/json"}, content=b'{"id":"33144","version":1}')
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    from app.services.http_client import HttpClient

    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=transport)
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    try:
        candidates = await pdf.resolve_pdf_candidates("https://elifesciences.org/articles/33144")
    finally:
        await http.aclose()
    assert candidates == ["https://cdn.elifesciences.org/articles/33144/elife-33144-v1.pdf"]