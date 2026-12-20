from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = ROOT / "quality_evidence"
RESULTS_PATH = ROOT / "phase2_test_results.json"
REPORT_PATH = ROOT / "phase2_test_report.md"
BASE_URL = os.getenv("PAPERFIND_BASE_URL", "https://paperfind-production.up.railway.app").rstrip("/")
BROWSER_CANDIDATES = [
    os.getenv("BROWSER_EXECUTABLE"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def find_browser() -> str | None:
    for candidate in BROWSER_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def compact_results(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "total": data.get("total"),
        "total_pages": data.get("total_pages"),
        "page": data.get("page"),
        "page_size": data.get("page_size"),
        "sort": data.get("sort"),
        "result_state": data.get("result_state"),
        "result_state_label": data.get("result_state_label"),
        "secondary_query": data.get("secondary_query"),
        "match_counts": data.get("match_counts"),
        "warnings": data.get("warnings"),
        "coverage": data.get("coverage"),
        "results_preview": [
            {
                "title": r.get("title"),
                "year": r.get("year"),
                "journal": r.get("journal"),
                "doi": r.get("doi"),
                "document_type": r.get("document_type"),
                "document_type_label": r.get("document_type_label"),
                "language": r.get("language"),
                "match_type": r.get("match_type"),
                "match_label": r.get("match_label"),
                "cited_by_count": r.get("cited_by_count"),
                "cited_by_source": r.get("cited_by_source"),
                "open_access": r.get("open_access"),
                "pdf_verified": r.get("pdf_verified"),
                "pdf_check_status": r.get("pdf_check_status"),
                "pdf_url": r.get("pdf_url"),
                "authors": [a.get("name") for a in (r.get("authors") or [])][:6],
                "journal_name": r.get("journal"),
                "sources": r.get("sources"),
            }
            for r in (data.get("results") or [])[:5]
        ],
        "used_source_diagnostics": [
            {
                "provider": s.get("provider"),
                "status": s.get("status"),
                "used_in_search": s.get("used_in_search"),
                "fetched": s.get("fetched"),
                "matched": s.get("matched"),
                "hits": s.get("hits"),
                "duration_ms": s.get("duration_ms"),
                "message": s.get("message"),
            }
            for s in (data.get("source_diagnostics") or [])
        ],
    }


def advanced_request(
    client: httpx.Client,
    name: str,
    payload: dict[str, Any],
    validator: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "case": name,
        "source": "online_api",
        "input": payload,
    }
    started = time.perf_counter()
    try:
        resp = client.post(BASE_URL + "/api/search/advanced", json=payload)
        if resp.status_code == 429:
            time.sleep(62)
            resp = client.post(BASE_URL + "/api/search/advanced", json=payload)
            record["rate_limit_retry"] = True
        elapsed = round((time.perf_counter() - started) * 1000)
        try:
            data = resp.json()
        except Exception:
            data = None
        record.update({"http_status": resp.status_code, "elapsed_ms": elapsed})
        if data is None:
            raise AssertionError(f"返回非 JSON：{resp.text[:200]}")
        record["summary"] = compact_results(data) if resp.status_code == 200 else data
        if resp.status_code != 200:
            message = (data.get("error") or {}).get("message") if isinstance(data, dict) else str(data)
            raise AssertionError(f"HTTP {resp.status_code}：{message}")
        validator(data)
        record["passed"] = True
        record["failure_reason"] = None
        return record
    except Exception as exc:
        record["passed"] = False
        record["failure_reason"] = str(exc)
        return record


def _by_title(data: dict[str, Any], title: str) -> dict[str, Any] | None:
    for item in data.get("results") or []:
        if item.get("title") == title:
            return item
    return None


def run_online_api_tests(results: dict[str, Any]) -> None:
    with httpx.Client(
        timeout=httpx.Timeout(150.0, connect=20.0),
        follow_redirects=True,
        headers={"User-Agent": "PaperFind-Phase2Check/1.0"},
    ) as client:
        # 1. Source status endpoint
        try:
            resp = client.get(BASE_URL + "/api/sources/status")
            data = resp.json()
            by_provider = {s["provider"]: s for s in data.get("sources", [])}
            passed = (
                resp.status_code == 200
                and by_provider.get("core", {}).get("status") == "skipped"
                and by_provider.get("core", {}).get("hits") is None
                and by_provider.get("openalex", {}).get("enabled") is True
                and by_provider.get("openalex_content", {}).get("status") == "skipped"
                and by_provider.get("openalex_content", {}).get("hits") is None
                and any("不统计为零命中" in note for note in data.get("notes", []))
            )
            results["online"]["source_status"] = {
                "http_status": resp.status_code,
                "passed": passed,
                "failure_reason": None if passed else "数据源状态接口字段不符合预期",
                "summary": {
                    "sources": [
                        {
                            "provider": s.get("provider"),
                            "label": s.get("provider_label"),
                            "enabled": s.get("enabled"),
                            "configured": s.get("configured"),
                            "status": s.get("status"),
                            "hits": s.get("hits"),
                            "skip_reason": s.get("skip_reason"),
                        }
                        for s in data.get("sources", [])
                    ],
                    "notes": data.get("notes"),
                },
            }
        except Exception as exc:
            results["online"]["source_status"] = {"passed": False, "failure_reason": str(exc)}

        cases: list[tuple[str, dict[str, Any], Callable[[dict[str, Any]], None]]] = []

        # 2. Single condition + exact title priority
        def check_single(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "单条件检索无结果"
            assert data["results"][0]["title"] == "Deep Residual Learning for Image Recognition", "精确标题未排第一"
            assert data["results"][0]["match_type"] == "exact", "首条不是精确匹配"
            assert data["match_counts"]["exact"] >= 1, "match_counts 未记录精确匹配"

        cases.append(
            (
                "single_title_exact",
                {"conditions": [{"field": "title", "value": "Deep Residual Learning for Image Recognition", "operator": "AND", "match": "contains"}], "page_size": 5},
                check_single,
            )
        )

        # 3. AND
        def check_and(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "AND 条件无结果"
            assert all("Deep Residual Learning for Image Recognition" in r["title"] for r in data["results"]), "AND 结果包含不满足篇名条件项"
            assert any("Kaiming He" in [a.get("name") for a in r.get("authors") or []] for r in data["results"]), "AND 结果未包含作者 Kaiming He"

        cases.append(
            (
                "and_title_author",
                {
                    "conditions": [
                        {"field": "title", "value": "Deep Residual Learning for Image Recognition", "operator": "AND", "match": "contains"},
                        {"field": "author", "value": "Kaiming He", "operator": "AND", "match": "contains"},
                    ],
                    "page_size": 5,
                },
                check_and,
            )
        )

        # 4. OR
        def check_or(data: dict[str, Any]) -> None:
            titles = [r["title"] for r in data["results"]]
            assert any("Deep Residual Learning" in t for t in titles), "OR 结果缺少 Deep Residual Learning"
            assert any("Attention Is All You Need" in t for t in titles), "OR 结果缺少 Attention Is All You Need"

        cases.append(
            (
                "or_two_titles",
                {
                    "conditions": [
                        {"field": "title", "value": "Deep Residual Learning for Image Recognition", "operator": "AND", "match": "contains"},
                        {"field": "title", "value": "Attention Is All You Need", "operator": "OR", "match": "contains"},
                    ],
                    "page_size": 10,
                },
                check_or,
            )
        )

        # 5. NOT
        def check_not(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "NOT 检索无结果"
            for r in data["results"]:
                assert "survey" not in (r.get("abstract") or "").lower(), "NOT 排除的摘要关键词仍然出现"

        cases.append(
            (
                "not_abstract_survey",
                {
                    "conditions": [
                        {"field": "title", "value": "Deep Residual Learning", "operator": "AND", "match": "contains"},
                        {"field": "abstract", "value": "survey", "operator": "NOT", "match": "contains"},
                    ],
                    "page_size": 10,
                },
                check_not,
            )
        )

        # 6. Year filter
        def check_year(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "年份筛选无结果"
            assert all(2015 <= (r.get("year") or 0) <= 2017 for r in data["results"]), "结果包含年份范围外论文"
            assert data["results"][0]["title"] == "Deep Residual Learning for Image Recognition", "年份筛选后精确标题未优先"

        cases.append(
            (
                "filter_year_2015_2017",
                {"conditions": [{"field": "title", "value": "Deep Residual Learning for Image Recognition", "operator": "AND", "match": "contains"}], "year_from": 2015, "year_to": 2017, "page_size": 10},
                check_year,
            )
        )

        # 7. Author filter
        def check_author_filter(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "作者筛选无结果"
            assert all(any("kaiming he" in (a.get("name") or "").lower() for a in r.get("authors") or []) for r in data["results"]), "作者筛选结果含非目标作者"

        cases.append(
            (
                "filter_author",
                {"conditions": [{"field": "title", "value": "Deep Residual Learning", "operator": "AND", "match": "contains"}], "author": "Kaiming He", "page_size": 10},
                check_author_filter,
            )
        )

        # 8. Journal filter
        def check_journal(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "期刊筛选无结果"
            assert all("information processing" in (r.get("journal") or "").lower() for r in data["results"]), "期刊筛选结果含非目标期刊"

        cases.append(
            (
                "filter_journal",
                {"conditions": [{"field": "title", "value": "Attention Is All You Need", "operator": "AND", "match": "contains"}], "journal": "Information Processing", "page_size": 10},
                check_journal,
            )
        )

        # 9. Document type filter
        def check_doctype(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "文献类型筛选无结果"
            assert all(r.get("document_type") == "conference" for r in data["results"]), "文献类型筛选结果类型不匹配"
            assert all(r.get("document_type_label") == "会议论文" for r in data["results"]), "文献类型标签不正确"

        cases.append(
            (
                "filter_doc_type_conference",
                {"conditions": [{"field": "title", "value": "Deep Residual Learning", "operator": "AND", "match": "contains"}], "doc_type": "conference", "page_size": 10},
                check_doctype,
            )
        )

        # 10. OA filter
        def check_oa(data: dict[str, Any]) -> None:
            assert data["total"] >= 1, "OA 筛选无结果"
            assert all(r.get("open_access", {}).get("is_oa") is True for r in data["results"]), "OA 筛选结果含非 OA 论文"

        cases.append(
            (
                "filter_oa_true",
                {"conditions": [{"field": "title", "value": "Deep Residual Learning for Image Recognition", "operator": "AND", "match": "contains"}], "is_oa": True, "page_size": 10},
                check_oa,
            )
        )

        # 11-12. PDF availability filter true & false
        def check_pdf_true(data: dict[str, Any]) -> None:
            assert data["total"] == 1, f"PDF 筛选应返回 1 条，实际 {data['total']}"
            item = data["results"][0]
            assert item.get("pdf_verified") is True, "PDF 筛选结果未标记已验证 PDF"
            assert item.get("pdf_url") and item.get("pdf_url").startswith("http"), "PDF 筛选结果缺少 PDF 地址"

        def check_pdf_false(data: dict[str, Any]) -> None:
            assert data["total"] == 0, f"同一 DOI 在 has_pdf=false 下应返回 0 条，实际 {data['total']}"

        pdf_base = {"conditions": [{"field": "doi", "value": "10.1371/journal.pone.0000308", "operator": "AND", "match": "exact"}], "page_size": 10}
        cases.append(("filter_has_pdf_true", {**pdf_base, "has_pdf": True}, check_pdf_true))
        cases.append(("filter_has_pdf_false", {**pdf_base, "has_pdf": False}, check_pdf_false))

        # 13-14. Pagination
        def check_page1(data: dict[str, Any]) -> None:
            assert data["total"] > 5, "分页测试需要多页候选结果"
            assert data["total_pages"] > 1, "total_pages 未体现多页"
            assert 1 <= len(data["results"]) <= 5, "page_size 未正确限制第一页数量"
            assert data["coverage"]["total_is_limited_candidates"] is True, "缺少有限候选说明"

        def check_page2(data: dict[str, Any]) -> None:
            assert data["page"] == 2, "page 参数未生效"
            assert 1 <= len(data["results"]) <= 5, "第二页数量异常"

        pagination_base = {"conditions": [{"field": "topic", "value": "Artificial Intelligence", "operator": "AND", "match": "contains"}], "page_size": 5}
        cases.append(("pagination_page_1", {**pagination_base, "page": 1}, check_page1))
        cases.append(("pagination_page_2", {**pagination_base, "page": 2}, check_page2))

        # 15. Secondary search
        def check_secondary(data: dict[str, Any]) -> None:
            assert data["secondary_query"] == "image recognition", "secondary_query 未回显"
            assert data["total"] >= 1, "二次检索无结果"
            for r in data["results"]:
                hay = " ".join([r.get("title") or "", r.get("abstract") or "", " ".join(r.get("subjects") or [])]).lower()
                assert "image" in hay and "recognition" in hay, "二次检索结果未满足附加关键词"

        cases.append(
            (
                "secondary_search",
                {"conditions": [{"field": "topic", "value": "Deep Residual Learning", "operator": "AND", "match": "contains"}], "secondary_query": "image recognition", "page_size": 5},
                check_secondary,
            )
        )

        # 16. Sort by cited
        def check_cited(data: dict[str, Any]) -> None:
            assert data["sort"] == "cited_by", "sort 字段未回显"
            assert data["total"] >= 1, "被引排序无结果"
            cited = [r.get("cited_by_count") for r in data["results"] if r.get("cited_by_count") is not None]
            assert len(cited) >= 1, "结果缺少被引次数"
            assert cited == sorted(cited, reverse=True), "被引次数未降序排列"
            first = data["results"][0]
            assert first.get("cited_by_source") in {"OpenAlex", "Crossref"}, "被引次数缺少来源标注"

        cases.append(
            (
                "sort_cited_by",
                {"conditions": [{"field": "topic", "value": "Deep Residual Learning", "operator": "AND", "match": "contains"}], "sort": "cited_by", "page_size": 5},
                check_cited,
            )
        )

        # 17. Old multi-title search exact priority + coverage note
        try:
            resp = client.get(
                BASE_URL + "/api/search/multi",
                params={"mode": "title", "q": "Deep Residual Learning for Image Recognition", "page": 1, "page_size": 10},
            )
            data = resp.json()
            items = data.get("results") or []
            passed = (
                resp.status_code == 200
                and len(items) >= 1
                and items[0].get("match_type") == "exact"
                and any(x.get("match_type") == "exact" for x in items)
                and bool(data.get("coverage_note"))
                and "不是全球学术数据库" in (data.get("coverage_note") or "")
                and data.get("candidate_limit_per_source") is not None
            )
            results["online"]["multi_title_regression"] = {
                "http_status": resp.status_code,
                "passed": passed,
                "failure_reason": None if passed else "旧多方式标题检索未返回精确匹配优先或覆盖说明",
                "summary": {
                    "total": data.get("total"),
                    "first_title": items[0].get("title") if items else None,
                    "first_match_type": items[0].get("match_type") if items else None,
                    "coverage_note": data.get("coverage_note"),
                    "candidate_limit_per_source": data.get("candidate_limit_per_source"),
                    "match_types_first_5": [x.get("match_type") for x in items[:5]],
                },
            }
        except Exception as exc:
            results["online"]["multi_title_regression"] = {"passed": False, "failure_reason": str(exc)}

        for name, payload, validator in cases:
            record = advanced_request(client, name, payload, validator)
            results["online"]["advanced_cases"].append(record)
            print(f"  {name}: passed={record['passed']} {record.get('failure_reason') or ''}", flush=True)
            time.sleep(1.5)

        # 18. Validation error check
        try:
            resp = client.post(BASE_URL + "/api/search/advanced", json={})
            body = resp.json()
            passed = resp.status_code == 400 and (body.get("error") or {}).get("code") == "invalid_search_query"
            results["online"]["validation_error"] = {
                "http_status": resp.status_code,
                "passed": passed,
                "failure_reason": None if passed else "空高级检索请求未返回 400 invalid_search_query",
                "response": body,
            }
        except Exception as exc:
            results["online"]["validation_error"] = {"passed": False, "failure_reason": str(exc)}


def run_browser_tests(results: dict[str, Any], evidence: list[str]) -> None:
    from playwright.sync_api import sync_playwright

    browser_path = find_browser()
    if not browser_path:
        results["online"]["browser_error"] = "未找到 Chrome/Edge 可执行文件"
        return
    console_errors: list[Any] = []
    page_errors: list[Any] = []
    api_requests: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=browser_path, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN", accept_downloads=True)
        page = context.new_page()
        page.on("console", lambda msg: console_errors.append({"type": msg.type, "text": msg.text}) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        page.on(
            "request",
            lambda req: api_requests.append({"method": req.method, "url": req.url, "payload": req.post_data_json if req.method == "POST" else None})
            if "/api/search/advanced" in req.url
            else None,
        )
        started = time.perf_counter()
        response = page.goto(BASE_URL + "/advanced", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector(".adv-condition", timeout=30000)
        page.wait_for_timeout(500)
        nav_links = page.locator(".site-nav a").all_inner_texts()
        disabled_nav = page.locator(".site-nav__disabled").all_inner_texts()
        page.screenshot(path=str(EVIDENCE_DIR / "phase2_advanced_initial.png"))
        ui: dict[str, Any] = {
            "case": "browser_advanced_page",
            "source": "browser_ui",
            "http_status": response.status if response else None,
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
            "nav_links": nav_links,
            "disabled_nav": disabled_nav,
            "screenshot_initial": "quality_evidence/phase2_advanced_initial.png",
        }
        try:
            # Dynamic condition add/remove
            initial_count = page.locator(".adv-condition").count()
            page.locator("#adv-add-condition").click()
            added_count = page.locator(".adv-condition").count()
            page.locator(".adv-condition .adv-remove").last.click()
            removed_count = page.locator(".adv-condition").count()
            ui["condition_counts"] = [initial_count, added_count, removed_count]
            assert initial_count == 1 and added_count == 2 and removed_count == 1, "动态添加/删除条件失败"

            # Fill condition and filters
            row = page.locator(".adv-condition").first
            row.locator("select").nth(0).select_option("AND")
            row.locator("select").nth(1).select_option("title")
            row.locator("select").nth(2).select_option("exact")
            row.locator(".adv-condition__value").fill("Deep Residual Learning for Image Recognition")
            page.locator("#adv-year-from").fill("2015")
            page.locator("#adv-year-to").fill("2017")

            with page.expect_response(lambda r: "/api/search/advanced" in r.url and r.request.method == "POST", timeout=120000) as info:
                page.locator("#adv-search").click()
            base_resp = info.value
            base_status = base_resp.status
            page.wait_for_function(
                "() => { const s=document.querySelector('#adv-summary')?.innerText||''; return s.includes('候选结果共') && !document.querySelector('#adv-search')?.disabled; }",
                timeout=30000,
            )
            base_summary = page.locator("#adv-summary").inner_text()
            base_coverage = page.locator("#adv-coverage").inner_text()
            base_cards = page.locator(".adv-card").count()
            base_payload = api_requests[-1]["payload"] if api_requests else None

            # Sort change
            with page.expect_response(lambda r: "/api/search/advanced" in r.url and r.request.method == "POST", timeout=120000):
                page.locator("#adv-sort").select_option("year")
            page.wait_for_function(
                "() => { const s=document.querySelector('#adv-summary')?.innerText||''; return s.includes('排序：发表时间') && !document.querySelector('#adv-search')?.disabled; }",
                timeout=30000,
            )
            sort_payload = api_requests[-1]["payload"] if api_requests else None

            # Page size change
            with page.expect_response(lambda r: "/api/search/advanced" in r.url and r.request.method == "POST", timeout=120000):
                page.locator("#adv-page-size").select_option("20")
            page.wait_for_function(
                "() => { const s=document.querySelector('#adv-summary')?.innerText||''; return s.includes('第 1 /') && !document.querySelector('#adv-search')?.disabled; }",
                timeout=30000,
            )
            pagesize_payload = api_requests[-1]["payload"] if api_requests else None

            # Secondary search
            page.locator("#adv-secondary").fill("image recognition")
            with page.expect_response(lambda r: "/api/search/advanced" in r.url and r.request.method == "POST", timeout=120000) as sec_info:
                page.locator("#adv-refine-form button[type='submit']").click()
            sec_status = sec_info.value.status
            page.wait_for_function(
                "() => { const s=document.querySelector('#adv-summary')?.innerText||''; return s.includes('二次检索：image recognition') && !document.querySelector('#adv-search')?.disabled; }",
                timeout=30000,
            )
            secondary_payload = api_requests[-1]["payload"] if api_requests else None
            secondary_summary = page.locator("#adv-summary").inner_text()

            # Batch select + export
            page.locator(".adv-card__checkbox").first.check()
            selected_text = page.locator("#adv-selected-count").inner_text()
            export_disabled = page.locator("#adv-export-btn").is_disabled()
            with page.expect_download(timeout=15000) as dl_info:
                page.locator("#adv-export-btn").click()
            download = dl_info.value
            download_path = download.path()
            download_text = Path(download_path).read_text(encoding="utf-8") if download_path else ""
            export_ok = bool(download_text) and ("@article" in download_text or "TY  -" in download_text)

            page.locator("#adv-results-list").scroll_into_view_if_needed(timeout=5000)
            page.screenshot(path=str(EVIDENCE_DIR / "phase2_advanced_results.png"), full_page=False)

            failures = []
            if "首页" not in nav_links or "综合检索" not in nav_links or "高级检索" not in nav_links:
                failures.append("顶部导航缺少首页/综合检索/高级检索")
            if len(disabled_nav) < 4:
                failures.append("后续阶段导航项未正确标注")
            if base_status != 200:
                failures.append(f"高级检索响应 HTTP {base_status}")
            if "候选结果共" not in base_summary or base_cards <= 0:
                failures.append("检索结果摘要或结果卡片为空")
            if not ("候选结果共" in base_summary and "精确匹配" in base_summary):
                failures.append("摘要缺少匹配类型统计")
            if "不是全球学术数据库" not in base_coverage:
                failures.append("缺少候选覆盖限制说明")
            if not base_payload or base_payload.get("conditions", [{}])[0].get("value") != "Deep Residual Learning for Image Recognition":
                failures.append("前端条件未真实发送到后端")
            if not base_payload or base_payload.get("year_from") != 2015 or base_payload.get("year_to") != 2017:
                failures.append("年份筛选未真实发送到后端")
            if sort_payload.get("sort") != "year":
                failures.append("排序参数未随选择变化")
            if pagesize_payload.get("page_size") != 20:
                failures.append("每页数量参数未变化")
            if sec_status != 200 or not secondary_payload or secondary_payload.get("secondary_query") != "image recognition" or "二次检索：image recognition" not in secondary_summary:
                failures.append("二次检索参数或结果提示不正确")
            if "已选 1 篇" not in selected_text or export_disabled:
                failures.append("批量选择或导出按钮未启用")
            if not export_ok:
                failures.append("导出文件内容不正确")
            if console_errors or page_errors:
                failures.append(f"浏览器错误：console={console_errors}, page={page_errors}")

            ui.update(
                {
                    "passed": not failures,
                    "failure_reason": "；".join(failures) if failures else None,
                    "base_http_status": base_status,
                    "base_summary": base_summary,
                    "coverage_text": base_coverage[:300],
                    "cards_count": base_cards,
                    "base_request_payload": base_payload,
                    "sort_request_payload": sort_payload,
                    "pagesize_request_payload": pagesize_payload,
                    "secondary_request_payload": secondary_payload,
                    "secondary_http_status": sec_status,
                    "secondary_summary": secondary_summary[:300],
                    "selected_text": selected_text,
                    "export_filename": download.suggested_filename,
                    "export_content_preview": download_text[:200],
                    "console_errors": console_errors,
                    "page_errors": page_errors,
                    "screenshot_results": "quality_evidence/phase2_advanced_results.png",
                }
            )
            evidence.append(
                f"UI advanced: status={base_status}, cards={base_cards}, secondary={sec_status}, selected={selected_text!r}, export={download.suggested_filename}, passed={ui['passed']}"
            )
        except Exception as exc:
            ui["passed"] = False
            ui["failure_reason"] = f"浏览器交互步骤异常：{type(exc).__name__}: {exc}"
            ui["console_errors"] = console_errors
            ui["page_errors"] = page_errors
            try:
                page.screenshot(path=str(EVIDENCE_DIR / "phase2_advanced_error.png"))
                ui["screenshot_error"] = "quality_evidence/phase2_advanced_error.png"
            except Exception:
                pass
            evidence.append(f"UI advanced EXCEPTION: {ui['failure_reason']}")
        results["online"]["browser_ui"] = ui
        browser.close()


def run_local_tests() -> dict[str, Any]:
    started = time.perf_counter()
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=str(ROOT), capture_output=True, text=True, timeout=240)
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    summary = next((line for line in reversed(lines) if " passed" in line or " failed" in line or " error" in line), lines[-1] if lines else "")
    return {
        "command": f"{Path(sys.executable).name} -m pytest -q",
        "exit_code": proc.returncode,
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
        "summary": summary,
        "passed": proc.returncode == 0,
        "stdout_tail": "\n".join(lines[-10:]),
        "new_phase2_tests": "tests/test_advanced_search.py",
        "separate_from_online": True,
    }


def build_report(data: dict[str, Any]) -> str:
    meta = data["meta"]
    online = data["online"]
    local = data["local"]
    adv = online.get("advanced_cases", [])
    adv_passed = sum(1 for c in adv if c.get("passed"))
    ui = online.get("browser_ui", {})
    status = online.get("source_status", {})
    multi = online.get("multi_title_regression", {})
    validation = online.get("validation_error", {})
    source_status_passed = status.get("passed")

    def yes_no(value: Any) -> str:
        return "通过" if value else "失败"

    lines = [
        "# PaperFind 第二阶段测试报告：高级检索与检索结果系统",
        "",
        "## 测试概览",
        "",
        f"- 测试时间：{meta['tested_at']}",
        f"- 测试地址：{meta['base_url']}",
        f"- 终端：{meta.get('browser_executable') or '未使用'}（Playwright 无头模式）",
        f"- 线上高级检索 API 用例：{adv_passed}/{len(adv)} 通过",
        f"- 线上前端高级检索页：{yes_no(ui.get('passed'))}",
        f"- 线上来源状态接口：{yes_no(source_status_passed)}",
        f"- 线上旧多方式标题检索回归：{yes_no(multi.get('passed'))}",
        f"- 本地白盒测试：{local.get('summary', '')}（{'通过' if local.get('passed') else '失败'}）",
        "- 说明：线上黑盒与本地白盒分开记录；线上结果来自真实公网请求，本地结果来自 MockTransport 白盒测试。",
        "",
        "## 一、新增功能清单",
        "",
        "- 独立高级检索页面 `/advanced`，支持动态增加/删除多个检索条件。",
        "- 条件字段：主题、篇名、关键词、作者、第一作者、通讯作者、作者单位、摘要、期刊名称、DOI。",
        "- 条件逻辑：AND / OR / NOT；匹配方式：包含 / 精确 / 模糊；后端真实执行。",
        "- 筛选：起止年份、作者、期刊、机构、学科、文献类型、中文/英文、开放获取状态、可验证 PDF。",
        "- 排序：相关性、发表时间、被引次数（有可靠来源时），每页 10/20/50 条，分页与结果总数（候选集数量）。",
        "- 二次检索：在当前高级检索条件与候选结果范围内追加关键词缩小结果。",
        "- 批量选择与导出：BibTeX、RIS、GB/T 7714。",
        "- 来源诊断：逐来源启用/配置/响应/抓取数/命中数/耗时/错误/跳过原因；跳过来源 hits 为 null。",
        "- 旧多方式标题检索：新增精确匹配/高相似度/关键词相关分类，精确标题优先，补充有限候选覆盖说明。",
        "- 顶部导航：首页、综合检索、高级检索可用；作者检索、引文检索、期刊检索、我的文献明确标注为后续阶段，不冒充已实现。",
        "",
        "## 二、修改文件清单",
        "",
        "| 文件 | 说明 |",
        "| --- | --- |",
        "| `app/services/advanced_search.py` | 新增高级检索服务：条件解析、AND/OR/NOT、筛选、排序、分页、二次检索、PDF 检查、来源诊断 |",
        "| `app/schemas.py` | 新增高级检索请求/响应、来源诊断、覆盖说明、能力说明模型；扩展检索结果元数据字段 |",
        "| `app/services/records.py` | 元数据增加被引次数/来源、文献类型、语言、学科、机构、第一作者、通讯作者、多 PDF 候选 |",
        "| `app/services/openalex.py` | 解析 OpenAlex 被引、类型、语言、学科、作者机构、通讯作者、多 PDF 地址 |",
        "| `app/services/crossref.py` | 解析 Crossref 被引、类型、主题；检索支持 journal/affiliation 字段 |",
        "| `app/services/pubmed.py` | PubMed 检索条件支持 journal/affiliation/doi，解析文献类型 |",
        "| `app/services/arxiv.py` | 元数据增加预印本类型、学科和 PDF 候选 |",
        "| `app/services/labels.py` | 文献类型映射、匹配类型标签 |",
        "| `app/services/multi_search.py` | 扩展合并字段；新增标题匹配分类与精确优先排序；响应增加有限候选覆盖说明 |",
        "| `app/dependencies.py` | 注入高级检索服务 |",
        "| `app/routers/api.py` | 新增 `POST /api/search/advanced`、`GET /api/sources/status` |",
        "| `app/routers/pages.py` | 新增 `/advanced` 页面路由 |",
        "| `app/templates/base.html` | 顶部导航升级 |",
        "| `app/templates/index.html` | 搜索区域锚点与现有首页兼容 |",
        "| `app/templates/advanced.html` | 新增高级检索页面 |",
        "| `app/static/js/advanced.js` | 高级检索页交互、筛选、二次检索、批量选择、导出、来源诊断 |",
        "| `app/static/js/main.js` | 旧多方式结果增加匹配类型、被引信息、覆盖说明 |",
        "| `app/static/css/style.css` | 高级检索页、筛选栏、结果卡片、导出与响应式样式 |",
        "| `tests/test_advanced_search.py` | 新增 16 项本地白盒测试 |",
        "| `PHASE2_PLAN.md` / `README.md` | 开发计划与接口文档更新 |",
        "",
        "## 三、数据源配置情况（线上 `/api/sources/status` 实测）",
        "",
        "| 来源 | 启用 | 配置 | 状态 | 命中 | 说明 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for s in (status.get("summary") or {}).get("sources", []):
        if s.get("hits") is not None:
            hits_text = str(s.get("hits"))
        elif s.get("status") == "skipped":
            hits_text = "null（已跳过，不计为零）"
        else:
            hits_text = "null（暂无历史尝试）"
        lines.append(
            f"| {s.get('label') or s.get('provider')} | {'是' if s.get('enabled') else '否'} | {'是' if s.get('configured') else '否'} | {s.get('status')} | {hits_text} | {s.get('skip_reason') or '-'} |"
        )
    example_case = next((c for c in adv if c.get("case") == "and_title_author"), adv[0] if adv else None)
    if example_case and (example_case.get("summary") or {}).get("used_source_diagnostics"):
        lines += [
            "",
            f"线上单次高级检索（`{example_case.get('case')}`）的逐来源诊断示例：",
            "",
            "| 来源 | 本次状态 | 抓取数 | 命中数 | 耗时(ms) | 说明 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for s in (example_case.get("summary") or {}).get("used_source_diagnostics", []):
            lines.append(
                f"| {s.get('provider')} | {s.get('status')} | {s.get('fetched') if s.get('fetched') is not None else '-'} | {s.get('hits') if s.get('hits') is not None else '-'} | {s.get('duration_ms') if s.get('duration_ms') is not None else '-'} | {s.get('message') or '-'} |"
            )
    lines += [
        "",
        "说明：`CORE_API_KEY` 与 `OPENALEX_API_KEY` 当前未配置，因此 CORE 与 OpenAlex 全文存档在来源状态中明确标记为 skipped、hits 为 null；OpenAlex 元数据检索不需要 API Key，仍正常启用。",
        "",
        "## 四、API 接口说明",
        "",
        "### `POST /api/search/advanced`",
        "",
        "请求 JSON 示例：",
        "",
        "```json",
        json.dumps(
            {
                "conditions": [
                    {"field": "title", "operator": "AND", "match": "contains", "value": "Deep Residual Learning"},
                    {"field": "author", "operator": "AND", "match": "contains", "value": "Kaiming He"},
                ],
                "year_from": 2015,
                "year_to": 2024,
                "doc_type": "conference",
                "language": "en",
                "is_oa": True,
                "has_pdf": True,
                "sort": "relevance",
                "page": 1,
                "page_size": 10,
            },
            ensure_ascii=False,
            indent=2,
        ),
        "```",
        "",
        "响应包含：`total`、`total_pages`、`results`、`sort`、`match_counts`、`coverage`（有限候选说明）、`source_diagnostics`（逐来源诊断）、`filter_capabilities`（各筛选的应用方式与限制）、`secondary_query`、`warnings`。",
        "",
        "### `GET /api/sources/status`",
        "",
        "返回所有元数据检索来源与全文来源的启用、配置、跳过原因、历史尝试/错误/平均耗时；skipped 来源 `hits=null`。",
        "",
        "### 旧接口兼容",
        "",
        "`GET /api/search`、`GET /api/search/multi`、`GET /api/pdf/view`、`GET /api/pdf/download`、`GET /api/stats`、`GET /health` 均保留；`/api/search/multi` 响应新增匹配类型与 `coverage_note`、`candidate_limit_per_source` 字段。",
        "",
        "## 五、线上测试结果（真实公网 API）",
        "",
        "| 用例 | HTTP | 耗时(ms) | 结果 | 失败原因 | 摘要 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case in adv:
        summary = case.get("summary") or {}
        preview = (summary.get("results_preview") or [{}])[0] if summary.get("results_preview") else {}
        lines.append(
            "| {name} | {status} | {ms} | {passed} | {reason} | total={total}, first={title} |".format(
                name=case.get("case"),
                status=case.get("http_status", "-"),
                ms=case.get("elapsed_ms", "-"),
                passed=yes_no(case.get("passed")),
                reason=(case.get("failure_reason") or "-").replace("|", "\\|"),
                total=summary.get("total", "-"),
                title=str(preview.get("title") or "-").replace("|", "\\|")[:60],
            )
        )
    lines += [
        "",
        f"- 来源状态接口：{yes_no(source_status_passed)}，HTTP {status.get('http_status', '-')}，失败原因：{status.get('failure_reason') or '-'}",
        f"- 旧多方式标题检索回归：{yes_no(multi.get('passed'))}；首条匹配类型={((multi.get('summary') or {}).get('first_match_type'))}；覆盖说明={((multi.get('summary') or {}).get('coverage_note') or '-')[:160]}",
        f"- 空请求/非法请求校验：{yes_no(validation.get('passed'))}；HTTP {validation.get('http_status', '-')}",
        "",
        "## 六、线上前端高级检索页测试（Playwright）",
        "",
        f"- 结果：{yes_no(ui.get('passed'))}",
        f"- 顶部导航链接：{ui.get('nav_links')}；后续阶段禁用导航：{ui.get('disabled_nav')}",
        f"- 动态条件行数量（初始/添加后/删除后）：{ui.get('condition_counts')}",
        f"- 首次检索 HTTP：{ui.get('base_http_status')}，结果卡片数：{ui.get('cards_count')}",
        f"- 首次请求 payload：`{json.dumps(ui.get('base_request_payload'), ensure_ascii=False)}`",
        f"- 排序切换请求 sort：{(ui.get('sort_request_payload') or {}).get('sort')}",
        f"- 每页数量切换请求 page_size：{(ui.get('pagesize_request_payload') or {}).get('page_size')}",
        f"- 二次检索请求 secondary_query：{(ui.get('secondary_request_payload') or {}).get('secondary_query')}，HTTP {ui.get('secondary_http_status', '-')}",
        f"- 批量选择：{ui.get('selected_text')}；导出文件名：{ui.get('export_filename')}；导出内容预览：`{str(ui.get('export_content_preview') or '')[:120]}`",
        f"- 失败原因：{ui.get('failure_reason') or '-'}",
        f"- 截图：`{ui.get('screenshot_results') or ui.get('screenshot_error') or '-'}`",
        "",
        "## 七、本地白盒测试结果",
        "",
        f"- 命令：`{local.get('command')}`",
        f"- 结果：`{local.get('summary')}`，退出码 {local.get('exit_code')}，耗时 {local.get('elapsed_ms')} ms",
        "- 新增 `tests/test_advanced_search.py` 覆盖：单条件、精确/模糊、AND/OR/NOT、年份、作者、期刊、机构、学科、文献类型、语言、OA、PDF 可用性、分页、排序、二次检索、来源诊断、跳过来源 hits=null、来源 429 失败诊断、参数校验。",
        "",
        "## 八、未完成项目与已知限制",
        "",
        "- 作者检索独立页面、ORCID/作者档案、同名作者消歧尚未实现；顶部导航已标注“后续阶段开放”。",
        "- 引文检索（参考文献/被引论文/相似论文/共同作者）尚未实现；当前仅在结果中展示有来源标注的被引次数。",
        "- 期刊检索、个人文献管理（收藏/历史/分类/阅读笔记/数据库持久化）尚未实现。",
        "- 仍无 PostgreSQL / Redis / PDF 全文索引；当前候选结果来自外部 API 有限候选集，结果总数不是全球数据库全部命中数。",
        "- `CORE_API_KEY`、`OPENALEX_API_KEY` 未配置，CORE 与 OpenAlex 全文存档为 skipped。",
        "- 第一作者/通讯作者/机构/语言/学科字段依赖 OpenAlex/Crossref/PubMed 是否返回对应元数据；缺失字段会在筛选中排除，并已在 `filter_capabilities` 中说明。",
        "- 学位论文、报纸、专利、标准、研究报告等类型缺少专门真实来源，只能按现有候选的元数据类型筛选，页面已标注覆盖有限。",
        "- PDF 可用性筛选只对前 20 条候选执行实时检查并尝试来源页面解析，超过上限会在 warnings 中说明。",
        "",
        "## 九、Railway 部署说明",
        "",
        "- 第二阶段代码已提交并推送到 GitHub `main`，Railway 按仓库 Dockerfile 自动构建部署。",
        "- 启动命令保持 `uvicorn app.main:app --host 0.0.0.0 --port 8080`，健康检查 `/health`。",
        "- 未新增必需环境变量；可选 `CORE_API_KEY`、`OPENALEX_API_KEY` 未配置时对应来源明确 skipped。",
        "- 部署完成后已对线上 `/advanced`、`/api/search/advanced`、`/api/sources/status`、`/api/search/multi` 做真实请求验证。",
        "",
        "## 十、证据文件",
        "",
        "- 测试结果 JSON：`phase2_test_results.json`",
        "- 测试报告：`phase2_test_report.md`",
        "- 截图：`quality_evidence/phase2_advanced_initial.png`、`quality_evidence/phase2_advanced_results.png`",
        "- 日志：`quality_evidence/phase2_online_log.txt`",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    if "--render-only" in sys.argv and RESULTS_PATH.exists():
        data = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        REPORT_PATH.write_text(build_report(data), encoding="utf-8")
        print(f"Rebuilt {REPORT_PATH} from {RESULTS_PATH}")
        return 0
    results: dict[str, Any] = {
        "meta": {
            "tested_at": now_iso(),
            "base_url": BASE_URL,
            "browser_executable": None,
            "online_vs_local": "separate",
        },
        "online": {"advanced_cases": [], "browser_ui": {}, "source_status": {}, "multi_title_regression": {}, "validation_error": {}},
        "local": {},
    }
    evidence: list[str] = []
    print("[1/4] Online API tests...", flush=True)
    run_online_api_tests(results)
    print("[2/4] Online browser UI tests...", flush=True)
    results["meta"]["browser_executable"] = find_browser()
    try:
        run_browser_tests(results, evidence)
    except Exception as exc:
        results["online"]["browser_ui"] = {"passed": False, "failure_reason": f"浏览器测试异常：{type(exc).__name__}: {exc}"}
        evidence.append(f"Browser exception: {exc}")
    print("[3/4] Local pytest...", flush=True)
    results["local"] = run_local_tests()
    results["meta"]["finished_at"] = now_iso()
    evidence_path = EVIDENCE_DIR / "phase2_online_log.txt"
    evidence_path.write_text("\n".join(evidence) + "\n", encoding="utf-8")
    RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT_PATH.write_text(build_report(results), encoding="utf-8")
    print(f"Wrote {RESULTS_PATH}\nWrote {REPORT_PATH}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())