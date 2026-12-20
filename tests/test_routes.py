from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import httpx
import pytest

from tests.helpers import (
    OA_DOI,
    OA_LANDING_URL,
    OA_PDF_URL,
    OA_TITLE,
    PDF_BYTES,
    SAMPLE_DOI,
    SAMPLE_TITLE,
    crossref_payload,
    json_response,
    make_test_client,
    openalex_location,
    openalex_work,
    unpaywall_location,
    unpaywall_payload,
)

RouteValue = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response] | None


def _resolve(route: RouteValue, request: httpx.Request) -> httpx.Response:
    if route is None:
        return httpx.Response(404)
    if isinstance(route, Exception):
        raise route
    if callable(route):
        return route(request)
    return route


def build_handler(
    *,
    crossref: RouteValue = None,
    openalex: RouteValue = None,
    unpaywall: RouteValue = None,
    pdf: RouteValue = None,
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.crossref.org":
            return _resolve(crossref, request)
        if host == "api.openalex.org":
            return _resolve(openalex, request)
        if host == "api.unpaywall.org":
            return _resolve(unpaywall, request)
        if pdf is not None:
            return _resolve(pdf, request)
        return httpx.Response(404)

    return handler


def open_access_openalex_work() -> dict[str, Any]:
    best = openalex_location(
        pdf_url=OA_PDF_URL,
        landing_page_url=OA_LANDING_URL,
        version="publishedVersion",
        license="https://creativecommons.org/licenses/by/4.0/",
        host_name="PLoS ONE",
        host_type="journal",
    )
    repository = openalex_location(
        pdf_url="https://broken.example.org/missing.pdf",
        landing_page_url="https://repo.example.org/item/1",
        version="acceptedVersion",
        license=None,
        host_name="Institutional Repository",
        host_type="repository",
    )
    return openalex_work(
        doi=OA_DOI,
        title=OA_TITLE,
        is_oa=True,
        oa_status="gold",
        oa_url=OA_PDF_URL,
        locations=[best, repository],
        best_oa_location=best,
        journal="PLOS ONE",
        year=2022,
    )


def open_access_unpaywall_payload() -> dict[str, Any]:
    location = unpaywall_location(
        url_for_pdf=OA_PDF_URL,
        url_for_landing_page=OA_LANDING_URL,
        host_type="publisher",
        version="publishedVersion",
        license="cc-by",
        is_best=True,
    )
    return unpaywall_payload(
        doi=OA_DOI,
        title=OA_TITLE,
        is_oa=True,
        oa_status="gold",
        locations=[location],
        best_oa_location=location,
        journal="PLOS ONE",
        year=2022,
    )


def test_home_health_static_and_security_headers(tmp_path: Path) -> None:
    client, _app = make_test_client(tmp_path, build_handler())
    with client:
        response = client.get("/")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        html = response.text
        assert "PaperFind" in html
        assert "免费文献检索平台" in html
        assert 'id="doi-form"' in html
        assert SAMPLE_DOI in html
        assert "/static/css/style.css" in html
        assert "/static/js/main.js" in html
        assert "frame-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "SAMEORIGIN"

        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "service": "paperfind", "version": "1.0.0"}

        assert client.get("/static/css/style.css").status_code == 200
        assert client.get("/static/js/main.js").status_code == 200
        assert client.get("/static/favicon.svg").status_code == 200

        missing_api = client.get("/api/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.json()["error"]["code"] == "http_error"


def test_invalid_and_missing_doi(tmp_path: Path) -> None:
    client, _app = make_test_client(tmp_path, build_handler())
    with client:
        invalid = client.get("/api/search", params={"doi": "not-a-doi"})
        assert invalid.status_code == 400
        payload = invalid.json()
        assert payload["error"]["code"] == "invalid_doi"
        assert "DOI 格式不正确" in payload["error"]["message"]

        missing = client.get("/api/search")
        assert missing.status_code == 400
        assert missing.json()["error"]["code"] == "invalid_request"

        stats = client.get("/api/stats").json()
        assert stats["total_searches"] == 0


def test_unknown_doi_returns_404_and_is_counted(tmp_path: Path) -> None:
    client, _app = make_test_client(tmp_path, build_handler())
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert response.status_code == 404
        payload = response.json()
        assert payload["error"]["code"] == "doi_not_found"
        assert SAMPLE_DOI in payload["error"]["message"]

        stats = client.get("/api/stats").json()
        assert stats["total_searches"] == 1
        assert stats["metadata_found"] == 0
        assert stats["found_fulltext"] == 0
        assert stats["not_found_fulltext"] == 1
        assert stats["success_rate"] == 0.0


def test_sample_doi_returns_metadata_and_honest_no_fulltext_state(tmp_path: Path) -> None:
    handler = build_handler(
        crossref=json_response(crossref_payload()),
        openalex=json_response(openalex_work(is_oa=False, oa_status="closed", locations=[])),
        unpaywall=json_response(unpaywall_payload(is_oa=False, oa_status="closed", locations=[])),
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": f"https://doi.org/{SAMPLE_DOI}"})
        assert response.status_code == 200
        payload = response.json()

        assert payload["query_doi"] == SAMPLE_DOI
        metadata = payload["metadata"]
        assert metadata["title"] == SAMPLE_TITLE
        assert [author["name"] for author in metadata["authors"]] == [
            "Hongyan Wan",
            "Wanting Ji",
            "Guoqing Wu",
        ]
        assert metadata["journal"] == "Information Sciences"
        assert metadata["year"] == 2021
        assert metadata["volume"] == "581"
        assert metadata["issue"] == "12"
        assert metadata["pages"] == "123-145"
        assert metadata["publisher"] == "Elsevier BV"
        assert metadata["abstract"].startswith("This paper proposes")
        assert metadata["publisher_url"] == f"https://doi.org/{SAMPLE_DOI}"
        assert metadata["metadata_sources"] == ["Crossref", "OpenAlex", "Unpaywall"]

        assert payload["open_access"] == {
            "is_oa": False,
            "status": "closed",
            "status_label": "非开放获取",
            "source": "Unpaywall",
        }
        assert payload["pdf_sources"] == []
        assert payload["verified_pdf_count"] == 0
        assert payload["publisher_url"] == f"https://doi.org/{SAMPLE_DOI}"
        assert "暂未发现合法" in payload["fallback_message"]
        assert payload["warnings"] == []
        assert payload["scanned_at"].endswith("Z")

        stats = client.get("/api/stats").json()
        assert stats["total_searches"] == 1
        assert stats["metadata_found"] == 1
        assert stats["found_fulltext"] == 0
        assert stats["not_found_fulltext"] == 1
        assert stats["broken_links"] == 0


def test_open_access_doi_preview_download_and_stats(tmp_path: Path) -> None:
    def pdf_route(request: httpx.Request) -> httpx.Response:
        if str(request.url) == OA_PDF_URL:
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        return httpx.Response(404)

    handler = build_handler(
        crossref=json_response(crossref_payload(doi=OA_DOI, title=OA_TITLE, journal="PLOS ONE", year=2022)),
        openalex=json_response(open_access_openalex_work()),
        unpaywall=json_response(open_access_unpaywall_payload()),
        pdf=pdf_route,
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": OA_DOI})
        assert response.status_code == 200
        payload = response.json()

        assert payload["query_doi"] == OA_DOI
        assert payload["metadata"]["title"] == OA_TITLE
        assert payload["metadata"]["metadata_sources"] == ["Crossref", "OpenAlex", "Unpaywall"]
        assert payload["open_access"]["is_oa"] is True
        assert payload["open_access"]["status"] == "gold"
        assert payload["open_access"]["status_label"] == "金色开放获取"
        assert payload["open_access"]["source"] == "Unpaywall"
        assert payload["verified_pdf_count"] == 1
        assert payload["fallback_message"] is None
        assert payload["warnings"] == []

        sources = payload["pdf_sources"]
        assert len(sources) == 2
        recommended = sources[0]
        assert recommended["check_status"] == "verified_pdf"
        assert recommended["direct_access"] is True
        assert recommended["is_recommended"] is True
        assert recommended["provider"] in {"unpaywall", "openalex"}
        assert recommended["provider_label"] in {"Unpaywall", "OpenAlex"}
        assert recommended["host_name"] in {"PLoS ONE", "PLOS ONE"}
        assert recommended["host_type"] == "publisher"
        assert recommended["host_type_label"] == "出版社"
        assert recommended["version"] == "publishedVersion"
        assert recommended["version_label"] == "出版社正式版"
        assert recommended["oa_status"] == "gold"
        assert recommended["oa_status_label"] == "金色开放获取"
        assert recommended["pdf_url"] == OA_PDF_URL
        assert recommended["direct_access"] is True
        assert recommended["last_checked_at"].endswith("Z")
        assert recommended["preview_path"].startswith("/api/pdf/view?token=")
        assert recommended["download_path"].startswith("/api/pdf/download?token=")

        broken = sources[1]
        assert broken["check_status"] == "unreachable"
        assert broken["direct_access"] is False
        assert broken["is_recommended"] is False
        assert broken["preview_path"] is None
        assert broken["download_path"] is None
        assert "404" in broken["check_message"]

        preview = client.get(recommended["preview_path"])
        assert preview.status_code == 200
        assert preview.headers["content-type"].startswith("application/pdf")
        assert preview.headers["content-disposition"].startswith("inline")
        assert preview.headers["cache-control"] == "private, no-store, max-age=0"
        assert preview.headers["x-content-type-options"] == "nosniff"
        assert preview.content == PDF_BYTES

        download = client.get(f"{recommended['download_path']}&name={OA_DOI}")
        assert download.status_code == 200
        assert download.headers["content-disposition"].startswith("attachment")
        assert "paperfind-10.1371_journal.pone.0261234.pdf" in download.headers["content-disposition"]
        assert download.content == PDF_BYTES

        stats = client.get("/api/stats").json()
        assert stats["total_searches"] == 1
        assert stats["found_fulltext"] == 1
        assert stats["not_found_fulltext"] == 0
        assert stats["success_rate"] == 100.0
        assert stats["candidate_count"] == 2
        assert stats["verified_pdf_count"] == 1
        assert stats["broken_links"] == 1
        assert sum(stats["source_hits"].values()) == 1
        assert stats["source_labels"]


def test_non_pdf_oa_link_is_blocked_and_tokens_cannot_bypass_checks(tmp_path: Path) -> None:
    bad_url = "https://publisher.example.org/paper.pdf"
    bad_landing = "https://publisher.example.org/landing"
    bad_location = openalex_location(
        pdf_url=bad_url,
        landing_page_url=bad_landing,
        version="publishedVersion",
        host_name="Paywalled Publisher",
        host_type="journal",
    )
    work = openalex_work(
        is_oa=True,
        oa_status="gold",
        oa_url=bad_url,
        locations=[bad_location],
        best_oa_location=bad_location,
    )

    def pdf_route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=b"<html><body><h1>Sign in to access this article</h1></body></html>",
        )

    handler = build_handler(
        crossref=json_response(crossref_payload()),
        openalex=json_response(work),
        unpaywall=None,
        pdf=pdf_route,
    )
    client, app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert response.status_code == 200
        payload = response.json()

        assert payload["verified_pdf_count"] == 0
        assert len(payload["pdf_sources"]) == 1
        candidate = payload["pdf_sources"][0]
        assert candidate["check_status"] == "blocked"
        assert candidate["direct_access"] is False
        assert candidate["is_recommended"] is False
        assert candidate["preview_path"] is None
        assert candidate["download_path"] is None
        assert "登录" in candidate["check_message"]
        assert payload["fallback_message"].startswith("发现了开放获取记录")
        assert payload["publisher_url"] == f"https://doi.org/{SAMPLE_DOI}"

        stats = client.get("/api/stats").json()
        assert stats["found_fulltext"] == 0
        assert stats["broken_links"] == 1
        assert stats["not_found_fulltext"] == 1

        bad_token = client.get("/api/pdf/view", params={"token": "tampered.token"})
        assert bad_token.status_code == 400
        assert bad_token.json()["error"]["code"] == "invalid_pdf_token"

        html_error = client.get(
            "/api/pdf/view",
            params={"token": "tampered.token"},
            headers={"accept": "text/html"},
        )
        assert html_error.status_code == 400
        assert html_error.headers["content-type"].startswith("text/html")
        assert "这份 PDF 暂时无法直接打开" in html_error.text

        token = app.state.deps.signer.sign(bad_url)
        rejected = client.get("/api/pdf/view", params={"token": token}, headers={"accept": "application/json"})
        assert rejected.status_code == 502
        assert rejected.json()["error"]["code"] == "pdf_unavailable"
        assert "登录" in rejected.json()["error"]["message"]

        rejected_html = client.get("/api/pdf/view", params={"token": token}, headers={"accept": "text/html"})
        assert rejected_html.status_code == 502
        assert rejected_html.headers["content-type"].startswith("text/html")
        assert "这份 PDF 暂时无法直接打开" in rejected_html.text


def test_partial_upstream_failure_returns_metadata_with_warning(tmp_path: Path) -> None:
    handler = build_handler(
        crossref=httpx.Response(500, text="upstream error"),
        openalex=json_response(openalex_work(is_oa=False, oa_status="closed", locations=[])),
        unpaywall=None,
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert response.status_code == 200
        payload = response.json()
        assert payload["metadata"]["title"] == SAMPLE_TITLE
        assert payload["metadata"]["metadata_sources"] == ["OpenAlex"]
        assert payload["open_access"]["source"] == "OpenAlex"
        assert payload["open_access"]["is_oa"] is False
        assert any("Crossref 暂时不可用" in item for item in payload["warnings"])


def test_all_upstream_timeouts_return_504(tmp_path: Path) -> None:
    def timeout_route(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    handler = build_handler(
        crossref=timeout_route,
        openalex=timeout_route,
        unpaywall=timeout_route,
    )
    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert response.status_code == 504
        payload = response.json()
        assert payload["error"]["code"] == "upstream_timeout"
        assert "超时" in payload["error"]["message"]


def test_missing_unpaywall_email_degrades_to_openalex_with_warning(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.crossref.org":
            return json_response(crossref_payload(doi=OA_DOI, title=OA_TITLE, journal="PLOS ONE", year=2022))
        if host == "api.openalex.org":
            return json_response(open_access_openalex_work())
        if host == "api.unpaywall.org":
            raise AssertionError("Unpaywall must not be called without UNPAYWALL_EMAIL")
        if str(request.url) == OA_PDF_URL:
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        return httpx.Response(404)

    client, _app = make_test_client(
        tmp_path,
        handler,
        unpaywall_email=None,
        crossref_mailto=None,
        openalex_mailto=None,
    )
    with client:
        response = client.get("/api/search", params={"doi": OA_DOI})
        assert response.status_code == 200
        payload = response.json()
        assert payload["verified_pdf_count"] == 1
        assert payload["open_access"]["source"] == "OpenAlex"
        assert payload["metadata"]["metadata_sources"] == ["Crossref", "OpenAlex"]
        assert any("UNPAYWALL_EMAIL" in item for item in payload["warnings"])
        preview = client.get(payload["pdf_sources"][0]["preview_path"])
        assert preview.status_code == 200
        assert preview.content == PDF_BYTES

        stats = client.get("/api/stats").json()
        assert stats["source_hits"] == {"openalex": 1}


def test_rate_limit_returns_429_with_retry_after(tmp_path: Path) -> None:
    client, _app = make_test_client(tmp_path, build_handler(), rate_limit_per_minute=1)
    with client:
        first = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert first.status_code == 404

        second = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert second.status_code == 429
        assert "retry-after" in second.headers
        payload = second.json()
        assert payload["error"]["code"] == "rate_limited"
        assert "频繁" in payload["error"]["message"]