from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from tests.helpers import (
    OA_DOI,
    OA_LANDING_URL,
    OA_PDF_URL,
    OA_TITLE,
    PDF_BYTES,
    SAMPLE_DOI,
    crossref_payload,
    json_response,
    make_test_client,
    openalex_location,
    openalex_work,
    unpaywall_location,
    unpaywall_payload,
)
from tests.test_routes import build_handler, open_access_openalex_work, open_access_unpaywall_payload


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("simulated source timeout", request=request)


def test_upstream_timeout_is_504_not_doi_not_found(tmp_path: Path) -> None:
    handler = build_handler(
        crossref=_timeout,
        openalex=_timeout,
        unpaywall=_timeout,
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
    assert response.status_code == 504
    payload = response.json()
    assert payload["error"]["code"] == "upstream_timeout"
    assert payload["error"]["code"] != "doi_not_found"


@pytest.mark.parametrize("status_code", [429, 500])
def test_upstream_429_and_500_are_502_not_doi_not_found(tmp_path: Path, status_code: int) -> None:
    upstream = httpx.Response(status_code, text=f"simulated {status_code}")
    handler = build_handler(crossref=upstream, openalex=upstream, unpaywall=upstream)
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
    assert response.status_code == 502
    payload = response.json()
    assert payload["error"]["code"] == "upstream_unavailable"
    assert payload["error"]["code"] != "doi_not_found"
    assert "暂时不可用" in payload["error"]["message"]


def test_one_source_429_does_not_break_search_when_others_succeed(tmp_path: Path) -> None:
    handler = build_handler(
        crossref=httpx.Response(429, text="rate limited"),
        openalex=json_response(openalex_work(is_oa=False, oa_status="closed", locations=[])),
        unpaywall=json_response(unpaywall_payload(is_oa=False, oa_status="closed", locations=[])),
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
    assert response.status_code == 200
    payload = response.json()
    assert payload["metadata"]["title"]
    assert payload["metadata"]["metadata_sources"]
    assert any("Crossref" in warning for warning in payload["warnings"])
    assert payload["result_state"] in {"no_free_fulltext", "landing_only"}


def test_pdf_redirected_to_login_page_is_not_marked_free_pdf(tmp_path: Path) -> None:
    def pdf_route(request: httpx.Request) -> httpx.Response:
        if str(request.url) == OA_PDF_URL:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body>Please sign in to access this article</body></html>",
            )
        return httpx.Response(404)

    best = openalex_location(
        pdf_url=OA_PDF_URL,
        landing_page_url=OA_LANDING_URL,
        version="publishedVersion",
        license="https://creativecommons.org/licenses/by/4.0/",
        host_name="PLoS ONE",
        host_type="journal",
    )
    unpaywall_loc = unpaywall_location(
        url_for_pdf=OA_PDF_URL,
        url_for_landing_page=OA_LANDING_URL,
        host_type="publisher",
        version="publishedVersion",
        license="cc-by",
        is_best=True,
    )
    handler = build_handler(
        crossref=json_response(crossref_payload(doi=OA_DOI, title=OA_TITLE, journal="PLOS ONE", year=2022)),
        openalex=json_response(
            openalex_work(
                doi=OA_DOI,
                title=OA_TITLE,
                is_oa=True,
                oa_status="gold",
                oa_url=OA_PDF_URL,
                locations=[best],
                best_oa_location=best,
                journal="PLOS ONE",
                year=2022,
            )
        ),
        unpaywall=json_response(
            unpaywall_payload(
                doi=OA_DOI,
                title=OA_TITLE,
                is_oa=True,
                oa_status="gold",
                locations=[unpaywall_loc],
                best_oa_location=unpaywall_loc,
                journal="PLOS ONE",
                year=2022,
            )
        ),
        pdf=pdf_route,
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": OA_DOI})
    assert response.status_code == 200
    payload = response.json()
    assert payload["verified_pdf_count"] == 0
    assert payload["result_state"] != "free_pdf"
    for candidate in payload["pdf_sources"]:
        assert candidate["check_status"] != "verified_pdf"
        assert candidate["direct_access"] is False
        assert candidate["preview_path"] is None
        assert candidate["download_path"] is None


def test_duplicate_pdf_sources_are_deduplicated(tmp_path: Path) -> None:
    def pdf_route(request: httpx.Request) -> httpx.Response:
        if str(request.url) == OA_PDF_URL:
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        return httpx.Response(404)

    best = openalex_location(
        pdf_url=OA_PDF_URL,
        landing_page_url=OA_LANDING_URL,
        version="publishedVersion",
        license="https://creativecommons.org/licenses/by/4.0/",
        host_name="PLoS ONE",
        host_type="journal",
    )
    unpaywall_loc = unpaywall_location(
        url_for_pdf=OA_PDF_URL,
        url_for_landing_page=OA_LANDING_URL,
        host_type="publisher",
        version="publishedVersion",
        license="cc-by",
        is_best=True,
    )
    handler = build_handler(
        crossref=json_response(crossref_payload(doi=OA_DOI, title=OA_TITLE, journal="PLOS ONE", year=2022)),
        openalex=json_response(
            openalex_work(
                doi=OA_DOI,
                title=OA_TITLE,
                is_oa=True,
                oa_status="gold",
                oa_url=OA_PDF_URL,
                locations=[best],
                best_oa_location=best,
                journal="PLOS ONE",
                year=2022,
            )
        ),
        unpaywall=json_response(
            unpaywall_payload(
                doi=OA_DOI,
                title=OA_TITLE,
                is_oa=True,
                oa_status="gold",
                locations=[unpaywall_loc],
                best_oa_location=unpaywall_loc,
                journal="PLOS ONE",
                year=2022,
            )
        ),
        pdf=pdf_route,
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        payload = client.get("/api/search", params={"doi": OA_DOI}).json()
    assert payload["verified_pdf_count"] == 1
    verified_urls = [item["pdf_url"] for item in payload["pdf_sources"] if item["check_status"] == "verified_pdf"]
    assert verified_urls == [OA_PDF_URL]
    assert len([item for item in payload["pdf_sources"] if item["pdf_url"] == OA_PDF_URL]) == 1