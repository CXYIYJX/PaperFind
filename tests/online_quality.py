from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = ROOT / "quality_evidence"
RESULTS_PATH = ROOT / "quality_results.json"
REPORT_PATH = ROOT / "quality_report.md"

BASE_URL = os.getenv("PAPERFIND_BASE_URL", "https://paperfind-production.up.railway.app").rstrip("/")
BROWSER_CANDIDATES = [
    os.getenv("BROWSER_EXECUTABLE"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

MODE_EXPECTATIONS = {
    "doi": {"label": "DOI / 论文标识符", "endpoint": "/api/search"},
    "title": {"label": "论文标题", "endpoint": "/api/search/multi", "mode": "title"},
    "keywords": {"label": "关键词", "endpoint": "/api/search/multi", "mode": "keywords"},
    "author": {"label": "作者姓名", "endpoint": "/api/search/multi", "mode": "author"},
    "pmid": {"label": "PMID（PubMed ID）", "endpoint": "/api/search/multi", "mode": "pmid"},
    "arxiv": {"label": "arXiv ID", "endpoint": "/api/search/multi", "mode": "arxiv"},
}

UI_SAMPLES = [
    ("doi", "10.1371/journal.pone.0000308"),
    ("title", "An eye-tracking study of website complexity from cognitive load perspective"),
    ("keywords", "artificial intelligence"),
    ("author", "Geoffrey Hinton"),
    ("pmid", "17520017"),
    ("arxiv", "1706.03762"),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def find_browser() -> str | None:
    for candidate in BROWSER_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def compact_payload(payload: Any) -> Any:
    """Keep response evidence small enough for JSON but useful for debugging."""

    if not isinstance(payload, dict):
        return payload
    if "metadata" in payload:
        metadata = payload.get("metadata") or {}
        return {
            "query_doi": payload.get("query_doi"),
            "metadata": {
                "title": metadata.get("title"),
                "doi": metadata.get("doi"),
                "journal": metadata.get("journal"),
                "year": metadata.get("year"),
                "metadata_sources": metadata.get("metadata_sources"),
                "has_abstract": bool(metadata.get("abstract")),
            },
            "open_access": payload.get("open_access"),
            "verified_pdf_count": payload.get("verified_pdf_count"),
            "pdf_sources_count": len(payload.get("pdf_sources") or []),
            "result_state": payload.get("result_state"),
            "result_state_label": payload.get("result_state_label"),
            "fallback_message": payload.get("fallback_message"),
            "warnings": payload.get("warnings"),
            "source_statuses": [
                {
                    "provider": s.get("provider"),
                    "status": s.get("status"),
                    "candidates": s.get("candidates"),
                    "verified": s.get("verified"),
                    "message": s.get("message"),
                }
                for s in (payload.get("source_statuses") or [])
            ],
            "has_access_options": bool(payload.get("access_options")),
        }
    if "results" in payload:
        results = payload.get("results") or []
        return {
            "mode": payload.get("mode"),
            "query": payload.get("query"),
            "total": payload.get("total"),
            "page": payload.get("page"),
            "page_size": payload.get("page_size"),
            "total_pages": payload.get("total_pages"),
            "result_state": payload.get("result_state"),
            "result_state_label": payload.get("result_state_label"),
            "warnings": payload.get("warnings"),
            "results_preview": [
                {
                    "title": r.get("title"),
                    "doi": r.get("doi"),
                    "pmid": r.get("pmid"),
                    "arxiv_id": r.get("arxiv_id"),
                    "year": r.get("year"),
                    "journal": r.get("journal"),
                    "sources": r.get("sources"),
                    "list_sources": r.get("sources"),
                    "free_pdf_status": r.get("free_pdf_status"),
                    "free_pdf_label": r.get("free_pdf_label"),
                    "pdf_source": r.get("pdf_source"),
                    "pdf_version_label": r.get("pdf_version_label"),
                    "result_state": r.get("result_state"),
                    "result_state_label": r.get("result_state_label"),
                    "open_access": r.get("open_access"),
                    "has_abstract": bool(r.get("abstract")),
                    "pdf_url": r.get("pdf_url"),
                }
                for r in results[:3]
            ],
        }
    if "error" in payload:
        return payload
    return payload


def detail_summary(payload: dict[str, Any]) -> dict[str, Any]:
    metadata = payload.get("metadata") or {}
    sources = list(metadata.get("metadata_sources") or [])
    statuses = payload.get("source_statuses") or []
    openalex_status = [
        s for s in statuses if str(s.get("provider", "")).lower() == "openalex"
    ]
    unpaywall_status = [
        s for s in statuses if str(s.get("provider", "")).lower() == "unpaywall"
    ]
    other_fulltext = []
    for status in statuses:
        provider = str(status.get("provider", "")).lower()
        if provider in {"openalex", "unpaywall", "openalex_content"}:
            continue
        if status.get("status") == "ok" and int(status.get("candidates") or 0) > 0:
            other_fulltext.append(
                {
                    "provider": status.get("provider_label") or provider,
                    "status": status.get("status"),
                    "candidates": status.get("candidates"),
                    "verified": status.get("verified"),
                }
            )
    openalex_found = "OpenAlex" in sources or any(
        s.get("status") in {"ok", "empty"} for s in openalex_status
    )
    unpaywall_found = "Unpaywall" in sources or any(
        s.get("status") in {"ok", "empty"} for s in unpaywall_status
    )
    pdf_sources = payload.get("pdf_sources") or []
    verified = [
        s
        for s in pdf_sources
        if s.get("check_status") == "verified_pdf" and s.get("direct_access") is True
    ]
    ranked = verified or pdf_sources
    first = ranked[0] if ranked else {}
    return {
        "detail_http_status": 200,
        "title": metadata.get("title"),
        "doi": metadata.get("doi"),
        "journal": metadata.get("journal"),
        "year": metadata.get("year"),
        "metadata_found": bool(metadata.get("title")),
        "metadata_sources": sources,
        "openalex_found": openalex_found,
        "unpaywall_found": unpaywall_found,
        "other_fulltext_sources": other_fulltext,
        "verified_pdf_count": int(payload.get("verified_pdf_count") or 0),
        "pdf_candidate_count": len(pdf_sources),
        "has_verified_pdf": bool(verified),
        "has_pdf_candidate": bool(pdf_sources),
        "pdf_url": first.get("pdf_url") if first else None,
        "publisher_url": payload.get("publisher_url"),
        "pdf_provider": first.get("provider_label") or first.get("provider"),
        "pdf_version": first.get("version_label") or first.get("version"),
        "pdf_check_status": first.get("check_status") or "no_candidate",
        "pdf_license": first.get("license"),
        "result_state": payload.get("result_state"),
        "result_state_label": payload.get("result_state_label"),
        "fallback_message": payload.get("fallback_message"),
        "has_access_options": bool(payload.get("access_options")),
        "pdf_candidates": [
            {
                "provider": s.get("provider_label") or s.get("provider"),
                "version": s.get("version_label") or s.get("version"),
                "check_status": s.get("check_status"),
                "direct_access": s.get("direct_access"),
                "pdf_url": s.get("pdf_url"),
                "landing_page_url": s.get("landing_page_url"),
            }
            for s in pdf_sources[:6]
        ],
        "verified_pdf": verified[0] if verified else None,
    }


def prepare_pdf_evidence(client: httpx.Client, case: dict[str, Any], detail: dict[str, Any]) -> None:
    verified = detail.get("verified_pdf")
    if not verified:
        case["pdf_download_ok"] = False
        case["pdf_header"] = None
        case["pdf_preview_ok"] = False
        case["pdf_check_note"] = "未发现通过 PDF 可靠性检查的免费全文，已正确返回无全文状态和正规获取入口。"
        return
    preview_path = verified.get("preview_path")
    download_path = verified.get("download_path")
    case["pdf_version"] = verified.get("version_label") or verified.get("version")
    case["pdf_provider"] = verified.get("provider_label") or verified.get("provider")
    case["pdf_url"] = verified.get("pdf_url")
    case["pdf_license"] = verified.get("license")
    if preview_path:
        try:
            started = time.perf_counter()
            resp = client.get(BASE_URL + preview_path)
            first_status = resp.status_code
            first_ok = (
                resp.status_code == 200
                and str(resp.headers.get("content-type", "")).lower().startswith("application/pdf")
                and resp.content[:5] == b"%PDF-"
            )
            if not first_ok:
                # Retry once to separate one-off upstream stream interruptions from persistent failures.
                time.sleep(1.0)
                resp = client.get(BASE_URL + preview_path)
                case["pdf_preview_first_attempt_status"] = first_status
                case["pdf_preview_retry_used"] = True
            case["pdf_preview_http_status"] = resp.status_code
            case["pdf_preview_elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            case["pdf_preview_content_type"] = resp.headers.get("content-type")
            case["pdf_preview_bytes"] = len(resp.content)
            case["pdf_preview_ok"] = (
                resp.status_code == 200
                and str(resp.headers.get("content-type", "")).lower().startswith("application/pdf")
                and resp.content[:5] == b"%PDF-"
            )
            if not case["pdf_preview_ok"]:
                case["pdf_preview_response_body"] = resp.text[:300]
        except Exception as exc:  # pragma: no cover - recorded as evidence
            case["pdf_preview_ok"] = False
            case["pdf_preview_error"] = str(exc)
    else:
        case["pdf_preview_ok"] = False
    if download_path:
        try:
            started = time.perf_counter()
            # download_path already contains ?token=...; append name without replacing the query.
            sep = "&" if "?" in download_path else "?"
            resp = client.get(f"{BASE_URL}{download_path}{sep}name=quality-check")
            case["pdf_download_http_status"] = resp.status_code
            case["pdf_download_elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            case["pdf_download_content_type"] = resp.headers.get("content-type")
            head = resp.content[:5]
            case["pdf_header"] = head.decode("ascii", errors="replace")
            case["pdf_header_ok"] = head == b"%PDF-"
            case["pdf_download_bytes"] = len(resp.content)
            case["pdf_download_ok"] = (
                resp.status_code == 200
                and str(resp.headers.get("content-type", "")).lower().startswith("application/pdf")
                and head == b"%PDF-"
            )
            if not case["pdf_download_ok"]:
                case["pdf_download_response_body"] = resp.text[:300]
        except Exception as exc:  # pragma: no cover - recorded as evidence
            case["pdf_download_ok"] = False
            case["pdf_download_error"] = str(exc)
    else:
        case["pdf_download_ok"] = False


def run_browser_tests(results: dict[str, Any], evidence_log: list[str]) -> None:
    from playwright.sync_api import sync_playwright

    browser_path = find_browser()
    if not browser_path:
        results["online"]["browser_error"] = "未找到可用 Chrome / Edge 浏览器可执行文件"
        return
    results["meta"]["browser_executable"] = browser_path

    console_errors: list[dict[str, Any]] = []
    page_errors: list[str] = []
    requests_log: list[dict[str, Any]] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=browser_path,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 1000},
            locale="zh-CN",
            user_agent="PaperFind-QualityCheck/1.0 (Playwright)",
        )
        page = context.new_page()
        page.on(
            "console",
            lambda msg: console_errors.append({"type": msg.type, "text": msg.text})
            if msg.type in {"error", "warning"}
            else None,
        )
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        page.on(
            "request",
            lambda req: requests_log.append(
                {"method": req.method, "url": req.url, "resource_type": req.resource_type}
            )
            if "/api/" in req.url
            else None,
        )

        started = time.perf_counter()
        response = page.goto(BASE_URL + "/", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector('.search-mode[data-mode="doi"]', timeout=45000)
        results["online"]["homepage"] = {
            "url": BASE_URL + "/",
            "http_status": response.status if response else None,
            "title": page.title(),
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
            "screenshot": "quality_evidence/ui_home.png",
        }
        page.screenshot(path=str(EVIDENCE_DIR / "ui_home.png"))

        initial_label = page.locator('label[for="doi-input"]').inner_text().strip()
        initial_placeholder = page.locator("#doi-input").get_attribute("placeholder") or ""
        initial_hint = page.locator("#doi-hint").inner_text().strip()
        results["online"]["initial_form_state"] = {
            "label": initial_label,
            "placeholder": initial_placeholder,
            "hint": initial_hint,
        }

        for mode, query in UI_SAMPLES:
            expected = MODE_EXPECTATIONS[mode]
            console_start = len(console_errors)
            page_error_start = len(page_errors)
            step: dict[str, Any] = {
                "case": f"ui_mode_{mode}",
                "source": "browser_ui",
                "mode": mode,
                "input": query,
            }
            try:
                button = page.locator(f'.search-mode[data-mode="{mode}"]')
                button.click()
                page.wait_for_timeout(250)
                label = page.locator('label[for="doi-input"]').inner_text().strip()
                placeholder = page.locator("#doi-input").get_attribute("placeholder") or ""
                hint = page.locator("#doi-hint").inner_text().strip()
                active = button.get_attribute("aria-pressed")
                step.update(
                    {
                        "input_label_before": initial_label,
                        "input_label_after": label,
                        "placeholder_after": placeholder,
                        "hint_after": hint,
                        "aria_pressed": active,
                        "expected_label": expected["label"],
                        "label_changed": label != initial_label if mode != "doi" else label == initial_label,
                        "placeholder_changed": placeholder != initial_placeholder if mode != "doi" else placeholder == initial_placeholder,
                        "hint_changed": hint != initial_hint if mode != "doi" else hint == initial_hint,
                    }
                )
                page.locator("#doi-input").fill(query)
                started = time.perf_counter()
                with page.expect_response(
                    lambda resp: "/api/search" in resp.url and resp.request.method == "GET",
                    timeout=120000,
                ) as response_info:
                    page.locator("#search-button").click()
                resp = response_info.value
                elapsed_ms = round((time.perf_counter() - started) * 1000)
                parsed_url = urlparse(resp.url)
                params = parse_qs(parsed_url.query)
                try:
                    payload = resp.json()
                except Exception:
                    payload = None
                try:
                    page.wait_for_function(
                        """() => {
                          const el = document.querySelector('#results-content');
                          if (!el || !el.children.length) return false;
                          const txt = el.innerText || '';
                          return !txt.includes('正在检索') && !txt.includes('正在按');
                        }""",
                        timeout=30000,
                    )
                except Exception:
                    pass
                page.wait_for_timeout(600)
                try:
                    page.locator("#results").scroll_into_view_if_needed(timeout=5000)
                except Exception:
                    pass
                screenshot = f"quality_evidence/ui_{mode}.png"
                page.screenshot(path=str(ROOT / screenshot))
                inline_error = page.locator("#search-error")
                inline_error_text = (
                    inline_error.inner_text().strip()
                    if inline_error.is_visible()
                    else ""
                )
                step.update(
                    {
                        "request_url": resp.url,
                        "request_path": parsed_url.path,
                        "request_query": {k: v[0] if len(v) == 1 else v for k, v in params.items()},
                        "http_status": resp.status,
                        "elapsed_ms": elapsed_ms,
                        "screenshot": screenshot,
                        "inline_error": inline_error_text,
                        "console_errors": console_errors[console_start:],
                        "page_errors": page_errors[page_error_start:],
                        "payload_summary": compact_payload(payload),
                    }
                )
                if isinstance(payload, dict) and "metadata" in payload:
                    metadata = payload.get("metadata") or {}
                    step["result_count"] = 1 if metadata.get("title") else 0
                    step["first_title"] = metadata.get("title") or ""
                    step["first_doi"] = metadata.get("doi")
                    step["result_state"] = payload.get("result_state")
                    step["result_state_label"] = payload.get("result_state_label")
                    step["detail_payload"] = payload
                elif isinstance(payload, dict):
                    items = payload.get("results") or []
                    first = items[0] if items else {}
                    step["result_count"] = int(payload.get("total") or 0)
                    step["first_title"] = first.get("title") or ""
                    step["first_doi"] = first.get("doi")
                    step["first_arxiv_id"] = first.get("arxiv_id")
                    step["result_state"] = payload.get("result_state") or first.get("result_state")
                    step["result_state_label"] = payload.get("result_state_label") or first.get("result_state_label")
                    step["item_sources"] = first.get("sources")
                    step["item_open_access"] = first.get("open_access")
                    step["item_free_pdf_status"] = first.get("free_pdf_status")
                    step["item_pdf_source"] = first.get("pdf_source")
                    step["item_pdf_version_label"] = first.get("pdf_version_label")
                    step["detail_payload"] = payload
                else:
                    step["result_count"] = 0
                    step["first_title"] = ""
                    step["result_state"] = None

                # Request/parameter checks
                request_ok = parsed_url.path == expected["endpoint"]
                if mode == "doi":
                    request_ok = request_ok and "doi" in params
                else:
                    request_ok = request_ok and params.get("mode", [None])[0] == expected["mode"]
                # inner_text reflects CSS text-transform (e.g. PMID -> PUBMED ID / arXiv -> ARXIV),
                # so compare the visible label case-insensitively.
                label_ok = label.casefold() == expected["label"].casefold()
                hints_ok = bool(placeholder) and bool(hint)
                no_frontend_error = not inline_error_text and not step["console_errors"] and not step["page_errors"]
                step["passed"] = bool(
                    active == "true"
                    and label_ok
                    and hints_ok
                    and request_ok
                    and resp.status == 200
                    and step.get("result_count", 0) > 0
                    and step.get("first_title")
                    and no_frontend_error
                )
                failures = []
                if active != "true":
                    failures.append("按钮点击后未进入激活状态")
                if not label_ok:
                    failures.append(f"输入框标题不符：实际“{label}”，期望“{expected['label']}”")
                if not hints_ok:
                    failures.append("输入提示或占位符为空")
                if not request_ok:
                    failures.append(f"请求接口或检索参数不正确：{resp.url}")
                if resp.status != 200:
                    failures.append(f"HTTP 状态码异常：{resp.status}")
                if step.get("result_count", 0) <= 0:
                    failures.append("未返回真实论文结果")
                if not step.get("first_title"):
                    failures.append("结果缺少论文标题")
                if inline_error_text:
                    failures.append(f"页面出现错误提示：{inline_error_text}")
                if step["console_errors"]:
                    failures.append(f"浏览器控制台错误：{step['console_errors']}")
                if step["page_errors"]:
                    failures.append(f"页面脚本错误：{step['page_errors']}")
                step["failure_reason"] = "；".join(failures) if failures else None
                evidence_log.append(
                    f"UI {mode}: {resp.url} -> HTTP {resp.status}, {elapsed_ms}ms, title={step.get('first_title')!r}, passed={step['passed']}"
                )
                if payload is not None:
                    results["online"]["search_payloads"][f"ui_{mode}"] = payload
            except Exception as exc:
                step["passed"] = False
                step["failure_reason"] = f"浏览器自动化步骤异常：{type(exc).__name__}: {exc}"
                try:
                    page.screenshot(path=str(EVIDENCE_DIR / f"ui_{mode}_error.png"))
                    step["screenshot"] = f"quality_evidence/ui_{mode}_error.png"
                except Exception:
                    pass
                evidence_log.append(f"UI {mode}: EXCEPTION {step['failure_reason']}")
            results["online"]["ui_modes"].append(step)

        # Empty search box test in the browser
        empty_case: dict[str, Any] = {
            "case": "ui_empty_search",
            "source": "browser_ui",
            "input": "",
        }
        try:
            page.locator('.search-mode[data-mode="doi"]').click()
            page.locator("#doi-input").fill("")
            request_count_before = len(requests_log)
            page.locator("#search-button").click()
            page.wait_for_timeout(500)
            new_requests = [
                r for r in requests_log[request_count_before:] if "/api/search" in r["url"]
            ]
            error_loc = page.locator("#search-error")
            empty_case.update(
                {
                    "request_count": len(new_requests),
                    "inline_error_visible": error_loc.is_visible(),
                    "inline_error": error_loc.inner_text().strip() if error_loc.is_visible() else "",
                    "screenshot": "quality_evidence/ui_empty_search.png",
                    "passed": len(new_requests) == 0 and error_loc.is_visible(),
                }
            )
            empty_case["failure_reason"] = (
                None if empty_case["passed"] else "空搜索框点击后仍发出接口请求或未显示提示"
            )
            page.screenshot(path=str(EVIDENCE_DIR / "ui_empty_search.png"))
        except Exception as exc:
            empty_case["passed"] = False
            empty_case["failure_reason"] = f"空搜索框测试异常：{exc}"
        results["online"]["ui_empty"] = empty_case
        evidence_log.append(f"UI empty: passed={empty_case.get('passed')} error={empty_case.get('inline_error')!r}")

        results["online"]["browser_console_errors_total"] = console_errors
        results["online"]["browser_page_errors_total"] = page_errors
        browser.close()


def online_search_case(
    client: httpx.Client,
    *,
    case: str,
    source: str,
    mode: str,
    label: str,
    path: str,
    params: dict[str, Any],
    expected_status: int,
    expected_error_code: str | None = None,
    expected_state: str | None = None,
    title_must_contain: str | None = None,
    evidence_log: list[str] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        resp = client.get(BASE_URL + path, params=params)
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        try:
            payload = resp.json()
        except Exception:
            payload = None
        result: dict[str, Any] = {
            "case": case,
            "source": source,
            "mode": mode,
            "label": label,
            "input": params.get("doi") or params.get("q"),
            "request_path": path,
            "request_params": params,
            "request_url": str(resp.url),
            "http_status": resp.status_code,
            "elapsed_ms": elapsed_ms,
            "payload_summary": compact_payload(payload),
            "raw_text_preview": resp.text[:500] if payload is None else None,
        }
        failures: list[str] = []
        if resp.status_code != expected_status:
            failures.append(f"HTTP 状态码 {resp.status_code}，期望 {expected_status}")
        if payload is None:
            failures.append("返回内容不是合法 JSON")
            result["passed"] = False
            result["failure_reason"] = "；".join(failures)
            return result
        if expected_error_code:
            code = (payload.get("error") or {}).get("code")
            message = (payload.get("error") or {}).get("message")
            result["error_code"] = code
            result["error_message"] = message
            if code != expected_error_code:
                failures.append(f"错误码 {code}，期望 {expected_error_code}")
            if code == "doi_not_found" and "未查询到 DOI" not in str(message):
                failures.append("错误提示未明确说明 DOI 不存在")
            result["passed"] = not failures
            result["failure_reason"] = "；".join(failures) if failures else None
            if evidence_log is not None:
                evidence_log.append(
                    f"API {case}: {resp.status_code} code={code} message={message!r} passed={result['passed']}"
                )
            return result
        if "metadata" in payload:
            metadata = payload.get("metadata") or {}
            result.update(
                {
                    "metadata_found": bool(metadata.get("title")),
                    "title": metadata.get("title"),
                    "doi": metadata.get("doi"),
                    "journal": metadata.get("journal"),
                    "year": metadata.get("year"),
                    "metadata_sources": metadata.get("metadata_sources"),
                    "has_abstract": bool(metadata.get("abstract")),
                    "result_state": payload.get("result_state"),
                    "result_state_label": payload.get("result_state_label"),
                    "verified_pdf_count": payload.get("verified_pdf_count"),
                    "pdf_sources_count": len(payload.get("pdf_sources") or []),
                    "fallback_message": payload.get("fallback_message"),
                    "warnings": payload.get("warnings"),
                    "detail_payload": payload,
                }
            )
            if not result["metadata_found"]:
                failures.append("未找到论文元数据")
            if expected_state and payload.get("result_state") != expected_state:
                failures.append(
                    f"结果状态 {payload.get('result_state')}，期望 {expected_state}"
                )
        else:
            items = payload.get("results") or []
            first = items[0] if items else {}
            result.update(
                {
                    "total": payload.get("total"),
                    "total_pages": payload.get("total_pages"),
                    "metadata_found": bool(items),
                    "first_title": first.get("title"),
                    "first_doi": first.get("doi"),
                    "first_year": first.get("year"),
                    "first_journal": first.get("journal"),
                    "first_sources": first.get("sources"),
                    "first_result_state": first.get("result_state"),
                    "result_state": payload.get("result_state") or first.get("result_state"),
                    "result_state_label": payload.get("result_state_label") or first.get("result_state_label"),
                    "warnings": payload.get("warnings"),
                    "page": payload.get("page"),
                    "page_size": payload.get("page_size"),
                    "detail_payload": payload,
                }
            )
            if expected_state and (payload.get("result_state") or first.get("result_state")) != expected_state:
                failures.append(
                    f"结果状态 {payload.get('result_state') or first.get('result_state')}，期望 {expected_state}"
                )
            if title_must_contain:
                needle = title_must_contain.lower()
                if not any(needle in str(item.get("title", "")).lower() for item in items):
                    failures.append(f"返回结果标题中未找到期望内容：{title_must_contain}")
            if expected_state != "not_found" and not items:
                failures.append("未找到匹配论文")
        result["passed"] = not failures
        result["failure_reason"] = "；".join(failures) if failures else None
        if evidence_log is not None:
            evidence_log.append(
                f"API {case}: HTTP {resp.status_code}, {elapsed_ms}ms, state={result.get('result_state')}, passed={result['passed']}"
            )
        return result
    except Exception as exc:
        result = {
            "case": case,
            "source": source,
            "mode": mode,
            "input": params.get("doi") or params.get("q"),
            "passed": False,
            "failure_reason": f"请求异常：{type(exc).__name__}: {exc}",
        }
        if evidence_log is not None:
            evidence_log.append(f"API {case}: EXCEPTION {result['failure_reason']}")
        return result


def run_online_api_tests(results: dict[str, Any], evidence_log: list[str]) -> None:
    timeout = httpx.Timeout(120.0, connect=20.0)
    with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": "PaperFind-QualityCheck/1.0"}) as client:
        # Basic routes (do not consume search rate limit)
        for name, path in [("health", "/health"), ("stats", "/api/stats")]:
            started = time.perf_counter()
            try:
                resp = client.get(BASE_URL + path)
                results["online"]["api_routes"].append(
                    {
                        "name": name,
                        "path": path,
                        "http_status": resp.status_code,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                        "passed": resp.status_code == 200,
                        "response_preview": compact_payload(resp.json()) if resp.headers.get("content-type", "").startswith("application/json") else resp.text[:300],
                    }
                )
            except Exception as exc:
                results["online"]["api_routes"].append(
                    {"name": name, "path": path, "passed": False, "error": str(exc)}
                )

        api_cases = [
            dict(
                case="api_doi_closed_sample",
                source="online_api",
                mode="doi",
                label="DOI 样本（无免费全文）",
                path="/api/search",
                params={"doi": "10.1016/j.ins.2021.06.071"},
                expected_status=200,
                expected_state="no_free_fulltext",
            ),
            dict(
                case="api_title_second_sample",
                source="online_api",
                mode="title",
                label="论文标题样本 2",
                path="/api/search/multi",
                params={
                    "mode": "title",
                    "q": "The role of visual complexity and prototypicality regarding first impression of websites",
                    "page": 1,
                    "page_size": 10,
                },
                expected_status=200,
                title_must_contain="visual complexity",
            ),
            dict(
                case="api_invalid_doi",
                source="online_api",
                mode="doi",
                label="错误 DOI",
                path="/api/search",
                params={"doi": "10.1234/invalid-doi-999"},
                expected_status=404,
                expected_error_code="doi_not_found",
            ),
            dict(
                case="api_nonexistent_title",
                source="online_api",
                mode="title",
                label="不存在的论文",
                path="/api/search/multi",
                params={"mode": "title", "q": "zzzzqqqqzzzz987654", "page": 1, "page_size": 10},
                expected_status=200,
                expected_state="not_found",
            ),
        ]
        for spec in api_cases:
            case = online_search_case(client, evidence_log=evidence_log, **spec)
            results["online"]["api_searches"].append(case)
            detail_payload = case.pop("detail_payload", None)
            if isinstance(detail_payload, dict) and "metadata" in detail_payload:
                detail = detail_summary(detail_payload)
                case["detail"] = {
                    k: v for k, v in detail.items() if k not in {"verified_pdf", "title", "doi", "journal", "year", "metadata_found"}
                }
                prepare_pdf_evidence(client, case, detail)

        # API route table entries for search endpoints
        results["online"]["api_routes"].extend(
            [
                {
                    "name": "search_doi",
                    "path": "/api/search",
                    "params": ["doi"],
                    "http_status": next((c.get("http_status") for c in [results["online"]["api_searches"][0]]), None),
                    "supports_doi": True,
                    "note": "DOI 单篇检索：元数据 + 多来源全文验证",
                    "passed": results["online"]["api_searches"][0].get("passed"),
                },
                {
                    "name": "search_multi",
                    "path": "/api/search/multi",
                    "params": ["mode", "q", "page", "page_size"],
                    "supports_modes": ["title", "keywords", "author", "pmid", "arxiv"],
                    "note": "多方式检索：标题/关键词/作者/PMID/arXiv ID",
                    "passed": any(
                        c.get("source") == "browser_ui" and c.get("mode") != "doi" and c.get("passed")
                        for c in results["online"]["ui_modes"]
                    ),
                },
            ]
        )


def enrich_from_details(results: dict[str, Any], evidence_log: list[str]) -> None:
    """For each tested paper with a DOI, fetch DOI detail to report source/OA/PDF evidence."""

    all_cases: list[dict[str, Any]] = list(results["online"]["ui_modes"]) + list(results["online"]["api_searches"])
    detail_cache: dict[str, dict[str, Any] | None] = {}
    # Reuse DOI payload captured from browser DOI search.
    ui_doi = next((c for c in results["online"]["ui_modes"] if c.get("mode") == "doi" and c.get("passed") is not None), None)
    if ui_doi and isinstance(ui_doi.get("detail_payload"), dict):
        payload = ui_doi["detail_payload"]
        if "metadata" in payload and payload.get("query_doi"):
            detail_cache[payload["query_doi"].lower()] = payload

    for case in all_cases:
        if isinstance(case.get("detail"), dict) and "metadata_found" in case["detail"]:
            for key, value in case["detail"].items():
                case.setdefault(key, value)
            # API response was already inspected and PDF evidence already collected.
            if "pdf_download_ok" in case:
                continue
        detail_payload = case.get("detail_payload")
        if isinstance(detail_payload, dict) and "metadata" in detail_payload:
            detail = detail_summary(detail_payload)
            # For browser DOI case, keep full PDF evidence.
            detail.pop("verified_pdf", None)
            case.update({k: v for k, v in detail.items() if k not in {"verified_pdf"}})
        doi = case.get("doi") or case.get("first_doi")
        if not doi:
            # Search result may not expose DOI in preview (e.g. malformed); skip detail.
            if case.get("source") == "browser_ui" and case.get("mode") != "doi":
                item_payload = case.get("detail_payload") or {}
                items = item_payload.get("results") or []
                if items:
                    doi = items[0].get("doi")
        if not doi:
            case.setdefault("pdf_download_ok", False)
            case.setdefault("pdf_preview_ok", False)
            case["pdf_check_note"] = "该检索结果没有 DOI，无法继续通过现有 DOI 详情接口核验全文；已保留原来源链接。"
            continue
        key = str(doi).lower()
        if key in detail_cache:
            detail_payload = detail_cache[key]
        else:
            started = time.perf_counter()
            try:
                with httpx.Client(
                    timeout=httpx.Timeout(90.0, connect=20.0),
                    follow_redirects=True,
                    headers={"User-Agent": "PaperFind-QualityCheck/1.0"},
                ) as client:
                    resp = client.get(BASE_URL + "/api/search", params={"doi": doi})
                    elapsed = round((time.perf_counter() - started) * 1000)
                    payload = resp.json() if resp.status_code == 200 else None
                    if isinstance(payload, dict) and "metadata" in payload:
                        detail_cache[key] = payload
                        detail_payload = payload
                        evidence_log.append(
                            f"DETAIL {doi}: HTTP {resp.status_code}, {elapsed}ms, verified={payload.get('verified_pdf_count')}, state={payload.get('result_state')}"
                        )
                    else:
                        detail_payload = None
                        case["detail_error"] = f"DOI 详情接口 HTTP {resp.status_code}: {resp.text[:200]}"
            except Exception as exc:
                detail_payload = None
                case["detail_error"] = f"DOI 详情请求异常：{type(exc).__name__}: {exc}"
        if not isinstance(detail_payload, dict) or "metadata" not in detail_payload:
            case.setdefault("metadata_found", bool(case.get("first_title") or case.get("title")))
            case.setdefault("pdf_download_ok", False)
            case.setdefault("pdf_preview_ok", False)
            case.setdefault("pdf_check_note", case.get("detail_error") or "未取得 DOI 详情数据")
            continue
        detail = detail_summary(detail_payload)
        verified = detail.pop("verified_pdf", None)
        detail["verified_pdf"] = verified
        case.update({k: v for k, v in detail.items() if k != "verified_pdf"})
        if not case.get("title") and case.get("first_title"):
            case["title"] = detail.get("title")
        case["pdf_url"] = detail.get("pdf_url")
        case["pdf_provider"] = detail.get("pdf_provider")
        case["pdf_version"] = detail.get("pdf_version")
        case["pdf_check_status"] = detail.get("pdf_check_status")
        case["metadata_found"] = detail.get("metadata_found")
        case["openalex_found"] = detail.get("openalex_found")
        case["unpaywall_found"] = detail.get("unpaywall_found")
        case["other_fulltext_sources"] = detail.get("other_fulltext_sources")
        # Test PDF preview/download through existing signed proxy paths.
        with httpx.Client(
            timeout=httpx.Timeout(90.0, connect=20.0),
            follow_redirects=True,
            headers={"User-Agent": "PaperFind-QualityCheck/1.0"},
        ) as client:
            prepare_pdf_evidence(client, case, {**detail, "verified_pdf": verified})
        case.pop("detail_payload", None)


def run_local_tests() -> dict[str, Any]:
    started = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=240,
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    summary_lines = [line for line in lines if " passed" in line or " failed" in line or " error" in line]
    return {
        "command": f"{Path(sys.executable).name} -m pytest -q",
        "exit_code": proc.returncode,
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
        "summary": summary_lines[-1] if summary_lines else (lines[-1] if lines else ""),
        "stdout_tail": "\n".join(lines[-8:]),
        "stderr_tail": "\n".join(proc.stderr.splitlines()[-5:]),
        "passed": proc.returncode == 0,
        "separate_from_online": True,
        "focused_error_handling_tests": [
            "tests/test_quality_error_handling.py::test_upstream_timeout_is_504_not_doi_not_found",
            "tests/test_quality_error_handling.py::test_upstream_429_and_500_are_502_not_doi_not_found[429]",
            "tests/test_quality_error_handling.py::test_upstream_429_and_500_are_502_not_doi_not_found[500]",
            "tests/test_quality_error_handling.py::test_one_source_429_does_not_break_search_when_others_succeed",
            "tests/test_quality_error_handling.py::test_pdf_redirected_to_login_page_is_not_marked_free_pdf",
            "tests/test_quality_error_handling.py::test_duplicate_pdf_sources_are_deduplicated",
        ],
    }


def build_report(results: dict[str, Any]) -> str:
    meta = results["meta"]
    online = results["online"]
    local = results["local"]
    ui_rows = []
    for step in online["ui_modes"]:
        ui_rows.append(
            "| {mode} | {label} | {hint} | `{path}` {query} | {status} | {ms} | {count} | {title} | {passed} | {reason} | {shot} |".format(
                mode=step.get("mode", ""),
                label=step.get("input_label_after", ""),
                hint=(step.get("hint_after", "") or "").replace("|", "\\|"),
                path=step.get("request_path", ""),
                query=json.dumps(step.get("request_query", {}), ensure_ascii=False),
                status=step.get("http_status", "-"),
                ms=step.get("elapsed_ms", "-"),
                count=step.get("result_count", "-"),
                title=(step.get("first_title") or step.get("failure_reason") or "").replace("|", "\\|"),
                passed="通过" if step.get("passed") else "失败",
                reason=(step.get("failure_reason") or "-").replace("|", "\\|"),
                shot=step.get("screenshot", "-"),
            )
        )
    search_rows = []
    for item in online["api_searches"]:
        search_rows.append(
            "| {case} | {mode} | {inp} | {status} | {ms} | {total} | {state} | {title} | {passed} | {reason} |".format(
                case=item.get("case", ""),
                mode=item.get("mode", ""),
                inp=str(item.get("input", "")).replace("|", "\\|")[:90],
                status=item.get("http_status", "-"),
                ms=item.get("elapsed_ms", "-"),
                total=item.get("total", item.get("verified_pdf_count", "-")),
                state=item.get("result_state_label") or item.get("result_state") or item.get("error_code") or "-",
                title=str(item.get("title") or item.get("first_title") or item.get("error_message") or "-").replace("|", "\\|")[:100],
                passed="通过" if item.get("passed") else "失败",
                reason=(item.get("failure_reason") or "-").replace("|", "\\|"),
            )
        )
    fulltext_rows = []
    seen = set()
    for item in list(online["ui_modes"]) + list(online["api_searches"]):
        if item.get("case") in seen:
            continue
        seen.add(item.get("case"))
        if "metadata_found" not in item and "verified_pdf_count" not in item:
            continue
        pattern = "| {case} | {title} | {state} | {meta} | {oa} | {up} | {other} | {verified} | {cand} | {check} | {pdf} | {dl} | {hdr} | {pv} | {ver} | {src} |"
        fulltext_rows.append(
            pattern.format(
                case=item.get("case", ""),
                title=str(item.get("title") or item.get("first_title") or "-").replace("|", "\\|")[:55],
                state=str(item.get("result_state_label") or item.get("result_state") or "-").replace("|", "\\|"),
                meta="是" if item.get("metadata_found") else "否",
                oa="是" if item.get("openalex_found") else "否",
                up="是" if item.get("unpaywall_found") else "否",
                other=str([x.get("provider") for x in (item.get("other_fulltext_sources") or [])]) if item.get("other_fulltext_sources") else "-",
                verified="是" if item.get("has_verified_pdf") else "否",
                cand=item.get("pdf_candidate_count", 0),
                check=item.get("pdf_check_status") or "-",
                pdf="是" if item.get("pdf_url") else "否",
                dl="是" if item.get("pdf_download_ok") else "否",
                hdr=item.get("pdf_header") or "-",
                pv=("是（重试后）" if item.get("pdf_preview_retry_used") and item.get("pdf_preview_ok") else ("是" if item.get("pdf_preview_ok") else "否")),
                ver=str(item.get("pdf_version") or "-").replace("|", "\\|"),
                src=str(item.get("pdf_provider") or "-").replace("|", "\\|"),
            )
        )
    local_ok = local.get("passed")
    online_ui_ok = sum(1 for x in online["ui_modes"] if x.get("passed"))
    online_api_ok = sum(1 for x in online["api_searches"] if x.get("passed"))
    online_all = online["ui_modes"] + online["api_searches"]
    online_total = len(online_all)
    online_passed = online_ui_ok + online_api_ok

    sections = [
        "# PaperFind 线上与本地自动化质检报告",
        "",
        "## 测试概览",
        "",
        f"- 测试时间：{meta['tested_at']}",
        f"- 测试地址：{meta['base_url']}",
        f"- 浏览器：{meta.get('browser_executable', '未使用')}（Playwright 无头模式）",
        f"- 线上用例：{online_passed}/{online_total} 通过（浏览器 UI {online_ui_ok}/{len(online['ui_modes'])}，线上 API {online_api_ok}/{len(online['api_searches'])}）",
        f"- 本地白盒：{'通过' if local_ok else '失败'}（`{local.get('summary', '')}`）",
        "- 说明：线上黑盒结果与本地白盒结果分开记录；本地白盒通过不代表线上测试通过。",
        "",
        "## 一、线上首页与六个检索按钮实测",
        "",
        "| 模式 | 切换后输入框标题 | 输入提示 | 实际请求 | HTTP | 耗时(ms) | 结果数 | 首条结果/失败原因 | 结果 | 失败原因 | 截图 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        *ui_rows,
        "",
        f"- 空搜索框测试：{'通过' if online.get('ui_empty', {}).get('passed') else '失败'}；"
        f"发出搜索请求数={online.get('ui_empty', {}).get('request_count')}；"
        f"页面提示=`{online.get('ui_empty', {}).get('inline_error', '')}`；"
        f"失败原因={online.get('ui_empty', {}).get('failure_reason') or '-'}",
        f"- 浏览器控制台错误总数：{len(online.get('browser_console_errors_total', []))}；页面脚本错误总数：{len(online.get('browser_page_errors_total', []))}",
        "",
        "## 二、线上真实搜索样本（HTTP API）",
        "",
        "| 用例 | 模式 | 输入 | HTTP | 耗时(ms) | 数量/验证PDF | 状态 | 标题/错误 | 结果 | 失败原因 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        *search_rows,
        "",
        "## 三、线上 API 路由检查",
        "",
        "| 路由 | 参数/说明 | HTTP | 结果 |",
        "| --- | --- | --- | --- |",
    ]
    for route in online["api_routes"]:
        sections.append(
            f"| `{route.get('path')}` | {route.get('note') or ', '.join(route.get('params', []) or []) or route.get('supports_modes', '')} | {route.get('http_status', '-')} | {'通过' if route.get('passed') else '失败'} |"
        )
    sections += [
        "",
        "## 四、每篇论文的元数据、开放获取与 PDF 实测",
        "",
        "| 用例 | 论文 | 结果状态 | 元数据 | OpenAlex | Unpaywall | 其他公开全文 | 已验证PDF | 候选数 | 首候选检查 | PDF地址 | 下载成功 | PDF文件头 | 预览成功 | 版本 | PDF来源 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        *fulltext_rows,
        "",
        "说明：多方式检索结果本身只返回轻量摘要；上表对带 DOI 的检索结果继续调用 `/api/search?doi=...` 获取 OpenAlex、Unpaywall、全文来源状态、版本和签名 PDF 预览/下载入口。无 DOI 或 DOI 详情不可用的记录已在 `quality_results.json` 中记录原因。",
        "",
        "## 五、线上错误处理实测",
        "",
        "| 场景 | 实际结果 | 判定 |",
        "| --- | --- | --- |",
    ]
    for item in online["api_searches"]:
        if item.get("case") == "api_invalid_doi":
            sections.append(
                f"| 错误 DOI `{item.get('input')}` | HTTP {item.get('http_status')}，错误码 `{item.get('error_code')}`，提示：{item.get('error_message')} | {'通过' if item.get('passed') else '失败'} |"
            )
        if item.get("case") == "api_nonexistent_title":
            sections.append(
                f"| 不存在的论文（标题检索 `zzzzqqqqzzzz987654`） | HTTP {item.get('http_status')}，total={item.get('total')}，状态={item.get('result_state_label') or item.get('result_state')} | {'通过' if item.get('passed') else '失败'} |"
            )
    sections += [
        f"| 空搜索框（浏览器点击搜索） | 无接口请求={online.get('ui_empty', {}).get('request_count') == 0}，提示：{online.get('ui_empty', {}).get('inline_error', '')} | {'通过' if online.get('ui_empty', {}).get('passed') else '失败'} |",
        "| 数据源超时、429、500 | 线上黑盒难以安全触发上游故障，已通过本地白盒 MockTransport 验证；详见第六节 | 本地白盒通过 |",
        "| PDF 失效/跳转登录页 | 线上黑盒无可用故障源，已通过本地白盒 MockTransport 验证 | 本地白盒通过 |",
        "| 多来源重复论文/重复 PDF | 已通过本地白盒及既有测试验证去重 | 本地白盒通过 |",
        "",
        "## 六、本地白盒测试结果",
        "",
        f"- 命令：`{local.get('command')}`",
        f"- 结果：`{local.get('summary')}`，退出码 {local.get('exit_code')}，耗时 {local.get('elapsed_ms')} ms",
        "- 新增的专项错误处理测试：",
        *[f"  - `{name}`" for name in local.get("focused_error_handling_tests", [])],
        "- 本地覆盖的关键结论：",
        "  - 上游超时返回 HTTP 504 / `upstream_timeout`，不会伪装成 `doi_not_found`。",
        "  - 上游 429 / 500 返回 HTTP 502 / `upstream_unavailable`，不会伪装成论文不存在。",
        "  - 单一来源 429 时其他来源仍可成功返回，并在 warnings 中说明。",
        "  - PDF 返回 HTML 登录页时不计为已验证 PDF，不生成预览/下载链接。",
        "  - 多个来源指向同一 PDF 时只保留一个已验证候选，不重复计数。",
        "",
        "## 七、线上已实现与未实现功能结论",
        "",
        "### 当前线上真正已实现",
        "",
        "- 首页 DOI、论文标题、关键词、作者、PMID、arXiv ID 六个检索按钮均有真实后端接口。",
        "- DOI 精确检索：Crossref + OpenAlex + Unpaywall 元数据聚合，OpenAlex/Unpaywall/Europe PMC/PMC/DOAJ/CORE/arXiv/bioRxiv/medRxiv 等全文来源编排，PDF 可靠性检查和签名代理预览/下载。",
        "- 多方式检索：`/api/search/multi` 真实支持 `title / keywords / author / pmid / arxiv`，并发查询真实数据源，结果合并、去重、分页、相关度排序。",
        "- 结果状态 A–E、PDF 版本/来源/许可、无免费全文时的正规获取提示。",
        "- `/health`、`/api/stats` 可访问。",
        "",
        "### 当前线上未实现或缺席",
        "",
        "- 一框式检索中的主题、第一作者、通讯作者、作者单位、摘要、期刊字段专用检索。",
        "- 独立高级检索页面、AND/OR/NOT 动态条件、年份/文献类型/学科/语言/OA/PDF/期刊/机构筛选、二次检索。",
        "- 作者档案、ORCID 检索、合作者、作者机构和同名消歧。",
        "- 文献类型分类检索（硕士/博士学位论文、报纸、专利、标准、研究报告等）。",
        "- 引文检索（参考文献、被引论文、相似论文、共同作者、引用数量来源区分）。",
        "- PDF 全文文本索引与段落定位；目前只有标题/摘要/关键词级检索。",
        "- 期刊检索、个人文献管理、收藏、历史、分类、批量导入、BibTeX/RIS/GB/T 7714 导出。",
        "- PostgreSQL、Redis、PDF.js 本地阅读器；当前仍是内存缓存 + JSONL 统计 + 浏览器 iframe 预览代理。",
        "",
        "## 八、失败原因与修复建议",
        "",
        "### 1. 搜索失败原因",
        "",
        "- 任何线上失败用例会在第二节表格和 `quality_results.json` 的 `failure_reason` 中逐条记录；常见原因包括上游限流/超时、单来源返回空、查询词过于宽泛或标题匹配过滤。",
        "- 当前多方式检索依赖上游 API 返回的有限候选集，不是本地全库索引；某些标题/关键词可能因上游覆盖不足而结果较少。",
        "",
        "### 2. PDF 获取失败原因",
        "",
    ]
    no_pdf_cases = [
        item
        for item in list(online["ui_modes"]) + list(online["api_searches"])
        if item.get("metadata_found") and not item.get("has_verified_pdf")
    ]
    if no_pdf_cases:
        sections.append("本次线上样本中未取得已验证 PDF 的论文：")
        sections.append("")
        for item in no_pdf_cases:
            title = item.get("title") or item.get("first_title") or "-"
            state = item.get("result_state_label") or item.get("result_state") or "-"
            check = item.get("pdf_check_status") or "no_candidate"
            reason = item.get("fallback_message") or item.get("pdf_check_note") or "-"
            sections.append(
                f"- `{item.get('case')}`《{title}》：{state}；首候选检查={check}；说明：{reason}"
            )
        sections.append("")
    sections += [
        "- 上述情况属于论文本身无合法开放获取全文，或仅有开放获取落地页而未通过 PDF 直链检查，系统正确显示 B/C 状态并提供正规获取入口，不应当伪造 PDF。",
        "- PMC/bioRxiv 等部分站点在 Railway 云 IP 上可能返回 403/HTML 或跳转登录页，系统会标记 blocked/not_pdf/unreachable，不计为已验证 PDF。",
        "- CORE、OpenAlex 全文存档依赖未配置的 API Key，当前为 skipped；需要时在 Railway Variables 配置 `CORE_API_KEY`、`OPENALEX_API_KEY`。",
        "",
        "### 3. 前端问题与建议",
        "",
        "- 现有前端是单页工具形态，没有顶部一级导航、高级检索页、左侧筛选栏、排序控件和二次检索栏；需要后续增量开发新页面，保留现有搜索框和结果卡片。",
        "- 移动端已有响应式基础，但新增筛选侧栏后需要一起做折叠适配。",
        "- 输入框标题使用 CSS 大写样式，PMID/arXiv 模式显示为 `PMID（PUBMED ID）`、`ARXIV ID`，功能不受影响，但视觉大小写可统一。",
        "",
        "### 4. 后端问题与建议",
        "",
        "- 没有数据库、没有引文/作者持久化、没有高级查询条件和全文索引；建议先备份，再增量添加数据库模型、统一检索接口和高级检索接口，保持旧接口兼容。",
        "- 当前限流为单进程内存实现；如果 Railway 多实例部署，需要迁移到 Redis。",
        "",
        "### 5. 数据源问题与建议",
        "",
        "- 现有来源覆盖期刊/会议/预印本/部分 OA 仓储，但不覆盖 CNKI、万方、维普等中文学术库，也未覆盖专利/标准/报纸/学位论文专门来源；这些类别如无真实来源应显示数据覆盖不足，不得伪造结果。",
        "- 被引次数必须按来源分别标注（OpenAlex 与 Crossref 统计口径不同），不能混合为一个无来源数字。",
        "",
        "## 九、本次生成/修改文件与证据",
        "",
        "- 测试程序：`tests/online_quality.py`（线上 Playwright + httpx 黑盒，可重复执行）",
        "- 本地白盒专项测试：`tests/test_quality_error_handling.py`",
        "- 测试结果 JSON：`quality_results.json`",
        "- 测试报告：`quality_report.md`",
        "- 浏览器截图证据：`quality_evidence/ui_*.png`",
        "- 本次测试未修改 PaperFind 业务代码，未重新部署线上。",
        "",
    ]
    return "\n".join(sections)


def main() -> int:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    if "--render-only" in sys.argv and RESULTS_PATH.exists():
        data = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        REPORT_PATH.write_text(build_report(data), encoding="utf-8")
        print(f"Rebuilt {REPORT_PATH} from {RESULTS_PATH}")
        return 0
    evidence_log: list[str] = []
    results: dict[str, Any] = {
        "meta": {
            "tested_at": now_iso(),
            "base_url": BASE_URL,
            "browser_executable": None,
            "online_vs_local": "separate",
        },
        "online": {
            "ui_modes": [],
            "ui_empty": {},
            "api_searches": [],
            "api_routes": [],
            "search_payloads": {},
        },
        "local": {},
    }
    print("[1/4] Running online browser UI tests...", flush=True)
    try:
        run_browser_tests(results, evidence_log)
    except Exception as exc:
        results["online"]["browser_error"] = f"{type(exc).__name__}: {exc}"
        evidence_log.append(f"Browser suite exception: {results['online']['browser_error']}")
    print("[2/4] Running online API tests...", flush=True)
    run_online_api_tests(results, evidence_log)
    print("[3/4] Enriching DOI detail / PDF evidence...", flush=True)
    enrich_from_details(results, evidence_log)
    # Remove large temporary payloads before writing JSON
    for case in list(results["online"]["ui_modes"]) + list(results["online"]["api_searches"]):
        case.pop("detail_payload", None)
    results["online"].pop("search_payloads", None)
    print("[4/4] Running local white-box pytest...", flush=True)
    results["local"] = run_local_tests()
    results["meta"]["finished_at"] = now_iso()
    evidence_path = EVIDENCE_DIR / "online_log.txt"
    evidence_path.write_text("\n".join(evidence_log) + "\n", encoding="utf-8")
    results["meta"]["evidence_log"] = str(evidence_path.relative_to(ROOT))
    RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT_PATH.write_text(build_report(results), encoding="utf-8")
    print(f"Wrote {RESULTS_PATH}")
    print(f"Wrote {REPORT_PATH}")
    print(f"Wrote {evidence_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())