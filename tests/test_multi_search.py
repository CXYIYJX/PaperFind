from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

import httpx

from app.schemas import Author
from app.services.multi_search import merge_records, normalize_text, split_keywords
from app.services.records import MetadataRecord
from tests.helpers import (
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

PMID = "17520017"
PMID_DOI = "10.1371/journal.pone.0000458"
SECOND_DOI = "10.9999/multi.second"
SECOND_TITLE = "A second paper about webpage layout evaluation"


def _crossref_items(items: list[dict[str, Any]]) -> httpx.Response:
    return json_response(
        {
            "status": "ok",
            "message-type": "work-list",
            "message": {"total-results": len(items), "items": items},
        }
    )


def _crossref_message(doi: str, title: str, authors: list[dict[str, Any]], journal: str = "Information Sciences", year: int = 2021) -> dict[str, Any]:
    return crossref_payload(
        doi=doi,
        title=title,
        authors=authors,
        journal=journal,
        year=year,
    )["message"]


def _openalex_search(results: list[dict[str, Any]]) -> httpx.Response:
    return json_response({"meta": {"count": len(results)}, "results": results})


def _pubmed_search(ids: list[str]) -> httpx.Response:
    return json_response({"esearchresult": {"count": str(len(ids)), "idlist": ids}})


def _pubmed_summary() -> httpx.Response:
    return json_response(
        {
            "result": {
                "uids": [PMID],
                PMID: {
                    "uid": PMID,
                    "title": "Impact of HIV on cell survival and antiviral activity of plasmacytoid dendritic cells.",
                    "pubdate": "2007 Jul",
                    "source": "PLoS One",
                    "fulljournalname": "PLoS ONE",
                    "authors": [{"name": "Meyers JH"}, {"name": "Justement JS"}],
                    "articleids": [
                        {"idtype": "pubmed", "value": PMID},
                        {"idtype": "doi", "value": PMID_DOI},
                    ],
                },
            }
        }
    )


def test_text_normalization_and_keyword_split() -> None:
    assert normalize_text("  WEBPAGE-Layout: Aesthetic Evaluation! ") == "webpage layout aesthetic evaluation"
    assert split_keywords("webpage, layout；evaluation  model") == ["webpage", "layout", "evaluation", "model"]


def test_merge_records_uses_doi_and_title() -> None:
    records = [
        MetadataRecord(source="Crossref", doi=SAMPLE_DOI, title=SAMPLE_TITLE),
        MetadataRecord(source="OpenAlex", doi=SAMPLE_DOI.upper(), title="A different case title"),
        MetadataRecord(source="PubMed", title=SAMPLE_TITLE, pmid="123456"),
    ]
    merged = merge_records(records)
    assert len(merged) == 1
    assert merged[0].doi == SAMPLE_DOI
    assert merged[0].pmid == "123456"
    assert merged[0].sources == ["Crossref", "OpenAlex", "PubMed"]


def test_multi_search_title_dedupes_and_paginates(tmp_path: Path) -> None:
    sample_item = _crossref_message(SAMPLE_DOI, SAMPLE_TITLE, [
        {"given": "Hongyan", "family": "Wan"},
        {"given": "Wanting", "family": "Ji"},
    ])
    second_item = _crossref_message(SECOND_DOI, SECOND_TITLE, [{"given": "Test", "family": "Author"}], journal="Test Journal", year=2024)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org" and request.url.path.rstrip("/") == "/works":
            return _crossref_items([sample_item, second_item])
        if request.url.host == "api.openalex.org" and request.url.path.rstrip("/") == "/works":
            return _openalex_search(
                [
                    openalex_work(doi=SAMPLE_DOI, title=SAMPLE_TITLE, journal="Information Sciences", year=2021),
                    openalex_work(doi=SECOND_DOI, title=SECOND_TITLE, journal="Test Journal", year=2024),
                ]
            )
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return _pubmed_search([])
        if request.url.host == "api.unpaywall.org":
            doi = unquote(request.url.path.split("/v2/", 1)[1])
            if doi == SAMPLE_DOI:
                return json_response(unpaywall_payload(doi=doi, title=SAMPLE_TITLE, is_oa=False, oa_status="closed"))
            return json_response(
                unpaywall_payload(
                    doi=doi,
                    title=SECOND_TITLE,
                    is_oa=True,
                    oa_status="gold",
                    best_oa_location=unpaywall_location(url_for_pdf="https://example.org/second.pdf", url_for_landing_page="https://example.org/second"),
                    locations=[unpaywall_location(url_for_pdf="https://example.org/second.pdf", url_for_landing_page="https://example.org/second")],
                )
            )
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get(
            "/api/search/multi",
            params={"mode": "title", "q": "WEBPAGE layout: aesthetic evaluation", "page": 1, "page_size": 1},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["mode"] == "title"
        assert payload["total"] == 2
        assert payload["total_pages"] == 2
        assert payload["page"] == 1
        assert len(payload["results"]) == 1
        first = payload["results"][0]
        assert first["doi"] in {SAMPLE_DOI, SECOND_DOI}
        assert first["title"] in {SAMPLE_TITLE, SECOND_TITLE}
        assert set(first["sources"]) == {"Crossref", "OpenAlex"}

        page_two = client.get(
            "/api/search/multi",
            params={"mode": "title", "q": "webpage layout aesthetic evaluation", "page": 2, "page_size": 1},
        )
        assert page_two.status_code == 200
        assert len(page_two.json()["results"]) == 1

        sample = client.get(
            "/api/search/multi",
            params={"mode": "title", "q": "webpage layout aesthetic evaluation", "page": 1, "page_size": 10},
        ).json()
        sample_item = next(item for item in sample["results"] if item["doi"] == SAMPLE_DOI)
        assert len(sample_item["sources"]) == 2
        assert sample_item["free_pdf_status"] == "none"
        assert sample_item["open_access"]["is_oa"] is False


def test_multi_search_keywords_and_unpaywall_enrichment(tmp_path: Path) -> None:
    doi = "10.1000/keyword.1"
    title = "Webpage layout evaluation with multi-keyword matching"
    cr_item = _crossref_message(doi, title, [{"given": "Alice", "family": "Example"}], journal="Layout Journal", year=2023)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org" and request.url.path.rstrip("/") == "/works":
            return _crossref_items([cr_item])
        if request.url.host == "api.openalex.org" and request.url.path.rstrip("/") == "/works":
            return _openalex_search([openalex_work(doi=doi, title=title, journal="Layout Journal", year=2023)])
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return _pubmed_search([])
        if request.url.host == "api.unpaywall.org":
            return json_response(
                unpaywall_payload(
                    doi=doi,
                    title=title,
                    is_oa=True,
                    oa_status="green",
                    best_oa_location=unpaywall_location(url_for_pdf="https://example.org/kw.pdf", url_for_landing_page="https://example.org/kw"),
                    locations=[unpaywall_location(url_for_pdf="https://example.org/kw.pdf", url_for_landing_page="https://example.org/kw")],
                )
            )
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search/multi", params={"mode": "keywords", "q": "webpage layout evaluation"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        item = payload["results"][0]
        assert item["title"] == title
        assert set(item["sources"]) == {"Crossref", "OpenAlex"}
        assert item["open_access"]["is_oa"] is True
        assert item["open_access"]["status"] == "green"
        assert item["free_pdf_status"] == "likely"


def test_multi_search_author_filters_name_boundaries(tmp_path: Path) -> None:
    good_doi = "10.1000/author.good"
    wrong_doi = "10.1000/author.wrong"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org" and request.url.path.rstrip("/") == "/works":
            return _crossref_items(
                [
                    _crossref_message(good_doi, "A good author paper", [{"given": "Hongyan", "family": "Wan"}]),
                    _crossref_message(wrong_doi, "A wrong author paper", [{"given": "Hongyan", "family": "Wang"}]),
                ]
            )
        if request.url.host == "api.openalex.org" and request.url.path.rstrip("/") == "/works":
            return _openalex_search([])
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return _pubmed_search([])
        if request.url.host == "api.unpaywall.org":
            return json_response(unpaywall_payload(doi=good_doi, is_oa=False, oa_status="closed"))
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search/multi", params={"mode": "author", "q": "Hongyan Wan"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert payload["results"][0]["doi"] == good_doi


def test_multi_search_pmid_merges_pubmed_and_openalex(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "eutils.ncbi.nlm.nih.gov" and request.url.path.endswith("esearch.fcgi"):
            return _pubmed_search([PMID])
        if request.url.host == "eutils.ncbi.nlm.nih.gov" and request.url.path.endswith("esummary.fcgi"):
            return _pubmed_summary()
        if request.url.host == "api.crossref.org" and request.url.path.startswith("/works/"):
            return json_response(crossref_payload(doi=PMID_DOI, title="Impact of HIV on cell survival and antiviral activity of plasmacytoid dendritic cells.", journal="PLoS ONE", year=2007))
        if request.url.host == "api.openalex.org" and request.url.path.startswith("/works/"):
            return json_response(
                openalex_work(
                    doi=PMID_DOI,
                    title="Impact of HIV on cell survival and antiviral activity of plasmacytoid dendritic cells.",
                    is_oa=True,
                    oa_status="gold",
                    oa_url="https://example.org/pmid.pdf",
                    best_oa_location=openalex_location(pdf_url="https://example.org/pmid.pdf", landing_page_url="https://example.org/pmid"),
                    locations=[openalex_location(pdf_url="https://example.org/pmid.pdf", landing_page_url="https://example.org/pmid")],
                    journal="PLoS ONE",
                    year=2007,
                )
            )
        if request.url.host == "api.unpaywall.org":
            return json_response(
                unpaywall_payload(
                    doi=PMID_DOI,
                    title="Impact of HIV on cell survival and antiviral activity of plasmacytoid dendritic cells.",
                    is_oa=True,
                    oa_status="gold",
                    best_oa_location=unpaywall_location(url_for_pdf="https://example.org/pmid.pdf", url_for_landing_page="https://example.org/pmid"),
                    locations=[unpaywall_location(url_for_pdf="https://example.org/pmid.pdf", url_for_landing_page="https://example.org/pmid")],
                    journal="PLoS ONE",
                    year=2007,
                )
            )
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search/multi", params={"mode": "pmid", "q": PMID})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        item = payload["results"][0]
        assert item["pmid"] == PMID
        assert item["doi"] == PMID_DOI
        assert set(item["sources"]) == {"PubMed", "Crossref", "OpenAlex"}
        assert item["open_access"]["is_oa"] is True
        assert item["free_pdf_status"] == "likely"


def test_multi_search_validation_errors(tmp_path: Path) -> None:
    client, _app = make_test_client(tmp_path, lambda request: httpx.Response(404))
    with client:
        bad_mode = client.get("/api/search/multi", params={"mode": "unknown", "q": "test"})
        assert bad_mode.status_code == 400
        assert bad_mode.json()["error"]["code"] == "invalid_search_query"

        bad_pmid = client.get("/api/search/multi", params={"mode": "pmid", "q": "abc"})
        assert bad_pmid.status_code == 400
        assert bad_pmid.json()["error"]["code"] == "invalid_search_query"

        missing_q = client.get("/api/search/multi", params={"mode": "title"})
        assert missing_q.status_code == 400
        assert missing_q.json()["error"]["code"] == "invalid_request"