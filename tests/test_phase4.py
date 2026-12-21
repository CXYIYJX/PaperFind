from __future__ import annotations

import asyncio
import json
import sqlite3
import types
from pathlib import Path
from typing import Any

import fakeredis.aioredis
import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.database import Author, Database
from app.services.fulltext_check import FulltextCheckService
from app.services.http_client import HttpClient
from app.services.pdf_service import PdfService
from app.services.redis_cache import RedisCache
from tests.helpers import (
    OA_DOI,
    OA_PDF_URL,
    PDF_BYTES,
    SAMPLE_DOI,
    SAMPLE_TITLE,
    crossref_payload,
    json_response,
    make_settings,
    make_test_client,
    openalex_location,
    openalex_work,
    unpaywall_location,
    unpaywall_payload,
)


def _database_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'phase4.db').as_posix()}"


def _init_database(tmp_path: Path) -> str:
    url = _database_url(tmp_path)
    from sqlalchemy import create_engine

    from app.database import Base

    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    return url


def _fake_redis() -> fakeredis.aioredis.FakeRedis:
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


def _phase4_handler(requests_seen: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if requests_seen is not None:
            requests_seen.append(request)
        host = (request.url.host or "").lower()
        if host == "api.crossref.org":
            return json_response(crossref_payload())
        if host == "api.openalex.org":
            return json_response(openalex_work(is_oa=False, oa_status="closed", locations=[]))
        if host == "api.unpaywall.org":
            return json_response(unpaywall_payload(is_oa=False, oa_status="closed", locations=[]))
        if host == "example.org":
            return httpx.Response(404)
        return httpx.Response(404)

    return handler


def _oa_handler(requests_seen: list[httpx.Request] | None = None, *, pdf_mode: str = "valid"):
    pdf_url = "https://example.org/oa-paper.pdf"
    landing_url = "https://example.org/oa-paper"

    def handler(request: httpx.Request) -> httpx.Response:
        if requests_seen is not None:
            requests_seen.append(request)
        host = (request.url.host or "").lower()
        if host == "api.crossref.org":
            return json_response(crossref_payload(doi=OA_DOI, title="Open Access Test Paper"))
        if host == "api.openalex.org":
            location = openalex_location(pdf_url=pdf_url, landing_page_url=landing_url)
            return json_response(
                openalex_work(
                    doi=OA_DOI,
                    title="Open Access Test Paper",
                    is_oa=True,
                    oa_status="gold",
                    oa_url=pdf_url,
                    locations=[location],
                    best_oa_location=location,
                )
            )
        if host == "api.unpaywall.org":
            location = unpaywall_location(url_for_pdf=pdf_url, url_for_landing_page=landing_url)
            return json_response(
                unpaywall_payload(
                    doi=OA_DOI,
                    title="Open Access Test Paper",
                    is_oa=True,
                    oa_status="gold",
                    locations=[location],
                    best_oa_location=location,
                )
            )
        if host == "example.org":
            if str(request.url) == pdf_url or str(request.url) == landing_url:
                if pdf_mode == "valid":
                    return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
                if pdf_mode == "html":
                    return httpx.Response(
                        200,
                        headers={"content-type": "text/html"},
                        text="<html><body>Please sign in to subscribe</body></html>",
                    )
            return httpx.Response(404)
        return httpx.Response(404)

    return handler


def _register(client: TestClient, email: str, password: str = "secret-pass-123", name: str = "Test User") -> httpx.Response:
    import re as _re

    from tests.helpers import ensure_test_invitation

    code = ensure_test_invitation(client)
    username = "user_" + _re.sub(r"[^A-Za-z0-9_]", "_", email.split("@")[0].lower())[:30]
    return client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": name,
            "username": username,
            "invitation_code": code,
        },
    )


# ---------------------------------------------------------------------------
# PostgreSQL / Alembic / persistence
# ---------------------------------------------------------------------------


def test_alembic_initial_migration_is_repeatable_and_creates_schema(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "migration.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    config = Config("alembic.ini")
    config.set_main_option("script_location", "alembic")
    command.upgrade(config, "0001_phase4")
    command.upgrade(config, "0001_phase4")  # idempotent repeat deployment must not destroy data
    con = sqlite3.connect(db_file)
    try:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {
            "papers", "authors", "author_affiliations", "paper_authors", "references", "citations",
            "paper_citation_metrics", "users", "user_collections", "user_favorites", "user_notes",
            "search_history", "source_records",
        }
        assert expected.issubset(tables)
        assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0001_phase4"
        paper_indexes = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='papers'")}
        assert "ux_papers_doi_lower" in paper_indexes
        user_indexes = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='users'")}
        assert "ux_users_email_lower" in user_indexes
    finally:
        con.close()


def test_database_persists_doi_search_and_sources_without_duplicates(tmp_path: Path) -> None:
    url = _init_database(tmp_path)
    fake = _fake_redis()
    client, app = make_test_client(tmp_path, _phase4_handler(), database_url=url, redis_client=fake)
    with client:
        first = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert first.status_code == 200
        second = client.get("/api/search", params={"doi": SAMPLE_DOI})
        assert second.status_code == 200
        counts = app.state.deps.persistence.get_paper_db_counts_sync(SAMPLE_DOI)
        assert app.state.deps.cache.status()["backend"] == "redis"
        assert app.state.deps.cache.hits >= 1
    assert counts["papers"] == 1
    assert counts["paper_authors"] >= 1
    assert counts["source_records"] >= 1
    with app.state.deps.database.session() as session:
        from sqlalchemy import select

        from app.database import Paper, PaperAuthor

        papers = session.scalars(select(Paper)).all()
        assert len(papers) == 1
        assert papers[0].doi == SAMPLE_DOI.lower()
        assert papers[0].title == SAMPLE_TITLE
        # Crossref metadata authors have no OpenAlex author ID / ORCID, so they stay in
        # paper_authors.raw_author_name instead of being merged into `authors` by name.
        assert counts["authors"] == 0
        rows = session.scalars(select(PaperAuthor)).all()
        assert len(rows) >= 1 and rows[0].raw_author_name


def test_authors_display_name_is_not_unique_but_identity_is(tmp_path: Path) -> None:
    url = _init_database(tmp_path)
    settings = make_settings(tmp_path, database_url=url)
    database = Database(settings)
    try:
        with database.session() as session:
            session.add(Author(openalex_id="https://openalex.org/A1", display_name="Wei Zhang"))
            session.add(Author(orcid="0000-0002-1825-0097", display_name="Wei Zhang"))
        # Same display_name is allowed; duplicate ORCID must be rejected.
        with pytest.raises(Exception):
            with database.session() as session:
                session.add(Author(orcid="0000-0002-1825-0097", display_name="Different Name"))
        with database.session() as session:
            from sqlalchemy import func, select

            assert session.scalar(select(func.count()).select_from(Author)) == 2
    finally:
        database.dispose()


def test_configured_database_failure_aborts_startup_loudly(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        database_url=f"sqlite:///{(tmp_path / 'missing_dir' / 'nope.db').as_posix()}",
        app_env="testing",
    )
    from app.main import create_app

    http_client = HttpClient(timeout=1.0, transport=httpx.MockTransport(lambda request: httpx.Response(404)))
    app = create_app(settings=settings, http_client=http_client)
    with pytest.raises(RuntimeError):
        with TestClient(app):
            pass


# ---------------------------------------------------------------------------
# Redis cache + degradation
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_redis_cache_works_and_degrades_to_memory() -> None:
    fake = _fake_redis()
    cache = RedisCache("redis://fake", client=fake)
    await cache.startup()
    assert cache.status()["backend"] == "redis"
    await cache.set_json("k1", {"v": 1}, 60)
    assert await cache.get_json("k1") == {"v": 1}
    assert cache.status()["hits"] == 1

    class BrokenRedis:
        async def ping(self):
            raise ConnectionError("down")

        async def get(self, key):
            raise ConnectionError("down")

        async def set(self, key, value, ex=None):
            raise ConnectionError("down")

        async def delete(self, key):
            raise ConnectionError("down")

        async def aclose(self):
            return None

    broken = RedisCache("redis://broken", client=BrokenRedis())
    await broken.startup()
    status = broken.status()
    assert status["connected"] is False
    assert status["backend"] == "memory_fallback"
    assert status["fallback"] is True
    await broken.set_json("k2", {"v": 2}, 60)
    assert await broken.get_json("k2") == {"v": 2}
    assert broken.status()["errors"] >= 1


# ---------------------------------------------------------------------------
# Auth, account isolation, personal library
# ---------------------------------------------------------------------------


def test_auth_register_login_logout_password_hashing_and_limits(tmp_path: Path) -> None:
    url = _init_database(tmp_path)
    client, app = make_test_client(tmp_path, _phase4_handler(), database_url=url, redis_client=_fake_redis())
    with client:
        me = client.get("/api/auth/me").json()
        assert me == {"authenticated": False, "user": None, "database_configured": True}

        weak = _register(client, "weak@example.com", "short")
        assert weak.status_code == 400
        reg = _register(client, "Alice@Example.com", "secret-pass-123", "Alice")
        assert reg.status_code == 200
        body = reg.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "alice@example.com"
        assert "password_hash" not in body["user"]
        assert "HttpOnly" in reg.headers.get("set-cookie", "")
        assert client.get("/api/auth/me").json()["authenticated"] is True

        duplicate = _register(client, "alice@example.com", "secret-pass-123")
        assert duplicate.status_code == 409

        with app.state.deps.database.session() as session:
            from sqlalchemy import select
            from app.database import User

            user = session.scalars(select(User)).first()
            assert user is not None
            assert user.password_hash.startswith("$argon2id$")
            assert "secret-pass-123" not in user.password_hash

        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200
        assert client.get("/api/library/favorites").status_code == 401
        assert client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrong-pass-999"}).status_code == 401
        login = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "secret-pass-123"})
        assert login.status_code == 200
        assert client.get("/api/auth/me").json()["authenticated"] is True

    limited_client, _ = make_test_client(
        tmp_path / "limited",
        _phase4_handler(),
        database_url=url,
        redis_client=_fake_redis(),
        auth_rate_limit_per_minute=2,
    )
    with limited_client:
        assert limited_client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "bad-pass-1"}).status_code == 401
        assert limited_client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "bad-pass-2"}).status_code == 401
        third = limited_client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "bad-pass-3"})
        assert third.status_code == 429
        assert "Retry-After" in third.headers


def test_user_data_isolation_between_accounts(tmp_path: Path) -> None:
    url = _init_database(tmp_path)
    client, _app = make_test_client(tmp_path, _phase4_handler(), database_url=url, redis_client=_fake_redis())
    with client:
        assert _register(client, "a@example.com", name="User A").status_code == 200
        assert client.post("/api/library/favorites", json={"doi": SAMPLE_DOI}).status_code == 200
        favorite = client.get("/api/library/favorites").json()["items"][0]
        assert client.post("/api/library/notes", json={"doi": SAMPLE_DOI, "content": "A 的私人笔记"}).status_code == 200
        note = client.get("/api/library/notes").json()["items"][0]
        collection = client.post("/api/library/collections", json={"name": "A 的分类"}).json()

        client.cookies.clear()
        assert _register(client, "b@example.com", name="User B").status_code == 200
        assert client.get("/api/library/favorites").json()["items"] == []
        assert client.get("/api/library/notes").json()["items"] == []
        assert client.get("/api/library/collections").json()["items"] == []
        assert client.get("/api/library/history").json()["items"] == []
        # B cannot alter/delete A's favorite, note, collection or history.
        assert client.patch(f"/api/library/favorites/{favorite['id']}", json={"reading_status": "read"}).status_code == 404
        assert client.delete(f"/api/library/favorites/{favorite['id']}").status_code == 404
        assert client.patch(f"/api/library/notes/{note['id']}", json={"content": "篡改"}).status_code == 404
        assert client.delete(f"/api/library/notes/{note['id']}").status_code == 404
        assert client.patch(f"/api/library/collections/{collection['id']}", json={"name": "篡改"}).status_code == 404
        assert client.delete(f"/api/library/collections/{collection['id']}").status_code == 404

        client.cookies.clear()
        assert client.post("/api/auth/login", json={"email": "a@example.com", "password": "secret-pass-123"}).status_code == 200
        items = client.get("/api/library/favorites").json()["items"]
        assert len(items) == 1
        assert items[0]["paper"]["doi"] == SAMPLE_DOI
        notes = client.get("/api/library/notes").json()["items"]
        assert notes[0]["content"] == "A 的私人笔记"


def test_library_favorites_collections_notes_export_import_history(tmp_path: Path) -> None:
    url = _init_database(tmp_path)
    client, app = make_test_client(tmp_path, _phase4_handler(), database_url=url, redis_client=_fake_redis())
    with client:
        assert _register(client, "lib@example.com", "secret-pass-123", "Lib User").status_code == 200
        col = client.post("/api/library/collections", json={"name": "毕业论文", "description": "学位论文"}).json()
        assert col["name"] == "毕业论文"
        assert client.post("/api/library/collections", json={"name": "毕业论文"}).status_code == 400
        renamed = client.patch(f"/api/library/collections/{col['id']}", json={"name": "研究背景", "description": "背景资料"}).json()
        assert renamed["name"] == "研究背景"

        added = client.post("/api/library/favorites", json={"doi": SAMPLE_DOI})
        assert added.status_code == 200
        favorite = added.json()
        assert favorite["paper"]["title"] == SAMPLE_TITLE
        assert favorite["reading_status"] == "unread"
        fav_id = favorite["id"]

        updated = client.patch(f"/api/library/favorites/{fav_id}", json={"reading_status": "reading", "collection_id": col["id"]}).json()
        assert updated["reading_status"] == "reading"
        assert updated["collection_id"] == col["id"]
        filtered = client.get("/api/library/favorites", params={"reading_status": "reading", "collection_id": col["id"]}).json()
        assert filtered["total"] == 1
        assert client.get("/api/library/favorites", params={"reading_status": "read"}).json()["total"] == 0

        note = client.post("/api/library/notes", json={"doi": SAMPLE_DOI, "content": "初版笔记"}).json()
        assert note["content"] == "初版笔记"
        patched_note = client.patch(f"/api/library/notes/{note['id']}", json={"content": "第二版笔记"}).json()
        assert patched_note["content"] == "第二版笔记"
        assert client.get("/api/library/notes").json()["items"][0]["content"] == "第二版笔记"

        overview = client.get("/api/library/overview").json()["overview"]
        assert overview["favorites"] == 1
        assert overview["collections"] == 1
        assert overview["notes"] == 1
        assert overview["history"] >= 1  # favorite resolution searched DOI while logged in

        bib = client.get("/api/library/export", params={"format": "bibtex"})
        assert bib.status_code == 200
        assert "@" in bib.text and SAMPLE_TITLE in bib.text
        ris = client.get("/api/library/export", params={"format": "ris"})
        assert ris.status_code == 200 and "TY  - JOUR" in ris.text
        exported_json = client.get("/api/library/export", params={"format": "json"})
        assert exported_json.status_code == 200
        assert json.loads(exported_json.text)[0]["paper"]["doi"] == SAMPLE_DOI

        imported = client.post(
            "/api/library/import",
            json={"text": f"{SAMPLE_DOI}\nnot-a-valid-doi", "collection_id": col["id"]},
        )
        assert imported.status_code == 200
        result = imported.json()
        assert result["succeeded"] == 1 and result["failed"] == 1
        assert any(item["status"] == "error" for item in result["results"])
        assert client.get("/api/library/favorite-dois").json()["dois"] == [SAMPLE_DOI]

        hist_items = client.get("/api/library/history").json()["items"]
        assert len(hist_items) >= 1
        deleted_hist = client.delete(f"/api/library/history/{hist_items[0]['id']}")
        assert deleted_hist.status_code == 200
        assert client.delete("/api/library/history").json()["ok"] is True
        assert client.get("/api/library/history").json()["items"] == []

        # Deleting a favorite must not delete the public paper metadata.
        assert client.delete(f"/api/library/favorites/{fav_id}").status_code == 200
        assert client.get("/api/library/favorites").json()["items"] == []
        counts = app.state.deps.persistence.get_paper_db_counts_sync(SAMPLE_DOI)
        assert counts["papers"] == 1
        assert client.delete(f"/api/library/collections/{col['id']}").status_code == 200
        assert client.get("/api/library/collections").json()["items"] == []


# ---------------------------------------------------------------------------
# PDF fulltext check, cache, HTML error page detection
# ---------------------------------------------------------------------------


def test_fulltext_check_endpoint_returns_verified_pdf_and_preview_download(tmp_path: Path) -> None:
    url = _init_database(tmp_path)
    seen: list[httpx.Request] = []
    client, app = make_test_client(tmp_path, _oa_handler(seen), database_url=url, redis_client=_fake_redis())
    with client:
        response = client.post("/api/fulltext/check", json={"doi": OA_DOI})
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "A"
        assert data["verified_pdf_count"] >= 1
        verified = [s for s in data["pdf_sources"] if s.get("direct_access") and s.get("preview_path")]
        assert verified
        preview_path = verified[0]["preview_path"]
        download_path = verified[0]["download_path"]
        preview = client.get(preview_path)
        assert preview.status_code == 200
        assert preview.content.startswith(b"%PDF-")
        download = client.get(download_path)
        assert download.status_code == 200
        assert "attachment" in download.headers.get("content-disposition", "")
        assert download.content.startswith(b"%PDF-")

        # Second check uses cached DOI/PDF verification results.
        second = client.post("/api/fulltext/check", json={"doi": OA_DOI}).json()
        assert second["status"] == "A"
        assert second["cached"] is True
        assert app.state.deps.cache.status()["hits"] >= 1

        # A user-triggered force refresh still succeeds.
        forced = client.post("/api/fulltext/check", json={"doi": OA_DOI, "force_refresh": True})
        assert forced.status_code == 200
        assert forced.json()["status"] == "A"


def test_html_error_page_is_not_treated_as_pdf(tmp_path: Path) -> None:
    url = _init_database(tmp_path)
    client, app = make_test_client(tmp_path, _oa_handler(pdf_mode="html"), database_url=url, redis_client=_fake_redis())
    with client:
        data = client.post("/api/fulltext/check", json={"doi": OA_DOI}).json()
    assert data["verified_pdf_count"] == 0
    assert data["status"] in {"D", "B"}
    assert not any(s.get("direct_access") and s.get("preview_path") for s in data["pdf_sources"])


@pytest.mark.anyio
async def test_pdf_service_redis_cache_ttl_and_timeout_not_cached() -> None:
    fake = _fake_redis()
    cache = RedisCache("redis://fake", client=fake)
    await cache.startup()
    calls = {"count": 0}
    pdf_url = "https://example.org/cache-paper.pdf"
    html_url = "https://example.org/html-paper.pdf"
    timeout_url = "https://example.org/timeout-paper.pdf"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls["count"] += 1
        if url == pdf_url:
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
        if url == html_url:
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<html>login required</html>")
        if url == timeout_url:
            return httpx.Response(504, text="gateway timeout")
        return httpx.Response(404)

    http = HttpClient(timeout=1.0, max_retries=0, retry_backoff=0, transport=httpx.MockTransport(handler))
    try:
        service = PdfService(http, check_timeout=1.0, resolve_dns=False, check_cache_ttl_seconds=0, cache=cache)
        first = await service.check_pdf(pdf_url)
        assert first.is_pdf is True and first.cached is False
        count_after_first = calls["count"]
        # New service instance with empty L1 cache still gets the result from Redis.
        service2 = PdfService(http, check_timeout=1.0, resolve_dns=False, check_cache_ttl_seconds=0, cache=cache)
        second = await service2.check_pdf(pdf_url)
        assert second.is_pdf is True and second.cached is True
        assert calls["count"] == count_after_first
        keys = await fake.keys("paperfind:*")
        valid_key = [k for k in keys if "pdf:check" in k][0]
        assert 86000 <= await fake.ttl(valid_key) <= 86400

        invalid = await service.check_pdf(html_url)
        assert invalid.is_pdf is False
        assert invalid.status in {"not_pdf", "blocked", "unreachable"}
        invalid_key = [k for k in await fake.keys("paperfind:*") if k != valid_key][0]
        assert 3500 <= await fake.ttl(invalid_key) <= 3600

        timeout_result = await service.check_pdf(timeout_url)
        assert timeout_result.status in {"timeout", "unreachable", "not_pdf"}
    finally:
        await http.aclose()


def test_fulltext_status_classification_a_to_e() -> None:
    classify = FulltextCheckService.classify

    def source(status: str):
        return types.SimpleNamespace(status=status)

    def candidate(status: str):
        return types.SimpleNamespace(check_status=status)

    def response(*, verified=0, candidates=(), statuses=()):
        return types.SimpleNamespace(
            verified_pdf_count=verified,
            pdf_sources=list(candidates),
            source_statuses=list(statuses),
            result_state_label="状态",
        )

    assert classify(response(verified=1))[0] == "A"
    assert classify(response(candidates=[candidate("unverified")]))[0] == "B"
    assert classify(response(statuses=[source("ok")]))[0] == "C"
    assert classify(response(candidates=[candidate("not_pdf")], statuses=[source("ok")]))[0] == "D"
    assert classify(response(statuses=[source("error"), source("timeout")]))[0] == "E"


# ---------------------------------------------------------------------------
# Advanced search PDF pagination > 20 + API protection + system status
# ---------------------------------------------------------------------------


def test_advanced_has_pdf_checks_beyond_first_20_candidates(tmp_path: Path) -> None:
    from tests.test_advanced_search import PAPERS, _openalex_word

    works: list[dict[str, Any]] = []
    for index in range(25):
        doi = f"10.1000/pdf-page-{index:02d}"
        work = _openalex_word(
            {
                **PAPERS[0],
                "doi": doi,
                "title": f"Artificial Intelligence PDF Pagination Study Number {index:02d}",
                "abstract": "Artificial intelligence pagination candidate.",
                "keywords": ["artificial intelligence"],
                "pdf": f"https://example.org/page-paper-{index:02d}.pdf" if index == 21 else None,
                "is_oa": index == 21,
                "year": 2020 + (index % 5),
            }
        )
        works.append(work)

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host == "api.openalex.org":
            return json_response({"meta": {"count": len(works)}, "results": works})
        if host == "api.crossref.org":
            return json_response({"status": "ok", "message": {"total-results": 0, "items": []}})
        if host == "eutils.ncbi.nlm.nih.gov":
            if "esearch" in request.url.path:
                return json_response({"esearchresult": {"count": "0", "idlist": []}})
            return json_response({"result": {}})
        if host == "example.org":
            if str(request.url) == "https://example.org/page-paper-21.pdf":
                return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)
            return httpx.Response(404)
        return httpx.Response(404)

    client, _app = make_test_client(tmp_path, handler)
    with client:
        result = client.post(
            "/api/search/advanced",
            json={
                "conditions": [{"field": "keywords", "value": "artificial intelligence", "operator": "AND", "match": "contains"}],
                "has_pdf": True,
                "page_size": 50,
            },
        )
        assert result.status_code == 200
        payload = result.json()
    assert payload["total"] >= 1
    assert any(r["doi"] == "10.1000/pdf-page-21" for r in payload["results"])
    assert any(r.get("pdf_verified") is True for r in payload["results"])


def test_legacy_stateless_mode_system_status_and_library_route(tmp_path: Path) -> None:
    client, _app = make_test_client(tmp_path, _phase4_handler())
    with client:
        home = client.get("/")
        assert home.status_code == 200
        assert 'href="/library"' in home.text
        assert "/static/css/phase4.css" in home.text
        assert "/static/js/library.js" in home.text
        library_page = client.get("/library")
        assert library_page.status_code == 200
        assert "我的文献" in library_page.text and "library-app" in library_page.text
        me = client.get("/api/auth/me").json()
        assert me["database_configured"] is False
        assert client.get("/api/library/favorites").status_code == 503
        status = client.get("/api/system/status").json()
        assert status["database"]["configured"] is False
        assert status["database"]["persistence_enabled"] is False
        assert "password" not in json.dumps(status).lower()