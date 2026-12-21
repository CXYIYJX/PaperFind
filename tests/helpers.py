from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.http_client import HttpClient
from app.services.access_control import hash_invitation_code

TEST_INVITATION_CODE = "PF-TEST-TEST-TEST"

SAMPLE_DOI = "10.1016/j.ins.2021.06.071"
SAMPLE_TITLE = "A novel webpage layout aesthetic evaluation model for quantifying webpage layout design"
OA_DOI = "10.1371/journal.pone.0261234"
OA_TITLE = "Expanding the utility of the ROX index among patients with acute hypoxemic respiratory failure"
OA_PDF_URL = "https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0261234&type=printable"
OA_LANDING_URL = "https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0261234"


def _build_test_pdf_bytes() -> bytes:
    """Build a real text-layer PDF used as the shared test fixture.

    Phase 8 round 2 requires PDF identity verification from actual PDF text
    (not just the header). The fixture contains both documented test papers so
    existing mock handlers using ``PDF_BYTES`` can exercise verified paths for
    either SAMPLE_DOI or OA_DOI without weakening production identity rules.
    """

    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    content = "\n".join(
        [
            SAMPLE_TITLE,
            "Authors: Alice Zhang, Bob Li",
            "Journal of Test Research, 2021",
            f"DOI: {SAMPLE_DOI}",
            "",
            OA_TITLE,
            "Authors: Test Author, Second Author",
            "PLOS ONE, 2026",
            f"DOI: {OA_DOI}",
            "",
            "Abstract",
            "This synthetic test PDF fixture is used only by automated tests.",
        ]
    )
    page.insert_textbox(pymupdf.Rect(36, 36, 560, 806), content, fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


PDF_BYTES = _build_test_pdf_bytes()


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "app_env": "test",
        "unpaywall_email": "researcher@example.org",
        "crossref_mailto": "researcher@example.org",
        "openalex_mailto": "researcher@example.org",
        "app_secret_key": "unit-test-secret-key-0123456789",
        "http_timeout": 2.0,
        "pdf_check_timeout": 2.0,
        "upstream_max_retries": 0,
        "rate_limit_per_minute": 100,
        "pdf_rate_limit_per_minute": 100,
        "stats_file": tmp_path / "stats.jsonl",
        "pdf_token_ttl_seconds": 3600,
        "enable_dns_guard": False,
        "fulltext_worker_enabled": False,
    }
    data.update(overrides)
    return Settings(**data)


def make_test_client(
    tmp_path: Path,
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    redis_client: Any | None = None,
    **overrides: Any,
) -> tuple[TestClient, Any]:
    settings = make_settings(tmp_path, **overrides)
    transport = httpx.MockTransport(handler)
    http_client = HttpClient(
        timeout=settings.http_timeout,
        max_retries=0,
        retry_backoff=0,
        transport=transport,
    )
    app = create_app(settings=settings, http_client=http_client, redis_client=redis_client)
    return TestClient(app), app


def ensure_test_invitation(client: TestClient) -> str:
    """Create a reusable test invitation directly in the test database (Phase 6 invite-only auth)."""

    from app.database import Invitation

    deps = client.app.state.deps
    if deps.persistence.enabled:
        with deps.database.session() as session:
            existing = session.query(Invitation).filter(Invitation.code_hash == hash_invitation_code(TEST_INVITATION_CODE)).first()
            if existing is None:
                session.add(
                    Invitation(
                        code_hash=hash_invitation_code(TEST_INVITATION_CODE),
                        code_prefix=TEST_INVITATION_CODE[:8],
                        created_by=None,
                        max_uses=100000,
                        used_count=0,
                        status="active",
                        note="pytest reusable invitation",
                    )
                )
    return TEST_INVITATION_CODE


def json_response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code,
        content=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
    )


def inverted_index(text: str) -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}
    for index, word in enumerate(text.split()):
        result.setdefault(word, []).append(index)
    return result


def crossref_payload(
    *,
    doi: str = SAMPLE_DOI,
    title: str = SAMPLE_TITLE,
    abstract: str | None = None,
    authors: list[dict[str, Any]] | None = None,
    journal: str = "Information Sciences",
    year: int = 2021,
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "DOI": doi,
        "title": [title],
        "author": authors
        if authors is not None
        else [
            {"given": "Hongyan", "family": "Wan", "affiliation": [{"name": "Lanzhou University"}]},
            {"given": "Wanting", "family": "Ji"},
            {"given": "Guoqing", "family": "Wu"},
        ],
        "container-title": [journal],
        "published": {"date-parts": [[year, 10, 1]]},
        "volume": "581",
        "issue": "12",
        "page": "123-145",
        "publisher": "Elsevier BV",
        "URL": f"https://doi.org/{doi}",
    }
    if abstract is not None:
        message["abstract"] = abstract
    return {"status": "ok", "message-type": "work", "message": message}


def openalex_work(
    *,
    doi: str = SAMPLE_DOI,
    title: str = SAMPLE_TITLE,
    is_oa: bool = False,
    oa_status: str = "closed",
    oa_url: str | None = None,
    locations: list[dict[str, Any]] | None = None,
    best_oa_location: dict[str, Any] | None = None,
    abstract_text: str | None = "This paper proposes an aesthetic evaluation model for webpage layouts.",
    journal: str = "Information Sciences",
    year: int = 2021,
) -> dict[str, Any]:
    return {
        "id": "https://openalex.org/W123456789",
        "doi": f"https://doi.org/{doi}",
        "display_name": title,
        "publication_year": year,
        "authorships": [
            {
                "author": {"display_name": "Hongyan Wan"},
                "institutions": [{"display_name": "Lanzhou University"}],
                "raw_affiliation_strings": ["Lanzhou University"],
            },
            {
                "author": {"display_name": "Wanting Ji"},
                "institutions": [],
                "raw_affiliation_strings": [],
            },
        ],
        "primary_location": {
            "landing_page_url": f"https://doi.org/{doi}",
            "pdf_url": None,
            "is_oa": is_oa,
            "version": "publishedVersion",
            "license": None,
            "source": {
                "display_name": journal,
                "type": "journal",
                "host_organization_name": "Elsevier BV",
            },
        },
        "biblio": {"volume": "581", "issue": "12", "first_page": "123", "last_page": "145"},
        "open_access": {"is_oa": is_oa, "oa_status": oa_status, "oa_url": oa_url},
        "best_oa_location": best_oa_location,
        "locations": locations if locations is not None else [],
        "abstract_inverted_index": inverted_index(abstract_text) if abstract_text else None,
    }


def openalex_location(
    *,
    pdf_url: str | None = None,
    landing_page_url: str | None = None,
    is_oa: bool = True,
    version: str = "publishedVersion",
    license: str | None = "https://creativecommons.org/licenses/by/4.0/",
    host_name: str = "PLoS ONE",
    host_type: str = "journal",
) -> dict[str, Any]:
    source = None
    if host_name:
        source = {
            "display_name": host_name,
            "type": host_type,
            "host_organization_name": "Public Library of Science",
        }
    return {
        "pdf_url": pdf_url,
        "landing_page_url": landing_page_url,
        "is_oa": is_oa,
        "version": version,
        "license": license,
        "source": source,
    }


def unpaywall_payload(
    *,
    doi: str = SAMPLE_DOI,
    title: str = SAMPLE_TITLE,
    is_oa: bool = False,
    oa_status: str = "closed",
    locations: list[dict[str, Any]] | None = None,
    best_oa_location: dict[str, Any] | None = None,
    journal: str = "Information Sciences",
    year: int = 2021,
) -> dict[str, Any]:
    return {
        "doi": doi,
        "title": title,
        "journal_name": journal,
        "year": year,
        "publisher": "Elsevier BV",
        "is_oa": is_oa,
        "oa_status": oa_status,
        "best_oa_location": best_oa_location,
        "oa_locations": locations if locations is not None else [],
    }


def unpaywall_location(
    *,
    url_for_pdf: str | None = None,
    url_for_landing_page: str | None = None,
    url: str | None = None,
    host_type: str = "publisher",
    version: str = "publishedVersion",
    license: str | None = "cc-by",
    is_best: bool = True,
) -> dict[str, Any]:
    return {
        "url": url or url_for_pdf or url_for_landing_page,
        "url_for_pdf": url_for_pdf,
        "url_for_landing_page": url_for_landing_page,
        "host_type": host_type,
        "version": version,
        "license": license,
        "is_best": is_best,
    }