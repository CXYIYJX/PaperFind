from __future__ import annotations

import json

import httpx
import pymupdf
import pytest

from app.services.fulltext.aggregator import FullTextAggregator
from app.services.fulltext.base import RawLocation
from app.services.http_client import HttpClient
from app.services.labels import (
    classify_pdf_document_type,
    license_status_for,
    pdf_document_type_label,
)
from app.services.pdf_identity import PdfTextExtraction, identify_pdf_identity
from app.services.pdf_service import PdfService
from app.services.search_service import SearchService


def make_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(36, 36, 560, 806), text[:3000], fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.mark.anyio
async def test_r3_035_survey_title_substring_and_year_is_mismatch_not_verified() -> None:
    survey_pdf = make_pdf([
        "Recent Advances in Natural Language Processing via Large Pre-Trained\n"
        "Language Models: A Survey\n"
        "Bonan Min, Hayley Ross, Elior Sulem\n"
        "2015, 2021"
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=survey_pdf)

    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    try:
        result = await pdf.check_pdf(
            "https://arxiv.org/pdf/2111.01243v1",
            expected_doi="10.1126/science.aaa8685",
            expected_title="Advances in natural language processing",
            expected_authors=["Julia Hirschberg", "Christopher D. Manning"],
            expected_year=2015,
        )
    finally:
        await http.aclose()

    assert result.verified is False
    assert result.status == "mismatch"
    assert result.verification_status == "mismatch"
    assert result.identity_status == "mismatch"
    assert result.identity_basis == "pdf_text_title_embedded_author_conflict"
    assert result.title_match is False


def test_title_plus_year_without_author_is_unverified_and_title_only_not_enough() -> None:
    exact_extraction = PdfTextExtraction(
        status="ready",
        page_count=2,
        text_pages=["A Standalone Paper Title\n2021\nSome body text but no author names"],
    )
    exact = identify_pdf_identity(
        extraction=exact_extraction,
        expected_doi="10.1000/target",
        expected_title="A Standalone Paper Title",
        expected_authors=["Alice Zhang"],
        expected_year=2021,
    )
    assert exact.status == "unverified"
    assert exact.basis == "pdf_text_title_year_no_author"

    embedded_extraction = PdfTextExtraction(
        status="ready",
        page_count=2,
        text_pages=["Recent Advances in Natural Language Processing via Large Models\n2015\nOther Authors"],
    )
    embedded = identify_pdf_identity(
        extraction=embedded_extraction,
        expected_doi="10.1126/science.aaa8685",
        expected_title="Advances in natural language processing",
        expected_authors=["Julia Hirschberg", "Christopher D. Manning"],
        expected_year=2015,
    )
    assert embedded.status == "mismatch"
    assert embedded.basis == "pdf_text_title_embedded_author_conflict"


def test_doi_exact_remains_strongest_positive_evidence() -> None:
    extraction = PdfTextExtraction(
        status="ready",
        page_count=2,
        text_pages=["A completely different layout/first line\nDOI: 10.1000/target\nAlice Zhang\n2021"],
    )
    result = identify_pdf_identity(
        extraction=extraction,
        expected_doi="10.1000/target",
        expected_title="Target Title",
        expected_authors=["Alice Zhang"],
        expected_year=2021,
    )
    assert result.status == "match"
    assert result.basis == "pdf_text_doi_exact"


def _mit_dspace_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if request.url.host in {"hdl.handle.net", "dspace.mit.edu"} and "/server/api/" not in request.url.path:
        raise AssertionError(f"landing page must not be requested when REST API resolves: {url}")
    if "/bundles/orig-" in request.url.path:
        item_uuid = request.url.path.split("/bundles/orig-")[1].split("/")[0]
        pdf_uuid = "e70dd88c-b089-4372-bcda-d23988ce029e" if item_uuid == "item-b" else "ba1dcfb7-fb32-4222-bc84-7bfe1165588c"
        return httpx.Response(
            200,
            headers={"content-type": "application/hal+json"},
            json={
                "_embedded": {
                    "bitstreams": [
                        {
                            "name": "paper.pdf",
                            "uuid": pdf_uuid,
                            "mimeType": "application/pdf",
                            "_links": {"content": {"href": f"https://dspace.mit.edu/server/api/core/bitstreams/{pdf_uuid}/content"}},
                        },
                        {
                            "name": "supplement.txt",
                            "uuid": "supp-1",
                            "mimeType": "text/plain",
                            "_links": {"content": {"href": "https://dspace.mit.edu/server/api/core/bitstreams/supp-1/content"}},
                        },
                    ]
                }
            },
        )
    if request.url.path.endswith("/bundles"):
        item_uuid = request.url.path.split("/")[-2]
        return httpx.Response(
            200,
            headers={"content-type": "application/hal+json"},
            json={
                "_embedded": {
                    "bundles": [
                        {
                            "name": "TEXT",
                            "_links": {"bitstreams": {"href": f"https://dspace.mit.edu/server/api/core/bundles/text-{item_uuid}/bitstreams"}},
                        },
                        {
                            "name": "ORIGINAL",
                            "_links": {"bitstreams": {"href": "https://dspace.mit.edu/server/api/core/bundles/orig-%s/bitstreams" % item_uuid}},
                        },
                    ]
                }
            },
        )
    if "pid/find" in request.url.path or request.url.path.rstrip("/").split("/")[-1].startswith("item-"):
        if "139656" in url or "item-b" in url:
            item_uuid = "item-b"
        else:
            item_uuid = "item-a"
        return httpx.Response(
            200,
            headers={"content-type": "application/hal+json"},
            json={
                "uuid": item_uuid,
                "_links": {"bundles": {"href": f"https://dspace.mit.edu/server/api/core/items/{item_uuid}/bundles"}},
            },
        )
    raise AssertionError(f"unexpected API request {url}")


@pytest.mark.anyio
async def test_mit_dspace_rest_resolver_returns_official_bitstreams_for_f50_005_and_f50_011() -> None:
    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(_mit_dspace_handler))
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    try:
        f50_005 = await pdf.resolve_pdf_candidates("https://hdl.handle.net/1721.1/138824")
        f50_011 = await pdf.resolve_pdf_candidates("https://hdl.handle.net/1721.1/139656")
    finally:
        await http.aclose()
    assert f50_005 == ["https://dspace.mit.edu/server/api/core/bitstreams/ba1dcfb7-fb32-4222-bc84-7bfe1165588c/content"]
    assert f50_011 == ["https://dspace.mit.edu/server/api/core/bitstreams/e70dd88c-b089-4372-bcda-d23988ce029e/content"]


def test_conference_abstract_classification_and_license_status_separation() -> None:
    doc_type, full, abstract = classify_pdf_document_type(
        page_count=1,
        text="EGU General Assembly 2024\nRocMLMs: Predicting Rock Properties\nAbstract\nCC BY 4.0",
        version_type="accepted_manuscript",
    )
    assert (doc_type, full, abstract) == ("conference_abstract", False, True)
    assert pdf_document_type_label(doc_type) == "会议摘要"

    full_doc_type, full_flag, abstract_flag = classify_pdf_document_type(
        page_count=12,
        text="Introduction\nMethods\nResults",
        version_type="accepted_manuscript",
    )
    assert (full_doc_type, full_flag, abstract_flag) == ("accepted_manuscript", True, False)

    assert license_status_for(license_category="cc_by", license_text="CC BY 4.0", verification_status="verified", is_verified_pdf=True) == "license_confirmed"
    assert license_status_for(license_category="unknown", license_text=None, verification_status="verified", is_verified_pdf=True) == "open_access_status_known"
    assert license_status_for(license_category="all_rights_reserved", license_text="All rights reserved", verification_status="restricted") == "restricted"
    assert license_status_for(license_category="unknown", license_text=None, verification_status="unverified", is_open_access=False) == "license_unknown"


class _FakeSource:
    name = "fake"
    provider_label = "Fake Repository"

    def __init__(self, locations: list[RawLocation]) -> None:
        self.locations = locations

    async def collect(self, doi: str) -> list[RawLocation]:
        return self.locations


@pytest.mark.anyio
async def test_aggregator_prefers_full_paper_over_conference_abstract_and_exposes_fields() -> None:
    title = "RocMLMs: Predicting Rock Properties Through Machine Learning Models"
    full_pdf = make_pdf([
        f"{title}\nBuchanan Kerswell, Nestor G. Cerpa, Andrea Tommasi\n2024\nDOI: 10.1029/2024jh000264\nAbstract\nIntroduction\nResults",
        "Second page body text with methods and results.",
    ])
    abstract_pdf = make_pdf([
        "EGU General Assembly 2024\nEGU24-8578\n"
        f"{title}\nBuchanan Kerswell, Nestor G. Cerpa\nAbstract\nCC BY 4.0"
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        body = abstract_pdf if "abstract" in str(request.url) else full_pdf
        return httpx.Response(200, headers={"content-type": "application/pdf", "content-length": str(len(body))}, content=body)

    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    source = _FakeSource([
        RawLocation(
            provider="openaire_graph", provider_label="OpenAIRE Graph", host_name="CSIC", host_type="repository",
            version="acceptedVersion", license="https://creativecommons.org/licenses/by/4.0/",
            pdf_url="https://repo.example.org/egu-abstract.pdf", landing_page_url="https://repo.example.org/egu",
            source_url="https://repo.example.org/egu",
        ),
        RawLocation(
            provider="openaire_graph", provider_label="OpenAIRE Graph", host_name="HAL", host_type="repository",
            version="acceptedVersion", license="https://creativecommons.org/licenses/by/4.0/",
            pdf_url="https://repo.example.org/hal-full.pdf", landing_page_url="https://repo.example.org/hal",
            source_url="https://repo.example.org/hal",
        ),
    ])
    try:
        result = await FullTextAggregator(pdf, max_candidates=4, sync_verify_limit=4).search(
            "10.1029/2024jh000264", [source], oa_status="gold",
            title=title, authors=["Buchanan Kerswell", "Nestor G. Cerpa", "Andrea Tommasi"], year=2024,
        )
    finally:
        await http.aclose()

    assert result.verified_count == 2
    first = result.candidates[0]
    assert first.is_recommended is True
    assert first.document_type == "accepted_manuscript"
    assert first.is_full_paper is True
    assert first.is_conference_abstract is False
    assert first.license_status == "license_confirmed"
    assert first.document_type_label == "作者接收稿"
    abstract = next(c for c in result.candidates if c.pdf_url and "abstract" in c.pdf_url)
    assert abstract.document_type == "conference_abstract"
    assert abstract.document_type_label == "会议摘要"
    assert abstract.is_full_paper is False
    assert abstract.is_conference_abstract is True
    assert abstract.is_recommended is False


@pytest.mark.anyio
async def test_biorxiv_520_is_unavailable_and_never_verified() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(520, headers={"content-type": "text/html"}, content="<html>origin error</html>")

    http = HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    pdf = PdfService(http, check_timeout=5.0, resolve_dns=False)
    try:
        result = await pdf.check_pdf(
            "https://www.biorxiv.org/content/biorxiv/early/2018/03/27/286583.full.pdf",
            expected_doi="10.1093/nar/gkaa817",
            expected_title="MYC as a driver of stochastic chromatin networks: implications for the fitness of cancer cells",
            expected_authors=["Noriyuki Sumida", "Emmanouil G Sifakis"],
            expected_year=2020,
        )
    finally:
        await http.aclose()
    assert result.verified is False
    assert result.verification_status in {"unavailable", "blocked"}
    assert result.status != "verified_pdf"


def test_classify_result_state_marks_unavailable_only_as_no_free_fulltext() -> None:
    class Candidate:
        check_status = "unavailable"
        is_pdf = False
        verification_status = "unavailable"

    assert SearchService._classify_result_state(0, [Candidate()], []) == "no_free_fulltext"