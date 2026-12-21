from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.schemas import PdfSource
from app.services.author_profile import AuthorProfileDiscovery
from app.services.discovery_store import DiscoveryStore
from app.services.fulltext.aggregator import FullTextAggregator, build_discovery_summary, build_versions
from app.services.fulltext.base import RawLocation
from app.services.fulltext.figshare_source import FigshareSource
from app.services.fulltext.hal_source import HalSource
from app.services.fulltext.matching import match_paper_identity, normalize_title, title_similarity
from app.services.fulltext.openaire_source import OpenAireSource
from app.services.fulltext.semantic_scholar_source import SemanticScholarSource
from app.services.fulltext.zenodo_source import ZenodoSource
from app.services.http_client import HttpClient
from app.services.pdf_service import PdfService
from app.services.repository_discovery import (
    build_fulltext_source_diagnostics,
    build_repository_registry,
)
from tests.helpers import PDF_BYTES, SAMPLE_DOI


def make_http(handler, *, timeout: float = 2.0) -> HttpClient:
    return HttpClient(timeout=timeout, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))


def make_pdf_service(handler) -> tuple[PdfService, HttpClient]:
    http = make_http(handler)
    return PdfService(http, check_timeout=1.0, resolve_dns=False), http


def test_phase7_matching_priority_and_doi_conflict() -> None:
    assert match_paper_identity(target_doi=SAMPLE_DOI, target_title="A", candidate_doi=SAMPLE_DOI.upper(), candidate_title="different")["status"] == "matched"
    conflict = match_paper_identity(target_doi=SAMPLE_DOI, target_title="A", candidate_doi="10.9999/other", candidate_title="A")
    assert conflict["status"] == "mismatch" and conflict["basis"] == "doi_conflict"
    assert match_paper_identity(target_doi=SAMPLE_DOI, target_title="Attention Is All You Need", candidate_title="attention is all you need!", candidate_authors=["Ashish Vaswani"], target_authors=["Ashish Vaswani"])["status"] == "matched"
    assert normalize_title("Attention: Is All You Need?") == "attention is all you need"
    assert title_similarity("A novel webpage layout aesthetic evaluation model", "A novel webpage layout aesthetic evaluation model for quantifying design") > 0.9
    weak = match_paper_identity(target_doi=SAMPLE_DOI, target_title="Attention Is All You Need", candidate_title="Attention Is All You Need", candidate_authors=["Someone Else"], target_authors=["Ashish Vaswani"])
    assert weak["status"] == "possible"
    related = match_paper_identity(target_doi=SAMPLE_DOI, target_title="Deep Residual Learning for Image Recognition", target_authors=["Kaiming He"], target_year=2016, candidate_title="Deep Residual Learning for Image Recognition", candidate_authors=["Kaiming He"], candidate_year=2016)
    assert related["status"] == "matched" and related["basis"] == "title_exact+author_year"


@pytest.mark.anyio
async def test_phase7_pdf_deep_verification_states() -> None:
    good = lambda request: httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
    service, http = make_pdf_service(good)
    try:
        result = await service.check_pdf("https://example.org/a.pdf", expected_doi=SAMPLE_DOI, expected_title="Sample Paper")
        assert result.verified is True
        assert result.status == "verified_pdf"
        assert result.verification_status == "verified"
        assert result.structure_checked is True and result.has_eof is True
        assert result.file_size == len(PDF_BYTES)
        assert result.identity_status == "match"  # PDF fixture contains the target DOI in its text layer
        assert result.identity_confidence in {"high", "medium"}
        assert result.pdf_text_extracted is True
    finally:
        await http.aclose()

    captcha = lambda request: httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>Verify you are human - captcha</html>")
    service, http = make_pdf_service(captcha)
    try:
        r = await service.check_pdf("https://example.org/b.pdf")
        assert r.status == "blocked" and r.verification_status == "blocked"
    finally:
        await http.aclose()

    broken = lambda request: httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF-1.7\nthis is broken")
    service, http = make_pdf_service(broken)
    try:
        r = await service.check_pdf("https://example.org/c.pdf")
        assert r.status == "invalid_pdf" and r.verification_status == "invalid" and r.verified is False
    finally:
        await http.aclose()

    other_pdf = b"%PDF-1.4\n% DOI: 10.9999/other-paper\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    mismatch = lambda request: httpx.Response(200, headers={"content-type": "application/pdf"}, content=other_pdf)
    service, http = make_pdf_service(mismatch)
    try:
        r = await service.check_pdf("https://example.org/d.pdf", expected_doi=SAMPLE_DOI)
        assert r.status == "mismatch" and r.verification_status == "mismatch"
        assert r.identity_status == "mismatch" and r.verified is False
    finally:
        await http.aclose()

    service, http = make_pdf_service(good)
    try:
        r = await service.check_pdf("https://example.org/e.pdf", license_info="All rights reserved - no reuse")
        assert r.status == "restricted" and r.verification_status == "restricted" and r.verified is False
    finally:
        await http.aclose()


def _orjson(payload, status: int = 200, method: str = "GET") -> httpx.Response:
    return httpx.Response(status, headers={"content-type": "application/json"}, content=json.dumps(payload).encode())


@pytest.mark.anyio
async def test_phase7_new_sources_parse_official_responses() -> None:
    openaire_payload = {
        "response": {
            "results": {
                "result": [
                    {
                        "metadata": {
                            "oaf:entity": {
                                "oaf:result": {
                                    "pid": [{"@classid": "doi", "$": SAMPLE_DOI}],
                                    "title": {"$": "Sample"},
                                    "dateofacceptance": {"$": "2021-01-01"},
                                    "children": {
                                        "instance": [
                                            {
                                                "accessright": {"@classid": "OPEN"},
                                                "hostedby": {"@name": "University Repository"},
                                                "collectedfrom": {"@name": "OpenAIRE"},
                                                "url": {"$": "https://repo.example.org/record/1"},
                                                "webresource": {"url": {"$": "https://repo.example.org/record/1/file.pdf"}},
                                            }
                                        ]
                                    },
                                }
                            }
                        }
                    }
                ]
            }
        }
    }
    s2_payload = {
        "paperId": "abc123",
        "title": "Sample",
        "year": 2021,
        "isOpenAccess": True,
        "externalIds": {"DOI": SAMPLE_DOI},
        "openAccessPdf": {"url": "https://pdf.example.org/sample.pdf", "status": "GREEN"},
    }
    hal_payload = {"response": {"docs": [{"title_s": ["Sample"], "uri_s": "https://hal.science/hal-1", "fileMain_s": "https://hal.science/hal-1/document", "licence_s": "CC-BY", "docType_s": "ART", "structName_s": "CNRS"}]}}
    zenodo_payload = {"hits": {"hits": [{"metadata": {"doi": SAMPLE_DOI, "publication_date": "2021-01-01", "license": {"id": "cc-by-4.0"}, "resource_type": {"type": "publication", "subtype": "preprint"}}, "links": {"self_html": "https://zenodo.org/records/1"}, "files": [{"key": "paper.pdf", "mimetype": "application/pdf", "links": {"self": "https://zenodo.org/records/1/files/paper.pdf"}}]}]}}
    figshare_search = [{"id": 42, "doi": SAMPLE_DOI, "url_public_html": "https://figshare.com/articles/42"}]
    figshare_detail = {"license": {"name": "CC BY 4.0"}, "published_date": "2021-01-01"}
    figshare_files = [{"name": "paper.pdf", "mimetype": "application/pdf", "download_url": "https://figshare.com/ndownloader/files/1"}]

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "api.openaire.eu":
            return _orjson(openaire_payload)
        if host == "api.semanticscholar.org":
            return _orjson(s2_payload)
        if host == "api.archives-ouvertes.fr":
            return _orjson(hal_payload)
        if host == "zenodo.org":
            return _orjson(zenodo_payload)
        if host == "api.figshare.com":
            if request.method == "POST":
                return _orjson(figshare_search)
            if request.url.path.endswith("/files"):
                return _orjson(figshare_files)
            return _orjson(figshare_detail)
        raise AssertionError(f"unexpected {request.url}")

    http = make_http(handler)
    try:
        oa = await OpenAireSource(http).collect(SAMPLE_DOI)
        assert len(oa) == 2 and {x.host_name for x in oa} == {"University Repository"}
        assert any(x.pdf_url == "https://repo.example.org/record/1/file.pdf" for x in oa)
        assert oa[0].source_url == "https://repo.example.org/record/1"
        assert oa[0].match_basis == "openaire_doi_exact"

        s2 = await SemanticScholarSource(http).collect(SAMPLE_DOI)
        assert s2[0].pdf_url == "https://pdf.example.org/sample.pdf"
        assert s2[0].version == "unknown" and "Unknown Version" in (s2[0].version_evidence or "")

        hal = await HalSource(http).collect(SAMPLE_DOI)
        assert hal[0].pdf_url == "https://hal.science/hal-1/document"
        assert hal[0].institution_name == "CNRS"

        zen = await ZenodoSource(http).collect(SAMPLE_DOI)
        assert zen[0].version == "submittedVersion"
        assert zen[0].pdf_url == "https://zenodo.org/records/1/files/paper.pdf"
        assert zen[0].license == "cc-by-4.0"

        fig = await FigshareSource(http).collect(SAMPLE_DOI)
        assert fig[0].pdf_url == "https://figshare.com/ndownloader/files/1"
        assert fig[0].license == "CC BY 4.0"
    finally:
        await http.aclose()


@pytest.mark.anyio
async def test_phase7_aggregator_builds_versions_and_discovery_summary() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

    service, http = make_pdf_service(handler)
    try:
        class Source:
            name = "openaire"
            provider_label = "OpenAIRE"

            async def collect(self, doi: str) -> list[RawLocation]:
                return [
                    RawLocation(provider="unpaywall", provider_label="Unpaywall", host_name="Publisher", host_type="publisher", version="publishedVersion", license="cc-by", pdf_url="https://example.org/vor.pdf", source_url="https://doi.org/10.1/a", is_best=True, match_basis="doi"),
                    RawLocation(provider="openaire", provider_label="OpenAIRE", host_name="University Repo", host_type="repository", version="acceptedVersion", license="cc-by", pdf_url="https://example.org/am.pdf", source_url="https://repo.example.org/1", repository_name="University Repo", institution_name="Example University", match_basis="openaire_doi_exact", identity_status="source_match"),
                    RawLocation(provider="arxiv", provider_label="arXiv", host_name="arXiv", host_type="repository", version="submittedVersion", pdf_url="https://example.org/pre.pdf", source_url="https://arxiv.org/abs/1234"),
                ]

        aggregator = FullTextAggregator(service)
        result = await aggregator.search(SAMPLE_DOI, [Source()], oa_status="green", title="Sample Paper")
    finally:
        await http.aclose()
    assert result.verified_count == 3
    types = {c.version_type for c in result.candidates}
    assert types == {"published_pdf", "accepted_manuscript", "preprint"}
    assert all(c.is_verified_pdf and c.is_downloadable and c.verification_status == "verified" for c in result.candidates)
    assert all(c.paper_id == f"doi:{SAMPLE_DOI}" for c in result.candidates)
    assert all(c.source_url for c in result.candidates)
    assert next(c for c in result.candidates if c.provider == "openaire").institution_name == "Example University"
    versions = build_versions(result.candidates)
    assert len(versions) == 3
    assert [v["version_type"] for v in versions] == ["published_pdf", "accepted_manuscript", "preprint"]
    summary = build_discovery_summary(paper_id=f"doi:{SAMPLE_DOI}", candidates=result.candidates, last_updated_at="2026-01-01T00:00:00Z")
    assert summary["total_versions"] == 3 and summary["verified_pdf_count"] == 3 and summary["candidate_count"] == 3


@pytest.mark.anyio
async def test_phase7_author_profile_discovery_from_openalex_and_orcid() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.openalex.org":
            return _orjson({"id": "https://openalex.org/A123", "display_name": "Alice Researcher", "orcid": "https://orcid.org/0000-0002-1234-5678", "last_known_institutions": [{"display_name": "Example University"}]})
        if request.url.host == "pub.orcid.org":
            return _orjson({"person": {"researcher-urls": {"researcher-url": [{"url": {"value": "https://alice.example.org/"}}]}}})
        raise AssertionError(str(request.url))

    http = make_http(handler)
    work = {"authorships": [{"author": {"id": "https://openalex.org/A123", "display_name": "Alice Researcher", "orcid": "https://orcid.org/0000-0002-1234-5678"}, "institutions": [{"display_name": "Example University"}]}]}
    try:
        profiles = await AuthorProfileDiscovery(http).discover(doi=SAMPLE_DOI, openalex_work=work, authors=[])
    finally:
        await http.aclose()
    assert len(profiles) == 1
    p = profiles[0]
    assert p["homepage_url"] == "https://alice.example.org/"
    assert p["profile_url"] == "https://openalex.org/authors/A123"
    assert p["verified"] is True and p["orcid"] == "0000-0002-1234-5678"
    assert p["institution"] == "Example University"


def test_phase7_repository_registry_and_diagnostics() -> None:
    settings = SimpleNamespace(
        openaire_enabled=True,
        core_api_key=None,
        openalex_api_key=None,
        semantic_scholar_enabled=True,
        semantic_scholar_api_key=None,
        hal_enabled=True,
        zenodo_enabled=True,
        figshare_enabled=True,
        unpaywall_email="test@example.org",
    )
    registry = {r["name"]: r for r in build_repository_registry(settings)}
    assert registry["CORE"]["requires_key"] is True and registry["CORE"]["api_key_configured"] is False
    assert registry["BASE"]["source_type"] == "manual" and registry["BASE"]["enabled"] is False
    assert registry["SSRN"]["source_type"] == "manual"
    assert registry["DSpace@MIT（OAI-PMH 示例）"]["source_type"] == "oai"

    metrics = {"openaire": {"attempts": 4, "errors": 0, "verified_hits": 3, "candidates": 12, "candidate_searches": 3, "average_duration_ms": 321.5}, "core": {"attempts": 4, "skipped": 4, "candidates": 0}, "figshare": {"attempts": 2, "errors": 2, "candidates": 0}}
    diags = {d["source_key"]: d for d in build_fulltext_source_diagnostics(settings, metrics, [])}
    assert diags["core"]["request_status"] == "not_configured" and diags["core"]["api_key_configured"] is False
    assert diags["core"]["verified_pdf_count"] is None  # skipped is never zero hits
    assert diags["core"]["attempts"] is None and diags["core"]["skipped_attempts"] == 4
    assert diags["core"]["candidates"] is None and diags["core"]["matched_papers"] is None
    assert diags["openaire"]["request_status"] == "normal" and diags["openaire"]["verified_pdf_count"] == 3
    assert diags["openaire"]["candidates"] == 12 and diags["openaire"]["matched_papers"] == 3
    assert diags["semantic_scholar"]["request_status"] == "configured_untested"
    assert diags["base"]["request_status"] == "manual_only"
    assert diags["figshare"]["request_status"] == "request_failed"
    # Configured-but-untested must not be reported as normal.
    assert all(d["request_status"] != "normal" for d in diags.values() if d["attempts"] is None and not d["manual_only"])


def test_phase7_discovery_store_and_alembic_migration(tmp_path: Path, monkeypatch) -> None:
    from alembic import command
    from alembic.config import Config

    db_file = tmp_path / "phase7.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = Config("alembic.ini")
    config.set_main_option("script_location", "alembic")
    command.upgrade(config, "head")
    command.upgrade(config, "head")

    from app.database import Database
    from tests.helpers import make_settings

    settings = make_settings(tmp_path, database_url=f"sqlite:///{db_file}")
    database = Database(settings)
    store = DiscoveryStore(database, settings)
    candidates = [
        PdfSource(
            provider="openaire",
            provider_label="OpenAIRE",
            source_name="OpenAIRE",
            source_url="https://repo.example.org/1",
            pdf_url="https://repo.example.org/1.pdf",
            paper_id=f"doi:{SAMPLE_DOI}",
            version="acceptedVersion",
            version_label="作者接受稿",
            version_type="accepted_manuscript",
            version_type_label="作者接收稿（Accepted Manuscript）",
            version_evidence="OpenAIRE instance",
            license="cc-by",
            is_open_access=True,
            is_downloadable=True,
            is_verified_pdf=True,
            verification_status="verified",
            verification_status_label="已验证 PDF",
            identity_status="match",
            identity_match_basis="doi",
            direct_access=True,
            check_status="verified_pdf",
            last_checked_at="2026-01-01T00:00:00Z",
        )
    ]
    versions = build_versions(candidates)
    summary = build_discovery_summary(paper_id=f"doi:{SAMPLE_DOI}", candidates=candidates, last_updated_at="2026-01-01T00:00:00Z")
    saved = store.save_discovery_sync(doi=SAMPLE_DOI, title="Sample", pdf_sources=candidates, versions=versions, summary=summary, repository_logs=[{"repository_name": "OpenAIRE", "candidates": 1, "matched": 1, "verified": 1, "status": "ok"}], author_profiles=[{"author_name": "Alice", "author_key": "A1", "profile_url": "https://openalex.org/authors/A1", "source_name": "OpenAlex", "verified": True}])
    assert saved["persisted"] is True and saved["sources"] == 1 and saved["versions"] == 1 and saved["version_files"] == 1
    stored = store.get_paper_discovery_sync(SAMPLE_DOI)
    assert stored["sources"][0]["source_name"] == "OpenAIRE"
    assert stored["sources"][0]["is_verified_pdf"] is True
    assert stored["versions"][0]["version_type"] == "accepted_manuscript"
    assert len(stored["versions"][0]["files"]) == 1
    assert stored["author_profiles"][0]["homepage_url"] is None
    assert stored["repository_logs"][0]["repository_name"] == "OpenAIRE"
    stats = store.stats_sync()
    assert stats["paper_fulltext_sources"] == 1 and stats["paper_versions"] == 1 and stats["fulltext_verification_records"] == 1
    assert store.seed_repository_sources_sync(build_repository_registry(SimpleNamespace(openaire_enabled=True, core_api_key=None, openalex_api_key=None, semantic_scholar_enabled=True, semantic_scholar_api_key=None, hal_enabled=True, zenodo_enabled=True, figshare_enabled=True, unpaywall_email="x@example.org"))) == 17
    assert len(store.list_repository_sources_sync()) == 17
    database.dispose()


def test_phase7_author_homepages_filter_social_networks() -> None:
    record = {
        "person": {
            "researcher-urls": {
                "researcher-url": [
                    {"url": {"value": "https://twitter.com/researcher"}},
                    {"url": {"value": "https://www.linkedin.com/in/researcher"}},
                    {"url": {"value": "https://scholar.example.edu/people/researcher"}},
                    {"url": {"value": "https://orcid.org/0000-0002-1234-5678"}},
                ]
            }
        }
    }
    urls = AuthorProfileDiscovery._orcid_homepages(record)
    assert urls == ["https://scholar.example.edu/people/researcher", "https://orcid.org/0000-0002-1234-5678"]