"""Phase 7 browser verification for local or online PaperFind."""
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
    parser.add_argument("--doi", default="10.1371/journal.pone.0000308")
    parser.add_argument("--output", default="phase7_ui_results.json")
    parser.add_argument("--evidence-dir", default="phase7_evidence")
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

        # 1. Home + DOI result with Phase 7 discovery UI
        url = f"{base}/?doi={args.doi}"
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("#results:not([hidden])", timeout=90000)
        page.wait_for_selector("#phase7-versions", timeout=120000)
        page.wait_for_selector(".p7-discovery-summary", timeout=30000)
        summary_text = page.locator(".p7-discovery-summary").inner_text()
        step("doi_result_page_loaded", True, page.url)
        step("phase7_discovery_summary_visible", "全文发现概览" in summary_text or "发现版本" in summary_text, summary_text[:160])
        cards = page.locator("#phase7-versions .p7-version-card").count()
        step("phase7_version_cards_rendered", cards > 0, {"cards": cards})
        actions = page.locator("#phase7-discovery-actions .btn").count()
        step("phase7_discovery_actions_rendered", actions >= 4, {"buttons": actions})
        step("discovery_action_texts", all(t in page.locator("#phase7-discovery-actions").inner_text() for t in ["重新搜索全文", "搜索其他版本", "联系作者", "图书馆文献传递"]), page.locator("#phase7-discovery-actions").inner_text()[:200])
        step("legacy_result_sections_still_present", page.locator(".access-options").count() > 0 and (page.locator(".pdf-hero").count() > 0 or page.locator(".source-card").count() > 0), {"access_options": page.locator(".access-options").count(), "pdf_hero": page.locator(".pdf-hero").count(), "source_cards": page.locator(".source-card").count()})
        page.locator(".p7-discovery-summary").scroll_into_view_if_needed()
        page.screenshot(path=str(ev / f"{args.prefix}_discovery_summary.png"), full_page=False)
        page.locator("#phase7-versions").scroll_into_view_if_needed()
        page.screenshot(path=str(ev / f"{args.prefix}_discovery_versions.png"), full_page=False)
        if page.locator("#phase7-contact-author").count() > 0:
            page.locator("#phase7-contact-author").scroll_into_view_if_needed()
            email_text = page.locator("#phase7-author-email").text_content() or ""
            step("contact_author_email_template", "DOI" in email_text and "10.1371/journal.pone.0000308" in email_text, {"length": len(email_text)})
            lib_text = page.locator("#phase7-library-request").inner_text()
            step("library_delivery_channels", "CALIS" in lib_text and "NSTL" in lib_text, lib_text[:160])
            page.screenshot(path=str(ev / f"{args.prefix}_outreach_assistant.png"), full_page=False)
        else:
            step("contact_author_section", False, "missing #phase7-contact-author")

        # mobile layout sanity on same result page
        mobile_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", is_mobile=True)
        mpage = mobile_ctx.new_page()
        mpage.goto(url, wait_until="domcontentloaded", timeout=60000)
        mpage.wait_for_selector(".p7-discovery-summary", timeout=120000)
        overflow = mpage.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")
        step("mobile_no_horizontal_overflow", overflow["sw"] <= overflow["iw"] + 4, overflow)
        mpage.screenshot(path=str(ev / f"{args.prefix}_mobile_discovery.png"), full_page=False)
        mobile_ctx.close()

        # 2. Sources diagnostics page
        page.goto(f"{base}/sources", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("#p7-diag-table tbody tr", timeout=60000)
        diag_rows = page.locator("#p7-diag-table tbody tr").count()
        step("sources_page_diagnostics_rows", diag_rows >= 10, {"rows": diag_rows})
        reg_rows = page.locator("#p7-registry-table tbody tr").count()
        step("sources_page_registry_rows", reg_rows >= 10, {"rows": reg_rows})
        body = page.locator("#p7-diag-table").inner_text()
        step("sources_page_no_false_normal_for_unconfigured", "CORE" in body and "未配置" in body, body[:260])
        page.screenshot(path=str(ev / f"{args.prefix}_sources.png"), full_page=True)

        page_has_errors = [e for e in console_errors if "favicon" not in e.lower()]
        step("no_console_or_page_errors", not page_has_errors and not page_errors, {"console": page_has_errors[:5], "page": page_errors[:5]})
        browser.close()

    result = {
        "base_url": base,
        "prefix": args.prefix,
        "doi": args.doi,
        "passed": sum(1 for s in steps if s["passed"]),
        "failed": sum(1 for s in steps if not s["passed"]),
        "steps": steps,
        "console_errors": console_errors,
        "page_errors": page_errors,
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE {result['passed']} passed / {result['failed']} failed -> {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())