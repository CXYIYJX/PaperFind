from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.errors import InvalidSearchQueryError
from app.schemas import Author
from app.services.arxiv import ArxivService, normalize_arxiv_id
from app.services.http_client import HttpClient
from app.services.multi_search import merge_records
from app.services.records import MetadataRecord
from tests.helpers import (
    OA_DOI,
    OA_PDF_URL,
    OA_TITLE,
    PDF_BYTES,
    crossref_payload,
    json_response,
    make_test_client,
)
from tests.test_routes import build_handler, open_access_openalex_work, open_access_unpaywall_payload

ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <opensearch:totalResults xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">1</opensearch:totalResults>
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <title>Attention Is All You Need</title>
    <summary>This is the arXiv abstract for the transformer paper.</summary>
    <published>2017-06-12T17:57:34Z</published>
    <author><name>Ashish Vaswani</name></author>
    <author><name>Noam Shazeer</name></author>
    <link rel="alternate" href="http://arxiv.org/abs/1706.03762v7"/>
    <link title="pdf" href="http://arxiv.org/pdf/1706.03762v7"/>
  </entry>
</feed>"""


def _atom_response() -> httpx.Response:
    return httpx.Response(200, content=ARXIV_XML.encode("utf-8"), headers={"content-type": "application/atom+xml"})


def _empty_crossref() -> httpx.Response:
    return json_response({"status": "ok", "message": {"total-results": 0, "items": []}})


def _empty_openalex() -> httpx.Response:
    return json_response({"meta": {"count": 0}, "results": []})


def test_normalize_arxiv_id_variants() -> None:
    assert normalize_arxiv_id("1706.03762") == "1706.03762"
    assert normalize_arxiv_id("arXiv:1706.03762v7") == "1706.03762v7"
    assert normalize_arxiv_id("https://arxiv.org/abs/1706.03762") == "1706.03762"
    assert normalize_arxiv_id("https://arxiv.org/pdf/1706.03762v7.pdf") == "1706.03762v7"
    with pytest.raises(InvalidSearchQueryError):
        normalize_arxiv_id("not-an-arxiv-id")


@pytest.mark.anyio
async def test_arxiv_service_fetch_parses_abstract_and_pdf() -> None:
    http = HttpClient(
        timeout=1.0,
        max_retries=0,
        retry_backoff=0,
        transport=httpx.MockTransport(lambda request: _atom_response()),
    )
    try:
        service = ArxivService(http)
        record = await service.fetch("1706.03762")
    finally:
        await http.aclose()
    assert record is not None
    assert record.source == "arXiv"
    assert record.arxiv_id == "1706.03762v7"
    assert record.title == "Attention Is All You Need"
    assert [author.name for author in record.authors] == ["Ashish Vaswani", "Noam Shazeer"]
    assert record.year == 2017
    assert "transformer paper" in (record.abstract or "")
    assert record.oa_pdf_url == "http://arxiv.org/pdf/1706.03762v7"
    assert record.oa_version == "submittedVersion"


@pytest.mark.parametrize(
    ("mode", "query"),
    [("arxiv", "arXiv:1706.03762"), ("arxiv", "https://arxiv.org/abs/1706.03762"), ("arxiv", "1706.03762v7")],
)
def test_multi_search_arxiv_mode_route(tmp_path: Path, mode: str, query: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "export.arxiv.org":
            return _atom_response()
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        response = client.get("/api/search/multi", params={"mode": mode, "q": query})
        assert response.status_code == 200
        payload = response.json()
    assert payload["mode"] == "arxiv"
    assert payload["total"] == 1
    item = payload["results"][0]
    assert item["arxiv_id"] == "1706.03762v7"
    assert item["arxiv_url"] == "https://arxiv.org/abs/1706.03762v7"
    assert item["doi"] == "10.48550/arXiv.1706.03762"
    assert "transformer paper" in item["abstract"]
    assert item["sources"] == ["arXiv"]
    assert item["result_state"] == "free_pdf"
    assert item["result_state_label"].startswith("A")
    assert item["pdf_source"] == "arXiv"
    assert item["pdf_version_label"] == "预印本"
    assert item["free_pdf_status"] == "likely"


def test_multi_search_invalid_arxiv_id_returns_400(tmp_path: Path) -> None:
    client, _app = make_test_client(tmp_path, lambda request: httpx.Response(404))
    with client:
        response = client.get("/api/search/multi", params={"mode": "arxiv", "q": "invalid"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_search_query"


def test_merge_avoids_false_title_merges() -> None:
    title = "Editorial: Special Issue on Testing"
    records = [
        MetadataRecord(source="Crossref", doi="10.1000/a", title=title, authors=[Author(name="Alice Smith")], year=2020),
        MetadataRecord(source="OpenAlex", title=title, authors=[Author(name="Bob Jones")], year=2020),
        MetadataRecord(source="PubMed", title=title, authors=[Author(name="Alice Smith")], year=2024),
        MetadataRecord(source="arXiv", title="Editorial - Special Issue on Testing!", authors=[Author(name="Alice Smith")], year=2020),
    ]
    merged = merge_records(records)
    assert len(merged) == 3
    by_title = [item for item in merged if item.doi == "10.1000/a"][0]
    # Different author or far-away year must stay separate; close title with same author/year merges.
    assert set(by_title.sources) == {"Crossref", "arXiv"}
    assert by_title.doi == "10.1000/a"


def test_merge_prefers_doi_over_conflicting_title() -> None:
    records = [
        MetadataRecord(source="Crossref", doi="10.1000/first", title="A Study of Testing Systems", authors=[Author(name="Alice Smith")], year=2020),
        MetadataRecord(source="OpenAlex", doi="10.1000/first", title="A Study of Testing Systems (preprint title)", authors=[Author(name="Alice Smith")], year=2020),
        MetadataRecord(source="OpenAlex", doi="10.1000/second", title="A Study of Testing Systems", authors=[Author(name="Alice Smith")], year=2020),
    ]
    merged = merge_records(records)
    assert len(merged) == 2
    assert {item.doi for item in merged} == {"10.1000/first", "10.1000/second"}


def test_multi_search_result_states_not_found_and_source_error(tmp_path: Path) -> None:
    def empty_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org":
            return _empty_crossref()
        if request.url.host == "api.openalex.org":
            return _empty_openalex()
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return json_response({"esearchresult": {"count": "0", "idlist": []}})
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, empty_handler)
    with client:
        payload = client.get("/api/search/multi", params={"mode": "title", "q": "zzzz no such paper"}).json()
    assert payload["total"] == 0
    assert payload["result_state"] == "not_found"
    assert payload["result_state_label"].startswith("D")

    def partial_error_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org":
            return httpx.Response(500, text="boom")
        if request.url.host == "api.openalex.org":
            return _empty_openalex()
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return json_response({"esearchresult": {"count": "0", "idlist": []}})
        return httpx.Response(404)

    client2, _app2 = make_test_client(tmp_path, partial_error_handler)
    with client2:
        payload2 = client2.get("/api/search/multi", params={"mode": "title", "q": "zzzz no such paper"}).json()
    assert payload2["total"] == 0
    assert payload2["result_state"] == "source_error"
    assert payload2["result_state_label"].startswith("E")
    assert payload2["warnings"]


def test_doi_search_result_state_and_abstract_fields(tmp_path: Path) -> None:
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
        payload = client.get("/api/search", params={"doi": OA_DOI}).json()
    assert payload["result_state"] == "free_pdf"
    assert payload["result_state_label"].startswith("A")
    assert payload["metadata"]["abstract"].startswith("This paper proposes")