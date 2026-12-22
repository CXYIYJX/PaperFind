from __future__ import annotations

import httpx
import pytest

from app.errors import PDFUnavailableError
from app.services.http_client import HttpClient
from app.services.pdf_service import PdfService
from tests.helpers import PDF_BYTES


def make_pdf_service(handler, *, resolve_dns: bool = False) -> tuple[PdfService, HttpClient]:
    transport = httpx.MockTransport(handler)
    http = HttpClient(timeout=1.0, max_retries=0, retry_backoff=0, transport=transport)
    service = PdfService(http, check_timeout=1.0, resolve_dns=resolve_dns)
    return service, http


@pytest.mark.anyio
async def test_check_pdf_follows_redirect_and_verifies_magic_bytes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://oa.example.org/start.pdf":
            return httpx.Response(302, headers={"location": "https://cdn.example.org/final.pdf"})
        if str(request.url) == "https://cdn.example.org/final.pdf":
            assert request.headers.get("range") == "bytes=0-2047"
            return httpx.Response(206, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        raise AssertionError(f"unexpected URL {request.url}")

    service, http = make_pdf_service(handler)
    try:
        result = await service.check_pdf("https://oa.example.org/start.pdf")
    finally:
        await http.aclose()

    assert result.verified is True
    assert result.status == "verified_pdf"
    assert result.direct_access is True
    assert result.final_url == "https://cdn.example.org/final.pdf"
    assert result.http_status == 206
    assert result.content_type == "application/pdf"


@pytest.mark.anyio
async def test_check_pdf_rejects_html_login_page() -> None:
    html = b"<!doctype html><html><body><h1>Sign in to access this article</h1></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html)

    service, http = make_pdf_service(handler)
    try:
        result = await service.check_pdf("https://publisher.example.org/article")
    finally:
        await http.aclose()

    assert result.verified is False
    assert result.status == "blocked"
    assert result.direct_access is False
    assert "登录" in result.message


@pytest.mark.anyio
async def test_check_pdf_rejects_html_and_fake_pdf() -> None:
    def html_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html><body>landing page</body></html>")

    service, http = make_pdf_service(html_handler)
    try:
        html_result = await service.check_pdf("https://example.org/landing")
    finally:
        await http.aclose()
    assert html_result.status == "not_pdf"
    assert html_result.verified is False

    def fake_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"this is not a pdf")

    service, http = make_pdf_service(fake_handler)
    try:
        fake_result = await service.check_pdf("https://example.org/fake.pdf")
    finally:
        await http.aclose()
    assert fake_result.status == "not_pdf"
    assert fake_result.verified is False
    assert "%PDF-" in fake_result.message


@pytest.mark.anyio
async def test_check_pdf_status_errors_and_timeout() -> None:
    for status, expected in ((404, "unreachable"), (410, "unreachable"), (403, "blocked"), (429, "blocked"), (500, "unreachable")):
        service, http = make_pdf_service(lambda request, status=status: httpx.Response(status))
        try:
            result = await service.check_pdf("https://example.org/paper.pdf")
        finally:
            await http.aclose()
        assert result.status == expected
        assert result.http_status == status

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    service, http = make_pdf_service(timeout_handler)
    try:
        result = await service.check_pdf("https://example.org/slow.pdf")
    finally:
        await http.aclose()
    assert result.status == "timeout"


@pytest.mark.anyio
async def test_check_pdf_detects_redirect_loop() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://example.org/loop.pdf"})

    service, http = make_pdf_service(handler)
    try:
        result = await service.check_pdf("https://example.org/loop.pdf")
    finally:
        await http.aclose()

    assert result.status == "unreachable"
    assert "循环" in result.message or "重定向" in result.message


@pytest.mark.anyio
async def test_check_pdf_handles_cookie_bootstrap_redirect_back_to_same_url() -> None:
    pdf_url = "https://www.example.org/articles/paper.pdf"
    authorize_url = "https://idp.example.org/authorize?client=paperfind"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == pdf_url:
            if "idp_session=abc" not in request.headers.get("cookie", ""):
                return httpx.Response(303, headers={"location": authorize_url})
            return httpx.Response(206, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        if url == authorize_url:
            return httpx.Response(
                302,
                headers={
                    "location": pdf_url,
                    "set-cookie": "idp_session=abc; Domain=.example.org; Path=/; HttpOnly",
                },
            )
        raise AssertionError(f"unexpected URL {url}")

    service, http = make_pdf_service(handler)
    try:
        result = await service.check_pdf(pdf_url)
    finally:
        await http.aclose()

    assert result.verified is True
    assert result.final_url == pdf_url
    assert result.status == "verified_pdf"


@pytest.mark.anyio
async def test_check_pdf_blocks_local_and_private_addresses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network must not be reached for blocked addresses")

    service, http = make_pdf_service(handler)
    try:
        local = await service.check_pdf("http://127.0.0.1/secret.pdf")
        localhost = await service.check_pdf("http://localhost/secret.pdf")
        metadata = await service.check_pdf("http://169.254.169.254/latest/meta-data")
    finally:
        await http.aclose()

    assert local.status == "blocked"
    assert localhost.status == "blocked"
    assert metadata.status == "blocked"


@pytest.mark.anyio
async def test_resolve_pdf_candidates_from_landing_page() -> None:
    html = """
    <!doctype html>
    <html>
      <head>
        <meta name="citation_pdf_url" content="/pdfs/article.pdf">
        <link rel="alternate" type="application/pdf" href="https://cdn.example.org/alt.pdf">
      </head>
      <body>
        <a href="/download/file?id=1">Download PDF</a>
        <a href="/about">About this journal</a>
      </body>
    </html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("range") == "bytes=0-524287"
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html.encode("utf-8"))

    service, http = make_pdf_service(handler)
    try:
        candidates = await service.resolve_pdf_candidates("https://landing.example.org/article")
    finally:
        await http.aclose()

    assert candidates[0] == "https://landing.example.org/pdfs/article.pdf"
    assert "https://cdn.example.org/alt.pdf" in candidates
    assert "https://landing.example.org/download/file?id=1" in candidates
    assert all("about" not in item for item in candidates)
    assert len(candidates) <= 4


@pytest.mark.anyio
async def test_resolve_pdf_candidates_when_landing_url_is_already_pdf() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

    service, http = make_pdf_service(handler)
    try:
        candidates = await service.resolve_pdf_candidates("https://repository.example.org/bitstream/paper.pdf")
    finally:
        await http.aclose()

    assert candidates == ["https://repository.example.org/bitstream/paper.pdf"]


@pytest.mark.anyio
async def test_stream_verified_and_reject_changed_non_pdf() -> None:
    def valid_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

    service, http = make_pdf_service(valid_handler)
    try:
        async with service.stream_verified("https://example.org/paper.pdf") as response:
            body = b"".join([chunk async for chunk in response.aiter_bytes()])
        assert body == PDF_BYTES
    finally:
        await http.aclose()

    def invalid_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>login</html>")

    service, http = make_pdf_service(invalid_handler)
    try:
        with pytest.raises(PDFUnavailableError):
            async with service.stream_verified("https://example.org/not-pdf"):
                pass
    finally:
        await http.aclose()