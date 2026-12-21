"""Phase 8 browser verification for local or online PaperFind."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--prefix", default="local")
    parser.add_argument("--output", default="phase8_ui_results.json")
    parser.add_argument("--evidence-dir", default="phase8_evidence")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    ev = Path(args.evidence_dir)
    ev.mkdir(exist_ok=True)
    steps: list[dict[str, Any]] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    def step(name: str, ok: bool, detail: Any = None) -> None:
        steps.append({"name": name, "passed": bool(ok), "detail": detail})
        print(("PASS " if ok else "FAIL ") + name + (f" :: {detail}" if detail is not None else ""), flush=True)
        if not ok:
            raise AssertionError(f"{name}: {detail}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
        page = ctx.new_page()
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))

        # 1. Home modes and cross-source title search
        page.goto(f"{base}/?mode=title&q=webpage%20layout%20aesthetic%20evaluation", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("#results:not([hidden])", timeout=90000)
        page.wait_for_selector(".multi-filter-panel", timeout=120000)
        page.wait_for_selector(".multi-card", timeout=60000)
        modes = page.locator(".search-mode").count()
        step("search_modes_include_orcid_issn", modes >= 8, {"modes": modes})
        cards = page.locator(".multi-card").count()
        step("multi_result_cards_rendered", cards > 0, {"cards": cards})
        filter_text = page.locator(".multi-filter-panel").inner_text()
        step("multi_filter_panel_controls", "已验证 PDF" in filter_text and "排序方式" in filter_text and "PDF 版本" in filter_text, filter_text[:160])
        totals_chips = page.locator(".multi-source-total-chip").count()
        step("source_upstream_totals_visible", totals_chips >= 2, {"chips": totals_chips})
        page.screenshot(path=str(ev / f"{args.prefix}_multi_results.png"), full_page=False)
        page.locator(".multi-filter-panel").scroll_into_view_if_needed()
        page.screenshot(path=str(ev / f"{args.prefix}_filters.png"), full_page=False)

        # Apply year filter and verify the backend receives it
        page.locator("#multi-filter-year-from").fill("2020")
        page.locator("#multi-filter-sort").select_option("year")
        with page.expect_response(lambda r: "/api/search/multi" in r.url and "year_from=2020" in r.url and "sort=year" in r.url, timeout=90000) as resp_info:
            page.locator(".multi-filter-panel button[type=submit]").click()
        resp = resp_info.value
        step("filter_request_sent_to_backend", resp.status == 200 and "year_from=2020" in resp.url and "sort=year" in resp.url, {"status": resp.status, "url": resp.url[:220]})
        page.wait_for_selector(".multi-filter-panel", timeout=30000)
        page.wait_for_timeout(300)
        step("filter_panel_after_apply", page.locator("#multi-filter-year-from").input_value() == "2020", page.locator("#multi-filter-year-from").input_value())
        page.screenshot(path=str(ev / f"{args.prefix}_filtered_results.png"), full_page=False)

        # 2. Mobile layout sanity
        mobile_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", is_mobile=True)
        mpage = mobile_ctx.new_page()
        mpage.goto(f"{base}/?mode=title&q=webpage%20layout%20aesthetic%20evaluation", wait_until="domcontentloaded", timeout=60000)
        mpage.wait_for_selector(".multi-filter-panel", timeout=120000)
        overflow = mpage.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")
        step("mobile_no_horizontal_overflow", overflow["sw"] <= overflow["iw"] + 6, overflow)
        mpage.screenshot(path=str(ev / f"{args.prefix}_mobile_multi.png"), full_page=False)
        mobile_ctx.close()

        # 3. DOI page legacy + phase7 features still present
        page.goto(f"{base}/?doi=10.1371/journal.pone.0000308", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("#results:not([hidden])", timeout=90000)
        page.wait_for_selector(".p7-discovery-summary", timeout=120000)
        step("doi_legacy_result_still_rendered", page.locator(".access-options").count() > 0 or page.locator(".pdf-hero").count() > 0, {"access": page.locator(".access-options").count()})
        page.screenshot(path=str(ev / f"{args.prefix}_doi_result.png"), full_page=False)

        # 4. Sources diagnostics page
        page.goto(f"{base}/sources", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("#p7-diag-table tbody tr", timeout=60000)
        diag_rows = page.locator("#p7-diag-table tbody tr").count()
        step("sources_diagnostics_rows", diag_rows >= 10, {"rows": diag_rows})
        body = page.locator("#p7-diag-table").inner_text()
        step("sources_unconfigured_not_false_normal", "CORE" in body and "未配置" in body, body[:180])
        page.screenshot(path=str(ev / f"{args.prefix}_sources.png"), full_page=True)

        page_has_errors = [e for e in console_errors if "favicon" not in e.lower()]
        step("no_console_or_page_errors", not page_has_errors and not page_errors, {"console": page_has_errors[:5], "page": page_errors[:5]})
        browser.close()

    result = {
        "base_url": base,
        "prefix": args.prefix,
        "passed": sum(1 for s in steps if s["passed"]),
        "failed": sum(1 for s in steps if not s["passed"]),
        "steps": steps,
        "console_errors": console_errors,
        "page_errors": page_errors,
        "run_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE {result['passed']} passed / {result['failed']} failed -> {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())