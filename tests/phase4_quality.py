from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
EVIDENCE_DIR = Path("phase4_evidence")
TOKEN_FILE = Path(".tools/railway_token.txt")
RAILWAY_GRAPHQL = "https://backboard.railway.com/graphql/v2"
PAPER_SERVICE_ID = "78aa4390-61eb-4844-8359-202f9dba92d2"
ENVIRONMENT_ID = "d9f0b0bf-1e3c-4652-bb0e-532b8b0f5aea"
PROJECT_ID = "d2b633a2-7291-4e23-90b8-ed0f52c74190"

OA_DOI = "10.1371/journal.pone.0261234"
CLOSED_DOI = "10.1016/j.ins.2021.06.071"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_case(
    client: httpx.Client,
    cases: list[dict[str, Any]],
    *,
    name: str,
    method: str,
    path: str,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    expected_status: int | set[int] = 200,
    validate: Callable[[httpx.Response, Any], tuple[bool, Any]],
    kind: str = "api",
) -> httpx.Response | None:
    started = time.perf_counter()
    entry: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "method": method,
        "path": path,
        "input": params if params is not None else json_body,
        "expected_status": expected_status if isinstance(expected_status, int) else sorted(expected_status),
        "http_status": None,
        "duration_ms": None,
        "passed": False,
        "failure_reason": None,
        "result_summary": None,
    }
    response: httpx.Response | None = None
    try:
        if method == "GET":
            response = client.get(path, params=params)
        elif method == "POST":
            response = client.post(path, json=json_body)
        elif method == "PATCH":
            response = client.patch(path, json=json_body)
        elif method == "DELETE":
            response = client.delete(path)
        else:
            raise ValueError(f"unsupported method {method}")
        entry["http_status"] = response.status_code
        try:
            data = response.json()
        except ValueError:
            data = response.text[:1000]
        expected = {expected_status} if isinstance(expected_status, int) else set(expected_status)
        if response.status_code not in expected:
            entry["failure_reason"] = f"HTTP {response.status_code}，预期 {sorted(expected)}；响应片段：{str(data)[:300]}"
            entry["result_summary"] = str(data)[:300]
        else:
            ok, detail = validate(response, data)
            entry["passed"] = bool(ok)
            entry["result_summary"] = detail
            if not ok:
                entry["failure_reason"] = f"断言失败：{detail}"
    except Exception as exc:  # noqa: BLE001 - report must capture all failures
        entry["failure_reason"] = f"{type(exc).__name__}: {exc}"
    finally:
        entry["duration_ms"] = int((time.perf_counter() - started) * 1000)
        cases.append(entry)
    return response


def railway_graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    response = httpx.post(
        RAILWAY_GRAPHQL,
        headers={"Project-Access-Token": token, "Content-Type": "application/json"},
        json={"query": query, "variables": variables},
        timeout=30.0,
    )
    response.raise_for_status()
    data = response.json()
    if data.get("errors"):
        raise RuntimeError(str(data["errors"])[:500])
    return data["data"]


def restart_paperfind_service(wait_seconds: int = 180) -> dict[str, Any]:
    data = railway_graphql(
        "query($serviceId:String!,$environmentId:String!){ serviceInstance(serviceId:$serviceId,environmentId:$environmentId){ latestDeployment { id status } } }",
        {"serviceId": PAPER_SERVICE_ID, "environmentId": ENVIRONMENT_ID},
    )
    deployment_id = data["serviceInstance"]["latestDeployment"]["id"]
    railway_graphql("mutation($id:String!){ deploymentRestart(id:$id) }", {"id": deployment_id})
    restarted_at = utc_now()
    return {"deployment_id": deployment_id, "restart_requested_at": restarted_at, "wait_seconds": wait_seconds}


def wait_until_healthy(base_url: str, timeout_seconds: int = 180, min_restart_at: float | None = None) -> dict[str, Any]:
    deadline = time.time() + timeout_seconds
    attempts = 0
    last_error = None
    while time.time() < deadline:
        attempts += 1
        try:
            health = httpx.get(f"{base_url}/health", timeout=15.0)
            status = httpx.get(f"{base_url}/api/system/status", timeout=15.0)
            if health.status_code == 200 and status.status_code == 200:
                payload = status.json()
                if payload.get("database", {}).get("connected") is True:
                    # If a restart was requested, give the platform a moment so we don't
                    # hit the old process before it is replaced.
                    if min_restart_at is not None and time.time() - min_restart_at < 8:
                        time.sleep(2)
                        continue
                    return {"attempts": attempts, "health": health.json(), "status": payload}
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(3)
    raise RuntimeError(f"service did not become healthy within {timeout_seconds}s: {last_error}")


def api_checks(base_url: str, label: str, email: str, password: str, do_restart: bool) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    cases: list[dict[str, Any]] = []
    context: dict[str, Any] = {}
    notes: list[str] = []
    timeout = httpx.Timeout(150.0, connect=15.0)
    with httpx.Client(base_url=base_url, timeout=timeout, follow_redirects=True) as anon:
        # 1. Health + system status
        run_case(anon, cases, name="health", method="GET", path="/health",
                 validate=lambda r, d: (isinstance(d, dict) and d.get("status") == "ok" and d.get("service") == "paperfind", d))

        def validate_status(r: httpx.Response, d: Any) -> tuple[bool, Any]:
            db = d.get("database", {}) if isinstance(d, dict) else {}
            redis = d.get("redis", {}) if isinstance(d, dict) else {}
            ok = bool(d.get("database", {}).get("connected")) and bool(db.get("configured")) and bool(d.get("redis"))
            if label == "online":
                ok = ok and db.get("dialect") == "postgresql" and db.get("migration_revision") == "0001_phase4" and db.get("persistence_enabled") is True
                ok = ok and redis.get("configured") is True and redis.get("connected") is True and redis.get("backend") == "redis"
            else:
                ok = ok and db.get("dialect") == "sqlite" and db.get("migration_revision") == "0001_phase4" and db.get("persistence_enabled") is True
            return ok, {
                "database": {k: db.get(k) for k in ("configured", "connected", "dialect", "migration_revision", "persistence_enabled")},
                "redis": {k: redis.get(k) for k in ("configured", "connected", "backend", "fallback", "hits", "misses", "sets", "errors")},
                "cache_ttls": d.get("cache_ttls"),
            }

        run_case(anon, cases, name="system_status", method="GET", path="/api/system/status", validate=validate_status)

        # 2. Pages + legacy regression
        run_case(anon, cases, name="home_page_with_library_nav", method="GET", path="/",
                 validate=lambda r, d: ('href="/library"' in r.text and "/static/js/library.js" in r.text, {"bytes": len(r.text)}))
        run_case(anon, cases, name="library_page_route", method="GET", path="/library",
                 validate=lambda r, d: ("我的文献" in r.text and "library-app" in r.text, {"bytes": len(r.text)}))

        search_resp = run_case(
            anon, cases, name="old_doi_search_oa_paper", method="GET", path="/api/search", params={"doi": OA_DOI},
            validate=lambda r, d: (
                isinstance(d, dict) and bool(d.get("metadata", {}).get("title")) and len(d.get("pdf_sources", [])) > 0,
                {"title": d.get("metadata", {}).get("title"), "result_state": d.get("result_state"),
                 "verified_pdf_count": d.get("verified_pdf_count"), "pdf_candidates": len(d.get("pdf_sources", []))},
            ),
            kind="regression",
        )
        if search_resp is not None and search_resp.status_code == 200:
            payload = search_resp.json()
            pdfs = payload.get("pdf_sources") or []
            verified = next((p for p in pdfs if p.get("direct_access") and p.get("preview_path")), None)
            context["doi_search_title"] = payload.get("metadata", {}).get("title")
            if verified:
                context["verified_preview_path"] = verified["preview_path"]
                context["verified_download_path"] = verified["download_path"]
                preview_path = verified["preview_path"]
                download_path = verified["download_path"]

                def validate_pdf(r: httpx.Response, d: Any) -> tuple[bool, Any]:
                    content_type = r.headers.get("content-type", "")
                    return r.content.startswith(b"%PDF-"), {"content_type": content_type, "bytes": len(r.content)}

                run_case(anon, cases, name="old_pdf_preview", method="GET", path=preview_path, validate=validate_pdf, kind="regression")

                def validate_download(r: httpx.Response, d: Any) -> tuple[bool, Any]:
                    return (
                        r.content.startswith(b"%PDF-") and "attachment" in r.headers.get("content-disposition", "").lower(),
                        {"content_disposition": r.headers.get("content-disposition"), "bytes": len(r.content)},
                    )

                run_case(anon, cases, name="old_pdf_download", method="GET", path=download_path, validate=validate_download, kind="regression")
            else:
                notes.append("OA 样本本次未返回已验证可直接预览的 PDF，跳过 PDF 预览/下载用例。")

        run_case(
            anon, cases, name="old_title_multi_search", method="GET", path="/api/search/multi",
            params={"mode": "title", "q": "webpage layout aesthetic evaluation", "page": 1, "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and isinstance(d.get("results"), list) and len(d.get("results", [])) > 0,
                {"total": d.get("total"), "returned": len(d.get("results", []))} if isinstance(d, dict) else str(d)[:200],
            ), kind="regression",
        )
        run_case(
            anon, cases, name="old_advanced_search", method="POST", path="/api/search/advanced",
            json_body={"conditions": [{"field": "title", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"}], "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and isinstance(d.get("results"), list) and len(d.get("results", [])) > 0,
                {"total": d.get("total"), "returned": len(d.get("results", []))} if isinstance(d, dict) else str(d)[:200],
            ), kind="regression",
        )
        author_resp = run_case(
            anon, cases, name="old_author_search", method="GET", path="/api/authors/search",
            params={"q": "Geoffrey Hinton", "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and len(d.get("results", [])) >= 1,
                {"total": d.get("total") if isinstance(d, dict) else None, "returned": len(d.get("results", []))} if isinstance(d, dict) else str(d)[:200],
            ), kind="regression",
        )
        author_id = None
        if author_resp is not None and author_resp.status_code == 200:
            results = author_resp.json().get("results") or []
            if results:
                author_id = results[0].get("id")
        if author_id:
            context["author_id"] = author_id
            run_case(
                anon, cases, name="old_author_detail", method="GET", path=f"/api/authors/{author_id}",
                validate=lambda r, d: (
                    isinstance(d, dict) and bool(d.get("name")),
                    {"name": d.get("name") if isinstance(d, dict) else None, "works_total": d.get("works_total") if isinstance(d, dict) else None},
                ), kind="regression",
            )
        run_case(
            anon, cases, name="old_citation_search", method="GET", path="/api/citations/paper",
            params={"doi": CLOSED_DOI, "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and bool(d.get("title") or d.get("doi")),
                {"doi": d.get("doi") if isinstance(d, dict) else None, "references": len(d.get("references", [])) if isinstance(d, dict) else None,
                 "cited_by_total": d.get("cited_by_total") if isinstance(d, dict) else None},
            ), kind="regression",
        )

        # 3. Fulltext on-demand check
        run_case(
            anon, cases, name="fulltext_check_oa", method="POST", path="/api/fulltext/check", json_body={"doi": OA_DOI},
            validate=lambda r, d: (
                isinstance(d, dict) and d.get("status") in {"A", "B", "C", "D", "E"} and bool(d.get("reason")),
                {"status": d.get("status"), "verified_pdf_count": d.get("verified_pdf_count"),
                 "candidate_count": d.get("candidate_count"), "cached": d.get("cached")} if isinstance(d, dict) else str(d)[:200],
            ), kind="fulltext",
        )
        run_case(
            anon, cases, name="fulltext_check_closed_paper", method="POST", path="/api/fulltext/check", json_body={"doi": CLOSED_DOI},
            validate=lambda r, d: (
                isinstance(d, dict) and d.get("status") in {"A", "B", "C", "D", "E"} and bool(d.get("reason")),
                {"status": d.get("status"), "verified_pdf_count": d.get("verified_pdf_count"),
                 "candidate_count": d.get("candidate_count")} if isinstance(d, dict) else str(d)[:200],
            ), kind="fulltext",
        )

        # 4. Auth + personal library (user A)
        with httpx.Client(base_url=base_url, timeout=timeout, follow_redirects=True) as client_a:
            run_case(client_a, cases, name="auth_me_anonymous", method="GET", path="/api/auth/me",
                     validate=lambda r, d: (d.get("authenticated") is False and d.get("database_configured") is True, d), kind="auth")
            run_case(client_a, cases, name="library_requires_login_anonymous", method="GET", path="/api/library/favorites",
                     expected_status=401, validate=lambda r, d: (True, str(d)[:160]), kind="auth")
            reg = run_case(
                client_a, cases, name="auth_register_user_a", method="POST", path="/api/auth/register",
                json_body={"email": email, "password": password, "display_name": "Phase4 Quality A"},
                validate=lambda r, d: (
                    d.get("authenticated") is True and d.get("user", {}).get("email") == email.lower() and "password_hash" not in json.dumps(d),
                    {"user_id": d.get("user", {}).get("id"), "email": d.get("user", {}).get("email"),
                     "set_cookie_httponly": "httponly" in r.headers.get("set-cookie", "").lower(),
                     "set_cookie_secure": "secure" in r.headers.get("set-cookie", "").lower()},
                ), kind="auth",
            )
            context["user_a_email"] = email
            context["password"] = password
            if reg is not None and reg.status_code == 200:
                context["user_a_id"] = reg.json().get("user", {}).get("id")
            run_case(client_a, cases, name="auth_me_after_register", method="GET", path="/api/auth/me",
                     validate=lambda r, d: (d.get("authenticated") is True, {"authenticated": d.get("authenticated")}), kind="auth")

            col_resp = run_case(
                client_a, cases, name="library_create_collection", method="POST", path="/api/library/collections",
                json_body={"name": "毕业论文", "description": "第四阶段质量测试分类"},
                validate=lambda r, d: (isinstance(d, dict) and d.get("name") == "毕业论文", {"id": d.get("id"), "name": d.get("name")}),
                kind="library",
            )
            if col_resp is not None and col_resp.status_code == 200:
                context["collection_id"] = col_resp.json().get("id")
            run_case(client_a, cases, name="library_duplicate_collection_rejected", method="POST", path="/api/library/collections",
                     json_body={"name": "毕业论文"}, expected_status={400, 409},
                     validate=lambda r, d: (True, str(d)[:160]), kind="library")

            fav_resp = run_case(
                client_a, cases, name="library_add_favorite_by_doi", method="POST", path="/api/library/favorites",
                json_body={"doi": OA_DOI},
                validate=lambda r, d: (
                    isinstance(d, dict) and bool(d.get("id")) and d.get("paper", {}).get("doi") == OA_DOI
                    and d.get("reading_status") == "unread",
                    {"favorite_id": d.get("id"), "title": d.get("paper", {}).get("title"), "reading_status": d.get("reading_status")},
                ), kind="library",
            )
            favorite_id = fav_resp.json().get("id") if fav_resp is not None and fav_resp.status_code == 200 else None
            context["favorite_id"] = favorite_id
            if favorite_id is not None:
                run_case(
                    client_a, cases, name="library_update_favorite_status_and_collection", method="PATCH",
                    path=f"/api/library/favorites/{favorite_id}",
                    json_body={"reading_status": "key", "collection_id": context.get("collection_id")},
                    validate=lambda r, d: (
                        isinstance(d, dict) and d.get("reading_status") == "key" and d.get("collection_id") == context.get("collection_id"),
                        {"reading_status": d.get("reading_status"), "collection_id": d.get("collection_id"), "collection_name": d.get("collection_name")},
                    ), kind="library",
                )
            note_marker = f"phase4-{label}-note-{uuid.uuid4().hex[:8]}"
            context["note_marker"] = note_marker
            note_resp = run_case(
                client_a, cases, name="library_save_note", method="POST", path="/api/library/notes",
                json_body={"doi": OA_DOI, "content": note_marker},
                validate=lambda r, d: (isinstance(d, dict) and d.get("content") == note_marker, {"note_id": d.get("id"), "content": d.get("content")}),
                kind="library",
            )
            if note_resp is not None and note_resp.status_code == 200:
                context["note_id"] = note_resp.json().get("id")
                note_id = context["note_id"]

                def validate_patch_note(r: httpx.Response, d: Any) -> tuple[bool, Any]:
                    return isinstance(d, dict) and d.get("content") == note_marker + "-v2", {"note_id": d.get("id"), "updated_at": d.get("updated_at")}

                run_case(client_a, cases, name="library_update_note", method="PATCH", path=f"/api/library/notes/{note_id}",
                         json_body={"content": note_marker + "-v2"}, validate=validate_patch_note, kind="library")
                context["note_marker"] = note_marker + "-v2"
            run_case(
                client_a, cases, name="library_overview", method="GET", path="/api/library/overview",
                validate=lambda r, d: (
                    isinstance(d, dict) and (d.get("overview", {}).get("favorites") or 0) >= 1
                    and (d.get("overview", {}).get("collections") or 0) >= 1
                    and (d.get("overview", {}).get("notes") or 0) >= 1,
                    d.get("overview") if isinstance(d, dict) else None,
                ), kind="library",
            )
            run_case(
                client_a, cases, name="library_filter_favorites", method="GET", path="/api/library/favorites",
                params={"reading_status": "key"},
                validate=lambda r, d: (
                    isinstance(d, dict) and d.get("total", 0) >= 1 and all(i.get("reading_status") == "key" for i in d.get("items", [])),
                    {"total": d.get("total")} if isinstance(d, dict) else None,
                ), kind="library",
            )
            run_case(
                client_a, cases, name="library_export_bibtex", method="GET", path="/api/library/export", params={"format": "bibtex"},
                validate=lambda r, d: (r.text.startswith("@") and OA_DOI in r.text, {"bytes": len(r.text), "preview": r.text[:120]}),
                kind="library",
            )
            run_case(
                client_a, cases, name="library_export_ris", method="GET", path="/api/library/export", params={"format": "ris"},
                validate=lambda r, d: ("TY  - JOUR" in r.text, {"bytes": len(r.text)}), kind="library",
            )
            run_case(
                client_a, cases, name="library_import_dois_mixed", method="POST", path="/api/library/import",
                json_body={"text": f"{OA_DOI}\nnot-a-valid-doi", "collection_id": context.get("collection_id")},
                validate=lambda r, d: (
                    isinstance(d, dict) and d.get("succeeded") == 1 and d.get("failed") == 1
                    and any(i.get("status") == "error" for i in d.get("results", [])),
                    {"succeeded": d.get("succeeded"), "failed": d.get("failed"),
                     "results": [{"doi": i.get("doi"), "status": i.get("status"), "message": i.get("message")} for i in d.get("results", [])]},
                ), kind="library",
            )
            run_case(
                client_a, cases, name="library_history", method="GET", path="/api/library/history", params={"limit": 20},
                validate=lambda r, d: (isinstance(d, dict) and d.get("total", 0) >= 1, {"total": d.get("total"), "first": (d.get("items") or [{}])[0]}),
                kind="library",
            )

            # 5. User B isolation checks
            with httpx.Client(base_url=base_url, timeout=timeout, follow_redirects=True) as client_b:
                email_b = f"phase4-{label}-b-{uuid.uuid4().hex[:8]}@example.com"
                run_case(
                    client_b, cases, name="isolation_register_user_b", method="POST", path="/api/auth/register",
                    json_body={"email": email_b, "password": password, "display_name": "Phase4 Quality B"},
                    validate=lambda r, d: (d.get("authenticated") is True, {"email": d.get("user", {}).get("email")}),
                    kind="isolation",
                )
                run_case(
                    client_b, cases, name="isolation_b_favorites_empty", method="GET", path="/api/library/favorites",
                    validate=lambda r, d: (isinstance(d, dict) and d.get("total") == 0, {"total": d.get("total") if isinstance(d, dict) else None}),
                    kind="isolation",
                )
                run_case(
                    client_b, cases, name="isolation_b_notes_empty", method="GET", path="/api/library/notes",
                    validate=lambda r, d: (isinstance(d, dict) and d.get("total") == 0, {"total": d.get("total") if isinstance(d, dict) else None}),
                    kind="isolation",
                )
                if favorite_id is not None:
                    run_case(
                        client_b, cases, name="isolation_b_cannot_update_a_favorite", method="PATCH",
                        path=f"/api/library/favorites/{favorite_id}", json_body={"reading_status": "read"},
                        expected_status=404, validate=lambda r, d: (True, str(d)[:160]), kind="isolation",
                    )
                    run_case(
                        client_b, cases, name="isolation_b_cannot_delete_a_favorite", method="DELETE",
                        path=f"/api/library/favorites/{favorite_id}", expected_status=404,
                        validate=lambda r, d: (True, str(d)[:160]), kind="isolation",
                    )
                if context.get("note_id") is not None:
                    run_case(
                        client_b, cases, name="isolation_b_cannot_read_a_note_via_update", method="PATCH",
                        path=f"/api/library/notes/{context['note_id']}", json_body={"content": "hacked"},
                        expected_status=404, validate=lambda r, d: (True, str(d)[:160]), kind="isolation",
                    )
                    run_case(
                        client_b, cases, name="isolation_b_cannot_delete_a_note", method="DELETE",
                        path=f"/api/library/notes/{context['note_id']}", expected_status=404,
                        validate=lambda r, d: (True, str(d)[:160]), kind="isolation",
                    )
                if context.get("collection_id") is not None:
                    run_case(
                        client_b, cases, name="isolation_b_cannot_update_a_collection", method="PATCH",
                        path=f"/api/library/collections/{context['collection_id']}", json_body={"name": "篡改"},
                        expected_status=404, validate=lambda r, d: (True, str(d)[:160]), kind="isolation",
                    )
                    run_case(
                        client_b, cases, name="isolation_b_cannot_delete_a_collection", method="DELETE",
                        path=f"/api/library/collections/{context['collection_id']}", expected_status=404,
                        validate=lambda r, d: (True, str(d)[:160]), kind="isolation",
                    )
            run_case(
                client_a, cases, name="isolation_a_data_intact", method="GET", path="/api/library/favorites",
                validate=lambda r, d: (
                    isinstance(d, dict) and d.get("total", 0) >= 1
                    and any(i.get("paper", {}).get("doi") == OA_DOI for i in d.get("items", [])),
                    {"total": d.get("total")} if isinstance(d, dict) else None,
                ), kind="isolation",
            )
            run_case(client_a, cases, name="auth_logout", method="POST", path="/api/auth/logout",
                     validate=lambda r, d: (d.get("ok") is True, d), kind="auth")
            run_case(client_a, cases, name="library_after_logout_401", method="GET", path="/api/library/favorites",
                     expected_status=401, validate=lambda r, d: (True, str(d)[:160]), kind="auth")
            run_case(client_a, cases, name="auth_login_user_a", method="POST", path="/api/auth/login",
                     json_body={"email": email, "password": password},
                     validate=lambda r, d: (d.get("authenticated") is True, {"email": d.get("user", {}).get("email")}), kind="auth")
            if label == "online":
                run_case(
                    anon, cases, name="online_redis_cache_hits_after_searches", method="GET", path="/api/system/status",
                    validate=lambda r, d: (
                        d.get("redis", {}).get("backend") == "redis" and (d.get("redis", {}).get("hits", 0) + d.get("redis", {}).get("misses", 0)) >= 1,
                        d.get("redis"),
                    ), kind="cache",
                )

        # 6. Online-only Railway restart persistence (accounts + favorites + notes)
        if label == "online" and do_restart and context.get("user_a_email"):
            restart_entry: dict[str, Any] = {
                "name": "online_railway_restart_persistence", "kind": "persistence", "method": "RAILWAY",
                "path": "deploymentRestart + re-login", "input": {"service": "paperfind", "email": context["user_a_email"]},
                "http_status": None, "duration_ms": None, "passed": False, "failure_reason": None, "result_summary": None,
            }
            started = time.perf_counter()
            try:
                restart = restart_paperfind_service()
                restart_ts = time.time()
                healthy = wait_until_healthy(base_url, timeout_seconds=200, min_restart_at=restart_ts)
                with httpx.Client(base_url=base_url, timeout=timeout, follow_redirects=True) as after:
                    login = after.post("/api/auth/login", json={"email": context["user_a_email"], "password": context["password"]})
                    ok_login = login.status_code == 200 and login.json().get("authenticated") is True
                    favorites = after.get("/api/library/favorites").json() if ok_login else {}
                    notes_data = after.get("/api/library/notes").json() if ok_login else {}
                    collections = after.get("/api/library/collections").json() if ok_login else {}
                    fav_ok = any(i.get("paper", {}).get("doi") == OA_DOI for i in favorites.get("items", []))
                    note_ok = any(i.get("content") == context.get("note_marker") for i in notes_data.get("items", []))
                    col_ok = any(c.get("name") == "毕业论文" for c in collections.get("items", []))
                    status = healthy.get("status", {})
                    ok = ok_login and fav_ok and note_ok and col_ok and status.get("database", {}).get("connected") is True
                    restart_entry["http_status"] = login.status_code
                    restart_entry["passed"] = ok
                    restart_entry["result_summary"] = {
                        "deployment_id": restart["deployment_id"],
                        "restart_requested_at": restart["restart_requested_at"],
                        "healthy_attempts": healthy["attempts"],
                        "login_after_restart": ok_login,
                        "favorite_persisted": fav_ok,
                        "note_persisted": note_ok,
                        "collection_persisted": col_ok,
                        "database": status.get("database"),
                        "redis": {k: status.get("redis", {}).get(k) for k in ("backend", "connected", "hits", "errors")},
                        "favorites_total": favorites.get("total"),
                        "notes_total": notes_data.get("total"),
                    }
                    if not ok:
                        restart_entry["failure_reason"] = "重启后登录/收藏/笔记/分类校验未全部通过"
            except Exception as exc:  # noqa: BLE001
                restart_entry["failure_reason"] = f"{type(exc).__name__}: {exc}"
            finally:
                restart_entry["duration_ms"] = int((time.perf_counter() - started) * 1000)
                cases.append(restart_entry)
    return cases, context, notes


def browser_checks(base_url: str, label: str, email: str, password: str, note_marker: str) -> tuple[list[dict[str, Any]], list[str]]:
    from playwright.sync_api import sync_playwright

    EVIDENCE_DIR.mkdir(exist_ok=True)
    cases: list[dict[str, Any]] = []
    notes: list[str] = []
    browser_logs: list[str] = []
    logs: list[str] = []

    def wait_until(predicate: Callable[[], Any], timeout: float = 30.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if predicate():
                    return True
            except Exception:  # noqa: BLE001 - element can be re-rendered between checks
                pass
            time.sleep(0.4)
        return False

    def record(name: str, passed: bool, detail: Any = None, failure: str | None = None, screenshot: str | None = None, elapsed: int = 0) -> None:
        cases.append({
            "name": name, "kind": "browser", "method": "PLAYWRIGHT", "path": "/library",
            "http_status": None, "duration_ms": elapsed, "passed": bool(passed),
            "failure_reason": failure, "result_summary": detail,
            "screenshot": screenshot,
        })

    try:
        with sync_playwright() as p:
            executable = CHROME_PATH if Path(CHROME_PATH).exists() else None
            browser = p.chromium.launch(executable_path=executable, headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 950})
            page = context.new_page()
            page.on("console", lambda m: logs.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: logs.append(f"pageerror: {e}"))

            # --- /library register + personal library UI ---
            started = time.perf_counter()
            try:
                page.goto(f"{base_url}/library", wait_until="networkidle", timeout=60000)
                auth_visible = page.locator("#library-auth").is_visible()
                page.click('[data-auth-tab="register"]')
                page.fill("#auth-email", email)
                page.fill("#auth-name", f"UI {label}")
                page.fill("#auth-password", password)
                page.click("#auth-submit")
                page.wait_for_selector("#library-dashboard:not([hidden])", timeout=30000)
                user_name = page.locator("#library-user-name").inner_text()
                record("browser_register_and_dashboard", auth_visible and bool(user_name), {"auth_form_visible": auth_visible, "user_name": user_name}, elapsed=int((time.perf_counter() - started) * 1000))

                # create collection
                page.click('[data-library-tab="collections"]')
                page.fill("#collection-name", "待阅读")
                page.fill("#collection-desc", "浏览器测试分类")
                page.click("#collection-create-submit")
                collection_ok = wait_until(lambda: "待阅读" in page.locator("#collection-list").inner_text(), 20)
                record("browser_create_collection", collection_ok, {"collection": "待阅读"}, None if collection_ok else "分类未出现在列表")

                # add favorite by DOI
                page.click('[data-library-tab="favorites"]')
                page.fill("#fav-add-doi", OA_DOI)
                page.click("#fav-add-submit")
                favorite_ok = wait_until(lambda: "ROX index" in page.locator("#fav-list").inner_text(), 90)
                fav_text = page.locator("#fav-list").inner_text()
                record("browser_add_favorite_by_doi", favorite_ok and "ROX index" in fav_text, {"card_excerpt": fav_text[:260].replace("\n", " | ")}, None if favorite_ok else "收藏未出现在列表")

                # update reading status to key
                status_select = page.locator("#fav-list article select").first
                status_select.select_option("key")
                status_ok = wait_until(lambda: "阅读状态：重点文献" in page.locator("#fav-list").inner_text(), 20)
                record("browser_update_reading_status", status_ok, {"reading_status": "重点文献"}, None if status_ok else "阅读状态未更新为重点文献")

                # save note
                textarea = page.locator("#fav-list textarea").first
                textarea.fill(note_marker)
                page.get_by_role("button", name="保存笔记").first.click()
                note_saved = wait_until(lambda: page.locator("#fav-list textarea").first.input_value() == note_marker, 20)
                page.wait_for_timeout(800)
                record("browser_save_note", note_saved, {"note_length": len(note_marker)}, None if note_saved else "笔记未保存")

                # reload -> persistence in UI
                page.reload(wait_until="networkidle", timeout=60000)
                page.wait_for_selector("#library-dashboard:not([hidden])", timeout=30000)
                page.wait_for_selector("#fav-list article", timeout=30000)
                note_after_reload = wait_until(lambda: page.locator("#fav-list textarea").first.input_value() == note_marker, 30)
                after_reload_text = page.locator("#fav-list").inner_text()
                shot = EVIDENCE_DIR / f"{label}_library.png"
                page.screenshot(path=str(shot), full_page=True)
                record(
                    "browser_library_persisted_after_reload",
                    note_after_reload and "ROX index" in after_reload_text and "重点文献" in after_reload_text,
                    {"favorite_visible": "ROX index" in after_reload_text, "note_persisted": note_after_reload, "screenshot": str(shot)},
                    None if note_after_reload else "刷新后笔记/收藏未保留",
                    screenshot=str(shot),
                )

                # logout + login via UI
                page.click("#library-logout")
                page.wait_for_selector("#library-auth:not([hidden])", timeout=15000)
                page.fill("#auth-email", email)
                page.fill("#auth-password", password)
                page.click("#auth-submit")
                page.wait_for_selector("#library-dashboard:not([hidden])", timeout=30000)
                record("browser_logout_and_login", True, {"email": email})

                # home search result favorite button
                home_started = time.perf_counter()
                try:
                    page.goto(f"{base_url}/?doi={OA_DOI}", wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_selector(".js-favorite-btn", timeout=120000)
                    fav_btn = page.locator(".js-favorite-btn").first
                    fav_btn.click()
                    active_ok = wait_until(lambda: "is-active" in (page.locator(".js-favorite-btn").first.get_attribute("class") or ""), 30)
                    home_shot = EVIDENCE_DIR / f"{label}_home_favorite.png"
                    page.screenshot(path=str(home_shot), full_page=False)
                    record(
                        "browser_home_result_favorite_button", active_ok,
                        {"button_text": fav_btn.inner_text(), "screenshot": str(home_shot)},
                        None if active_ok else "点击收藏后按钮未变为已收藏",
                        screenshot=str(home_shot), elapsed=int((time.perf_counter() - home_started) * 1000),
                    )
                except Exception as exc:  # noqa: BLE001
                    record("browser_home_result_favorite_button", False, None, f"{type(exc).__name__}: {exc}", elapsed=int((time.perf_counter() - home_started) * 1000))
            except Exception as exc:  # noqa: BLE001
                try:
                    fail_shot = EVIDENCE_DIR / f"{label}_library_failure.png"
                    page.screenshot(path=str(fail_shot), full_page=True)
                except Exception:
                    fail_shot = None
                record("browser_library_flow", False, None, f"{type(exc).__name__}: {exc}", screenshot=str(fail_shot) if fail_shot else None, elapsed=int((time.perf_counter() - started) * 1000))
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001
        record("browser_launch", False, None, f"{type(exc).__name__}: {exc}")
    if logs:
        browser_logs = logs[:30]
        notes.append(f"浏览器控制台日志（前 {len(browser_logs)} 条）：{browser_logs[:5]}")
    return cases, notes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--label", choices=["local", "online"], required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--skip-browser", action="store_true")
    parser.add_argument("--railway-restart", action="store_true", help="仅线上：测试 Railway 服务重启后用户收藏/笔记仍保留")
    parser.add_argument("--email", default=None)
    args = parser.parse_args()

    suffix = uuid.uuid4().hex[:8]
    email = args.email or f"phase4-{args.label}-{suffix}@example.com"
    password = f"P4-quality-pass-{suffix}"
    note_marker = f"phase4-{args.label}-note-{suffix}"
    started_at = utc_now()

    cases, context, notes = api_checks(args.base_url, args.label, email, password, args.railway_restart)
    if not args.skip_browser:
        browser_cases, browser_notes = browser_checks(args.base_url, args.label, f"phase4-ui-{args.label}-{suffix}@example.com", password, note_marker)
        cases.extend(browser_cases)
        notes.extend(browser_notes)
    passed = sum(1 for c in cases if c.get("passed"))
    failed = len(cases) - passed
    result = {
        "label": args.label,
        "base_url": args.base_url,
        "started_at": started_at,
        "finished_at": utc_now(),
        "summary": {"total": len(cases), "passed": passed, "failed": failed},
        "notes": notes,
        "cases": cases,
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"label": args.label, "base_url": args.base_url, "summary": result["summary"], "failed_cases": [c["name"] for c in cases if not c["passed"]]}, ensure_ascii=False))
    for c in cases:
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"[{mark}] {c['name']} ({c.get('duration_ms')} ms)" + (f" -> {c.get('failure_reason')}" if not c["passed"] else ""))


if __name__ == "__main__":
    main()