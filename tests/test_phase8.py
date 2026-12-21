from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.schemas import IdentityDiscoveryRequest
from app.services.fulltext.aggregator import FullTextAggregator
from app.services.fulltext.base import RawLocation
from app.services.fulltext.identity_discovery import IdentityFulltextService
from app.services.http_client import HttpClient
from app.services.labels import normalize_license_category
from app.services.metadata_sources import (
    CoreSearchService,
    DoajSearchService,
    EuropePmcSearchService,
    OpenAireSearchService,
    SemanticScholarSearchService,
)
from app.services.pdf_service import PdfService
from tests.helpers import (
    PDF_BYTES,
    SAMPLE_DOI,
    SAMPLE_TITLE,
    crossref_payload,
    json_response,
    make_test_client,
    openalex_work,
)


def test_phase8_license_normalization() -> None:
    assert normalize_license_category("https://creativecommons.org/licenses/by/4.0/")[0] == "cc_by"
    assert normalize_license_category("https://creativecommons.org/licenses/by/4.0/")[2] is True
    assert normalize_license_category("CC BY-NC 4.0")[0] == "cc_by_nc"
    assert normalize_license_category("CC BY-NC 4.0")[2] is False
    assert normalize_license_category("CC BY-NC-ND 4.0")[0] == "cc_by_nc_nd"
    assert normalize_license_category("All rights reserved")[0] == "all_rights_reserved"
    assert normalize_license_category(None)[0] == "unknown"


def test_phase8_metadata_source_parsers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.semanticscholar.org":
            return json_response(
                {
                    "total": 1,
                    "data": [
                        {
                            "title": "Semantic Scholar Sample",
                            "abstract": "S2 abstract",
                            "authors": [{"name": "Alice S2"}],
                            "venue": "S2 Venue",
                            "year": 2024,
                            "externalIds": {"DOI": "10.1000/s2.1", "ArXiv": "2401.00001", "PubMed": "12345678"},
                            "citationCount": 12,
                            "openAccessPdf": {"url": "https://example.org/s2.pdf"},
                            "publicationTypes": ["JournalArticle"],
                        }
                    ],
                }
            )
        if request.url.host == "api.openaire.eu":
            return json_response(
                {
                    "response": {
                        "header": {"total": {"$": "42"}},
                        "results": {
                            "result": [
                                {
                                    "metadata": {
                                        "oaf:entity": {
                                            "oaf:result": {
                                                "title": {"$": "OpenAIRE Sample"},
                                                "creator": [{"$": "Bob OA"}],
                                                "journal": {"$": "OA Journal"},
                                                "dateofacceptance": {"$": "2023-05-01"},
                                                "pid": [{"@classid": "doi", "$": "10.1000/oa.1"}],
                                                "description": {"$": "OA abstract"},
                                                "bestaccessright": {"@classid": "OPEN"},
                                                "children": {
                                                    "instance": [
                                                        {
                                                            "accessright": {"@classid": "OPEN"},
                                                            "url": {"$": "https://repo.example.org/bitstream/1/paper.pdf"},
                                                        }
                                                    ]
                                                },
                                            }
                                        }
                                    }
                                }
                            ]
                        },
                    }
                }
            )
        if request.url.host == "www.ebi.ac.uk":
            return json_response(
                {
                    "hitCount": 7,
                    "nextCursorMark": "cursor-2",
                    "resultList": {
                        "result": [
                            {
                                "title": "Europe PMC Sample",
                                "pmid": "12345678",
                                "pmcid": "PMC123456",
                                "doi": "10.1000/epmc.1",
                                "authorList": {"author": [{"fullName": "Carol EPMC"}]},
                                "journalInfo": {"journal": {"title": "EPMC Journal"}, "yearOfPublication": "2022"},
                                "abstractText": "EPMC abstract",
                                "isOpenAccess": "Y",
                                "fullTextUrlList": {
                                    "fullTextUrl": [{"url": "https://europepmc.org/articles/PMC123456?pdf=render", "documentStyle": "pdf", "availabilityCode": "OA"}]
                                },
                                "citedByCount": 3,
                            }
                        ]
                    },
                }
            )
        if request.url.host == "doaj.org":
            return json_response(
                {
                    "total": 5,
                    "results": [
                        {
                            "bibjson": {
                                "title": "DOAJ Sample",
                                "author": [{"name": "Dana DOAJ"}],
                                "journal": {"title": "DOAJ Journal"},
                                "year": 2021,
                                "identifier": [{"type": "doi", "id": "10.1000/doaj.1"}],
                                "link": [{"type": "fulltext", "url": "https://doaj.example.org/article/1.pdf"}],
                                "license": [{"title": "CC BY"}],
                            }
                        }
                    ],
                }
            )
        if request.url.host == "api.core.ac.uk":
            return json_response({"totalHits": 2, "results": []})
        return httpx.Response(404)

    async def run() -> None:
        http = HttpClient(timeout=2.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
        try:
            s2_records, s2_total = await SemanticScholarSearchService(http).search_works("x", mode="title", limit=5)
            assert s2_total == 1 and len(s2_records) == 1
            assert s2_records[0].doi == "10.1000/s2.1" and s2_records[0].oa_pdf_url == "https://example.org/s2.pdf"

            oa_records, oa_total = await OpenAireSearchService(http).search_works("x", mode="title", limit=5)
            assert oa_total == 42 and len(oa_records) == 1
            assert oa_records[0].doi == "10.1000/oa.1" and oa_records[0].is_oa is True
            assert oa_records[0].oa_pdf_url == "https://repo.example.org/bitstream/1/paper.pdf"

            epmc_records, epmc_total = await EuropePmcSearchService(http).search_works("x", mode="title", limit=5)
            assert epmc_total == 7 and len(epmc_records) == 1
            assert epmc_records[0].pmid == "12345678" and epmc_records[0].doi == "10.1000/epmc.1"
            assert "pdf=render" in (epmc_records[0].oa_pdf_url or "")

            doaj_records, doaj_total = await DoajSearchService(http).search_works("x", mode="title", limit=5)
            assert doaj_total == 5 and len(doaj_records) == 1
            assert doaj_records[0].doi == "10.1000/doaj.1" and doaj_records[0].oa_license == "CC BY"

            with pytest.raises(Exception):
                await CoreSearchService(http, api_key=None).search_works("x", mode="title", limit=5)
            core_records, core_total = await CoreSearchService(http, api_key="test-key").search_works("x", mode="title", limit=5)
            assert core_total == 2 and core_records == []
        finally:
            await http.aclose()

    import asyncio

    asyncio.run(run())


def test_phase8_multi_filters_pagination_and_provenance(tmp_path: Path) -> None:
    doi_new = "10.1000/phase8.new"
    doi_old = "10.1000/phase8.old"
    title_new = "Global Academic Search Engine Evaluation"
    title_old = "Global Academic Search Engine Evaluation"

    seen_rows: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org" and request.url.path.rstrip("/") == "/works":
            seen_rows.append(int(request.url.params.get("rows", "0")))
            items = []
            if True:
                a = crossref_payload(doi=doi_new, title=title_new, authors=[{"given": "A", "family": "Author"}], journal="New Journal", year=2024)
                b = crossref_payload(doi=doi_old, title=title_old, authors=[{"given": "B", "family": "Author"}], journal="Old Journal", year=2018)
                items = [a["message"], b["message"]]
            return json_response({"status": "ok", "message-type": "work-list", "message": {"total-results": 2, "items": items}})
        if request.url.host == "api.openalex.org" and request.url.path.rstrip("/") == "/works":
            work_new = openalex_work(doi=doi_new, title=title_new, journal="New Journal", year=2024)
            work_old = openalex_work(doi=doi_old, title=title_old, journal="Old Journal", year=2018)
            work_old["language"] = "zh"
            return json_response({"meta": {"count": 2}, "results": [work_new, work_old]})
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return json_response({"esearchresult": {"count": "0", "idlist": []}})
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        page1 = client.get(
            "/api/search/multi",
            params={"mode": "title", "q": "Global Academic Search Engine Evaluation", "page": 1, "page_size": 10},
        ).json()
        assert page1["candidate_limit_per_source"] == 30
        assert page1["total"] == 2
        assert page1["source_totals"]["Crossref"] == 2
        assert page1["source_totals"]["OpenAlex"] == 2
        assert any(d["provider"] == "core" and d["status"] == "not_configured" for d in page1["source_diagnostics"])
        assert page1["has_more"] is False

        page2 = client.get(
            "/api/search/multi",
            params={"mode": "title", "q": "Global Academic Search Engine Evaluation", "page": 2, "page_size": 10},
        ).json()
        assert page2["candidate_limit_per_source"] == 60
        assert seen_rows[-1] == 60

        filtered = client.get(
            "/api/search/multi",
            params={
                "mode": "title",
                "q": "Global Academic Search Engine Evaluation",
                "page": 1,
                "page_size": 10,
                "year_from": 2020,
                "sort": "year",
            },
        ).json()
        assert filtered["total"] == 1
        assert filtered["results"][0]["doi"] == doi_new
        assert filtered["filters"]["year_from"] == 2020
        assert any(cap["filter_key"] == "has_verified_pdf" for cap in filtered["filter_capabilities"])


def test_phase8_identity_discovery_matches_doi_and_reuses_search() -> None:
    class FakeCrossref:
        async def search_works(self, query: str, *, mode: str, rows: int = 6, offset: int = 0) -> tuple[list[Any], int]:
            from app.services.records import MetadataRecord

            return [MetadataRecord(source="Crossref", title=SAMPLE_TITLE, doi=SAMPLE_DOI, year=2021)], 1

    class FakeOpenALex:
        async def search_works(self, query: str, *, mode: str, per_page: int = 6, page: int = 1) -> tuple[list[Any], int]:
            return [], 0

    class FakeSearch:
        async def search(self, doi: str, *, use_cache: bool = True) -> Any:
            metadata = SimpleNamespace(title=SAMPLE_TITLE, doi=doi, year=2021, journal="Information Sciences", authors=[])
            summary = SimpleNamespace(verified_pdf_count=1)
            return SimpleNamespace(
                metadata=metadata,
                result_state="free_pdf",
                result_state_label="A · 已找到免费 PDF",
                fulltext_discovery=summary,
                pdf_sources=[],
                versions=[],
                source_statuses=[],
                access_options=None,
                warnings=[],
            )

    class FakePdf:
        async def check_pdf(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("should not be called when DOI is matched")

    service = IdentityFulltextService(
        crossref=FakeCrossref(),  # type: ignore[arg-type]
        openalex=FakeOpenALex(),  # type: ignore[arg-type]
        semantic_scholar=None,
        openaire_search=None,
        europepmc=None,
        doaj=None,
        arxiv=None,
        core=None,
        search_service=FakeSearch(),
        pdf_service=FakePdf(),  # type: ignore[arg-type]
    )

    import asyncio

    result = asyncio.run(
        service.discover(
            IdentityDiscoveryRequest(
                title="A novel webpage layout aesthetic evaluation model for quantifying webpage layout design",
                authors=["Hongyan Wan"],
                year=2021,
            )
        )
    )
    assert result["mode"] == "doi_full_discovery"
    assert result["matched_doi"] == SAMPLE_DOI
    assert result["matched_metadata"]["matched_by"] == "Crossref"
    assert result["verified_pdf_count"] == 1


@pytest.mark.anyio
async def test_phase8_aggregator_pending_verification_and_license_category() -> None:
    def pdf_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

    http = HttpClient(timeout=2.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(pdf_handler))
    pdf_service = PdfService(http, check_timeout=1.0, resolve_dns=False)
    aggregator = FullTextAggregator(pdf_service, max_candidates=6, sync_verify_limit=2)

    class FakeSource:
        name = "openalex"
        provider_label = "OpenAlex"

        async def collect(self, doi: str) -> list[RawLocation]:
            return [
                RawLocation(
                    provider="openalex",
                    provider_label="OpenAlex",
                    pdf_url=f"https://example.org/{index}.pdf",
                    version="publishedVersion",
                    host_type="publisher",
                    license="CC BY 4.0",
                )
                for index in range(5)
            ]

    try:
        result = await aggregator.search(SAMPLE_DOI, [FakeSource()], oa_status="gold")
    finally:
        await http.aclose()
    assert result.candidate_count == 5
    assert result.pending_verification_count == 3
    assert result.verified_count == 2
    pending = [c for c in result.candidates if c.verification_status == "unverified"]
    assert len(pending) == 3 and all(c.check_status == "unchecked" for c in pending)
    verified = [c for c in result.candidates if c.is_verified_pdf]
    assert len(verified) == 2
    assert all(c.license_category == "cc_by" and c.is_redistributable is True for c in verified)


from app.config import Settings
from app.database import Base, Database
from app.services.discovery_store import DiscoveryStore
from sqlalchemy import create_engine


def test_phase8_pdf_verify_evidence_and_metric_persistence(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".pdf"):
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        if request.url.host == "api.crossref.org":
            return json_response({"status": "ok", "message": {"DOI": SAMPLE_DOI, "title": [SAMPLE_TITLE]}})
        if request.url.host == "api.openalex.org":
            return json_response(openalex_work(doi=SAMPLE_DOI, title=SAMPLE_TITLE))
        if request.url.host == "api.unpaywall.org":
            return httpx.Response(404)
        return httpx.Response(404)

    client, app = make_test_client(tmp_path, handler)
    with client:
        verify = client.post(
            "/api/pdf/verify",
            json={"url": "https://example.org/good.pdf", "expected_doi": SAMPLE_DOI, "expected_title": SAMPLE_TITLE},
        )
        assert verify.status_code == 200
        data = verify.json()
        assert data["verified"] is True
        assert data["header_checked"] is True
        assert data["eof_checked"] is True
        assert data["dangerous_action_found"] is False
        assert data["blocked_reason"] is None

    db_path = tmp_path / "phase8_metrics.db"
    settings = Settings(app_env="test", database_url=f"sqlite:///{db_path}")
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    store = DiscoveryStore(Database(settings), settings)
    saved = store.save_discovery_sync(
        doi=SAMPLE_DOI,
        title=SAMPLE_TITLE,
        pdf_sources=[],
        versions=[],
        summary={},
        source_statuses=[
            SimpleNamespace(provider="semantic_scholar", status="error", candidates=0, verified=0, duration_ms=123, message="请求频率受限（HTTP 429）"),
            SimpleNamespace(provider="openai", status="ok", candidates=3, verified=1, duration_ms=456, message="ok"),
            SimpleNamespace(provider="core", status="skipped", candidates=0, verified=0, duration_ms=0, message="CORE_API_KEY 未配置"),
        ],
    )
    assert saved["persisted"] is True and saved["metric_events"] == 3
    metrics = store.aggregate_source_metrics_sync(days=30, role="fulltext")
    s2 = metrics["semantic_scholar"]
    assert s2["attempts"] == 1 and s2["errors"] == 1 and s2["rate_limit_count"] == 1
    assert metrics["openai"]["verified_hits"] == 1 and metrics["openai"]["candidates"] == 3
    assert metrics["core"]["skipped"] == 1 and metrics["core"]["attempts"] == 0