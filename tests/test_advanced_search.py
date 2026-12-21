from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.helpers import PDF_BYTES, json_response, make_test_client

PDF_A_URL = "https://example.org/ai-security.pdf"
PDF_D_URL = "https://example.org/ai-education.pdf"

PAPERS: list[dict[str, Any]] = [
    {
        "doi": "10.1000/ai-sec",
        "title": "Artificial Intelligence for Information Security",
        "authors": [("Alice Zhang", "Tsinghua University", True)],
        "journal": "Journal of Security",
        "year": 2022,
        "abstract": "Artificial intelligence methods for information security detection.",
        "keywords": ["artificial intelligence", "information security"],
        "subjects": ["Computer Science", "Artificial Intelligence"],
        "type": "journal-article",
        "language": "en",
        "cited": 120,
        "is_oa": True,
        "pdf": PDF_A_URL,
        "arxiv": None,
    },
    {
        "doi": "10.1000/med-img",
        "title": "Medical Image Analysis with Deep Learning",
        "authors": [("Bob Li", "Peking University", True)],
        "journal": "Medical Imaging Journal",
        "year": 2021,
        "abstract": "Medical imaging analysis using deep learning models.",
        "keywords": ["medical imaging", "deep learning"],
        "subjects": ["Medicine", "Radiology"],
        "type": "journal-article",
        "language": "en",
        "cited": 300,
        "is_oa": False,
        "pdf": None,
        "arxiv": None,
    },
    {
        "doi": "10.1000/cloud-sec",
        "title": "Information Security in Cloud Computing",
        "authors": [("Chen Wei", "Lanzhou University", True)],
        "journal": "Journal of Security",
        "year": 2023,
        "abstract": "Information security challenges in cloud computing systems.",
        "keywords": ["information security", "cloud computing"],
        "subjects": ["Computer Science"],
        "type": "proceedings-article",
        "language": "zh",
        "cited": 15,
        "is_oa": True,
        "pdf": None,
        "arxiv": None,
    },
    {
        "doi": "10.48550/arXiv.2401.00001",
        "title": "Artificial Intelligence in Education",
        "authors": [("Alice Zhang", "Tsinghua University", True)],
        "journal": "arXiv",
        "year": 2024,
        "abstract": "A preprint about artificial intelligence and education.",
        "keywords": ["artificial intelligence", "education"],
        "subjects": ["Computer Science", "Education"],
        "type": "preprint",
        "language": "en",
        "cited": None,
        "is_oa": True,
        "pdf": PDF_D_URL,
        "arxiv": "2401.00001",
    },
    {
        "doi": "10.1000/old-paper",
        "title": "A Classic Study of Print Media",
        "authors": [("David Old", "Oxford University", False)],
        "journal": "Media History",
        "year": 2010,
        "abstract": "A classic paper about print media.",
        "keywords": ["media", "history"],
        "subjects": ["Arts and Humanities"],
        "type": "journal-article",
        "language": "en",
        "cited": 5,
        "is_oa": False,
        "pdf": None,
        "arxiv": None,
    },
]


def _crossref_item(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "DOI": p["doi"],
        "title": [p["title"]],
        "author": [
            {
                "given": name.split(" ", 1)[0],
                "family": name.split(" ", 1)[-1],
                "affiliation": [{"name": aff}],
            }
            for name, aff, _corr in p["authors"]
        ],
        "container-title": [p["journal"]],
        "published": {"date-parts": [[p["year"], 1, 1]]},
        "abstract": p["abstract"],
        "subject": p["subjects"],
        "type": p["type"],
        "is-referenced-by-count": p["cited"] or 0,
        "URL": f"https://doi.org/{p['doi']}",
    }


def _openalex_word(p: dict[str, Any]) -> dict[str, Any]:
    words = p["abstract"].split()
    inverted: dict[str, list[int]] = {}
    for idx, word in enumerate(words):
        inverted.setdefault(word, []).append(idx)
    best = None
    if p["pdf"]:
        best = {
            "pdf_url": p["pdf"],
            "landing_page_url": f"https://example.org/landing/{p['doi']}",
            "version": "submittedVersion" if p["type"] == "preprint" else "publishedVersion",
            "license": "cc-by",
            "is_oa": True,
        }
    work: dict[str, Any] = {
        "id": f"https://openalex.org/W{p['doi']}",
        "doi": f"https://doi.org/{p['doi']}",
        "display_name": p["title"],
        "publication_year": p["year"],
        "authorships": [
            {
                "author": {"display_name": name},
                "institutions": [{"display_name": aff}],
                "raw_affiliation_strings": [aff],
                "is_corresponding": corr,
            }
            for name, aff, corr in p["authors"]
        ],
        "primary_location": {
            "landing_page_url": f"https://example.org/landing/{p['doi']}",
            "source": {"display_name": p["journal"]},
        },
        "abstract_inverted_index": inverted,
        "keywords": [{"display_name": k} for k in p["keywords"]],
        "concepts": [{"display_name": s} for s in p["subjects"]],
        "type": p["type"],
        "language": p["language"],
        "cited_by_count": p["cited"],
        "open_access": {
            "is_oa": p["is_oa"],
            "oa_status": "gold" if p["is_oa"] else "closed",
            "oa_url": p["pdf"] or f"https://example.org/landing/{p['doi']}",
        },
        "best_oa_location": best,
        "locations": [best] if best else [],
    }
    if p["arxiv"]:
        work["ids"] = {"pmid": None}
    return work


class ApiRecorder:
    def __init__(self, *, fail_openalex: int | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.fail_openalex = fail_openalex

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = (request.url.host or "").lower()
        if host == "api.crossref.org":
            if "/works/" in request.url.path and request.url.path.rstrip("/").split("/")[-1].startswith("10."):
                doi = "/".join(request.url.path.split("/works/", 1)[-1].split("/"))
                for p in PAPERS:
                    if p["doi"].lower() == doi.lower():
                        return json_response({"status": "ok", "message": _crossref_item(p)})
                return httpx.Response(404)
            return json_response(
                {
                    "status": "ok",
                    "message": {
                        "total-results": len(PAPERS),
                        "items": [_crossref_item(p) for p in PAPERS],
                    },
                }
            )
        if host == "api.openalex.org":
            if self.fail_openalex:
                return httpx.Response(self.fail_openalex, text="simulated source error")
            path = request.url.path or ""
            decoded = httpx.URL(str(request.url)).path
            if "/works/" in decoded and "https://doi.org/" in str(request.url):
                target = str(request.url)
                for p in PAPERS:
                    if p["doi"].lower() in target.lower():
                        return json_response(_openalex_word(p))
                return httpx.Response(404)
            return json_response(
                {
                    "meta": {"count": len(PAPERS)},
                    "results": [_openalex_word(p) for p in PAPERS],
                }
            )
        if host == "eutils.ncbi.nlm.nih.gov":
            if "esearch" in request.url.path:
                return json_response({"esearchresult": {"count": "0", "idlist": []}})
            return json_response({"result": {}})
        if host == "export.arxiv.org":
            return httpx.Response(404)
        if host == "api.unpaywall.org":
            doi = request.url.path.rsplit("/", 1)[-1]
            for p in PAPERS:
                if p["doi"].lower() == doi.lower():
                    return json_response(
                        {
                            "doi": p["doi"],
                            "title": p["title"],
                            "is_oa": p["is_oa"],
                            "oa_status": "gold" if p["is_oa"] else "closed",
                            "best_oa_location": {
                                "url_for_pdf": p["pdf"],
                                "url_for_landing_page": f"https://example.org/landing/{p['doi']}",
                                "version": "submittedVersion" if p["type"] == "preprint" else "publishedVersion",
                                "license": "cc-by",
                            },
                            "oa_locations": [],
                        }
                    )
            return httpx.Response(404)
        if host == "example.org":
            if str(request.url) in {PDF_A_URL, PDF_D_URL}:
                return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        return httpx.Response(404)


def _client(tmp_path: Path, recorder: ApiRecorder | None = None):
    rec = recorder or ApiRecorder()
    client, app = make_test_client(tmp_path, rec)
    return client, app, rec


def _post(client, payload: dict[str, Any]) -> httpx.Response:
    return client.post("/api/search/advanced", json=payload)


def test_single_condition_and_exact_title_classification(tmp_path: Path) -> None:
    client, app, rec = _client(tmp_path)
    with client:
        payload = _post(
            client,
            {"conditions": [{"field": "title", "value": "Artificial Intelligence for Information Security", "operator": "AND", "match": "exact"}]},
        ).json()
        fuzzy = _post(
            client,
            {"conditions": [{"field": "title", "value": "Artificial Intelligence for Information Securty", "operator": "AND", "match": "fuzzy"}]},
        ).json()
    assert payload["total"] == 1
    assert payload["results"][0]["title"] == "Artificial Intelligence for Information Security"
    assert payload["results"][0]["match_type"] == "exact"
    assert payload["results"][0]["match_label"] == "精确匹配"
    assert fuzzy["total"] >= 1
    assert fuzzy["results"][0]["match_type"] in {"high", "exact"}
    assert payload["coverage"]["total_is_limited_candidates"] is True
    assert "不是全球学术数据库" in payload["coverage"]["note"]


def test_and_or_not_conditions_are_real_backend_logic(tmp_path: Path) -> None:
    client, app, rec = _client(tmp_path)
    with client:
        and_payload = _post(
            client,
            {
                "conditions": [
                    {"field": "title", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"},
                    {"field": "keywords", "value": "information security", "operator": "AND", "match": "contains"},
                ]
            },
        ).json()
        or_payload = _post(
            client,
            {
                "conditions": [
                    {"field": "title", "value": "Medical Image Analysis", "operator": "AND", "match": "contains"},
                    {"field": "title", "value": "Information Security in Cloud Computing", "operator": "OR", "match": "contains"},
                ]
            },
        ).json()
        not_payload = _post(
            client,
            {
                "conditions": [
                    {"field": "topic", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"},
                    {"field": "abstract", "value": "education", "operator": "NOT", "match": "contains"},
                ]
            },
        ).json()
    assert [r["title"] for r in and_payload["results"]] == ["Artificial Intelligence for Information Security"]
    assert {r["title"] for r in or_payload["results"]} == {
        "Medical Image Analysis with Deep Learning",
        "Information Security in Cloud Computing",
    }
    assert [r["title"] for r in not_payload["results"]] == ["Artificial Intelligence for Information Security"]


@pytest.mark.parametrize(
    ("payload_extra", "expected_titles"),
    [
        ({"year_from": 2022, "year_to": 2023}, {"Artificial Intelligence for Information Security", "Information Security in Cloud Computing"}),
        ({"author": "Alice Zhang"}, {"Artificial Intelligence for Information Security", "Artificial Intelligence in Education"}),
        ({"journal": "Journal of Security"}, {"Artificial Intelligence for Information Security", "Information Security in Cloud Computing"}),
        ({"affiliation": "Tsinghua University"}, {"Artificial Intelligence for Information Security", "Artificial Intelligence in Education"}),
        ({"subject": "Computer Science"}, {"Artificial Intelligence for Information Security", "Information Security in Cloud Computing", "Artificial Intelligence in Education"}),
        ({"doc_type": "conference"}, {"Information Security in Cloud Computing"}),
        ({"language": "zh"}, {"Information Security in Cloud Computing"}),
        ({"is_oa": True}, {"Artificial Intelligence for Information Security", "Information Security in Cloud Computing", "Artificial Intelligence in Education"}),
        ({"is_oa": False}, {"Medical Image Analysis with Deep Learning", "A Classic Study of Print Media"}),
    ],
)
def test_filters_are_applied_to_real_candidates(tmp_path: Path, payload_extra: dict[str, Any], expected_titles: set[str]) -> None:
    client, app, rec = _client(tmp_path)
    base_condition = {"field": "topic", "value": "a", "operator": "AND", "match": "contains"}
    payload = {"conditions": [base_condition], "page_size": 20, **payload_extra}
    with client:
        data = _post(client, payload).json()
    assert {r["title"] for r in data["results"]} == expected_titles


def test_pdf_filter_and_metadata_are_real(tmp_path: Path) -> None:
    client, app, rec = _client(tmp_path)
    with client:
        has_pdf = _post(
            client,
            {
                "conditions": [{"field": "topic", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"}],
                "has_pdf": True,
                "page_size": 20,
            },
        ).json()
        no_pdf = _post(
            client,
            {
                "conditions": [{"field": "topic", "value": "information security", "operator": "AND", "match": "contains"}],
                "has_pdf": False,
                "page_size": 20,
            },
        ).json()
    assert {r["title"] for r in has_pdf["results"]} == {
        "Artificial Intelligence for Information Security",
        "Artificial Intelligence in Education",
    }
    assert all(r["pdf_verified"] is True for r in has_pdf["results"])
    assert [r["title"] for r in no_pdf["results"]] == ["Information Security in Cloud Computing"]
    assert has_pdf["filter_capabilities"]


def test_pagination_sorting_and_secondary_query(tmp_path: Path) -> None:
    client, app, rec = _client(tmp_path)
    with client:
        page1 = _post(
            client,
            {"conditions": [{"field": "topic", "value": "a", "operator": "AND", "match": "contains"}], "page": 1, "page_size": 2},
        ).json()
        page2 = _post(
            client,
            {"conditions": [{"field": "topic", "value": "a", "operator": "AND", "match": "contains"}], "page": 2, "page_size": 2},
        ).json()
        by_year = _post(
            client,
            {"conditions": [{"field": "topic", "value": "a", "operator": "AND", "match": "contains"}], "sort": "year", "page_size": 20},
        ).json()
        by_cited = _post(
            client,
            {"conditions": [{"field": "topic", "value": "a", "operator": "AND", "match": "contains"}], "sort": "cited_by", "page_size": 20},
        ).json()
        secondary = _post(
            client,
            {
                "conditions": [{"field": "topic", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"}],
                "secondary_query": "security",
                "page_size": 20,
            },
        ).json()
    assert page1["total"] == 5
    assert page1["total_pages"] == 3
    assert len(page1["results"]) == 2
    assert len(page2["results"]) == 2
    assert {r["key"] for r in page1["results"]}.isdisjoint({r["key"] for r in page2["results"]})
    years = [r["year"] for r in by_year["results"]]
    assert years == sorted(years, reverse=True)
    assert by_cited["results"][0]["title"] == "Medical Image Analysis with Deep Learning"
    assert by_cited["results"][0]["cited_by_count"] == 300
    assert by_cited["results"][0]["cited_by_source"] == "OpenAlex"
    assert [r["title"] for r in secondary["results"]] == ["Artificial Intelligence for Information Security"]
    assert secondary["secondary_query"] == "security"


def test_source_diagnostics_and_skipped_sources_not_zero_hits(tmp_path: Path) -> None:
    client, app, rec = _client(tmp_path)
    with client:
        search = _post(
            client,
            {"conditions": [{"field": "topic", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"}]},
        ).json()
        status = client.get("/api/sources/status").json()
    used = {d["provider"]: d for d in search["source_diagnostics"]}
    assert used["crossref"]["used_in_search"] is True
    assert used["openalex"]["used_in_search"] is True
    assert used["arxiv"]["used_in_search"] is True
    assert used["arxiv"]["status"] == "empty"
    assert used["arxiv"]["hits"] == 0
    core = used["core"]
    assert core["status"] == "skipped"
    assert core["enabled"] is False
    assert core["configured"] is False
    assert core["hits"] is None
    assert "CORE_API_KEY" in (core["skip_reason"] or "")
    assert status["sources"]
    status_by = {s["provider"]: s for s in status["sources"]}
    assert status_by["core"]["hits"] is None
    assert status_by["core"]["status"] == "skipped"
    assert status_by["openalex"]["used_in_search"] is True
    assert any("不统计为零命中" in note for note in status["notes"])


def test_source_failure_produces_warning_and_valid_diagnostics(tmp_path: Path) -> None:
    rec = ApiRecorder(fail_openalex=429)
    client, app, _ = _client(tmp_path, rec)
    with client:
        response = _post(
            client,
            {"conditions": [{"field": "topic", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"}]},
        )
    assert response.status_code == 200
    data = response.json()
    assert data["warnings"]
    diag = {d["provider"]: d for d in data["source_diagnostics"]}
    assert diag["openalex"]["status"] == "rate_limited"
    assert diag["openalex"]["hits"] is None
    assert diag["crossref"]["status"] == "ok"


def test_validation_errors(tmp_path: Path) -> None:
    client, app, rec = _client(tmp_path)
    with client:
        assert _post(client, {}).status_code == 400
        assert _post(client, {"conditions": [{"field": "bad_field", "value": "x"}]}).status_code == 400
        assert _post(client, {"conditions": [{"field": "title", "value": "x", "operator": "NOT"}]}).status_code == 400
        assert _post(client, {"conditions": [{"field": "title", "value": "x"}], "year_from": 2025, "year_to": 2020}).status_code == 400
        assert _post(client, {"conditions": [{"field": "title", "value": "x"}], "sort": "bad"}).status_code == 400
        assert _post(client, {"conditions": [{"field": "title", "value": "x"}], "language": "fr"}).status_code == 400