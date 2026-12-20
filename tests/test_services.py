from __future__ import annotations

import httpx
import pytest

from app.errors import UpstreamError, UpstreamTimeoutError
from app.services.crossref import CrossrefService
from app.services.http_client import HttpClient
from app.services.openalex import OpenAlexService
from app.services.unpaywall import UnpaywallService
from tests.helpers import (
    OA_DOI,
    OA_PDF_URL,
    PDF_BYTES,
    SAMPLE_DOI,
    crossref_payload,
    json_response,
    openalex_location,
    openalex_work,
    unpaywall_payload,
)


def make_http(handler, *, max_retries: int = 0) -> HttpClient:
    transport = httpx.MockTransport(handler)
    return HttpClient(
        timeout=1.0,
        max_retries=max_retries,
        retry_backoff=0,
        transport=transport,
    )


@pytest.mark.anyio
async def test_crossref_fetch_parses_metadata() -> None:
    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["mailto"] = request.url.params.get("mailto")
        return json_response(
            crossref_payload(
                abstract="<jats:p>Hello <jats:italic>world</jats:italic> &amp; friends.</jats:p>",
            )
        )

    http = make_http(handler)
    try:
        service = CrossrefService(http, mailto="researcher@example.org")
        record = await service.fetch(SAMPLE_DOI)
    finally:
        await http.aclose()

    assert record is not None
    assert record.source == "Crossref"
    assert record.title == "A novel webpage layout aesthetic evaluation model for quantifying webpage layout design"
    assert [author.name for author in record.authors] == ["Hongyan Wan", "Wanting Ji", "Guoqing Wu"]
    assert record.authors[0].affiliation == "Lanzhou University"
    assert record.journal == "Information Sciences"
    assert record.year == 2021
    assert record.volume == "581"
    assert record.issue == "12"
    assert record.pages == "123-145"
    assert record.publisher == "Elsevier BV"
    assert record.abstract == "Hello world & friends."
    assert record.landing_page_url == f"https://doi.org/{SAMPLE_DOI}"
    assert captured["mailto"] == "researcher@example.org"


@pytest.mark.anyio
async def test_crossref_handles_404_and_server_error() -> None:
    http = make_http(lambda request: httpx.Response(404))
    try:
        assert await CrossrefService(http).fetch(SAMPLE_DOI) is None
    finally:
        await http.aclose()

    http = make_http(lambda request: httpx.Response(503, text="unavailable"))
    try:
        with pytest.raises(UpstreamError) as exc_info:
            await CrossrefService(http).fetch(SAMPLE_DOI)
        assert "503" in exc_info.value.message
    finally:
        await http.aclose()


@pytest.mark.anyio
async def test_openalex_fetch_and_parse() -> None:
    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["mailto"] = request.url.params.get("mailto")
        return json_response(
            openalex_work(
                abstract_text="Attention is all you need for layout evaluation",
                is_oa=True,
                oa_status="gold",
                oa_url=OA_PDF_URL,
            )
        )

    http = make_http(handler)
    try:
        service = OpenAlexService(http, mailto="researcher@example.org")
        work = await service.fetch_work(SAMPLE_DOI)
        assert work is not None
        record = service.parse_metadata(SAMPLE_DOI, work)
    finally:
        await http.aclose()

    assert captured["mailto"] == "researcher@example.org"
    assert SAMPLE_DOI in (captured["path"] or "")
    assert record.source == "OpenAlex"
    assert record.title.startswith("A novel webpage layout")
    assert [author.name for author in record.authors] == ["Hongyan Wan", "Wanting Ji"]
    assert record.authors[0].affiliation == "Lanzhou University"
    assert record.journal == "Information Sciences"
    assert record.publisher == "Elsevier BV"
    assert record.year == 2021
    assert record.volume == "581"
    assert record.issue == "12"
    assert record.pages == "123-145"
    assert record.abstract == "Attention is all you need for layout evaluation"
    assert record.is_oa is True
    assert record.oa_status == "gold"
    assert record.oa_url == OA_PDF_URL


@pytest.mark.anyio
async def test_openalex_404_and_invalid_payload() -> None:
    http = make_http(lambda request: httpx.Response(404))
    try:
        assert await OpenAlexService(http).fetch_work(SAMPLE_DOI) is None
    finally:
        await http.aclose()

    http = make_http(lambda request: httpx.Response(200, text="not json"))
    try:
        with pytest.raises(UpstreamError):
            await OpenAlexService(http).fetch_work(SAMPLE_DOI)
    finally:
        await http.aclose()


@pytest.mark.anyio
async def test_unpaywall_requires_email_and_handles_errors() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        assert request.url.params.get("email") == "researcher@example.org"
        return json_response(
            unpaywall_payload(
                doi=OA_DOI,
                is_oa=True,
                oa_status="gold",
                locations=[
                    {
                        "url": OA_PDF_URL,
                        "url_for_pdf": OA_PDF_URL,
                        "url_for_landing_page": "https://doi.org/10.1371/journal.pone.0261234",
                        "host_type": "publisher",
                        "version": "publishedVersion",
                        "license": "cc-by",
                        "is_best": True,
                    }
                ],
            )
        )

    http = make_http(handler)
    try:
        assert await UnpaywallService(http, email=None).fetch(OA_DOI) is None
        assert called is False

        service = UnpaywallService(http, email="researcher@example.org")
        data = await service.fetch(OA_DOI)
        assert data is not None
        assert data["is_oa"] is True
        assert data["oa_locations"][0]["url_for_pdf"] == OA_PDF_URL
        assert called is True
    finally:
        await http.aclose()

    http = make_http(lambda request: httpx.Response(404))
    try:
        assert await UnpaywallService(http, email="researcher@example.org").fetch(SAMPLE_DOI) is None
    finally:
        await http.aclose()

    http = make_http(lambda request: httpx.Response(422, json={"error": True, "message": "invalid email"}))
    try:
        with pytest.raises(UpstreamError) as exc_info:
            await UnpaywallService(http, email="bad@example.org").fetch(SAMPLE_DOI)
        assert "UNPAYWALL_EMAIL" in exc_info.value.message
    finally:
        await http.aclose()


@pytest.mark.anyio
async def test_http_client_retries_retryable_status() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text="busy")
        return json_response({"ok": True})

    http = make_http(handler, max_retries=1)
    try:
        response = await http.get("https://api.example.org/test")
    finally:
        await http.aclose()
    assert response.status_code == 200
    assert calls == 2


@pytest.mark.anyio
async def test_http_client_timeout_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    http = make_http(handler, max_retries=0)
    try:
        with pytest.raises(UpstreamTimeoutError):
            await http.get("https://api.example.org/slow")
    finally:
        await http.aclose()