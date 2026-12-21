from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.errors import UpstreamError
from app.services.http_client import HttpClient
from app.services.metadata_diagnostics import (
    METADATA_SOURCE_KEYS,
    build_metadata_source_diagnostics,
)
from app.services.metadata_sources import SemanticScholarSearchService
from tests.helpers import (
    SAMPLE_TITLE,
    crossref_payload,
    json_response,
    make_test_client,
    openalex_work,
)


def test_followup_metadata_source_diagnostics_mapping() -> None:
    settings = SimpleNamespace(
        core_api_key=None,
        openalex_api_key=None,
        semantic_scholar_api_key=None,
        semantic_scholar_enabled=True,
        openaire_search_enabled=True,
        europepmc_search_enabled=True,
        doaj_enabled=True,
    )
    persistent = {
        "crossref": {
            "attempts": 3,
            "errors": 1,
            "timeout_count": 0,
            "rate_limit_count": 1,
            "candidates": 90,
            "matched_total": 12,
            "average_duration_ms": 1200.0,
            "last_checked_at": "2026-12-21T10:00:00+00:00",
            "last_error": "HTTP 429",
        },
        "openalex": {
            "attempts": 2,
            "errors": 0,
            "candidates": 60,
            "matched_total": 8,
            "average_duration_ms": 500.0,
        },
        "core": {"attempts": 0, "skipped": 4, "candidates": 0},
        "semantic_scholar": {
            "attempts": 4,
            "errors": 4,
            "rate_limit_count": 4,
            "candidates": 0,
            "matched_total": 0,
        },
        # Pollution from old advanced-search events must never be presented as metadata sources.
        "biorxiv": {"attempts": 1, "candidates": 0},
        "pmc": {"attempts": 1, "candidates": 0},
        "unpaywall": {"attempts": 1, "candidates": 0},
        "openalex_content": {"attempts": 1, "candidates": 0},
    }
    diags = {item["source_key"]: item for item in build_metadata_source_diagnostics(settings, persistent)}
    assert set(diags) == METADATA_SOURCE_KEYS
    assert "biorxiv" not in diags and "pmc" not in diags and "unpaywall" not in diags
    assert diags["crossref"]["status"] == "degraded"
    assert diags["crossref"]["candidates"] == 90 and diags["crossref"]["matched_papers"] == 12
    assert diags["crossref"]["rate_limit_count"] == 1
    assert diags["openalex"]["status"] == "normal" and diags["openalex"]["matched_papers"] == 8
    assert diags["openalex"]["api_key_configured"] is False  # metadata does not require the optional key
    assert diags["core"]["status"] == "not_configured"
    assert diags["core"]["candidates"] is None and diags["core"]["matched_papers"] is None
    assert diags["core"]["attempts"] is None and diags["core"]["skipped_attempts"] == 4
    assert diags["semantic_scholar"]["status"] == "request_failed"
    assert diags["semantic_scholar"]["attempts"] == 4 and diags["semantic_scholar"]["rate_limit_count"] == 4
    assert diags["doaj"]["status"] == "configured_untested"
    assert diags["doaj"]["candidates"] is None and diags["doaj"]["matched_papers"] is None


def _s2_http(handler: Any) -> HttpClient:
    return HttpClient(timeout=5.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))


def test_followup_semantic_scholar_cooldown_and_no_retry_after_long_wait() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "30"}, content=b"rate limited")

    service = SemanticScholarSearchService(
        _s2_http(handler),
        min_interval_seconds=0.01,
        max_retries=1,
        backoff_seconds=1.0,
        timeout_seconds=5.0,
    )
    import asyncio

    with pytest.raises(UpstreamError) as first:
        asyncio.run(service.search_works("test query", mode="title", limit=5))
    assert "429" in str(first.value) and "冷却" in str(first.value)
    assert calls == 1 and service.rate_limit_count == 1 and service.cooldown_count == 1
    started = time.monotonic()
    with pytest.raises(UpstreamError) as second:
        asyncio.run(service.search_works("test query", mode="title", limit=5))
    # Cooling-down calls fail fast without hitting the upstream again.
    assert calls == 1 and time.monotonic() - started < 0.8
    assert "冷却" in str(second.value)


def test_followup_semantic_scholar_success_cache() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return json_response(
            {
                "total": 1,
                "data": [
                    {
                        "title": "Cached S2 Paper",
                        "authors": [{"name": "Alice"}],
                        "year": 2024,
                        "externalIds": {"DOI": "10.1000/s2.cached"},
                        "openAccessPdf": {"url": "https://example.org/cached.pdf"},
                    }
                ],
            }
        )

    class MemoryCache:
        def __init__(self) -> None:
            self.data: dict[str, Any] = {}

        async def get_json(self, key: str) -> Any | None:
            return self.data.get(key)

        async def set_json(self, key: str, value: Any, ttl_seconds: int) -> bool:
            self.data[key] = value
            return True

    cache = MemoryCache()
    service = SemanticScholarSearchService(
        _s2_http(handler),
        cache=cache,
        min_interval_seconds=0.01,
        max_retries=0,
        timeout_seconds=5.0,
    )
    first_records, first_total = __import__("asyncio").run(
        service.search_works("Cached S2 Paper", mode="title", limit=5)
    )
    second_records, second_total = __import__("asyncio").run(
        service.search_works("Cached S2 Paper", mode="title", limit=5)
    )
    assert calls == 1
    assert first_total == second_total == 1
    assert len(first_records) == len(second_records) == 1
    assert second_records[0].title == "Cached S2 Paper" and second_records[0].doi == "10.1000/s2.cached"
    assert service.cache_hits == 1


def test_followup_multi_diagnostics_match_and_unique(tmp_path, monkeypatch) -> None:
    from alembic import command
    from alembic.config import Config

    db_file = tmp_path / "followup.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = Config("alembic.ini")
    config.set_main_option("script_location", "alembic")
    command.upgrade(config, "head")
    shared_doi = "10.1000/followup.shared"
    openalex_only_doi = "10.1000/followup.oa"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org" and request.url.path.rstrip("/") == "/works":
            item = crossref_payload(doi=shared_doi, title=SAMPLE_TITLE, authors=[{"given": "A", "family": "Author"}], journal="J", year=2024)["message"]
            return json_response({"status": "ok", "message-type": "work-list", "message": {"total-results": 1, "items": [item]}})
        if request.url.host == "api.openalex.org" and request.url.path.rstrip("/") == "/works":
            work1 = openalex_work(doi=shared_doi, title=SAMPLE_TITLE, journal="J", year=2024)
            work2 = openalex_work(doi=openalex_only_doi, title="OpenAlex Exclusive Followup Paper", journal="J", year=2024)
            return json_response({"meta": {"count": 2}, "results": [work1, work2]})
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return json_response({"esearchresult": {"count": "0", "idlist": []}})
        return httpx.Response(503)

    client, _app = make_test_client(tmp_path, handler, database_url=f"sqlite:///{db_file}")
    with client:
        response = client.get(
            "/api/search/multi",
            params={"mode": "title", "q": SAMPLE_TITLE, "page_size": 10},
        )
        assert response.status_code == 200
        payload = response.json()
        diags = {d["provider"]: d for d in payload["source_diagnostics"]}
        # Crossref contributed 1 record merged with OpenAlex: matched=1, unique_papers=0.
        assert diags["crossref"]["fetched"] == 1
        assert diags["crossref"]["matched"] == 1 and diags["crossref"]["matched_papers"] == 1
        assert diags["crossref"]["unique_papers"] == 0
        # OpenAlex returned 2, one shared + one exclusive -> matched=2, unique_papers=1.
        assert diags["openalex"]["fetched"] == 2
        assert diags["openalex"]["matched"] == 2 and diags["openalex"]["unique_papers"] == 1
        assert diags["core"]["status"] == "not_configured" and diags["core"]["used_in_search"] is False
        # arXiv/S2/OpenAIRE/EuropePMC/DOAJ were attempted and failed with 503 -> isolated errors.
        for key in ("arxiv", "semantic_scholar", "openaire", "europepmc", "doaj"):
            assert key in diags and diags[key]["used_in_search"] is True
            assert diags[key]["matched"] is None and diags[key]["status"] == "error"

        status = client.get("/api/sources/status")
        assert status.status_code == 200
        status_data = status.json()
        metadata_diags = {d["source_key"]: d for d in status_data["metadata_source_diagnostics"]}
        assert set(metadata_diags) == METADATA_SOURCE_KEYS
        # Persisted metadata diagnostics must not contain full-text-only config entries.
        for forbidden in ("biorxiv", "pmc", "unpaywall", "openalex_content"):
            assert forbidden not in metadata_diags
        assert metadata_diags["openalex"]["attempts"] == 1
        assert metadata_diags["openalex"]["candidates"] == 2
        assert metadata_diags["openalex"]["matched_papers"] == 2
        assert metadata_diags["core"]["status"] == "not_configured"
        # Cache hit on the same search must not inflate persisted attempt counters.
        client.get("/api/search/multi", params={"mode": "title", "q": SAMPLE_TITLE, "page_size": 10})
        status2 = client.get("/api/sources/status").json()
        openalex_diag2 = next(d for d in status2["metadata_source_diagnostics"] if d["source_key"] == "openalex")
        assert openalex_diag2["attempts"] == 1


def test_followup_advanced_search_includes_new_metadata_sources(tmp_path, monkeypatch) -> None:
    from alembic import command
    from alembic.config import Config

    db_file = tmp_path / "followup_advanced.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = Config("alembic.ini")
    config.set_main_option("script_location", "alembic")
    command.upgrade(config, "head")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.crossref.org":
            return json_response({"status": "ok", "message-type": "work-list", "message": {"total-results": 0, "items": []}})
        if request.url.host == "api.openalex.org":
            return json_response({"meta": {"count": 0}, "results": []})
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            return json_response({"esearchresult": {"count": "0", "idlist": []}})
        if request.url.host == "export.arxiv.org":
            return httpx.Response(200, content=b"<feed xmlns='http://www.w3.org/2005/Atom'></feed>", headers={"content-type": "application/atom+xml"})
        if request.url.host == "api.semanticscholar.org":
            return json_response({"total": 0, "data": []})
        if request.url.host == "api.openaire.eu":
            return json_response({"response": {"header": {"total": {"$": "0"}}, "results": {"result": []}}})
        if request.url.host == "www.ebi.ac.uk":
            return json_response({"hitCount": 0, "resultList": {"result": []}})
        if request.url.host == "doaj.org":
            return json_response({"total": 0, "results": []})
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler, database_url=f"sqlite:///{db_file}")
    with client:
        response = client.post(
            "/api/search/advanced",
            json={
                "conditions": [{"field": "title", "value": "Global Followup Advanced", "operator": "AND", "match": "contains"}],
                "page": 1,
                "page_size": 10,
            },
        )
        assert response.status_code == 200
        payload = response.json()
        used = {d["provider"] for d in payload["source_diagnostics"] if d.get("used_in_search")}
        # All configured metadata adapters were actually called for this title seed.
        assert {"crossref", "openalex", "pubmed", "arxiv", "semantic_scholar", "openaire", "europepmc", "doaj"}.issubset(used)
        assert any(d["provider"] == "core" and d["status"] == "skipped" for d in payload["source_diagnostics"])
        # Persisted metadata diagnostics stay clean after advanced search.
        status = client.get("/api/sources/status").json()
        keys = {d["source_key"] for d in status["metadata_source_diagnostics"]}
        assert "biorxiv" not in keys and "unpaywall" not in keys and "openalex_content" not in keys
        assert "semantic_scholar" in keys and "openaire" in keys and "doaj" in keys