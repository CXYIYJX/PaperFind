"""PaperFind Phase 5 real API + Playwright quality checks.

This script is intentionally black-box: it talks to a running PaperFind server over
HTTP and drives the real frontend with headless Chrome. Run it separately for local
and online targets so the two result files never mix.

Examples:
    .\\.venv\\Scripts\\python.exe tests\\phase5_quality.py --mode local ^
        --base-url http://127.0.0.1:8765 --output phase5_local_results.json

    .\\.venv\\Scripts\\python.exe tests\\phase5_quality.py --mode online ^
        --base-url https://paperfind-production.up.railway.app ^
        --output phase5_online_results.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

import httpx

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
OA_DOI_1 = "10.1371/journal.pone.0261234"
OA_DOI_2 = "10.1371/journal.pone.0000308"
PAYWALLED_DOI = "10.1016/j.ins.2021.06.071"
PASSWORD = "Phase5-pass-123!"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def short(value: Any, limit: int = 240) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Runner:
    def __init__(self, mode: str, base_url: str, evidence_dir: Path) -> None:
        self.mode = mode
        self.base_url = base_url.rstrip("/")
        self.evidence_dir = evidence_dir
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.cases: list[dict[str, Any]] = []
        self.notes: dict[str, Any] = {"mode": mode, "base_url": self.base_url, "started_at": utc_now()}

    def api(
        self,
        name: str,
        method: str,
        path: str,
        *,
        validate: Callable[[httpx.Response, Any], tuple[bool, Any]],
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        expected: int | set[int] = 200,
        client: httpx.Client | None = None,
        timeout: float = 180.0,
        kind: str = "api",
    ) -> httpx.Response | None:
        use_client = client or getattr(self, "http")
        started = time.perf_counter()
        expected_set = {expected} if isinstance(expected, int) else set(expected)
        entry: dict[str, Any] = {
            "name": name,
            "kind": kind,
            "method": method,
            "path": path,
            "input": params if params is not None else json_body,
            "expected_status": sorted(expected_set),
            "http_status": None,
            "duration_ms": None,
            "passed": False,
            "failure_reason": None,
            "result_summary": None,
        }
        response: httpx.Response | None = None
        try:
            if method == "GET":
                response = use_client.get(path, params=params, headers=headers, timeout=timeout)
            elif method == "POST":
                response = use_client.post(path, params=params, json=json_body, headers=headers, timeout=timeout)
            elif method == "PATCH":
                response = use_client.patch(path, json=json_body, timeout=timeout)
            elif method == "DELETE":
                response = use_client.delete(path, timeout=timeout)
            else:
                raise ValueError(f"unsupported method {method}")
            entry["http_status"] = response.status_code
            try:
                data = response.json()
            except ValueError:
                data = response.text[:2000]
            if response.status_code not in expected_set:
                entry["failure_reason"] = (
                    f"HTTP {response.status_code}，预期 {sorted(expected_set)}；响应片段：{short(data, 320)}"
                )
                entry["result_summary"] = short(data, 320)
            else:
                try:
                    ok, detail = validate(response, data)
                except Exception as exc:  # noqa: BLE001
                    ok, detail = False, f"validate error: {type(exc).__name__}: {exc}"
                entry["passed"] = bool(ok)
                entry["result_summary"] = short(detail, 500)
                if not ok:
                    entry["failure_reason"] = f"断言失败：{short(detail, 320)}"
        except Exception as exc:  # noqa: BLE001
            entry["failure_reason"] = f"{type(exc).__name__}: {exc}"
        finally:
            entry["duration_ms"] = int((time.perf_counter() - started) * 1000)
            self.cases.append(entry)
        return response

    def browser_case(
        self,
        name: str,
        path: str,
        *,
        passed: bool,
        detail: Any,
        evidence: str | None = None,
        duration_ms: int | None = None,
        failure_reason: str | None = None,
    ) -> None:
        self.cases.append(
            {
                "name": name,
                "kind": "browser",
                "method": "PLAYWRIGHT",
                "path": path,
                "input": None,
                "expected_status": "browser assertions pass",
                "http_status": None,
                "duration_ms": duration_ms,
                "passed": bool(passed),
                "failure_reason": failure_reason or (None if passed else short(detail, 320)),
                "result_summary": short(detail, 1800),
                "evidence": evidence,
            }
        )


def token_from_preview(path: str | None) -> str | None:
    if not path:
        return None
    query = parse_qs(urlparse(path).query)
    values = query.get("token") or []
    return values[0] if values else None


def wait_until(predicate: Callable[[], Any], timeout: float = 20.0, interval: float = 0.35) -> Any:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    return last


def poll_job(http: httpx.Client, job_id: int, timeout: float = 200.0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    deadline = time.time() + timeout
    timeline: list[dict[str, Any]] = []
    last: dict[str, Any] = {}
    while time.time() < deadline:
        response = http.get(f"/api/fulltext/jobs/{job_id}", timeout=30.0)
        response.raise_for_status()
        last = response.json()
        marker = {
            "status": last.get("status"),
            "progress": last.get("progress"),
            "attempts": last.get("attempts"),
            "message": last.get("message"),
        }
        if not timeline or timeline[-1] != marker:
            timeline.append(marker)
        if last.get("status") in {"succeeded", "failed", "cancelled"}:
            return last, timeline
        time.sleep(2.0)
    return last, timeline


def run_api_tests(runner: Runner, http: httpx.Client, state: dict[str, Any]) -> None:
    stamp = f"{int(time.time())}_{uuid.uuid4().hex[:6]}"
    email_a = f"p5qa_{stamp}@example.com"
    email_b = f"p5qb_{stamp}@example.com"
    state.update({"email_a": email_a, "email_b": email_b, "password": PASSWORD})

    # --- system / health ---
    runner.api(
        "health_check",
        "GET",
        "/health",
        validate=lambda r, d: (
            r.status_code == 200 and d.get("status") == "ok" and d.get("service") == "paperfind",
            {"status": d.get("status"), "service": d.get("service")},
        ),
    )

    def check_system(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        db = d.get("database") or {}
        redis_info = d.get("redis") or {}
        ft = d.get("fulltext") or {}
        ai_info = d.get("ai") or {}
        ok = (
            db.get("connected") is True
            and db.get("migration_revision") == "0002_phase5"
            and bool(db.get("dialect"))
            and bool((ft.get("worker") or {}).get("enabled"))
            and ai_info.get("configured") is not None
        )
        return ok, {
            "database": {k: db.get(k) for k in ("connected", "dialect", "migration_revision")},
            "redis_backend": redis_info.get("backend"),
            "redis_available": redis_info.get("available"),
            "fulltext_worker": ft.get("worker"),
            "fulltext_limits": ft.get("limits"),
            "ai": ai_info,
        }

    runner.api("system_status_phase5_migration_and_sources", "GET", "/api/system/status", validate=check_system)

    # --- existing DOI search regression (paid/closed paper, metadata must remain) ---
    def check_paywalled(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        blob = json.dumps(d, ensure_ascii=False).lower()
        metadata = d.get("metadata") or {}
        ok = r.status_code == 200 and "webpage layout aesthetic evaluation" in blob
        return ok, {
            "title": metadata.get("title"),
            "doi": metadata.get("doi"),
            "journal": metadata.get("journal"),
            "year": metadata.get("year"),
            "open_access": d.get("open_access"),
            "verified_pdf_count": d.get("verified_pdf_count"),
            "result_state": d.get("result_state"),
        }

    runner.api(
        "regression_doi_search_paywalled_paper",
        "GET",
        "/api/search",
        params={"doi": PAYWALLED_DOI},
        validate=check_paywalled,
        timeout=120.0,
    )
    runner.api(
        "error_invalid_doi",
        "GET",
        "/api/search",
        params={"doi": "10.1234/invalid-doi-999"},
        expected={400, 404},
        validate=lambda r, d: (
            isinstance(d, dict) and bool(d.get("error") or d.get("detail")),
            {"status": r.status_code, "body": short(d, 200)},
        ),
    )

    # --- account A register + favorites ---
    runner.api(
        "auth_register_user_a",
        "POST",
        "/api/auth/register",
        json_body={"email": email_a, "password": PASSWORD, "display_name": "Phase5 QA A"},
        validate=lambda r, d: (
            d.get("user", {}).get("email") == email_a,
            {"user": d.get("user"), "cookie_set": "session" in r.cookies},
        ),
    )

    def add_favorite(doi: str, key: str):
        def validate(r: httpx.Response, d: Any) -> tuple[bool, Any]:
            paper = d.get("paper") or {}
            if not paper.get("id") or not paper.get("title"):
                return False, {"body": short(d, 300)}
            state[key] = int(paper["id"])
            return True, {"paper_id": paper["id"], "title": paper.get("title"), "doi": paper.get("doi"), "year": paper.get("year")}

        return runner.api(
            f"library_add_favorite_{key}",
            "POST",
            "/api/library/favorites",
            json_body={"doi": doi},
            validate=validate,
            timeout=150.0,
        )

    add_favorite(OA_DOI_1, "pid1")
    add_favorite(OA_DOI_2, "pid2")
    pid1, pid2 = state.get("pid1"), state.get("pid2")
    if not pid1 or not pid2:
        raise RuntimeError("failed to create favorite papers; later Phase 5 tests need paper ids")

    # --- reader bootstrap + PDF stream/range + download ---
    def check_bootstrap(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        pdf = d.get("pdf") or {}
        token = token_from_preview(pdf.get("preview_path"))
        state["token1"] = token
        ok = (
            pdf.get("available") is True
            and bool(token)
            and bool(pdf.get("source_provider"))
            and bool(pdf.get("pdf_version"))
            and bool(d.get("paper", {}).get("title"))
            and (d.get("user") or {}).get("authenticated") is True
        )
        return ok, {
            "available": pdf.get("available"),
            "source_provider": pdf.get("source_provider"),
            "pdf_version": pdf.get("pdf_version"),
            "license": pdf.get("license"),
            "preview_path_has_token": bool(token),
            "download_path_has_token": token_from_preview(pdf.get("download_path")) is not None,
            "title": (d.get("paper") or {}).get("title"),
            "fulltext_status": (d.get("fulltext") or {}).get("status"),
            "authenticated": (d.get("user") or {}).get("authenticated"),
        }

    runner.api(
        "reader_bootstrap_real_paper",
        "GET",
        "/api/reader/bootstrap",
        params={"paper_id": pid1},
        validate=check_bootstrap,
    )
    token1 = state.get("token1")

    def check_pdf_stream(r: httpx.Response, _d: Any) -> tuple[bool, Any]:
        body = r.content
        ctype = r.headers.get("content-type", "")
        ok = body.startswith(b"%PDF-") and "pdf" in ctype.lower() and r.status_code in {200, 206}
        summary = {
            "status": r.status_code,
            "content_type": ctype,
            "bytes": len(body),
            "magic": body[:5].decode("latin-1", "ignore"),
            "content_range": r.headers.get("content-range"),
            "accept_ranges": r.headers.get("accept-ranges"),
        }
        state["range_status"] = r.status_code
        return ok, summary

    if token1:
        runner.api(
            "pdf_preview_range_stream",
            "GET",
            "/api/pdf/view",
            params={"token": token1},
            headers={"Range": "bytes=0-2047"},
            validate=check_pdf_stream,
        )

        def check_download(r: httpx.Response, _d: Any) -> tuple[bool, Any]:
            body = r.content
            ok = r.status_code == 200 and body.startswith(b"%PDF-") and "attachment" in r.headers.get("content-disposition", "").lower()
            return ok, {
                "status": r.status_code,
                "content_type": r.headers.get("content-type"),
                "content_disposition": r.headers.get("content-disposition"),
                "bytes": len(body),
                "magic": body[:5].decode("latin-1", "ignore"),
            }

        runner.api(
            "pdf_download_attachment",
            "GET",
            "/api/pdf/download",
            params={"token": token1},
            validate=check_download,
        )
    runner.api(
        "pdf_invalid_token_rejected",
        "GET",
        "/api/pdf/view",
        params={"token": "invalid.token.value"},
        expected=400,
        validate=lambda r, d: (
            (d.get("error") or {}).get("code") == "invalid_pdf_token",
            {"error": d.get("error")},
        ),
    )

    # --- progress + user isolation ---
    runner.api(
        "reader_progress_save_user_a",
        "POST",
        f"/api/reader/{pid1}/progress",
        json_body={"current_page": 2, "total_pages": 12, "progress_percent": 16.7, "reading_status": "reading"},
        validate=lambda r, d: (
            (d.get("progress") or {}).get("current_page") == 2
            and (d.get("progress") or {}).get("reading_status") == "reading",
            {"progress": d.get("progress")},
        ),
    )
    runner.api(
        "auth_logout_user_a",
        "POST",
        "/api/auth/logout",
        validate=lambda r, d: (r.status_code == 200 and d.get("ok") is True, {"body": d}),
    )
    runner.api(
        "auth_register_user_b",
        "POST",
        "/api/auth/register",
        json_body={"email": email_b, "password": PASSWORD, "display_name": "Phase5 QA B"},
        validate=lambda r, d: (d.get("user", {}).get("email") == email_b, {"user": d.get("user")}),
    )
    runner.api(
        "isolation_user_b_progress_empty",
        "GET",
        f"/api/reader/{pid1}/progress",
        validate=lambda r, d: (d.get("progress") is None, {"progress": d.get("progress")}),
    )
    runner.api(
        "isolation_user_b_favorites_empty",
        "GET",
        "/api/library/favorites",
        validate=lambda r, d: (
            (d.get("total") in (0, None)) or (len(d.get("items") or d.get("favorites") or []) == 0),
            {"total": d.get("total"), "keys": list(d.keys())},
        ),
    )

    def check_b_favorites_fulltext(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        results = d.get("results") or []
        ok = r.status_code == 200 and all(item.get("paper_id") != pid1 for item in results) and d.get("total") == 0
        return ok, {"total": d.get("total"), "paper_ids": [item.get("paper_id") for item in results]}

    runner.api(
        "isolation_user_b_cannot_search_a_favorites_fulltext",
        "GET",
        "/api/fulltext/search",
        params={"q": "ROX index", "favorites_only": "true"},
        validate=check_b_favorites_fulltext,
    )
    runner.api(
        "auth_logout_user_b",
        "POST",
        "/api/auth/logout",
        validate=lambda r, d: (r.status_code == 200 and d.get("ok") is True, {"body": d}),
    )
    runner.api(
        "auth_login_user_a",
        "POST",
        "/api/auth/login",
        json_body={"email": email_a, "password": PASSWORD},
        validate=lambda r, d: (d.get("user", {}).get("email") == email_a, {"user": d.get("user")}),
    )
    runner.api(
        "isolation_user_a_progress_untouched",
        "GET",
        f"/api/reader/{pid1}/progress",
        validate=lambda r, d: (
            (d.get("progress") or {}).get("current_page") == 2,
            {"progress": d.get("progress")},
        ),
    )

    # --- fulltext extraction queue: paper 1 ---
    runner.api(
        "fulltext_status_before_extraction",
        "GET",
        f"/api/papers/{pid1}/fulltext/status",
        validate=lambda r, d: (
            d.get("paper_id") == pid1 and "ready" in d,
            {"ready": d.get("ready"), "latest_job": (d.get("latest_job") or {}).get("status")},
        ),
    )

    def process_and_wait(paper_id: int, token: str | None, key: str, *, force: bool = False) -> None:
        state[f"timeline_{key}"] = []

        def check_enqueue(r: httpx.Response, d: Any) -> tuple[bool, Any]:
            job = d.get("job") or {}
            if not job.get("id"):
                return False, {"body": short(d, 300)}
            state[f"job_{key}"] = int(job["id"])
            state[f"enqueue_{key}"] = d
            return True, {
                "job_id": job.get("id"),
                "status": job.get("status"),
                "deduplicated": d.get("deduplicated"),
                "already_processed": d.get("already_processed"),
                "message": d.get("message"),
            }

        payload: dict[str, Any] = {"force": force}
        if token:
            payload["token"] = token
        runner.api(
            f"fulltext_enqueue_{key}",
            "POST",
            f"/api/papers/{paper_id}/fulltext/process",
            json_body=payload,
            validate=check_enqueue,
        )
        job_id = state.get(f"job_{key}")
        if not job_id:
            return
        job, timeline = poll_job(http, job_id)
        state[f"timeline_{key}"] = timeline
        state[f"job_final_{key}"] = job
        enqueue_info = state.get(f"enqueue_{key}") or {}
        deduped = bool(enqueue_info.get("already_processed"))
        ok = job.get("status") == "succeeded" and job.get("progress") == 100 and (deduped or int(job.get("attempts") or 0) >= 1)
        runner.cases.append(
            {
                "name": f"fulltext_job_wait_{key}",
                "kind": "api",
                "method": "GET",
                "path": f"/api/fulltext/jobs/{job_id}",
                "input": {"paper_id": paper_id},
                "expected_status": [200],
                "http_status": 200,
                "duration_ms": None,
                "passed": bool(ok),
                "failure_reason": None if ok else f"job 未成功完成：{short(job, 300)}",
                "result_summary": short(
                    {
                        "job_id": job_id,
                        "status": job.get("status"),
                        "progress": job.get("progress"),
                        "attempts": job.get("attempts"),
                        "max_attempts": job.get("max_attempts"),
                        "message": job.get("message"),
                        "timeline": timeline,
                        "deduplicated": deduped,
                        "fulltext_id": job.get("fulltext_id"),
                    },
                    600,
                ),
            }
        )

    process_and_wait(pid1, token1, "paper1")

    def check_status_ready(paper_id: int, min_pages: int, min_chars: int):
        def validate(r: httpx.Response, d: Any) -> tuple[bool, Any]:
            ft = d.get("fulltext") or {}
            ok = (
                d.get("ready") is True
                and ft.get("status") == "ready"
                and int(ft.get("page_count") or 0) >= min_pages
                and int(ft.get("char_count") or 0) >= min_chars
                and ft.get("has_text_layer") is True
                and ft.get("ocr_status") != "needed"
                and bool(ft.get("parser_version"))
            )
            return ok, {
                "ready": d.get("ready"),
                "status": ft.get("status"),
                "page_count": ft.get("page_count"),
                "char_count": ft.get("char_count"),
                "has_text_layer": ft.get("has_text_layer"),
                "ocr_status": ft.get("ocr_status"),
                "parser_version": ft.get("parser_version"),
                "source_provider": ft.get("source_provider"),
                "pdf_version": ft.get("pdf_version"),
            }

        return validate

    runner.api(
        "fulltext_status_ready_paper1",
        "GET",
        f"/api/papers/{pid1}/fulltext/status",
        validate=check_status_ready(pid1, 5, 5000),
    )

    # --- structured extraction bundle ---
    def check_bundle(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        ft = d.get("fulltext") or {}
        sections = d.get("sections") or []
        structured = ft.get("structured") or {}
        raw_fields = structured.get("fields") if isinstance(structured.get("fields"), (dict, list)) else structured
        fields = raw_fields or {}
        field_map = {f.get("key"): f for f in fields if isinstance(f, dict)} if isinstance(fields, list) else fields
        abstract_field = field_map.get("abstract") or {}
        abstract_text = str(abstract_field.get("value") or "")
        rq_field = field_map.get("research_question") or {}
        rq_text = str(rq_field.get("value") or "")
        section_names = [s.get("section_name") for s in sections]
        ok = (
            ft.get("status") == "ready"
            and len(sections) >= 3
            and int(d.get("chunks_count") or 0) >= 5
            and bool(field_map)
            and any("abstract" in (name or "").lower() or "摘要" in (name or "") for name in section_names)
            and not abstract_text.startswith("Published:")
            and not rq_text.startswith("Published:")
        )
        state["paper1_section_names"] = section_names[:20]
        return ok, {
            "sections_count": len(sections),
            "section_names": section_names[:12],
            "chunks_count": d.get("chunks_count"),
            "field_keys": sorted(field_map.keys()),
            "abstract_preview": short(abstract_text, 180),
            "research_question_preview": short(rq_text, 160),
            "unidentified_fields": [k for k, v in field_map.items() if isinstance(v, dict) and v.get("status") != "extracted"],
            "pages_used": structured.get("pages_used"),
        }

    runner.api("fulltext_bundle_structured_parse_paper1", "GET", f"/api/papers/{pid1}/fulltext", validate=check_bundle)

    # --- fulltext search ---
    def check_ft_hits(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        results = d.get("results") or []
        cov = d.get("coverage") or {}
        ok = (
            d.get("scope") == "fulltext"
            and cov.get("searched_fulltext") is True
            and (d.get("total") or 0) >= 3
            and len(results) >= 3
            and any("rox" in (item.get("snippet") or "").lower() for item in results)
            and all(item.get("page_number") for item in results)
            and all(item.get("reader_url", "").startswith("/reader/") for item in results)
            and all(item.get("source_provider") for item in results)
            and all(item.get("pdf_version") for item in results)
            and cov.get("total_is_index_corpus_count") is True
        )
        state["ft_total"] = d.get("total")
        state["ft_first_item"] = results[0] if results else {}
        return ok, {
            "total_pages_hit": d.get("total"),
            "total_pages": d.get("total_pages"),
            "first": {k: results[0].get(k) for k in ("paper_id", "page_number", "section_name", "source_provider", "pdf_version", "reader_url")} if results else None,
            "first_snippet": short(results[0].get("snippet"), 140) if results else None,
            "coverage": cov,
        }

    runner.api(
        "fulltext_search_keyword_with_pages",
        "GET",
        "/api/fulltext/search",
        params={"q": "ROX index", "page_size": 5},
        validate=check_ft_hits,
    )

    def check_pagination(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        results = d.get("results") or []
        first = state.get("ft_first_item") or {}
        ok = (
            d.get("page") == 2
            and d.get("page_size") == 5
            and (d.get("total") or 0) == state.get("ft_total")
            and (d.get("total_pages") or 0) >= 2
            and 0 < len(results) <= 5
            and all(item.get("page_number") != first.get("page_number") or item.get("paper_id") != first.get("paper_id") for item in results)
        )
        return ok, {
            "page": d.get("page"),
            "page_size": d.get("page_size"),
            "total": d.get("total"),
            "total_pages": d.get("total_pages"),
            "titles": [short(item.get("title"), 50) for item in results],
        }

    runner.api(
        "fulltext_search_pagination_page2",
        "GET",
        "/api/fulltext/search",
        params={"q": "ROX index", "page": 2, "page_size": 5},
        validate=check_pagination,
    )

    def check_filtered(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        results = d.get("results") or []
        ok = (
            (d.get("total") or 0) >= 1
            and all(item.get("paper_id") == pid1 for item in results)
            and all(item.get("year") == 2022 for item in results)
            and all((item.get("doi") or "").lower() == OA_DOI_1 for item in results)
        )
        return ok, {
            "total": d.get("total"),
            "paper_ids": sorted({item.get("paper_id") for item in results}),
            "years": sorted({item.get("year") for item in results}),
            "sections": sorted({item.get("section_name") for item in results}),
        }

    runner.api(
        "fulltext_search_filters_year_doi_favorites",
        "GET",
        "/api/fulltext/search",
        params={"q": "ROX", "doi": OA_DOI_1, "year_from": 2022, "year_to": 2022, "favorites_only": "true", "page_size": 10},
        validate=check_filtered,
    )
    runner.api(
        "fulltext_search_year_range_outside_zero",
        "GET",
        "/api/fulltext/search",
        params={"q": "ROX", "year_from": 1990, "year_to": 1995},
        validate=lambda r, d: (
            d.get("total") == 0 and d.get("results") == [] and (d.get("coverage") or {}).get("total_is_index_corpus_count") is True,
            {"total": d.get("total"), "total_pages": d.get("total_pages")},
        ),
    )

    def check_chinese_fallback(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        cov = d.get("coverage") or {}
        ok = r.status_code == 200 and d.get("scope") == "fulltext" and cov.get("total_is_index_corpus_count") is True and isinstance(d.get("results"), list)
        return ok, {"total": d.get("total"), "query": d.get("query"), "coverage_note": short(cov.get("note"), 120)}

    runner.api(
        "fulltext_search_chinese_bigram_fallback_runs",
        "GET",
        "/api/fulltext/search",
        params={"q": "呼吸 患者", "page_size": 5},
        validate=check_chinese_fallback,
    )

    def check_metadata_scope(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        results = d.get("results") or []
        ok = (
            d.get("scope") == "metadata"
            and (d.get("coverage") or {}).get("searched_fulltext") is False
            and any(item.get("paper_id") == pid1 for item in results)
            and all(item.get("result_scope") == "metadata_only" for item in results)
            and "未搜索" in ((d.get("coverage") or {}).get("note") or "")
        )
        return ok, {
            "total": d.get("total"),
            "scope": d.get("scope"),
            "item_result_scope": [item.get("result_scope") for item in results[:3]],
            "searched_fulltext": (d.get("coverage") or {}).get("searched_fulltext"),
            "paper_statuses": [(item.get("paper_id"), item.get("fulltext_status"), item.get("fulltext_indexed")) for item in results[:5]],
            "coverage_note": short((d.get("coverage") or {}).get("note"), 160),
        }

    runner.api(
        "fulltext_search_metadata_scope_labeled",
        "GET",
        "/api/fulltext/search",
        params={"q": "ROX index", "scope": "metadata", "page_size": 5},
        validate=check_metadata_scope,
    )
    runner.api(
        "fulltext_search_missing_query_rejected",
        "GET",
        "/api/fulltext/search",
        expected=400,
        validate=lambda r, d: (bool(d.get("error")) and d["error"].get("code") in {"invalid_search_query", "invalid_query"}, {"error": d.get("error")}),
    )

    # --- process paper 2 for compare/review ---
    def check_boot2(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        pdf = d.get("pdf") or {}
        token = token_from_preview(pdf.get("preview_path"))
        state["token2"] = token
        ok = pdf.get("available") is True and bool(token)
        return ok, {"available": pdf.get("available"), "source_provider": pdf.get("source_provider"), "pdf_version": pdf.get("pdf_version"), "title": (d.get("paper") or {}).get("title")}

    runner.api("reader_bootstrap_paper2", "GET", "/api/reader/bootstrap", params={"paper_id": pid2}, validate=check_boot2)
    process_and_wait(pid2, state.get("token2"), "paper2")
    runner.api("fulltext_status_ready_paper2", "GET", f"/api/papers/{pid2}/fulltext/status", validate=check_status_ready(pid2, 3, 3000))

    def check_index_status(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        index = d.get("index") or {}
        worker = d.get("worker") or {}
        ok = int(index.get("indexed_papers") or 0) >= 2 and worker.get("enabled") is True
        return ok, {"index": index, "worker": worker}

    runner.api("fulltext_index_stats_and_worker_status", "GET", "/api/fulltext/status", validate=check_index_status)

    # --- AI summary / compare / QA / review ---
    def check_summary(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        citations = d.get("citations") or []
        one = d.get("one_sentence_summary") or {}
        fields = d.get("fields") or []
        ok = (
            d.get("generated_by") in {"extractive", "llm"}
            and bool(one.get("text"))
            and len(citations) >= 1
            and all(int(c.get("page") or 0) >= 1 for c in citations)
            and bool(d.get("source_fulltext_id"))
            and isinstance(fields, list)
            and len(fields) >= 8
        )
        return ok, {
            "generated_by": d.get("generated_by"),
            "ai_configured": d.get("ai_configured"),
            "fallback_reason": short(d.get("fallback_reason"), 100),
            "one_sentence": short(one.get("text"), 180),
            "citations_count": len(citations),
            "citation_pages": [c.get("page") for c in citations[:8]],
            "fields_count": len(fields),
            "unidentified": [f.get("label") or f.get("key") for f in fields if f.get("status") == "not_identified"],
            "notice": short(d.get("notice"), 160),
        }

    summary1 = runner.api(
        "ai_summary_paper1_grounded",
        "POST",
        f"/api/papers/{pid1}/analysis",
        json_body={"analysis_type": "summary"},
        validate=check_summary,
    )
    if summary1 is not None and summary1.status_code == 200:
        state["summary1"] = summary1.json()

    runner.api(
        "ai_summary_cached_get",
        "GET",
        f"/api/papers/{pid1}/analysis",
        validate=lambda r, d: (
            d.get("exists") is True and isinstance(d.get("analysis"), dict) and bool((d.get("analysis") or {}).get("generated_by")),
            {"exists": d.get("exists"), "generated_by": (d.get("analysis") or {}).get("generated_by")},
        ),
    )

    def check_compare(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        dims = d.get("dimensions") or []
        citations = d.get("citations") or []
        cells = [cell for dim in dims for cell in dim.get("cells") or []]
        extracted = [c for c in cells if c.get("status") == "extracted"]
        missing = [c for c in cells if c.get("status") == "not_identified"]
        ok = (
            len(dims) == 9
            and len(cells) == 18
            and len(extracted) >= 4
            and all(c.get("value") == "未识别" and not c.get("pages") for c in missing)
            and len(citations) >= 1
            and all(int(c.get("page") or 0) >= 1 for c in citations)
        )
        return ok, {
            "generated_by": d.get("generated_by"),
            "dimensions": [dim.get("label") for dim in dims],
            "cells": len(cells),
            "extracted_cells": len(extracted),
            "not_identified_cells": len(missing),
            "citations_count": len(citations),
            "sample": [
                {
                    "dimension": dim.get("label"),
                    "cells": [{"status": c.get("status"), "pages": c.get("pages"), "value": short(c.get("value"), 80)} for c in dim.get("cells") or []],
                }
                for dim in dims[:3]
            ],
            "caveats": d.get("caveats"),
        }

    runner.api(
        "ai_compare_two_papers",
        "POST",
        "/api/ai/compare",
        json_body={"paper_ids": [pid1, pid2], "focus": "research methods and limitations"},
        validate=check_compare,
    )

    def check_qa_grounded(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        citations = d.get("citations") or []
        ok = (
            d.get("insufficient_evidence") is False
            and bool(d.get("answer"))
            and len(citations) >= 1
            and all(int(c.get("page") or 0) >= 1 for c in citations)
            and all(c.get("paper_id") in {pid1, pid2} for c in citations)
        )
        return ok, {
            "generated_by": d.get("generated_by"),
            "insufficient_evidence": d.get("insufficient_evidence"),
            "answer": short(d.get("answer"), 220),
            "citations_count": len(citations),
            "citation_pages": [(c.get("paper_id"), c.get("page")) for c in citations[:8]],
        }

    runner.api(
        "ai_qa_grounded_question",
        "POST",
        "/api/ai/qa",
        json_body={"question": "What is the ROX index and how was high-flow nasal cannula failure evaluated?", "paper_ids": [pid1, pid2]},
        validate=check_qa_grounded,
    )

    def check_qa_no_evidence(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        ok = d.get("insufficient_evidence") is True and (d.get("citations") or []) == [] and bool(d.get("answer"))
        return ok, {
            "insufficient_evidence": d.get("insufficient_evidence"),
            "answer": short(d.get("answer"), 220),
            "citations_count": len(d.get("citations") or []),
            "generated_by": d.get("generated_by"),
        }

    runner.api(
        "ai_qa_no_evidence_not_fabricated",
        "POST",
        "/api/ai/qa",
        json_body={"question": "zzzqqq flibbertigibbet xylophone quasar?", "paper_ids": [pid1, pid2]},
        validate=check_qa_no_evidence,
    )

    def check_review(r: httpx.Response, d: Any) -> tuple[bool, Any]:
        sections = d.get("sections") or []
        citations = d.get("citations") or []
        items = [item for sec in sections for item in sec.get("items") or []]
        ok = (
            len(sections) == 4
            and len(items) >= 3
            and len(citations) >= 1
            and all(int(c.get("page") or 0) >= 1 for c in citations)
            and bool(d.get("caveats"))
            and all(item.get("reader_url", "").startswith("/reader/") for item in items)
        )
        return ok, {
            "generated_by": d.get("generated_by"),
            "topic": d.get("topic"),
            "sections": [{"title": sec.get("title"), "items": len(sec.get("items") or [])} for sec in sections],
            "items_count": len(items),
            "citations_count": len(citations),
            "caveats": d.get("caveats"),
        }

    runner.api(
        "ai_review_two_papers",
        "POST",
        "/api/ai/review",
        json_body={"paper_ids": [pid1, pid2], "topic": "Clinical prediction models and sharing research data"},
        validate=check_review,
    )
    runner.api(
        "ai_compare_missing_paper_handled",
        "POST",
        "/api/ai/compare",
        json_body={"paper_ids": [pid1, 99999999], "focus": "methods"},
        expected=404,
        validate=lambda r, d: (bool(d.get("error")), {"error": d.get("error")}),
    )

    # --- auth gates on fresh anonymous client ---
    anon = httpx.Client(base_url=runner.base_url, timeout=30.0, follow_redirects=True)
    try:
        runner.api(
            "anonymous_progress_rejected",
            "GET",
            f"/api/reader/{pid1}/progress",
            expected=401,
            client=anon,
            validate=lambda r, d: ((d.get("error") or {}).get("code") == "not_authenticated", {"error": d.get("error")}),
        )
        runner.api(
            "anonymous_analysis_rejected",
            "POST",
            f"/api/papers/{pid1}/analysis",
            json_body={"analysis_type": "summary"},
            expected=401,
            client=anon,
            validate=lambda r, d: ((d.get("error") or {}).get("code") == "not_authenticated", {"error": d.get("error")}),
        )
        runner.api(
            "anonymous_favorites_fulltext_rejected",
            "GET",
            "/api/fulltext/search",
            params={"q": "ROX", "favorites_only": "true"},
            expected=401,
            client=anon,
            validate=lambda r, d: ((d.get("error") or {}).get("code") == "not_authenticated", {"error": d.get("error")}),
        )
    finally:
        anon.close()


def run_browser_tests(runner: Runner, state: dict[str, Any]) -> None:
    from playwright.sync_api import sync_playwright

    base = runner.base_url
    pid1, pid2 = state["pid1"], state["pid2"]
    email, password = state["email_a"], state["password"]
    prefix = f"{runner.mode}_"
    ev = runner.evidence_dir

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1440, "height": 950}, locale="zh-CN")
        page = context.new_page()
        console_logs: list[str] = []
        page_errors: list[str] = []

        def on_console(msg):
            if msg.type in {"error", "warning"}:
                console_logs.append(f"{msg.type}: {msg.text}")

        page.on("console", on_console)
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # ---------- login through real UI ----------
        started = time.perf_counter()
        try:
            page.goto(f"{base}/library", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#auth-email", timeout=30000)
            page.fill("#auth-email", email)
            page.fill("#auth-password", password)
            page.click("#auth-submit")
            page.wait_for_selector("#library-dashboard:not([hidden])", timeout=30000)
            ok = True
            detail = {"url": page.url, "dashboard_visible": True}
            failure = None
        except Exception as exc:  # noqa: BLE001
            ok, detail, failure = False, None, f"{type(exc).__name__}: {exc}"
        runner.browser_case(
            "ui_login_library_dashboard",
            "/library",
            passed=ok,
            detail=detail,
            duration_ms=int((time.perf_counter() - started) * 1000),
            failure_reason=failure,
        )

        # ---------- Reader: load, thumbnails, navigation, zoom, rotate, fullscreen, search, notes, AI ----------
        started = time.perf_counter()
        reader_detail: dict[str, Any] = {}
        reader_err: str | None = None
        try:
            page.goto(f"{base}/reader/{pid1}", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#reader-page canvas", timeout=60000)
            time.sleep(1.5)
            canvas_info = page.evaluate(
                "() => { const c=document.querySelector('#reader-page canvas'); return c ? {w:c.width,h:c.height} : null; }"
            )
            reader_detail["canvas"] = canvas_info
            reader_detail["pages_total"] = page.locator("#reader-page-total").inner_text(timeout=10000)
            reader_detail["zoom_initial"] = page.locator("#reader-zoom-label").inner_text(timeout=10000)
            reader_detail["source_label"] = page.locator("#reader-source-label").inner_text(timeout=10000)
            reader_detail["progress_label"] = page.locator("#reader-progress-label").inner_text(timeout=10000)
            reader_detail["fulltext_status_label"] = short(page.locator("#reader-fulltext-status").inner_text(timeout=10000), 120)
            reader_detail["text_layer_spans"] = page.locator(".textLayer span").count()
            time.sleep(2.0)
            reader_detail["thumbnail_canvases_initial"] = page.locator(".reader-thumb canvas").count()
            reader_detail["error_box_visible"] = page.locator("#reader-error").is_visible()
            page.screenshot(path=str(ev / f"{prefix}reader.png"), full_page=False)

            # next page (initial page may already be restored from saved progress)
            page_before_next = int(page.locator("#reader-page-input").input_value() or "1")
            expected_next = str(page_before_next + 1)
            page.click("#reader-next")
            changed = wait_until(
                lambda: page.locator("#reader-page-input").input_value() == expected_next
                and f"{expected_next} /" in page.locator("#reader-progress-label").inner_text(),
                15.0,
            )
            reader_detail["page_before_next"] = page_before_next
            reader_detail["next_page_value"] = page.locator("#reader-page-input").input_value()
            reader_detail["next_page_ok"] = bool(changed)

            # direct page input jump to 5
            page.fill("#reader-page-input", "5")
            page.press("#reader-page-input", "Enter")
            jumped = wait_until(
                lambda: page.locator("#reader-page-input").input_value() == "5"
                and "5 /" in page.locator("#reader-progress-label").inner_text(),
                15.0,
            )
            reader_detail["page_jump_5_ok"] = bool(jumped)

            # zoom in
            zoom_before = page.locator("#reader-zoom-label").inner_text()
            page.click("#reader-zoom-in")
            zoomed = wait_until(lambda: page.locator("#reader-zoom-label").inner_text() != zoom_before, 10.0)
            reader_detail["zoom_in"] = {"before": zoom_before, "after": page.locator("#reader-zoom-label").inner_text(), "changed": bool(zoomed)}
            page.click("#reader-zoom-out")
            time.sleep(0.8)
            page.click("#reader-fit-width")
            time.sleep(0.8)
            reader_detail["zoom_fit_width"] = page.locator("#reader-zoom-label").inner_text()
            page.click("#reader-fit-height")
            time.sleep(0.8)
            reader_detail["zoom_fit_height"] = page.locator("#reader-zoom-label").inner_text()
            page.click("#reader-rotate")
            time.sleep(0.8)
            reader_detail["rotate_clicked"] = True

            # fullscreen: enter via toolbar button, then exit via the same button (topbar stays visible)
            try:
                page.click("#reader-fullscreen")
                fs_entered = wait_until(lambda: page.evaluate("() => !!document.fullscreenElement"), 6.0)
                reader_detail["fullscreen_supported_in_headless"] = bool(fs_entered)
                fs_exited = False
                if fs_entered:
                    page.click("#reader-fullscreen")
                    fs_exited = wait_until(lambda: not page.evaluate("() => !!document.fullscreenElement"), 6.0)
                    if not fs_exited:
                        page.keyboard.press("Escape")
                        fs_exited = wait_until(lambda: not page.evaluate("() => !!document.fullscreenElement"), 4.0)
                reader_detail["fullscreen_exited"] = bool(fs_exited)
                time.sleep(0.5)
            except Exception as exc:  # noqa: BLE001
                reader_detail["fullscreen_error"] = f"{type(exc).__name__}: {exc}"

            # keyboard page turn (blur any focused input first, then use the document-level shortcut)
            page.evaluate("() => { const el=document.activeElement; if (el && el.blur) el.blur(); }")
            time.sleep(0.4)
            before_key = page.locator("#reader-page-input").input_value()
            page.keyboard.press("ArrowRight")
            expected_key = str(min(12, int(before_key) + 1))
            key_changed = wait_until(
                lambda: page.locator("#reader-page-input").input_value() == expected_key
                and f"{expected_key} /" in page.locator("#reader-progress-label").inner_text(),
                12.0,
            )
            reader_detail["keyboard_next"] = {"before": before_key, "after": page.locator("#reader-page-input").input_value(), "changed": bool(key_changed)}

            # go to page 7, blur to commit the number input, then let debounce save progress
            page.fill("#reader-page-input", "7")
            page.evaluate("() => document.getElementById('reader-page-input').blur()")
            jump7 = wait_until(
                lambda: page.locator("#reader-page-input").input_value() == "7"
                and "7 /" in page.locator("#reader-progress-label").inner_text(),
                12.0,
            )
            reader_detail["page_jump_7_ok"] = bool(jump7)
            time.sleep(2.5)
            saved = page.evaluate(f"async () => {{ const r = await fetch('/api/reader/{pid1}/progress', {{credentials:'same-origin'}}); return await r.json(); }}")
            reader_detail["saved_progress"] = (saved or {}).get("progress")

            # reload and check progress restored
            page.reload(wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#reader-page canvas", timeout=60000)
            restored = wait_until(lambda: page.locator("#reader-page-input").input_value() == "7", 15.0)
            reader_detail["progress_restored_after_reload"] = bool(restored)
            reader_detail["page_after_reload"] = page.locator("#reader-page-input").input_value()

            # in-PDF search
            page.locator('[data-left-tab="search"]').click()
            page.fill("#reader-search-input", "ROX index")
            page.click("#reader-search-form button[type=submit]")
            hits_ready = wait_until(lambda: page.locator(".reader-search-hit").count() > 0, 20.0)
            reader_detail["pdf_search_hits"] = page.locator(".reader-search-hit").count()
            reader_detail["pdf_search_summary"] = page.locator("#reader-search-summary").inner_text()
            if hits_ready:
                page.locator(".reader-search-hit").first.click()
                highlight_ready = wait_until(lambda: page.locator(".reader-hit").count() > 0, 12.0)
                reader_detail["pdf_search_highlight_count"] = page.locator(".reader-hit").count()
                reader_detail["pdf_search_after_click_page"] = page.locator("#reader-page-input").input_value()
                reader_detail["pdf_search_located"] = bool(highlight_ready)

            # thumbnails tab canvases
            page.locator('[data-left-tab="thumbs"]').click()
            time.sleep(0.8)
            reader_detail["thumbnail_canvases_after_tab"] = page.locator(".reader-thumb canvas").count()

            # notes
            page.locator('[data-right-tab="notes"]').click()
            page.fill("#reader-note-text", f"Phase5 {runner.mode} reading note {uuid.uuid4().hex[:6]}")
            page.click("#reader-note-save")
            note_saved = wait_until(lambda: "笔记已保存" in page.locator("#reader-note-status").inner_text(), 12.0)
            reader_detail["note_save_status"] = page.locator("#reader-note-status").inner_text()
            reader_detail["note_saved"] = bool(note_saved)

            # reader AI summary panel
            page.locator('[data-right-tab="ai"]').click()
            page.click("#reader-ai-generate")
            ai_ready = wait_until(lambda: len(page.locator("#reader-ai-result").inner_text().strip()) > 30, 25.0)
            reader_detail["reader_ai_summary_loaded"] = bool(ai_ready)
            reader_detail["reader_ai_preview"] = short(page.locator("#reader-ai-result").inner_text(), 160)
            reader_detail["console_errors"] = list(console_logs)
            reader_detail["page_errors"] = list(page_errors)
            page.screenshot(path=str(ev / f"{prefix}reader_scrolled.png"), full_page=False)

            checks = [
                canvas_info and canvas_info.get("w", 0) > 300,
                reader_detail["pages_total"].strip() not in {"", "–"},
                "来源" in reader_detail["source_label"] and "版本" in reader_detail["source_label"],
                reader_detail["text_layer_spans"] > 20,
                reader_detail["thumbnail_canvases_after_tab"] >= 1,
                reader_detail.get("next_page_ok"),
                reader_detail.get("page_jump_5_ok"),
                reader_detail.get("zoom_in", {}).get("changed"),
                reader_detail.get("fullscreen_supported_in_headless") is True,
                reader_detail.get("fullscreen_exited") is True,
                bool(reader_detail.get("keyboard_next", {}).get("changed")),
                reader_detail.get("page_jump_7_ok") is True,
                (reader_detail.get("saved_progress") or {}).get("current_page") == 7,
                reader_detail.get("progress_restored_after_reload"),
                reader_detail.get("pdf_search_hits", 0) > 0,
                reader_detail.get("pdf_search_located") is True,
                reader_detail.get("note_saved") is True and "笔记已保存" in reader_detail.get("note_save_status", ""),
                reader_detail.get("reader_ai_summary_loaded") is True,
                not reader_detail["error_box_visible"],
                not console_logs,
                not page_errors,
            ]
            ok = all(bool(x) for x in checks)
            if not ok:
                reader_err = f"reader assertions failed: {[i for i, x in enumerate(checks) if not bool(x)]}"
        except Exception as exc:  # noqa: BLE001
            ok, reader_err = False, f"{type(exc).__name__}: {exc}"
            try:
                page.screenshot(path=str(ev / f"{prefix}reader_failure.png"), full_page=False)
            except Exception:
                pass
        runner.browser_case(
            "ui_reader_pdfjs_full_flow",
            f"/reader/{pid1}",
            passed=ok,
            detail=reader_detail,
            evidence=f"{prefix}reader.png",
            duration_ms=int((time.perf_counter() - started) * 1000),
            failure_reason=reader_err,
        )

        # ---------- Fulltext page ----------
        started = time.perf_counter()
        ft_detail: dict[str, Any] = {}
        ft_err: str | None = None
        try:
            console_logs.clear(); page_errors.clear()
            page.goto(f"{base}/fulltext?q=ROX+index", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector(".p5-card", timeout=30000)
            time.sleep(1.0)
            ft_detail["card_count"] = page.locator(".p5-card").count()
            ft_detail["coverage"] = short(page.locator("#ft-coverage").inner_text(), 220)
            ft_detail["first_card"] = short(page.locator(".p5-card").first.inner_text(), 220)
            ft_detail["error_visible"] = page.locator("#ft-error").is_visible()
            page.screenshot(path=str(ev / f"{prefix}fulltext.png"), full_page=True)

            # metadata scope toggle through real UI
            page.locator('[data-scope="metadata"]').click()
            page.fill("#ft-q", "ROX index")
            page.click("#ft-submit")
            meta_ready = wait_until(lambda: page.locator(".p5-card").count() > 0 and "仅元数据" in page.locator("#ft-scope-note").inner_text() + page.locator("#ft-coverage").inner_text(), 20.0)
            ft_detail["metadata_scope_toggle_ok"] = bool(meta_ready)
            ft_detail["metadata_coverage"] = short(page.locator("#ft-coverage").inner_text(), 180)
            ft_detail["console_errors"] = list(console_logs)
            ft_detail["page_errors"] = list(page_errors)
            ok = (
                ft_detail["card_count"] >= 1
                and "ROX" in ft_detail["first_card"]
                and not ft_detail["error_visible"]
                and ft_detail["metadata_scope_toggle_ok"]
                and not console_logs
                and not page_errors
            )
            if not ok:
                ft_err = "fulltext page assertions failed"
        except Exception as exc:  # noqa: BLE001
            ok, ft_err = False, f"{type(exc).__name__}: {exc}"
        runner.browser_case(
            "ui_fulltext_search_page",
            "/fulltext?q=ROX+index",
            passed=ok,
            detail=ft_detail,
            evidence=f"{prefix}fulltext.png",
            duration_ms=int((time.perf_counter() - started) * 1000),
            failure_reason=ft_err,
        )

        # ---------- Analysis page ----------
        started = time.perf_counter()
        an_detail: dict[str, Any] = {}
        an_err: str | None = None
        try:
            console_logs.clear(); page_errors.clear()
            page.goto(f"{base}/paper/{pid1}/analysis", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#analysis-title", timeout=20000)
            wait_until(lambda: "正在加载" not in page.locator("#analysis-title").inner_text(), 15.0)
            time.sleep(2.0)
            if not page.locator("#analysis-result").is_visible():
                page.click("#analysis-generate")
                page.wait_for_selector("#analysis-result:not([hidden])", timeout=30000)
            an_detail["title"] = short(page.locator("#analysis-title").inner_text(), 120)
            an_detail["result_visible"] = page.locator("#analysis-result").is_visible()
            an_detail["result_preview"] = short(page.locator("#analysis-result").inner_text(), 240)
            an_detail["field_items"] = page.locator("#analysis-structure .p5-struct-item").count()
            an_detail["section_items"] = page.locator("#analysis-sections .p5-section-item").count()
            an_detail["structure_preview"] = short(page.locator("#analysis-structure").inner_text(), 220)
            an_detail["error_visible"] = page.locator("#analysis-error").is_visible()
            an_detail["console_errors"] = list(console_logs)
            an_detail["page_errors"] = list(page_errors)
            page.screenshot(path=str(ev / f"{prefix}analysis.png"), full_page=True)
            ok = (
                an_detail["result_visible"]
                and an_detail["field_items"] >= 8
                and an_detail["section_items"] >= 3
                and not an_detail["error_visible"]
                and not console_logs
                and not page_errors
            )
            if not ok:
                an_err = "analysis page assertions failed"
        except Exception as exc:  # noqa: BLE001
            ok, an_err = False, f"{type(exc).__name__}: {exc}"
        runner.browser_case(
            "ui_analysis_structured_summary_page",
            f"/paper/{pid1}/analysis",
            passed=ok,
            detail=an_detail,
            evidence=f"{prefix}analysis.png",
            duration_ms=int((time.perf_counter() - started) * 1000),
            failure_reason=an_err,
        )

        # ---------- AI workspace page ----------
        started = time.perf_counter()
        ai_detail: dict[str, Any] = {}
        ai_err: str | None = None
        try:
            console_logs.clear(); page_errors.clear()
            page.goto(f"{base}/ai", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#ai-workspace:not([hidden])", timeout=20000)
            wait_until(lambda: page.locator(".p5-paper-option").count() >= 2, 15.0)
            ai_detail["paper_options"] = page.locator(".p5-paper-option").count()
            checks = page.locator(".p5-paper-option input:not([disabled])")
            ai_detail["enabled_options"] = checks.count()
            for index in range(min(2, checks.count())):
                checks.nth(index).check()
            page.click("#ai-compare-btn")
            compare_ready = wait_until(lambda: "对比维度" in page.locator("#ai-result").inner_text(), 25.0)
            ai_detail["compare_ok"] = bool(compare_ready)
            ai_detail["compare_preview"] = short(page.locator("#ai-result").inner_text(), 200)
            page.screenshot(path=str(ev / f"{prefix}ai.png"), full_page=True)

            page.locator('[data-ai-tab="qa"]').click()
            page.fill("#ai-qa-question", "What is the ROX index used for?")
            page.click("#ai-qa-btn")
            qa_ready = wait_until(lambda: "文献问答" in page.locator("#ai-result").inner_text() and len(page.locator("#ai-result").inner_text()) > 80, 25.0)
            ai_detail["qa_ok"] = bool(qa_ready)
            ai_detail["qa_preview"] = short(page.locator("#ai-result").inner_text(), 180)

            page.locator('[data-ai-tab="review"]').click()
            page.fill("#ai-review-topic", "Clinical prediction models")
            page.click("#ai-review-btn")
            review_ready = wait_until(lambda: "研究主题概述" in page.locator("#ai-result").inner_text(), 25.0)
            ai_detail["review_ok"] = bool(review_ready)
            ai_detail["review_preview"] = short(page.locator("#ai-result").inner_text(), 180)
            ai_detail["console_errors"] = list(console_logs)
            ai_detail["page_errors"] = list(page_errors)
            ok = (
                ai_detail["enabled_options"] >= 2
                and ai_detail["compare_ok"]
                and ai_detail["qa_ok"]
                and ai_detail["review_ok"]
                and not console_logs
                and not page_errors
            )
            if not ok:
                ai_err = "AI workspace assertions failed"
        except Exception as exc:  # noqa: BLE001
            ok, ai_err = False, f"{type(exc).__name__}: {exc}"
        runner.browser_case(
            "ui_ai_compare_qa_review_page",
            "/ai",
            passed=ok,
            detail=ai_detail,
            evidence=f"{prefix}ai.png",
            duration_ms=int((time.perf_counter() - started) * 1000),
            failure_reason=ai_err,
        )

        # ---------- Mobile reader adaptation ----------
        started = time.perf_counter()
        mob_detail: dict[str, Any] = {}
        mob_err: str | None = None
        try:
            cookies = context.cookies()
            mob_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", is_mobile=True, has_touch=True)
            mob_ctx.add_cookies(cookies)
            mpage = mob_ctx.new_page()
            m_errors: list[str] = []
            m_console: list[str] = []
            m_bad_responses: list[tuple[int, str]] = []
            mpage.on("pageerror", lambda err: m_errors.append(str(err)))
            mpage.on("console", lambda msg: m_console.append(f"{msg.type}: {msg.text}") if msg.type in {"error", "warning"} else None)
            mpage.on("response", lambda r: m_bad_responses.append((r.status, r.url)) if r.status >= 400 else None)
            attempts = 0
            last_mobile_error: Exception | None = None
            for attempt in range(2):
                attempts += 1
                try:
                    mpage.goto(f"{base}/reader/{pid1}", wait_until="domcontentloaded", timeout=60000)
                    mpage.wait_for_selector("#reader-page canvas", timeout=35000)
                    break
                except Exception as exc:  # noqa: BLE001
                    last_mobile_error = exc
                    time.sleep(2.0)
            if last_mobile_error is not None and mpage.locator("#reader-page canvas").count() == 0:
                mob_detail["diagnostics"] = {
                    "paper_title": mpage.locator("#reader-paper-title").inner_text() if mpage.locator("#reader-paper-title").count() else None,
                    "error_box": mpage.locator("#reader-error").inner_text() if mpage.locator("#reader-error").count() and mpage.locator("#reader-error").is_visible() else None,
                    "console": m_console[:8],
                    "page_errors": m_errors[:8],
                    "bad_responses": m_bad_responses[:8],
                }
                try:
                    mpage.screenshot(path=str(ev / f"{prefix}reader_mobile_failure.png"), full_page=False)
                except Exception:
                    pass
                raise last_mobile_error
            mob_detail["load_attempts"] = attempts
            time.sleep(2.0)
            mob_detail["canvas"] = mpage.evaluate("() => { const c=document.querySelector('#reader-page canvas'); return c ? {w:c.width,h:c.height} : null; }")
            mob_detail["viewport"] = [390, 844]
            mob_detail["scroll_width"] = mpage.evaluate("() => document.documentElement.scrollWidth")
            mob_detail["client_width"] = mpage.evaluate("() => document.documentElement.clientWidth")
            mob_detail["left_open_before"] = mpage.locator("#reader-left").evaluate("el => el.classList.contains('is-open')")
            mpage.click("#reader-toggle-left")
            time.sleep(0.6)
            mob_detail["left_open_after"] = mpage.locator("#reader-left").evaluate("el => el.classList.contains('is-open')")
            mpage.screenshot(path=str(ev / f"{prefix}reader_mobile.png"), full_page=False)
            mob_detail["page_errors"] = m_errors
            ok = (
                bool(mob_detail["canvas"] and mob_detail["canvas"].get("w", 0) > 150)
                and mob_detail["left_open_before"] is False
                and mob_detail["left_open_after"] is True
                and mob_detail["scroll_width"] <= mob_detail["client_width"] + 2
                and not m_errors
            )
            if not ok:
                mob_err = "mobile reader assertions failed"
            mob_ctx.close()
        except Exception as exc:  # noqa: BLE001
            ok, mob_err = False, f"{type(exc).__name__}: {exc}"
        runner.browser_case(
            "ui_reader_mobile_adaptation",
            f"/reader/{pid1} (390x844)",
            passed=ok,
            detail=mob_detail,
            evidence=f"{prefix}reader_mobile.png",
            duration_ms=int((time.perf_counter() - started) * 1000),
            failure_reason=mob_err,
        )

        browser.close()


def build_report(runner: Runner) -> dict[str, Any]:
    passed = sum(1 for c in runner.cases if c["passed"])
    total = len(runner.cases)
    by_kind: dict[str, dict[str, int]] = {}
    for case in runner.cases:
        bucket = by_kind.setdefault(case["kind"], {"total": 0, "passed": 0, "failed": 0})
        bucket["total"] += 1
        bucket["passed" if case["passed"] else "failed"] += 1
    failed = [{"name": c["name"], "failure_reason": c["failure_reason"]} for c in runner.cases if not c["passed"]]
    return {
        "phase": "phase5",
        "mode": runner.mode,
        "base_url": runner.base_url,
        "started_at": runner.notes.get("started_at"),
        "finished_at": utc_now(),
        "summary": {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "by_kind": by_kind,
            "all_passed": passed == total and total > 0,
        },
        "meta": {k: v for k, v in runner.notes.items() if k not in {"mode", "base_url", "started_at"}},
        "failed_cases": failed,
        "cases": runner.cases,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="PaperFind Phase 5 quality checks")
    parser.add_argument("--mode", choices=["local", "online"], required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--evidence-dir", default="phase5_evidence")
    args = parser.parse_args()

    runner = Runner(args.mode, args.base_url, Path(args.evidence_dir))
    http = httpx.Client(base_url=runner.base_url, timeout=180.0, follow_redirects=True, headers={"User-Agent": "PaperFind-Phase5-QA/1.0"})
    runner.http = http
    state: dict[str, Any] = {}
    try:
        run_api_tests(runner, http, state)
        # Publish state needed by browser tests even if the full suite is still running.
        runner.notes["paper_id_1"] = state.get("pid1")
        runner.notes["paper_id_2"] = state.get("pid2")
        runner.notes["account_email"] = state.get("email_a")
        runner.notes["password_used"] = "shared QA password (not a real user credential)"
        runner.notes["range_http_status"] = state.get("range_status")
        runner.notes["ft_total_pages_hit"] = state.get("ft_total")
        runner.notes["paper1_section_names"] = state.get("paper1_section_names")
        runner.notes["job_timeline_paper1"] = state.get("timeline_paper1", [])
        runner.notes["job_timeline_paper2"] = state.get("timeline_paper2", [])
        try:
            run_browser_tests(runner, state)
        except Exception as exc:  # noqa: BLE001
            runner.browser_case(
                "ui_browser_suite",
                "/",
                passed=False,
                detail=None,
                failure_reason=f"{type(exc).__name__}: {exc}",
            )
    finally:
        http.close()

    report = build_report(runner)
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"mode": report["mode"], "summary": report["summary"], "failed_cases": report["failed_cases"]}, ensure_ascii=False, indent=2))
    return 0 if report["summary"]["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())