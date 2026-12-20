from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from tests.helpers import json_response, make_test_client

OA_AUTHOR_1 = {
    "id": "https://openalex.org/A5108093963",
    "orcid": None,
    "display_name": "Geoffrey E. Hinton",
    "works_count": 500,
    "cited_by_count": 723113,
    "last_known_institutions": [
        {"display_name": "University of Toronto", "ror": "https://ror.org/03dbr7087"},
        {"display_name": "Gradient (United States)"},
    ],
    "topics": [{"display_name": "Neural Networks and Applications"}],
    "updated_date": "2026-12-20T08:01:34",
}

OA_AUTHOR_2 = {
    "id": "https://openalex.org/A5153609875",
    "orcid": None,
    "display_name": "Geoffrey Hinton",
    "works_count": 3,
    "cited_by_count": 2,
    "last_known_institutions": [{"display_name": "University of Toronto"}],
    "topics": [],
    "updated_date": "2026-12-19T01:02:03",
}

OA_AUTHOR_ORCID = {
    "id": "https://openalex.org/A5001226970",
    "orcid": "https://orcid.org/0000-0002-1992-2684",
    "display_name": "Yann LeCun",
    "works_count": 400,
    "cited_by_count": 300000,
    "last_known_institutions": [{"display_name": "New York University"}],
    "topics": [{"display_name": "Deep Learning"}],
    "updated_date": "2026-12-18T00:00:00",
}


def _client(tmp_path: Path, handler):
    client, _ = make_test_client(tmp_path, handler)
    return client


def _orcid_item(orcid: str, given: str, family: str, org: str = "University of Toronto") -> dict[str, Any]:
    return {
        "orcid-id": orcid,
        "given-names": given,
        "family-names": family,
        "institution-name": [org],
    }


def _oa_work(wid: str, title: str, year: int = 2024, cited: int = 10, coauthor_id: str = "A2") -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{wid}",
        "display_name": title,
        "publication_year": year,
        "cited_by_count": cited,
        "doi": f"https://doi.org/10.1000/{wid.lower()}",
        "authorships": [
            {"author": {"id": "https://openalex.org/A1", "display_name": "Geoffrey E. Hinton"}},
            {"author": {"id": f"https://openalex.org/{coauthor_id}", "display_name": "Co Author"}},
        ],
        "primary_location": {"source": {"display_name": "Nature"}},
        "open_access": {"is_oa": True},
        "type": "article",
    }


def test_author_search_keeps_same_name_authors_separate_and_isolates_orcid(tmp_path: Path) -> None:
    requests_seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        host = (request.url.host or "").lower()
        if host == "api.openalex.org" and request.url.path == "/authors":
            return json_response({"results": [OA_AUTHOR_1, OA_AUTHOR_2], "meta": {"count": 2}})
        if host == "pub.orcid.org" and "expanded-search" in request.url.path:
            return json_response({
                "expanded-result": [_orcid_item("0000-0002-8063-7209", "Geoffrey", "Hinton")],
                "num-found": 1,
            })
        return httpx.Response(404)

    with _client(tmp_path, handler) as client:
        response = client.get("/api/authors/search", params={"q": "Geoffrey Hinton", "page_size": 10})
        assert response.status_code == 200
        data = response.json()
        # 2 OpenAlex same-name authors + 1 ORCID-only same-name record: never merged by name.
        assert data["total"] == 3
        assert len(data["results"]) == 3
        ids = [item["id"] for item in data["results"]]
        assert len(set(ids)) == 3
        oa_items = [item for item in data["results"] if item["source"] == "OpenAlex"]
        orcid_items = [item for item in data["results"] if item["source"] == "ORCID"]
        assert {item["openalex_id"] for item in oa_items} == {"A5108093963", "A5153609875"}
        assert len(orcid_items) == 1
        assert orcid_items[0]["orcid"] == "0000-0002-8063-7209"
        assert data["disambiguation_note"]
        assert {s["source"]: s["status"] for s in data["source_statuses"]} == {"OpenAlex": "ok", "ORCID": "ok"}
        assert requests_seen


def test_author_search_merges_only_by_exact_orcid(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.openalex.org" and request.url.path == "/authors":
            assert "orcid:https://orcid.org/0000-0002-1992-2684" in request.url.params.get("filter", "")
            return json_response({"results": [OA_AUTHOR_ORCID], "meta": {"count": 1}})
        if host == "pub.orcid.org" and "expanded-search" in request.url.path:
            return json_response({"expanded-result": [_orcid_item("0000-0002-1992-2684", "Yann", "LeCun", "New York University")], "num-found": 1})
        return httpx.Response(404)

    with _client(tmp_path, handler) as client:
        response = client.get("/api/authors/search", params={"orcid": "0000-0002-1992-2684"})
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert len(data["results"]) == 1
        item = data["results"][0]
        assert item["openalex_id"] == "A5001226970"
        assert item["orcid"] == "0000-0002-1992-2684"
        assert "OpenAlex" in item["sources"] and "ORCID" in item["sources"]


def test_author_search_resolves_affiliation_and_field_filters(tmp_path: Path) -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.openalex.org":
            path = request.url.path
            if path == "/institutions":
                return json_response({"results": [{"id": "https://openalex.org/I185261750", "display_name": "University of Toronto"}]})
            if path == "/topics":
                return json_response({"results": [{"id": "https://openalex.org/T11636", "display_name": "Artificial Intelligence in Healthcare"}]})
            if path == "/authors":
                captured.update(dict(request.url.params))
                return json_response({"results": [OA_AUTHOR_1], "meta": {"count": 1}})
        if host == "pub.orcid.org" and "expanded-search" in request.url.path:
            return json_response({"expanded-result": [], "num-found": 0})
        return httpx.Response(404)

    with _client(tmp_path, handler) as client:
        response = client.get(
            "/api/authors/search",
            params={"q": "Hinton", "affiliation": "University of Toronto", "field": "Artificial Intelligence"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["results"][0]["openalex_id"] == "A5108093963"
        filters = captured.get("filter", "")
        assert "affiliations.institution.id:I185261750" in filters
        assert "topics.id:T11636" in filters
        assert captured.get("search") == "Hinton"


def test_author_detail_openalex_aggregates_real_works_and_coauthors(tmp_path: Path) -> None:
    author_detail = dict(OA_AUTHOR_1)
    author_detail["summary_stats"] = {"h_index": 200, "i10_index": 300}

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host != "api.openalex.org":
            return httpx.Response(404)
        path = request.url.path
        if path == "/authors/A5108093963":
            return json_response(author_detail)
        if path == "/works":
            assert request.url.params.get("filter") == "author.id:A5108093963"
            return json_response({
                "results": [_oa_work("W1", "Deep learning"), _oa_work("W2", "Learning representations")],
                "meta": {"count": 412},
            })
        return httpx.Response(404)

    with _client(tmp_path, handler) as client:
        response = client.get("/api/authors/A5108093963")
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Geoffrey E. Hinton"
        assert data["openalex_id"] == "A5108093963"
        assert data["works_total"] == 412
        assert len(data["works"]) == 2
        assert data["works"][0]["title"] == "Deep learning"
        assert data["works"][0]["cited_by_source"] == "OpenAlex"
        assert data["cited_by_source"] == "OpenAlex"
        assert data["h_index"] == 200
        coauthor = next(c for c in data["coauthors"] if c["openalex_id"] == "A2")
        assert coauthor["works_together"] == 2
        assert "OpenAlex" in data["data_sources"]
        assert all(c["works_together"] >= 1 for c in data["coauthors"])


def test_author_detail_orcid_only_uses_orcid_without_inventing_fields(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.openalex.org" and request.url.path == "/authors":
            return json_response({"results": [], "meta": {"count": 0}})
        if host == "pub.orcid.org":
            path = request.url.path
            if path.endswith("/person"):
                return json_response({
                    "name": {"credit-name": {"value": "Geoffrey Hinton"}},
                    "biography": {"content": "Pioneer in deep learning."},
                    "keywords": {"keyword": [{"content": "deep learning"}]},
                    "researcher-urls": {"researcher-url": [{"url": {"value": "https://example.org/hinton"}}]},
                    "last-modified-date": {"value": 1700000000000},
                })
            if path.endswith("/works"):
                return json_response({
                    "group": [{
                        "work-summary": [{
                            "title": {"title": {"value": "ORCID indexed paper"}},
                            "publication-date": {"year": {"value": "2015"}},
                            "journal-title": {"value": "Nature"},
                            "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": "10.1038/nature14539"}]},
                            "url": {"value": "https://doi.org/10.1038/nature14539"},
                            "type": "journal-article",
                        }]
                    }]
                })
        return httpx.Response(404)

    with _client(tmp_path, handler) as client:
        response = client.get("/api/authors/0000-0002-8063-7209")
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Geoffrey Hinton"
        assert data["openalex_id"] is None
        assert data["orcid"] == "0000-0002-8063-7209"
        assert data["data_sources"] == ["ORCID"]
        assert data["homepage_url"] == "https://example.org/hinton"
        assert len(data["works"]) == 1
        assert data["works"][0]["year"] == 2015
        assert data["works"][0]["cited_by_count"] is None
        assert data["cited_by_count"] is None
        assert data["coauthors"] == []
        assert data["same_name_warning"]


def test_author_detail_invalid_identifier_returns_400(tmp_path: Path) -> None:
    with _client(tmp_path, lambda request: httpx.Response(404)) as client:
        response = client.get("/api/authors/not-an-id")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_search_query"


def _citation_handler(filters_seen: list[str] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.crossref.org":
            return json_response({
                "status": "ok",
                "message": {
                    "DOI": "10.1145/3065386",
                    "title": ["ImageNet classification with deep convolutional neural networks"],
                    "author": [{"given": "Alex", "family": "Krizhevsky"}, {"given": "Ilya", "family": "Sutskever"}],
                    "container-title": ["Communications of the ACM"],
                    "published": {"date-parts": [[2017, 1, 1]]},
                    "is-referenced-by-count": 800,
                    "reference-count": 2,
                    "deposited": {"date-time": "2025-06-18T19:05:20Z"},
                    "reference": [
                        {"DOI": "10.1000/crref1", "article-title": "Crossref reference one", "year": "2012", "author": "A. Author", "journal-title": "J. Test"},
                        {"unstructured": "Unstructured Crossref reference without title", "year": "1998"},
                    ],
                },
            })
        if host != "api.openalex.org":
            return httpx.Response(404)
        path = request.url.path
        if path.startswith("/works/https://doi.org/"):
            return json_response({
                "id": "https://openalex.org/W1",
                "display_name": "ImageNet classification with deep convolutional neural networks",
                "publication_year": 2012,
                "cited_by_count": 1000,
                "updated_date": "2026-12-20T07:20:27",
                "authorships": [
                    {"author": {"id": "https://openalex.org/A10", "display_name": "Alex Krizhevsky"}, "institutions": [{"display_name": "University of Toronto"}]},
                    {"author": {"id": "https://openalex.org/A11", "display_name": "Ilya Sutskever"}, "institutions": []},
                ],
                "referenced_works": ["https://openalex.org/W10", "https://openalex.org/W11"],
                "related_works": ["https://openalex.org/W20"],
            })
        if path == "/works":
            params = dict(request.url.params)
            filt = params.get("filter", "")
            if filters_seen is not None:
                filters_seen.append(filt)
            if params.get("group_by") == "publication_year":
                return json_response({"group_by": [{"key": "2024", "count": 32}, {"key": "2023", "count": 10}]})
            if filt.startswith("openalex_id:W10|W11"):
                return json_response({"results": [
                    {"id": "https://openalex.org/W10", "display_name": "Reference One", "publication_year": 1998, "doi": "https://doi.org/10.1000/ref1", "authorships": [], "cited_by_count": 5},
                    {"id": "https://openalex.org/W11", "display_name": "Reference Two", "publication_year": 2012, "doi": "https://doi.org/10.1000/ref2", "authorships": [], "cited_by_count": 50},
                ]})
            if filt.startswith("openalex_id:W20"):
                return json_response({"results": [
                    {"id": "https://openalex.org/W20", "display_name": "Similar Work", "publication_year": 2015, "doi": "https://doi.org/10.1000/sim1", "authorships": [], "cited_by_count": 20},
                ]})
            if filt.startswith("cites:W1"):
                works = [
                    {"id": "https://openalex.org/W30", "display_name": "Citing Paper One", "publication_year": 2024, "doi": "https://doi.org/10.1000/cite1", "authorships": [{"author": {"display_name": "Citer One"}}], "cited_by_count": 3},
                    {"id": "https://openalex.org/W31", "display_name": "Citing Paper Two", "publication_year": 2024, "doi": "https://doi.org/10.1000/cite2", "authorships": [], "cited_by_count": 1},
                ]
                return json_response({"results": works, "meta": {"count": 42}})
        return httpx.Response(404)

    return handler


def test_citation_graph_returns_separate_counts_references_and_real_graph(tmp_path: Path) -> None:
    filters_seen: list[str] = []
    with _client(tmp_path, _citation_handler(filters_seen)) as client:
        response = client.get("/api/citations/paper", params={"doi": "10.1145/3065386", "page_size": 5})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["doi"] == "10.1145/3065386"
        assert data["openalex_id"] == "W1"
        counts = {item["source"]: item for item in data["citation_counts"]}
        assert counts["OpenAlex"]["count"] == 1000
        assert counts["Crossref"]["count"] == 800
        assert "不可直接相加" in counts["OpenAlex"]["note"]
        assert "不可直接相加" in counts["Crossref"]["note"]
        assert counts["OpenAlex"]["updated_at"] == "2026-12-20T07:20:27"
        assert counts["Crossref"]["updated_at"] == "2025-06-18T19:05:20Z"
        assert data["references_count_by_source"] == {"OpenAlex": 2, "Crossref": 2}
        assert len(data["references"]) == 4
        assert {ref["source"] for ref in data["references"]} == {"OpenAlex", "Crossref"}
        assert data["cited_by_total"] == 42
        assert data["cited_by_total_pages"] == 9
        assert len(data["cited_by"]) == 2
        assert data["cited_by_page_size"] == 5
        assert data["similar"][0]["title"] == "Similar Work"
        assert data["citation_trend"] == [{"year": 2023, "count": 10}, {"year": 2024, "count": 32}]
        assert [c["openalex_id"] for c in data["coauthors"]] == ["A10", "A11"]
        node_types = {node["id"]: node["type"] for node in data["graph_nodes"]}
        assert "paper" in node_types.values()
        assert "reference" in node_types.values()
        assert "citing" in node_types.values()
        assert "similar" in node_types.values()
        assert "author" in node_types.values()
        relations = {edge["relation"] for edge in data["graph_edges"]}
        assert {"references", "cites", "related", "authored"} <= relations
        statuses = {s["source"]: s["status"] for s in data["source_statuses"]}
        assert statuses["OpenAlex"] == "ok" and statuses["Crossref"] == "ok"
        assert statuses["OpenAlex References"] == "ok" and statuses["OpenAlex Cited-by"] == "ok"
        assert data["data_sources"] == ["OpenAlex", "Crossref"]


def test_citation_graph_year_filter_and_pagination_reach_openalex(tmp_path: Path) -> None:
    filters_seen: list[str] = []
    with _client(tmp_path, _citation_handler(filters_seen)) as client:
        response = client.get(
            "/api/citations/paper",
            params={"doi": "10.1145/3065386", "year_from": 2024, "year_to": 2024, "page": 2, "page_size": 5},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["year_from"] == 2024 and data["year_to"] == 2024
        assert data["cited_by_page"] == 2
        assert any("cites:W1,publication_year:2024-2024" in f for f in filters_seen)
        assert data["citation_trend"] == [{"year": 2023, "count": 10}, {"year": 2024, "count": 32}]


def test_citation_graph_survives_openalex_timeout_with_crossref_only(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.openalex.org":
            raise httpx.ReadTimeout("timed out", request=request)
        if host == "api.crossref.org":
            return json_response({
                "status": "ok",
                "message": {
                    "DOI": "10.1145/3065386",
                    "title": ["Fallback Crossref Title"],
                    "author": [{"given": "Alex", "family": "Krizhevsky"}],
                    "container-title": ["Communications of the ACM"],
                    "published": {"date-parts": [[2017]]},
                    "is-referenced-by-count": 800,
                    "reference-count": 1,
                    "reference": [{"DOI": "10.1000/r1", "article-title": "Ref", "year": "2012"}],
                    "deposited": {"date-time": "2025-01-01T00:00:00Z"},
                },
            })
        return httpx.Response(404)

    with _client(tmp_path, handler) as client:
        response = client.get("/api/citations/paper", params={"doi": "10.1145/3065386"})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["title"] == "Fallback Crossref Title"
        assert data["data_sources"] == ["Crossref"]
        counts = {item["source"]: item for item in data["citation_counts"]}
        assert counts["OpenAlex"]["count"] is None
        assert counts["Crossref"]["count"] == 800
        assert any("OpenAlex" in w for w in data["warnings"])
        statuses = {s["source"]: s["status"] for s in data["source_statuses"]}
        assert statuses["OpenAlex"] == "timeout"
        assert statuses["Crossref"] == "ok"
        assert data["references"][0]["source"] == "Crossref"


def test_citation_graph_invalid_doi_and_unknown_doi(tmp_path: Path) -> None:
    with _client(tmp_path, lambda request: httpx.Response(404)) as client:
        bad = client.get("/api/citations/paper", params={"doi": "not-a-doi"})
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "invalid_doi"
        missing = client.get("/api/citations/paper", params={"doi": "10.1234/invalid-doi-999"})
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "doi_not_found"


def test_author_search_survives_openalex_timeout_and_keeps_orcid_results(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.openalex.org":
            raise httpx.ReadTimeout("timed out", request=request)
        if host == "pub.orcid.org" and "expanded-search" in request.url.path:
            return json_response({"expanded-result": [_orcid_item("0000-0002-8063-7209", "Geoffrey", "Hinton")], "num-found": 1})
        return httpx.Response(404)

    with _client(tmp_path, handler) as client:
        response = client.get("/api/authors/search", params={"q": "Geoffrey Hinton"})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["total"] == 1
        assert data["results"][0]["source"] == "ORCID"
        statuses = {s["source"]: s["status"] for s in data["source_statuses"]}
        assert statuses["OpenAlex"] == "timeout"
        assert statuses["ORCID"] == "ok"
        assert data["warnings"]


def test_phase3_services_cache_repeated_requests(tmp_path: Path) -> None:
    calls: list[str] = []

    def author_handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.url.host}{request.url.path}")
        host = (request.url.host or "").lower()
        if host == "api.openalex.org" and request.url.path == "/authors":
            return json_response({"results": [OA_AUTHOR_1], "meta": {"count": 1}})
        if host == "pub.orcid.org" and "expanded-search" in request.url.path:
            return json_response({"expanded-result": [], "num-found": 0})
        return httpx.Response(404)

    with _client(tmp_path, author_handler) as client:
        first = client.get("/api/authors/search", params={"q": "Geoffrey Hinton"})
        assert first.status_code == 200
        count_after_first = len(calls)
        assert count_after_first >= 2
        second = client.get("/api/authors/search", params={"q": "Geoffrey Hinton"})
        assert second.status_code == 200
        assert len(calls) == count_after_first
        assert second.json()["total"] == first.json()["total"]

    citation_calls: list[str] = []
    base_handler = _citation_handler()

    def citation_handler(request: httpx.Request) -> httpx.Response:
        citation_calls.append(str(request.url))
        return base_handler(request)

    with _client(tmp_path, citation_handler) as client:
        first = client.get("/api/citations/paper", params={"doi": "10.1145/3065386", "page_size": 5})
        assert first.status_code == 200
        count_after_first = len(citation_calls)
        assert count_after_first >= 5
        second = client.get("/api/citations/paper", params={"doi": "10.1145/3065386", "page_size": 5})
        assert second.status_code == 200
        assert len(citation_calls) == count_after_first
        assert second.json()["cited_by_total"] == first.json()["cited_by_total"]


def test_phase3_pages_render_and_new_nav_links_exist(tmp_path: Path) -> None:
    with _client(tmp_path, lambda request: httpx.Response(404)) as client:
        for path, expected in [
            ("/authors", "作者检索"),
            ("/authors/A5108093963", "作者详情"),
            ("/citations", "引文检索"),
        ]:
            response = client.get(path)
            assert response.status_code == 200, path
            assert expected in response.text
            assert 'href="/authors"' in response.text
            assert 'href="/citations"' in response.text
        # route /api/authors/search must not be swallowed by /api/authors/{author_id:path}
        response = client.get("/api/authors/search", params={"q": "Hinton"})
        assert response.status_code == 200
        assert response.json()["results"] == []