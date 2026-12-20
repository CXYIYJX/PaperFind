from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_api_case(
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
) -> None:
    started = time.perf_counter()
    entry: dict[str, Any] = {
        "name": name,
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
    try:
        if method == "GET":
            response = client.get(path, params=params)
        else:
            response = client.post(path, json=json_body)
        entry["http_status"] = response.status_code
        try:
            data = response.json()
        except ValueError:
            data = response.text[:500]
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
    except Exception as exc:  # noqa: BLE001 - test report should capture all failures
        entry["failure_reason"] = f"{type(exc).__name__}: {exc}"
    finally:
        entry["duration_ms"] = int((time.perf_counter() - started) * 1000)
        cases.append(entry)


def api_checks(base_url: str) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    cases: list[dict[str, Any]] = []
    warnings: list[str] = []
    limitations: list[str] = []
    with httpx.Client(base_url=base_url, timeout=httpx.Timeout(120.0, connect=15.0), follow_redirects=True) as client:
        # ---- Existing functionality regression ----
        run_api_case(
            client, cases, name="old_doi_search", method="GET", path="/api/search",
            params={"doi": "10.1371/journal.pone.0261234"},
            validate=lambda r, d: (
                isinstance(d, dict) and bool(d.get("metadata", {}).get("title")) and "pdf_sources" in d,
                {"title": d.get("metadata", {}).get("title"), "pdf_count": len(d.get("pdf_sources", []))} if isinstance(d, dict) else str(d)[:200],
            ),
        )
        run_api_case(
            client, cases, name="old_title_multi_search", method="GET", path="/api/search/multi",
            params={"mode": "title", "q": "webpage layout aesthetic evaluation", "page": 1, "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and isinstance(d.get("results"), list) and len(d.get("results", [])) > 0,
                {"total": d.get("total"), "returned": len(d.get("results", []))} if isinstance(d, dict) else str(d)[:200],
            ),
        )
        run_api_case(
            client, cases, name="old_sources_status", method="GET", path="/api/sources/status",
            validate=lambda r, d: (
                isinstance(d, dict) and "sources" in d,
                {"source_count": len(d.get("sources", []))} if isinstance(d, dict) else str(d)[:200],
            ),
        )

        # ---- Author search: name + same-name disambiguation ----
        def validate_author_name(r: httpx.Response, d: Any) -> tuple[bool, Any]:
            results = d.get("results", []) if isinstance(d, dict) else []
            ids = [x.get("id") for x in results]
            openalex_ids = [x.get("openalex_id") for x in results if x.get("openalex_id")]
            orcid_only = [x for x in results if x.get("source") == "ORCID" or (not x.get("openalex_id") and x.get("orcid"))]
            same_name_distinct = len(set(ids)) == len(ids) and len(set(openalex_ids)) >= 2
            ok = (
                isinstance(d, dict)
                and d.get("total", 0) >= 2
                and len(results) >= 2
                and same_name_distinct
                and any(x.get("openalex_id") == "A5108093963" for x in results)
                and bool(d.get("disambiguation_note"))
            )
            return ok, {
                "total": d.get("total") if isinstance(d, dict) else None,
                "returned": len(results),
                "ids": ids[:8],
                "openalex_ids": openalex_ids[:8],
                "orcid_only_count_on_page": len(orcid_only),
                "statuses": {s.get("source"): s.get("status") for s in d.get("source_statuses", [])} if isinstance(d, dict) else None,
            }

        run_api_case(
            client, cases, name="author_search_name_same_name_disambiguation", method="GET", path="/api/authors/search",
            params={"q": "Geoffrey Hinton", "page_size": 10}, validate=validate_author_name,
        )

        # ---- Author search: ORCID ----
        run_api_case(
            client, cases, name="author_search_orcid", method="GET", path="/api/authors/search",
            params={"orcid": "0000-0002-1992-2684", "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and len(d.get("results", [])) >= 1
                and any(x.get("openalex_id") == "A5001226970" and (x.get("orcid") or "").endswith("0000-0002-1992-2684") for x in d.get("results", [])),
                {
                    "total": d.get("total"),
                    "results": [{"id": x.get("id"), "name": x.get("name"), "openalex_id": x.get("openalex_id"), "orcid": x.get("orcid"), "sources": x.get("sources")} for x in d.get("results", [])[:3]],
                } if isinstance(d, dict) else str(d)[:200],
            ),
        )

        # ---- Author search: affiliation ----
        run_api_case(
            client, cases, name="author_search_affiliation", method="GET", path="/api/authors/search",
            params={"q": "Geoffrey Hinton", "affiliation": "University of Toronto", "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and len(d.get("results", [])) >= 1
                and any(x.get("openalex_id") == "A5108093963" and any("Toronto" in inst for inst in x.get("institutions", [])) for x in d.get("results", [])),
                {"total": d.get("total"), "results": [{"name": x.get("name"), "openalex_id": x.get("openalex_id"), "institutions": x.get("institutions", [])[:2]} for x in d.get("results", [])[:3]], "warnings": d.get("warnings")},
            ),
        )

        # ---- Author search: research field ----
        run_api_case(
            client, cases, name="author_search_field", method="GET", path="/api/authors/search",
            params={"field": "Artificial Intelligence", "page_size": 5},
            validate=lambda r, d: (
                isinstance(d, dict) and len(d.get("results", [])) >= 1 and any(x.get("topics") for x in d.get("results", [])),
                {"total": d.get("total"), "returned": len(d.get("results", [])), "first": [(x.get("name"), x.get("topics", [])[:1]) for x in d.get("results", [])[:3]], "warnings": d.get("warnings")},
            ),
        )

        # ---- Author detail: OpenAlex author ----
        run_api_case(
            client, cases, name="author_detail_openalex", method="GET", path="/api/authors/A5108093963",
            validate=lambda r, d: (
                isinstance(d, dict) and d.get("name") == "Geoffrey E. Hinton"
                and len(d.get("works", [])) >= 1 and len(d.get("coauthors", [])) >= 1
                and d.get("works_total", 0) >= len(d.get("works", []))
                and d.get("cited_by_source") == "OpenAlex"
                and "OpenAlex" in d.get("data_sources", []),
                {
                    "name": d.get("name"), "openalex_id": d.get("openalex_id"), "orcid": d.get("orcid"),
                    "works_shown": len(d.get("works", [])), "works_total": d.get("works_total"),
                    "coauthors": len(d.get("coauthors", [])), "h_index": d.get("h_index"), "i10_index": d.get("i10_index"),
                    "cited_by_count": d.get("cited_by_count"), "cited_by_source": d.get("cited_by_source"),
                    "first_work": (d.get("works") or [{}])[0].get("title"), "warnings": d.get("warnings"),
                } if isinstance(d, dict) else str(d)[:200],
            ),
        )

        # ---- Author detail: ORCID matched to OpenAlex ----
        run_api_case(
            client, cases, name="author_detail_orcid", method="GET", path="/api/authors/0000-0002-1992-2684",
            validate=lambda r, d: (
                isinstance(d, dict) and d.get("orcid") == "0000-0002-1992-2684" and d.get("openalex_id") == "A5001226970"
                and len(d.get("works", [])) >= 1,
                {"name": d.get("name"), "openalex_id": d.get("openalex_id"), "orcid": d.get("orcid"), "homepage_url": d.get("homepage_url"), "works_shown": len(d.get("works", [])), "data_sources": d.get("data_sources")},
            ) if isinstance(d, dict) else (False, str(d)[:200]),
        )

        # ---- Author detail: nonexistent author ----
        run_api_case(
            client, cases, name="author_detail_not_found", method="GET", path="/api/authors/A999999999999",
            expected_status=404,
            validate=lambda r, d: (
                isinstance(d, dict) and d.get("error", {}).get("code") == "author_not_found",
                d.get("error") if isinstance(d, dict) else str(d)[:200],
            ),
        )

        # ---- Citation graph: real DOI ----
        def validate_citation(r: httpx.Response, d: Any) -> tuple[bool, Any]:
            counts = {x.get("source"): x.get("count") for x in d.get("citation_counts", [])} if isinstance(d, dict) else {}
            statuses = {x.get("source"): x.get("status") for x in d.get("source_statuses", [])} if isinstance(d, dict) else {}
            ok = (
                isinstance(d, dict)
                and d.get("openalex_id")
                and isinstance(counts.get("OpenAlex"), int) and isinstance(counts.get("Crossref"), int)
                and len(d.get("references", [])) >= 1
                and len(d.get("similar", [])) >= 1
                and len(d.get("coauthors", [])) >= 1
                and d.get("cited_by_total", 0) >= 1
                and len(d.get("graph_nodes", [])) >= 3
                and len(d.get("graph_edges", [])) >= 2
                and len(d.get("citation_trend", [])) >= 1
                and statuses.get("OpenAlex") == "ok" and statuses.get("Crossref") == "ok"
            )
            return ok, {
                "title": d.get("title") if isinstance(d, dict) else None,
                "openalex_id": d.get("openalex_id") if isinstance(d, dict) else None,
                "citation_counts": counts,
                "references_count_by_source": d.get("references_count_by_source") if isinstance(d, dict) else None,
                "references_shown": len(d.get("references", [])) if isinstance(d, dict) else None,
                "cited_by_total": d.get("cited_by_total") if isinstance(d, dict) else None,
                "cited_by_total_unfiltered": d.get("cited_by_total_unfiltered") if isinstance(d, dict) else None,
                "cited_by_shown": len(d.get("cited_by", [])) if isinstance(d, dict) else None,
                "similar": len(d.get("similar", [])) if isinstance(d, dict) else None,
                "coauthors": len(d.get("coauthors", [])) if isinstance(d, dict) else None,
                "trend_points": len(d.get("citation_trend", [])) if isinstance(d, dict) else None,
                "graph_nodes": len(d.get("graph_nodes", [])) if isinstance(d, dict) else None,
                "graph_edges": len(d.get("graph_edges", [])) if isinstance(d, dict) else None,
                "statuses": statuses,
                "warnings": d.get("warnings") if isinstance(d, dict) else None,
            }

        run_api_case(
            client, cases, name="citation_graph_real_doi", method="GET", path="/api/citations/paper",
            params={"doi": "10.1145/3065386", "page_size": 5}, validate=validate_citation,
        )

        # ---- Citation graph: year filter + page 2 ----
        def validate_citation_year(r: httpx.Response, d: Any) -> tuple[bool, Any]:
            years = [x.get("year") for x in d.get("cited_by", []) if x.get("year") is not None]
            in_range = all(2020 <= y <= 2024 for y in years)
            ok = (
                isinstance(d, dict) and d.get("year_from") == 2020 and d.get("year_to") == 2024
                and d.get("cited_by_page") == 2 and in_range
                and d.get("cited_by_total", 0) >= 1
            )
            return ok, {
                "year_from": d.get("year_from") if isinstance(d, dict) else None,
                "year_to": d.get("year_to") if isinstance(d, dict) else None,
                "cited_by_page": d.get("cited_by_page") if isinstance(d, dict) else None,
                "cited_by_total": d.get("cited_by_total") if isinstance(d, dict) else None,
                "cited_by_total_pages": d.get("cited_by_total_pages") if isinstance(d, dict) else None,
                "page_item_years": years,
                "trend_years": [p.get("year") for p in d.get("citation_trend", [])] if isinstance(d, dict) else None,
            }

        run_api_case(
            client, cases, name="citation_graph_year_filter_page2", method="GET", path="/api/citations/paper",
            params={"doi": "10.1145/3065386", "year_from": 2020, "year_to": 2024, "page": 2, "page_size": 5},
            validate=validate_citation_year,
        )

        # ---- Citation graph: invalid / unknown DOI ----
        run_api_case(
            client, cases, name="citation_invalid_doi", method="GET", path="/api/citations/paper",
            params={"doi": "not-a-doi"}, expected_status=400,
            validate=lambda r, d: (isinstance(d, dict) and d.get("error", {}).get("code") == "invalid_doi", d.get("error") if isinstance(d, dict) else str(d)[:200]),
        )
        run_api_case(
            client, cases, name="citation_unknown_doi", method="GET", path="/api/citations/paper",
            params={"doi": "10.1234/invalid-doi-999"}, expected_status=404,
            validate=lambda r, d: (isinstance(d, dict) and d.get("error", {}).get("code") == "doi_not_found", d.get("error") if isinstance(d, dict) else str(d)[:200]),
        )

    limitations.append("线上环境无法人为注入上游超时/500/429；“数据源超时隔离”由本地 pytest MockTransport 用例覆盖（test_phase3.py）。")
    limitations.append("真实 OpenAlex 对部分作者不返回 ORCID（例如 A5108093963），页面按“未关联 ORCID”提示，不按姓名合并 ORCID 记录。")
    return cases, warnings, limitations


def playwright_checks(base_url: str, label: str, evidence_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    from playwright.sync_api import sync_playwright

    evidence_dir.mkdir(parents=True, exist_ok=True)
    pages: list[dict[str, Any]] = []
    console_errors: list[str] = []

    def record(name: str, passed: bool, detail: Any, screenshot: str | None = None) -> None:
        pages.append({"name": name, "passed": passed, "detail": detail, "screenshot": screenshot})

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME_PATH, headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900}, locale="zh-CN")
        page = context.new_page()
        page.on("console", lambda message: console_errors.append(f"console.{message.type}: {message.text}") if message.type == "error" else None)
        page.on("pageerror", lambda exc: console_errors.append(f"pageerror: {exc}"))

        # 1. Home page nav + DOI page relation shortcuts (regression check)
        try:
            page.goto(f"{base_url}/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector(".site-header", timeout=15000)
            nav_links = page.locator(".site-nav a").evaluate_all("els => els.map(e => e.getAttribute('href'))")
            page.goto(f"{base_url}/?doi=10.1371/journal.pone.0261234", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector(".paper-relations", timeout=60000)
            relation_links = page.locator(".paper-relations a").all_inner_texts()
            author_links = page.locator(".paper-authors a").count()
            shot = evidence_dir / f"{label}_doi_relations.png"
            page.screenshot(path=str(shot), full_page=False)
            ok = "/authors" in nav_links and "/citations" in nav_links and len(relation_links) >= 4
            record("doi_page_relation_entries", ok, {"nav_links": nav_links, "relation_links": relation_links, "linked_author_count": author_links}, str(shot))
        except Exception as exc:  # noqa: BLE001
            record("doi_page_relation_entries", False, f"{type(exc).__name__}: {exc}")

        # 2. Authors search page
        try:
            page.goto(f"{base_url}/authors", wait_until="domcontentloaded", timeout=60000)
            page.fill("#author-q", "Geoffrey Hinton")
            page.click("#author-search-btn")
            page.wait_for_selector(".author-card", timeout=45000)
            card_count = page.locator(".author-card").count()
            summary = page.locator("#author-summary").inner_text()
            has_orcid_only = page.locator(".author-card .p3-tag", has_text="ORCID 公开记录").count() > 0
            shot = evidence_dir / f"{label}_authors.png"
            page.screenshot(path=str(shot), full_page=False)
            ok = card_count >= 2 and "共找到" in summary and "Geoffrey" in page.locator("#author-results").inner_text()
            record("authors_search_page", ok, {"cards": card_count, "summary": summary[:180], "has_orcid_only_card": has_orcid_only}, str(shot))
        except Exception as exc:  # noqa: BLE001
            record("authors_search_page", False, f"{type(exc).__name__}: {exc}")

        # 3. Author detail page
        try:
            href = page.locator(".author-card a.btn--primary").first.get_attribute("href")
            page.goto(f"{base_url}{href}", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector(".author-profile__name", timeout=45000)
            name = page.locator(".author-profile__name").inner_text()
            works = page.locator(".work-item").count()
            coauthors = page.locator(".coauthor-card").count()
            stats = page.locator(".stat-card__num").all_inner_texts()
            shot = evidence_dir / f"{label}_author_detail.png"
            page.screenshot(path=str(shot), full_page=False)
            ok = bool(name) and works >= 1 and coauthors >= 1 and len(stats) == 4
            record("author_detail_page", ok, {"href": href, "name": name, "works_shown": works, "coauthors_shown": coauthors, "stats": stats}, str(shot))
        except Exception as exc:  # noqa: BLE001
            record("author_detail_page", False, f"{type(exc).__name__}: {exc}")

        # 4. Citation page + all tabs
        try:
            page.goto(f"{base_url}/citations?doi=10.1145%2F3065386", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector(".cite-summary__title", timeout=70000)
            title = page.locator(".cite-summary__title").inner_text()
            count_cards = page.locator(".cite-count-card").count()
            tabs = page.locator(".cite-tab").all_inner_texts()
            tab_details: dict[str, Any] = {}
            for tab_name, key in [("参考文献", "references"), ("被引论文", "cited_by"), ("相似论文", "similar"), ("共同作者", "coauthors"), ("引文关系图", "graph")]:
                page.locator(".cite-tab", has_text=tab_name).first.click()
                page.wait_for_timeout(500)
                if key == "coauthors":
                    tab_details[key] = {"coauthor_cards": page.locator(".coauthor-card").count()}
                elif key == "graph":
                    nodes = page.locator("svg .cite-graph-node").count()
                    tab_details[key] = {"svg_nodes": nodes}
                    page.locator(".cite-graph-wrap").scroll_into_view_if_needed()
                    page.wait_for_timeout(300)
                    shot = evidence_dir / f"{label}_citations_graph.png"
                    page.screenshot(path=str(shot), full_page=False)
                    tab_details[key]["screenshot"] = str(shot)
                else:
                    tab_details[key] = {"items": page.locator(".cite-item").count(), "empty": page.locator("#citation-tab-panel .p3-empty").count()}
            ok = bool(title) and count_cards == 2 and len(tabs) == 6 and tab_details["references"]["items"] >= 1 and tab_details["cited_by"]["items"] >= 1 and tab_details["coauthors"]["coauthor_cards"] >= 1 and tab_details["graph"]["svg_nodes"] >= 2
            record("citation_page_and_tabs", ok, {"title": title, "count_cards": count_cards, "tabs": tabs, "tab_details": tab_details}, tab_details.get("graph", {}).get("screenshot"))
        except Exception as exc:  # noqa: BLE001
            record("citation_page_and_tabs", False, f"{type(exc).__name__}: {exc}")

        # 5. Citation cited-by year filter through UI
        try:
            page.locator(".cite-tab", has_text="被引论文").first.click()
            page.wait_for_selector(".cite-year-form", timeout=10000)
            inputs = page.locator(".cite-year-form input")
            inputs.nth(0).fill("2020")
            inputs.nth(1).fill("2024")
            page.locator(".cite-year-form button").click()
            banner = page.locator("#citation-tab-panel .p3-banner", has_text="年份筛选：2020 至 2024")
            banner.wait_for(timeout=60000)
            note = banner.inner_text()
            ok = "2020 至 2024" in note and "被引" in note
            record("citation_ui_year_filter", ok, {"banner": note[:260]})
        except Exception as exc:  # noqa: BLE001
            record("citation_ui_year_filter", False, f"{type(exc).__name__}: {exc}")

        # 6. Existing advanced page still opens with nav and condition builder
        try:
            page.goto(f"{base_url}/advanced", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#adv-conditions .adv-condition", timeout=15000)
            record("advanced_page_regression", True, {"conditions": page.locator("#adv-conditions .adv-condition").count(), "nav_links": page.locator(".site-nav a").count()})
        except Exception as exc:  # noqa: BLE001
            record("advanced_page_regression", False, f"{type(exc).__name__}: {exc}")

        browser.close()
    return pages, console_errors


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--label", required=True, choices=["local", "online"])
    parser.add_argument("--output", required=True)
    parser.add_argument("--evidence-dir", default="phase3_evidence")
    parser.add_argument("--skip-browser", action="store_true")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    api_cases, warnings, limitations = api_checks(base_url)
    browser_cases: list[dict[str, Any]] = []
    console_errors: list[str] = []
    if not args.skip_browser:
        browser_cases, console_errors = playwright_checks(base_url, args.label, Path(args.evidence_dir))

    api_passed = sum(1 for c in api_cases if c["passed"])
    browser_passed = sum(1 for c in browser_cases if c["passed"])
    total = len(api_cases) + len(browser_cases)
    passed = api_passed + browser_passed
    result = {
        "label": args.label,
        "environment": "本地" if args.label == "local" else "线上",
        "base_url": base_url,
        "tested_at": utc_now(),
        "summary": {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "api_total": len(api_cases),
            "api_passed": api_passed,
            "browser_total": len(browser_cases),
            "browser_passed": browser_passed,
        },
        "api_cases": api_cases,
        "browser_cases": browser_cases,
        "console_errors": console_errors,
        "warnings": warnings,
        "limitations": limitations,
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "label": args.label,
        "base_url": base_url,
        "summary": result["summary"],
        "failed_api": [c["name"] for c in api_cases if not c["passed"]],
        "failed_browser": [c["name"] for c in browser_cases if not c["passed"]],
        "console_errors": console_errors[:5],
        "output": args.output,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()