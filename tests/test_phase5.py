from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fakeredis.aioredis
import httpx
import pymupdf
import pytest

from app.config import Settings
from app.database import Base, Paper
from app.services.ai_service import AIService
from app.services.fulltext_search import tokenize_fulltext_query
from app.services.pdf_extractor import extract_pdf_document
from app.services.phase5_store import Phase5Store
from tests.helpers import (
    crossref_payload,
    json_response,
    make_settings,
    make_test_client,
    openalex_location,
    openalex_work,
    unpaywall_location,
    unpaywall_payload,
)

TEST_DOI = "10.5555/widget.2024"
TEST_DOI_2 = "10.5555/widget.2025"
PDF_URL = "https://example.org/widget.pdf"
PDF_URL_2 = "https://example.org/widget2.pdf"
BAD_URL = "https://example.org/bad.pdf"


def make_pdf_bytes(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        y = 60
        for line in text.split("\n"):
            page.insert_text((50, y), line[:100], fontsize=10)
            y += 16
    data = doc.tobytes()
    doc.close()
    return data


def widget_pdf_bytes(topic: str = "adaptive widget layout", outcome: str = "satisfaction") -> bytes:
    return make_pdf_bytes(
        [
            f"A Study of Widget Layout Evaluation\nAlice Smith, Bob Lee\nAbstract\nThis study investigates whether {topic} improves {outcome}. We evaluate 120 participants using a controlled experiment. Results show that adaptive layouts improve {outcome} by 24 percent.",
            "Keywords: widget layout; user satisfaction; adaptive design\n1. Introduction\nPrior work has studied static interfaces, but adaptive layout remains underexplored. We investigate the effect of adaptive widget layout on satisfaction.",
            "2. Methods\nWe conducted a randomized experiment with 120 participants. The study design used a between-subjects procedure with two conditions.",
            "3. Results\nResults show that adaptive layout significantly improved satisfaction (p < 0.01). The benchmark dataset included 120 participant records.",
            "4. Discussion\n5. Conclusion\nAdaptive widget layouts improve satisfaction in our experiment.",
            "Limitations\nLimitations include a small sample size and single task setting. Future work should test longitudinal use in real applications.",
            "References\n[1] Smith, A. Prior work on interfaces. 2020.",
        ]
    )


def range_response(request: httpx.Request, data: bytes) -> httpx.Response:
    rng = request.headers.get("range")
    if rng and rng.startswith("bytes="):
        try:
            start_s, end_s = rng.replace("bytes=", "").split("-", 1)
            start = int(start_s or 0)
            end = int(end_s) if end_s else len(data) - 1
            end = min(end, len(data) - 1)
            chunk = data[start : end + 1]
            return httpx.Response(
                206,
                content=chunk,
                headers={
                    "content-type": "application/pdf",
                    "content-range": f"bytes {start}-{end}/{len(data)}",
                    "accept-ranges": "bytes",
                    "content-length": str(len(chunk)),
                },
            )
        except Exception:
            pass
    return httpx.Response(
        200,
        content=data,
        headers={"content-type": "application/pdf", "accept-ranges": "bytes", "content-length": str(len(data))},
    )


def pdf_handler(pdf_by_url: dict[str, bytes], requests_log: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if requests_log is not None:
            requests_log.append(request)
        host = (request.url.host or "").lower()
        url = str(request.url)
        if host == "api.crossref.org":
            doi = TEST_DOI
            if TEST_DOI_2 in url:
                doi = TEST_DOI_2
            return json_response(
                crossref_payload(
                    doi=doi,
                    title="A Study of Widget Layout Evaluation",
                    journal="Test Journal",
                    year=2024,
                    authors=[
                        {"given": "Alice", "family": "Smith"},
                        {"given": "Bob", "family": "Lee"},
                    ],
                )
            )
        if host == "api.openalex.org":
            doi = TEST_DOI_2 if TEST_DOI_2 in url else TEST_DOI
            pdf_url = PDF_URL_2 if doi == TEST_DOI_2 else PDF_URL
            location = openalex_location(pdf_url=pdf_url, landing_page_url=f"https://example.org/landing/{doi}")
            return json_response(
                openalex_work(
                    doi=doi,
                    title="A Study of Widget Layout Evaluation",
                    is_oa=True,
                    oa_status="gold",
                    oa_url=pdf_url,
                    locations=[location],
                    best_oa_location=location,
                )
            )
        if host == "api.unpaywall.org":
            doi = TEST_DOI_2 if TEST_DOI_2 in url else TEST_DOI
            pdf_url = PDF_URL_2 if doi == TEST_DOI_2 else PDF_URL
            location = unpaywall_location(url_for_pdf=pdf_url, url_for_landing_page=f"https://example.org/landing/{doi}")
            return json_response(
                unpaywall_payload(
                    doi=doi, title="A Study of Widget Layout Evaluation", is_oa=True, oa_status="gold",
                    locations=[location], best_oa_location=location,
                )
            )
        if host == "example.org":
            if url in pdf_by_url:
                return range_response(request, pdf_by_url[url])
            return httpx.Response(404)
        return httpx.Response(404)

    return handler


def init_db(tmp_path: Path) -> str:
    from sqlalchemy import create_engine

    url = f"sqlite:///{(tmp_path / 'phase5.db').as_posix()}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    return url


def add_paper(app: Any, *, doi: str, title: str, year: int = 2024, abstract: str | None = None) -> int:
    with app.state.deps.database.session() as session:
        paper = Paper(
            doi=doi.lower(),
            title=title,
            authors_json=[{"name": "Alice Smith"}, {"name": "Bob Lee"}],
            journal="Test Journal",
            year=year,
            abstract=abstract or "This study investigates adaptive widget layouts and user satisfaction.",
            is_oa=True,
            oa_status="gold",
            document_type="journal-article",
        )
        session.add(paper)
        session.flush()
        return paper.id


def register(client: httpx.Client, email: str, password: str = "phase5-pass-123") -> httpx.Response:
    import re as _re

    from tests.helpers import ensure_test_invitation

    code = ensure_test_invitation(client)
    username = "user_" + _re.sub(r"[^A-Za-z0-9_]", "_", email.split("@")[0].lower())[:30]
    return client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": "Phase5 User",
            "username": username,
            "invitation_code": code,
        },
    )


def make_p5_client(tmp_path: Path, handler, *, worker: bool = False, **overrides: Any):
    url = init_db(tmp_path)
    client, app = make_test_client(
        tmp_path,
        handler,
        database_url=url,
        redis_client=fakeredis.aioredis.FakeRedis(decode_responses=True),
        fulltext_worker_enabled=worker,
        fulltext_worker_poll_seconds=0.2,
        **overrides,
    )
    return client, app


# ---------------------------------------------------------------------------
# Migration + extractor
# ---------------------------------------------------------------------------


def test_phase5_migration_preserves_phase4_data_and_is_repeatable(tmp_path: Path, monkeypatch) -> None:
    import sqlite3

    from alembic import command
    from alembic.config import Config

    db_file = tmp_path / "p5_migrate.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    config = Config("alembic.ini")
    config.set_main_option("script_location", "alembic")
    command.upgrade(config, "0001_phase4")
    con = sqlite3.connect(db_file)
    try:
        con.execute(
            "INSERT INTO users(email,password_hash,display_name,is_active,created_at,updated_at) VALUES ('keep@example.com','hash','Keep',1,'2026-12-21','2026-12-21')"
        )
        con.execute(
            "INSERT INTO papers(doi,title,authors_json,is_oa,created_at,updated_at) VALUES ('10.5555/keep','Keep Paper','[]',1,'2026-12-21','2026-12-21')"
        )
        con.commit()
    finally:
        con.close()
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    con = sqlite3.connect(db_file)
    try:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {"paper_fulltexts", "paper_pages", "paper_sections", "paper_chunks", "fulltext_jobs", "reading_progress", "paper_analyses"}
        assert expected.issubset(tables)
        assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0005_phase8"
        assert con.execute("SELECT email FROM users").fetchone()[0] == "keep@example.com"
        assert con.execute("SELECT title FROM papers").fetchone()[0] == "Keep Paper"
    finally:
        con.close()


def test_pdf_extractor_parses_real_structure_and_flags_scanned_pdf() -> None:
    result = extract_pdf_document(widget_pdf_bytes(), max_pages=50)
    assert result.status == "ready"
    assert result.page_count == 7
    assert result.has_text_layer is True
    assert result.ocr_status == "not_required"
    assert result.char_count > 300
    assert len(result.sections) >= 6
    types = {s["section_type"] for s in result.sections}
    assert {"abstract", "keywords", "introduction", "methods", "results", "conclusion", "limitations", "references"}.issubset(types)
    for sec in result.sections:
        assert sec["section_name"] and sec["section_text"]
        assert sec["start_page"] >= 1 and sec["end_page"] >= sec["start_page"]
        assert sec["extraction_method"] and sec["confidence"] > 0
    fields = result.structured
    assert fields["abstract"]["status"] == "extracted"
    assert fields["abstract"]["pages"] == [1]
    assert fields["keywords"]["status"] == "extracted"
    assert "widget layout" in fields["keywords"]["value"]
    assert fields["research_question"]["status"] == "extracted"
    assert fields["methods"]["status"] == "extracted"
    assert fields["results"]["status"] == "extracted"
    assert fields["limitations"]["status"] == "extracted"
    assert fields["future_work"]["status"] == "extracted"
    assert fields["references"]["status"] == "extracted"
    assert fields["discussion"]["status"] in {"extracted", "not_identified"}
    # Unknown fields stay "未识别" instead of being fabricated.
    result_no_refs = extract_pdf_document(make_pdf_bytes(["Abstract\nA short abstract with enough characters to be a real text layer for testing."]))
    assert result_no_refs.structured["methods"]["status"] == "not_identified"
    assert result_no_refs.structured["methods"]["value"] == "未识别"
    # Chunks keep page ranges and section labels.
    assert result.chunks and all(c["page_start"] >= 1 and c["page_end"] >= c["page_start"] for c in result.chunks)
    # Scanned/no-text-layer PDF is explicitly flagged as needing OCR, not "ready".
    scanned = extract_pdf_document(make_pdf_bytes([""]))
    assert scanned.status == "needs_ocr"
    assert scanned.ocr_status == "needed"
    assert scanned.has_text_layer is False
    assert "OCR" in (scanned.error_message or "")
    # Non-PDF bytes fail clearly.
    invalid = extract_pdf_document(b"<html>not a pdf</html>")
    assert invalid.status == "failed"
    assert "PDF" in (invalid.error_message or "")


def test_chinese_fulltext_tokenizer_uses_bigrams() -> None:
    tokens = tokenize_fulltext_query("深度学习 页面布局评价")
    assert "深度" in tokens and "学习" in tokens
    assert "页面" in tokens and "布局" in tokens and "评价" in tokens
    assert tokenize_fulltext_query("ROX index") == ["rox", "index"]
    assert tokenize_fulltext_query("!!!") == []


# ---------------------------------------------------------------------------
# Queue + persistence + fulltext search
# ---------------------------------------------------------------------------


def test_fulltext_queue_processes_pdf_and_fulltext_search_works(tmp_path: Path) -> None:
    pdf_bytes = widget_pdf_bytes()
    seen: list[httpx.Request] = []
    client, app = make_p5_client(tmp_path, pdf_handler({PDF_URL: pdf_bytes}, seen))
    with client:
        paper_id = add_paper(app, doi=TEST_DOI, title="A Study of Widget Layout Evaluation")
        assert register(client, "ft@example.com").status_code == 200
        token = app.state.deps.signer.sign(PDF_URL)
        res = client.post(f"/api/papers/{paper_id}/fulltext/process", json={"token": token})
        assert res.status_code == 200
        job = res.json()["job"]
        assert job["status"] == "queued"
        # Duplicate active job is deduplicated.
        dup = client.post(f"/api/papers/{paper_id}/fulltext/process", json={"token": token})
        assert dup.json()["deduplicated"] is True
        assert dup.json()["job"]["id"] == job["id"]
        assert client.portal.call(app.state.deps.fulltext_queue.process_next_job) is True
        processed = client.get(f"/api/fulltext/jobs/{job['id']}").json()
        assert processed["status"] == "succeeded", processed
        assert processed["progress"] == 100
        assert processed["attempts"] == 1
        status_data = client.get(f"/api/papers/{paper_id}/fulltext/status").json()
        assert status_data["ready"] is True
        assert status_data["fulltext"]["page_count"] == 7
        assert status_data["fulltext"]["status"] == "ready"
        bundle = client.get(f"/api/papers/{paper_id}/fulltext").json()
        assert len(bundle["sections"]) >= 6
        assert bundle["chunks_count"] >= 6
        assert bundle["fulltext"]["structured"]["abstract"]["status"] == "extracted"
        # Reuse already processed version without duplicate parse.
        again = client.post(f"/api/papers/{paper_id}/fulltext/process", json={"token": token}).json()
        assert again["already_processed"] is True
        assert again["job"]["status"] == "succeeded"
        # Persisted pages/chunks in DB
        chunks = app.state.deps.phase5_store.get_chunks_sync(paper_id)
        assert chunks and any("adaptive widget layout" in c["text"] for c in chunks)
        # Fulltext search with keyword -> page hit + section + snippet
        hit = client.get("/api/fulltext/search", params={"q": "randomized experiment", "page_size": 10}).json()
        assert hit["scope"] == "fulltext"
        assert hit["total"] >= 1
        first = hit["results"][0]
        assert first["paper_id"] == paper_id
        assert first["page_number"] == 3
        assert first["section_name"] in {"2. Methods", "Methods", "正文"}
        assert "randomized experiment" in first["snippet"].lower()
        assert first["reader_url"].startswith(f"/reader/{paper_id}?page=3")
        assert hit["coverage"]["indexed_papers"] == 1
        assert hit["coverage"]["searched_fulltext"] is True
        assert hit["coverage"]["total_is_index_corpus_count"] is True
        # Metadata-only scope must be marked as not searching full text.
        meta = client.get("/api/fulltext/search", params={"q": "Widget Layout", "scope": "metadata"}).json()
        assert meta["scope"] == "metadata"
        assert meta["results"] and meta["results"][0]["result_scope"] == "metadata_only"
        assert meta["results"][0]["searched_fulltext"] is False
        assert meta["results"][0]["fulltext_status"] == "ready"
        assert "未搜索正文" in meta["results"][0]["scope_note"]
        # favorites_only requires login and filters to favorites.
        assert client.get("/api/fulltext/search", params={"q": "widget", "favorites_only": "true"}).status_code == 200
        client.post("/api/auth/logout")
        anon = client.get("/api/fulltext/search", params={"q": "widget", "favorites_only": "true"})
        assert anon.status_code == 401
        assert register(client, "fav@example.com").status_code == 200
        client.post("/api/library/favorites", json={"doi": TEST_DOI})
        fav_search = client.get("/api/fulltext/search", params={"q": "randomized experiment", "favorites_only": "true"}).json()
        assert fav_search["total"] >= 1
        # Filtering by section and year works; filtered-out section returns no hit.
        filtered = client.get("/api/fulltext/search", params={"q": "randomized experiment", "section": "methods", "year_from": 2024, "year_to": 2024}).json()
        assert filtered["total"] >= 1
        excluded = client.get("/api/fulltext/search", params={"q": "randomized experiment", "section": "references"}).json()
        assert excluded["total"] == 0
        idx = client.get("/api/fulltext/status").json()
        assert idx["index"]["indexed_papers"] == 1
        assert idx["index"]["pages"] == 7


def test_fulltext_queue_retries_and_marks_failure_after_max_attempts(tmp_path: Path) -> None:
    bad_html = b"<html><body>Please sign in to subscribe</body></html>"
    client, app = make_p5_client(
        tmp_path, pdf_handler({BAD_URL: bad_html}), fulltext_job_max_attempts=2
    )
    with client:
        paper_id = add_paper(app, doi=TEST_DOI, title="Bad PDF Paper")
        assert register(client, "retry@example.com").status_code == 200
        token = app.state.deps.signer.sign(BAD_URL)
        res = client.post(f"/api/papers/{paper_id}/fulltext/process", json={"token": token}).json()
        job_id = res["job"]["id"]
        first = client.portal.call(app.state.deps.fulltext_queue.process_next_job)
        assert first is True
        job = client.get(f"/api/fulltext/jobs/{job_id}").json()
        assert job["status"] == "queued"
        assert job["attempts"] == 1
        assert job["error_message"]
        assert len(job["logs"]) >= 2
        client.portal.call(app.state.deps.fulltext_queue.process_next_job)
        job = client.get(f"/api/fulltext/jobs/{job_id}").json()
        assert job["status"] == "failed"
        assert job["attempts"] == job["max_attempts"]
        assert len(job["logs"]) >= 3
        st = client.get(f"/api/papers/{paper_id}/fulltext/status").json()
        assert st["ready"] is False
        # A failed job should not leave fulltext marked ready.
        assert st["fulltext"] is None or st["fulltext"]["status"] != "ready"


# ---------------------------------------------------------------------------
# Reader + progress + Range
# ---------------------------------------------------------------------------


def test_reader_bootstrap_range_progress_and_isolation(tmp_path: Path) -> None:
    pdf_bytes = widget_pdf_bytes()
    seen: list[httpx.Request] = []
    client, app = make_p5_client(tmp_path, pdf_handler({PDF_URL: pdf_bytes}, seen))
    with client:
        paper_id = add_paper(app, doi=TEST_DOI, title="A Study of Widget Layout Evaluation")
        token = app.state.deps.signer.sign(PDF_URL)
        boot = client.get("/api/reader/bootstrap", params={"paper_id": paper_id, "token": token}).json()
        assert boot["paper"]["id"] == paper_id
        assert boot["pdf"]["available"] is True
        assert "/api/pdf/view?token=" in boot["pdf"]["preview_path"]
        assert boot["user"]["authenticated"] is False
        assert boot["desired_page"] == 1
        preview = boot["pdf"]["preview_path"]
        # Signed PDF supports HTTP Range passthrough for PDF.js.
        ranged = client.get(preview, headers={"Range": "bytes=0-99"})
        assert ranged.status_code == 206
        assert ranged.content == pdf_bytes[:100]
        assert ranged.headers.get("content-range", "").startswith("bytes 0-99/")
        assert ranged.headers.get("accept-ranges") == "bytes"
        # Without a token, bootstrap resolves a fresh verified PDF via DOI search.
        boot2 = client.get("/api/reader/bootstrap", params={"paper_id": paper_id}).json()
        assert boot2["pdf"]["available"] is True
        assert boot2["pdf"]["source_provider"]
        # Signed route with DOI also resolves.
        by_doi = client.get("/api/reader/bootstrap", params={"doi": TEST_DOI}).json()
        assert by_doi["paper"]["id"] == paper_id and by_doi["pdf"]["available"] is True
        # Progress requires login.
        assert client.post(f"/api/reader/{paper_id}/progress", json={"current_page": 2, "total_pages": 7, "progress_percent": 28.6}).status_code == 401
        assert register(client, "reader@example.com").status_code == 200
        saved = client.post(f"/api/reader/{paper_id}/progress", json={"current_page": 3, "total_pages": 7, "progress_percent": 42.9, "reading_status": "reading"})
        assert saved.status_code == 200
        assert saved.json()["progress"]["current_page"] == 3
        assert saved.json()["progress"]["reading_status"] == "reading"
        got = client.get(f"/api/reader/{paper_id}/progress").json()
        assert got["progress"]["current_page"] == 3
        assert got["progress"]["progress_percent"] == pytest.approx(42.9, abs=0.01)
        # Bootstrap now returns saved progress as desired page when page not specified.
        authed_boot = client.get("/api/reader/bootstrap", params={"paper_id": paper_id, "token": token}).json()
        assert authed_boot["user"]["authenticated"] is True
        assert authed_boot["user"]["progress"]["current_page"] == 3
        assert authed_boot["desired_page"] == 3
        # Another user cannot see or modify first user's progress.
        client.cookies.clear()
        assert register(client, "otherreader@example.com").status_code == 200
        assert client.get(f"/api/reader/{paper_id}/progress").json()["progress"] is None
        other_boot = client.get("/api/reader/bootstrap", params={"paper_id": paper_id, "token": token}).json()
        assert other_boot["user"]["progress"] is None
        assert other_boot["desired_page"] == 1
        assert client.post(f"/api/reader/{paper_id}/progress", json={"current_page": 6, "total_pages": 7, "progress_percent": 85.7}).status_code == 200
        # First user's progress remains untouched after logging back in.
        client.cookies.clear()
        assert client.post("/api/auth/login", json={"email": "reader@example.com", "password": "phase5-pass-123"}).status_code == 200
        assert client.get(f"/api/reader/{paper_id}/progress").json()["progress"]["current_page"] == 3
        # Reading page route exists.
        page = client.get(f"/reader/{paper_id}")
        assert page.status_code == 200
        assert "reader-app" in page.text and "/static/vendor/pdfjs/pdf.min.js" in page.text
        # Invalid token is rejected clearly.
        bad = client.get("/api/reader/bootstrap", params={"paper_id": paper_id, "token": "bad-token"})
        assert bad.status_code == 400


# ---------------------------------------------------------------------------
# AI summary / compare / QA / review
# ---------------------------------------------------------------------------


def _seed_second_paper_with_fulltext(app: Any, paper_id: int, pdf_url: str = PDF_URL_2, topic: str = "adaptive widget layout") -> None:
    result = extract_pdf_document(widget_pdf_bytes(topic=topic, outcome="task completion"))
    app.state.deps.phase5_store.save_fulltext_result_sync(
        paper_id,
        source_url=pdf_url,
        source_provider="Example Repository",
        pdf_version="acceptedVersion",
        result=result,
    )


def test_ai_summary_compare_qa_review_are_grounded_with_page_citations(tmp_path: Path) -> None:
    pdf_bytes = widget_pdf_bytes()
    client, app = make_p5_client(tmp_path, pdf_handler({PDF_URL: pdf_bytes, PDF_URL_2: widget_pdf_bytes(topic="adaptive navigation", outcome="task completion")}))
    with client:
        paper1 = add_paper(app, doi=TEST_DOI, title="A Study of Widget Layout Evaluation", year=2024)
        paper2 = add_paper(app, doi=TEST_DOI_2, title="Adaptive Navigation Evaluation", year=2025)
        paper3 = add_paper(app, doi="10.5555/no.fulltext", title="Paper Without Fulltext", year=2020)
        result1 = extract_pdf_document(pdf_bytes)
        app.state.deps.phase5_store.save_fulltext_result_sync(
            paper1, source_url=PDF_URL, source_provider="Example Repository", pdf_version="publishedVersion", result=result1
        )
        _seed_second_paper_with_fulltext(app, paper2)
        assert register(client, "ai@example.com", "phase5-pass-123").status_code == 200
        # Summary requires ready fulltext.
        missing = client.post(f"/api/papers/{paper3}/analysis", json={"analysis_type": "summary"})
        assert missing.status_code == 409
        assert missing.json()["error"]["code"] == "fulltext_not_ready"
        # Extractive summary (no AI key configured in tests).
        summary = client.post(f"/api/papers/{paper1}/analysis", json={"analysis_type": "summary"}).json()
        assert summary["generated_by"] == "extractive"
        assert summary["cached"] is False
        assert summary["ai_configured"] is False
        assert "adaptive widget layout" in summary["one_sentence_summary"]["text"].lower()
        assert summary["one_sentence_summary"]["pages"] == [1]
        assert summary["key_points"]
        assert all("pages" in point and point["pages"] for point in summary["key_points"])
        assert summary["citations"]
        assert all(c["page"] >= 1 and c["quote"] for c in summary["citations"])
        fields_by_key = {f["key"]: f for f in summary["fields"]}
        assert fields_by_key["methods"]["status"] == "extracted"
        assert fields_by_key["methods"]["pages"]
        # Cached second call.
        cached = client.post(f"/api/papers/{paper1}/analysis", json={"analysis_type": "summary"}).json()
        assert cached["cached"] is True
        got = client.get(f"/api/papers/{paper1}/analysis").json()
        assert got["exists"] is True
        # Compare 2 papers.
        compare = client.post("/api/ai/compare", json={"paper_ids": [paper1, paper2], "focus": "研究方法与局限性"})
        assert compare.status_code == 200
        comp = compare.json()
        assert len(comp["papers"]) == 2
        assert len(comp["dimensions"]) >= 8
        methods_dim = next(d for d in comp["dimensions"] if d["key"] == "methods")
        assert len(methods_dim["cells"]) == 2
        assert all(cell["status"] == "extracted" and cell["pages"] for cell in methods_dim["cells"])
        assert comp["citations"]
        assert comp["generated_by"] == "extractive"
        # Compare with paper missing fulltext is refused clearly.
        bad_compare = client.post("/api/ai/compare", json={"paper_ids": [paper1, paper3]})
        assert bad_compare.status_code == 409
        assert paper3 in bad_compare.json()["error"]["details"]["missing_paper_ids"]
        # QA grounded in selected papers.
        qa = client.post("/api/ai/qa", json={"question": "What method and dataset did the randomized experiment use?", "paper_ids": [paper1, paper2]}).json()
        assert qa["insufficient_evidence"] is False
        assert qa["answer"]
        assert qa["citations"]
        assert all(c["page"] >= 1 and c["reader_url"].startswith(f"/reader/{c['paper_id']}?page=") for c in qa["citations"])
        assert any("randomized" in c["snippet"].lower() or "dataset" in c["snippet"].lower() for c in qa["citations"])
        # Unrelated question must not fabricate an answer.
        unrelated = client.post("/api/ai/qa", json={"question": "quantum unicorn blockchain cryptocurrency", "paper_ids": [paper1]}).json()
        assert unrelated["insufficient_evidence"] is True
        assert unrelated["citations"] == []
        assert unrelated["generated_by"] == "retrieval_only"
        # Review outline grounded with page citations.
        review = client.post("/api/ai/review", json={"paper_ids": [paper1, paper2], "topic": "自适应界面研究进展"})
        assert review.status_code == 200
        rev = review.json()
        assert len(rev["sections"]) >= 4
        overview = next(s for s in rev["sections"] if s["key"] == "research_overview")
        assert len(overview["items"]) == 2
        assert all(item["pages"] for item in overview["items"])
        assert rev["citations"]
        # Review with one paper rejected.
        assert client.post("/api/ai/review", json={"paper_ids": [paper1]}).status_code in (400, 422)
        # Unauthenticated AI endpoints are rejected.
        client.post("/api/auth/logout")
        assert client.post(f"/api/papers/{paper1}/analysis", json={"analysis_type": "summary"}).status_code == 401
        assert client.post("/api/ai/qa", json={"question": "What method?", "paper_ids": [paper1]}).status_code == 401


@pytest.mark.anyio
async def test_ai_service_llm_path_and_failure_fallback(tmp_path: Path) -> None:
    url = init_db(tmp_path)
    settings = make_settings(tmp_path, database_url=url, ai_api_key="test-key", ai_base_url="https://llm.example.test/v1", ai_model="test-model")
    settings_plain = make_settings(tmp_path, database_url=url)
    from app.database import Database

    db = Database(settings_plain)
    store = Phase5Store(db, settings_plain)
    paper_id = add_paper_direct(db, TEST_DOI, "A Study of Widget Layout Evaluation")
    result = extract_pdf_document(widget_pdf_bytes())
    store.save_fulltext_result_sync(paper_id, source_url=PDF_URL, source_provider="Example", pdf_version="publishedVersion", result=result)
    captured: list[dict[str, Any]] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        content = json.dumps({
            "one_sentence_summary": "Adaptive widget layouts improve satisfaction in the controlled experiment.",
            "key_points": [{"text": "A randomized experiment with 120 participants found a 24 percent satisfaction improvement.", "pages": [1, 4]}],
            "methods": "Randomized experiment with 120 participants.",
            "results": "Satisfaction improved by 24 percent.",
            "limitations": "Small sample and single task setting.",
            "conclusion": "Adaptive layouts improve satisfaction.",
        })
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    ai_ok = AIService(settings, store, transport=httpx.MockTransport(ok_handler))
    summary = await ai_ok.summarize_paper(paper_id, force=True)
    assert summary["generated_by"] == "llm:test-model"
    assert summary["model_name"] == "test-model"
    assert summary["key_points"][0]["pages"] == [1, 4]
    assert summary["one_sentence_summary"]["text"].startswith("Adaptive widget layouts")
    assert captured and captured[0]["model"] == "test-model"
    prompt_text = json.dumps(captured[0]["messages"], ensure_ascii=False)
    assert "第1页" in prompt_text and "adaptive widget layout" in prompt_text.lower()
    assert "Bearer" not in prompt_text

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "upstream failure"})

    ai_fail = AIService(settings, store, transport=httpx.MockTransport(fail_handler))
    fallback = await ai_fail.summarize_paper(paper_id, force=True)
    assert fallback["generated_by"] == "extractive"
    assert "AI 模型调用失败" in (fallback.get("fallback_reason") or "")
    assert fallback["one_sentence_summary"]["pages"] == [1]
    # Without API key, no LLM request is made and extractive result is clearly labelled.
    ai_plain = AIService(settings_plain, store)
    plain = await ai_plain.summarize_paper(paper_id, force=True)
    assert plain["generated_by"] == "extractive"
    assert plain["ai_configured"] is False
    db.dispose()


def add_paper_direct(db: Any, doi: str, title: str) -> int:
    with db.session() as session:
        paper = Paper(
            doi=doi.lower(), title=title, authors_json=[{"name": "Alice Smith"}],
            journal="Test Journal", year=2024, abstract="Adaptive widget layout study.", is_oa=True,
            oa_status="gold", document_type="journal-article",
        )
        session.add(paper)
        session.flush()
        return paper.id