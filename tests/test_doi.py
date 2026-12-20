from __future__ import annotations

import pytest

from app.errors import InvalidDOIError, PDFTokenError
from app.security import PdfTokenSigner
from app.services.doi import doi_url, normalize_doi
from app.services.rate_limit import SlidingWindowRateLimiter


@pytest.mark.parametrize(
    "raw",
    [
        "10.1016/j.ins.2021.06.071",
        "  10.1016/j.ins.2021.06.071  ",
        "doi:10.1016/j.ins.2021.06.071",
        "DOI: 10.1016/j.ins.2021.06.071",
        "https://doi.org/10.1016/j.ins.2021.06.071",
        "http://dx.doi.org/10.1016/j.ins.2021.06.071",
        "<https://doi.org/10.1016/j.ins.2021.06.071>",
        "10.1016/j.ins.2021.06.071.",
    ],
)
def test_normalize_doi_accepts_common_forms(raw: str) -> None:
    assert normalize_doi(raw) == "10.1016/j.ins.2021.06.071"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not-a-doi",
        "10.1234",
        "11.1016/j.ins.2021.06.071",
        "10.1016/j.ins.2021.06.071 extra",
        "https://example.com/10.1016/j.ins.2021.06.071",
    ],
)
def test_normalize_doi_rejects_invalid_input(raw: str) -> None:
    with pytest.raises(InvalidDOIError):
        normalize_doi(raw)


def test_doi_url() -> None:
    assert doi_url("10.1016/j.ins.2021.06.071") == "https://doi.org/10.1016/j.ins.2021.06.071"


def test_pdf_token_roundtrip_and_expiry() -> None:
    signer = PdfTokenSigner("secret-key", ttl_seconds=600)
    url = "https://example.org/paper.pdf?download=1"
    token = signer.sign(url, now=1000)
    assert signer.verify(token, now=1100) == url
    assert "." in token

    with pytest.raises(PDFTokenError):
        signer.verify(token, now=1601)

    with pytest.raises(PDFTokenError):
        signer.verify(token[:-2] + "xx", now=1100)

    with pytest.raises(PDFTokenError):
        signer.verify("not-a-token", now=1100)


def test_pdf_token_rejects_non_http_url() -> None:
    signer = PdfTokenSigner("secret-key", ttl_seconds=600)
    token = signer.sign("javascript:alert(1)", now=1000)
    with pytest.raises(PDFTokenError):
        signer.verify(token, now=1001)


@pytest.mark.anyio
async def test_rate_limiter_blocks_and_recovers() -> None:
    limiter = SlidingWindowRateLimiter(limit=2, window_seconds=0.15)
    assert (await limiter.check("ip"))[0] is True
    assert (await limiter.check("ip"))[0] is True
    allowed, retry_after = await limiter.check("ip")
    assert allowed is False
    assert retry_after >= 1
    # Another key is independent.
    assert (await limiter.check("other"))[0] is True