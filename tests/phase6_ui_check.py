"""Phase 6 end-to-end browser verification (local or online).

Usage:
  python tests/phase6_ui_check.py --base-url http://127.0.0.1:8770 \
      --admin-email admin@paperfind.local --admin-password '...' --prefix local
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pymupdf
from playwright.sync_api import sync_playwright

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def make_pdf(path: Path, title: str) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 70), title[:100], fontsize=12)
    page.insert_text((50, 100), "Shared under CC BY 4.0 for PaperFind UI verification.", fontsize=10)
    doc.save(str(path))
    doc.close()


class Checker:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.steps: list[dict[str, Any]] = []
        self.console_errors: list[dict[str, Any]] = []
        self.expected_console_errors: list[dict[str, Any]] = []
        self.page_errors: list[str] = []
        self.evidence_dir = Path("phase6_evidence")
        self.evidence_dir.mkdir(exist_ok=True)

    def step(self, name: str, ok: bool, detail: Any = None) -> None:
        self.steps.append({"name": name, "passed": bool(ok), "detail": detail})
        print(("PASS " if ok else "FAIL ") + name + (f" :: {detail}" if detail is not None else ""), flush=True)
        if not ok:
            raise AssertionError(f"{name}: {detail}")

    def attach(self, context: Any, label: str) -> None:
        def on_console(msg: Any) -> None:
            if msg.type == "error":
                self.console_errors.append({"context": label, "text": msg.text})

        def on_pageerror(exc: Any) -> None:
            self.page_errors.append(f"{label}: {exc}")

        context.on("console", lambda msg: None)
        # page-level listeners are attached when each page is created


def new_page(browser: Any, checker: Checker, label: str) -> tuple[Any, Any]:
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page = context.new_page()
    page.on("console", lambda msg: checker.console_errors.append({"context": label, "text": msg.text}) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: checker.page_errors.append(f"{label}: {exc}"))
    return context, page


def absorb_expected_console(checker: Checker, mark: int, reason: str) -> None:
    new_errors = checker.console_errors[mark:]
    if new_errors:
        for item in new_errors:
            item["expected_reason"] = reason
        checker.expected_console_errors.extend(new_errors)
        del checker.console_errors[mark:]


def api_login(client: httpx.Client, base_url: str, email: str, password: str) -> dict[str, Any]:
    r = client.post(f"{base_url}/api/auth/login", json={"email": email, "password": password}, timeout=30)
    assert r.status_code == 200, f"login failed {r.status_code}: {r.text[:300]}"
    return r.json()["user"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--admin-email", default="")
    parser.add_argument("--admin-password", default="")
    parser.add_argument("--credentials", default="", help="Optional JSON file with admin email/password")
    parser.add_argument("--prefix", default="local")
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    if args.credentials:
        creds = json.loads(Path(args.credentials).read_text(encoding="utf-8"))
        args.admin_email = args.admin_email or creds["email"]
        args.admin_password = args.admin_password or creds["password"]
    base = args.base_url.rstrip("/")
    prefix = args.prefix
    suffix = uuid.uuid4().hex[:8]
    checker = Checker(base)

    sample_pdf = Path("data") / f"phase6_ui_sample_{prefix}_{suffix}.pdf"
    title = f"PaperFind UI Shared Test Paper {suffix}"
    admin_title = f"{prefix}_admin_screenshot"

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)

        # ---------------- Super admin flow ----------------
        admin_ctx, admin_page = new_page(browser, checker, "admin")
        admin_page.goto(f"{base}/login", wait_until="networkidle")
        admin_page.fill("#login-email", args.admin_email)
        admin_page.fill("#login-password", args.admin_password)
        admin_page.click("#login-submit")
        admin_page.wait_for_url("**/library", timeout=30000)
        admin_page.wait_for_selector("#library-dashboard:not([hidden])", timeout=15000)
        admin_page.wait_for_selector('.site-nav a[href="/admin"]', timeout=10000)
        checker.step("admin_login_and_admin_nav", True)

        # Invitation generation via UI
        admin_page.goto(f"{base}/admin/invitations", wait_until="networkidle")
        admin_page.wait_for_selector("#inv-note", timeout=15000)
        admin_page.fill("#inv-count", "1")
        admin_page.fill("#inv-max-uses", "1")
        admin_page.fill("#inv-note", f"UI E2E invite {suffix}")
        admin_page.click('button:has-text("生成邀请码")')
        admin_page.wait_for_selector(".p6-success + .p6-card .p6-code", timeout=15000)
        invite_code = admin_page.locator(".p6-success + .p6-card .p6-code").first.inner_text().strip()
        checker.step("admin_generate_invitation_ui", invite_code.startswith("PF-") and len(invite_code) >= 14, {"masked": invite_code[:5] + "…"})
        admin_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_admin_invitations.png"), full_page=True)

        # ---------------- Member A: register + upload PDF + request share ----------------
        a_ctx, a_page = new_page(browser, checker, "member_a")
        a_email = f"ui_author_{suffix}@example.com"
        a_username = f"ui_author_{suffix}"
        a_password = "MemberPass-12345!"
        a_page.goto(f"{base}/register", wait_until="networkidle")
        a_page.fill("#register-username", a_username)
        a_page.fill("#register-email", a_email)
        a_page.fill("#register-display-name", "UI Author")
        a_page.fill("#register-password", a_password)
        a_page.fill("#register-invitation", invite_code)
        a_page.click("#register-submit")
        a_page.wait_for_url("**/library", timeout=30000)
        a_page.wait_for_selector("#library-dashboard:not([hidden])", timeout=15000)
        checker.step("member_a_register_with_invitation_ui", True)

        make_pdf(sample_pdf, title)
        a_page.click('[data-library-tab="pdfs"]')
        a_page.wait_for_selector("#pdf-upload-form", timeout=10000)
        a_page.set_input_files("#pdf-upload-file", str(sample_pdf))
        a_page.fill("#pdf-upload-title", title)
        a_page.fill("#pdf-upload-doi", f"10.5555/phase6.ui.{suffix}")
        a_page.fill("#pdf-upload-authors", "UI Author Alice, UI Author Bob")
        a_page.fill("#pdf-upload-year", "2026")
        a_page.fill("#pdf-upload-source", "作者个人主页公开存档（作者授权公开）")
        a_page.fill("#pdf-upload-license", "CC BY 4.0")
        a_page.select_option("#pdf-upload-version", "acceptedVersion")
        a_page.fill("#pdf-upload-note", "LOCAL UI PRIVATE NOTE - not visible to admins")
        a_page.check("#pdf-upload-request-share")
        a_page.check("#pdf-upload-copyright-confirm")
        a_page.click("#pdf-upload-submit")
        a_page.wait_for_selector("#pdf-upload-message .p6-success", timeout=20000)
        upload_msg = a_page.locator("#pdf-upload-message").inner_text()
        checker.step("member_a_upload_pdf_and_request_share_ui", "上传到你的私人文献库" in upload_msg and "共享申请已提交" in upload_msg, {"message": upload_msg})
        a_page.wait_for_selector("#my-pdf-list article.p6-card", timeout=15000)
        checker.step("member_a_private_pdf_card_visible", title in a_page.locator("#my-pdf-list").inner_text())
        a_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_library_pdfs.png"), full_page=True)

        # ---------------- Admin creates second invite + Member B registers ----------------
        admin_page.goto(f"{base}/admin/invitations", wait_until="networkidle")
        admin_page.wait_for_selector("#inv-note", timeout=15000)
        admin_page.fill("#inv-note", f"UI E2E invite B {suffix}")
        admin_page.click('button:has-text("生成邀请码")')
        admin_page.wait_for_selector(".p6-success + .p6-card .p6-code", timeout=15000)
        invite_code_b = admin_page.locator(".p6-success + .p6-card .p6-code").first.inner_text().strip()

        b_ctx, b_page = new_page(browser, checker, "member_b")
        b_email = f"ui_reader_{suffix}@example.com"
        b_username = f"ui_reader_{suffix}"
        b_password = "MemberPass-12345!"
        b_new_password = "MemberPass-New-67890!"
        b_page.goto(f"{base}/register", wait_until="networkidle")
        b_page.fill("#register-username", b_username)
        b_page.fill("#register-email", b_email)
        b_page.fill("#register-display-name", "UI Reader B")
        b_page.fill("#register-password", b_password)
        b_page.fill("#register-invitation", invite_code_b)
        b_page.click("#register-submit")
        b_page.wait_for_url("**/library", timeout=30000)
        b_page.wait_for_selector("#library-dashboard:not([hidden])", timeout=15000)
        checker.step("member_b_register_with_invitation_ui", True)

        # Member B cannot access admin page (expected 403 document response)
        mark = len(checker.console_errors)
        b_page.goto(f"{base}/admin", wait_until="networkidle")
        checker.step("member_b_forbidden_admin_page", b_page.locator("h1").inner_text().strip() == "无访问权限", {"title": b_page.locator("h1").inner_text().strip()})
        absorb_expected_console(checker, mark, "intentional normal-user /admin 403 page")

        # Before approval shared library shows no matching item
        b_page.goto(f"{base}/shared-library", wait_until="networkidle")
        b_page.wait_for_selector("#shared-summary", timeout=15000)
        b_page.wait_for_timeout(800)
        checker.step("member_b_shared_empty_before_approval", title not in b_page.locator("#shared-list").inner_text())

        # ---------------- Admin reviews via UI ----------------
        admin_page.goto(f"{base}/admin/sharing", wait_until="networkidle")
        admin_page.wait_for_selector("table.p6-table", timeout=20000)
        admin_page.wait_for_selector('a:has-text("审核预览 PDF")', timeout=15000)
        preview_link = admin_page.locator('a:has-text("审核预览 PDF")').first.get_attribute("href")
        preview_resp = admin_ctx.request.get(f"{base}{preview_link}", timeout=30000)
        checker.step(
            "admin_review_preview_pdf",
            preview_resp.status == 200 and preview_resp.headers.get("content-type", "").startswith("application/pdf") and preview_resp.body()[:5] == b"%PDF-",
            {"status": preview_resp.status, "bytes": len(preview_resp.body())},
        )
        waiting_row = admin_page.locator("tr", has_text=title)
        waiting_row.locator('button:has-text("通过")').click()
        admin_page.wait_for_selector(".p6-success", timeout=15000)
        checker.step("admin_approve_shared_request_ui", "已通过审核" in admin_page.locator(".p6-success").first.inner_text())
        admin_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_admin_sharing.png"), full_page=True)

        # ---------------- Member B views shared library, downloads, favorites, reports ----------------
        b_page.goto(f"{base}/shared-library", wait_until="networkidle")
        b_page.wait_for_selector(f"article.p6-card:has-text('{title}')", timeout=20000)
        card = b_page.locator("article.p6-card", has_text=title).first
        card_text = card.inner_text()
        checker.step("member_b_sees_approved_shared_pdf", "CC BY 4.0" in card_text and "作者接受稿" in card_text)
        card.locator('button:has-text("收藏到我的文献")').click()
        b_page.wait_for_selector(f"article.p6-card:has-text('{title}') button:has-text('已收藏')", timeout=15000)
        checker.step("member_b_favorite_shared_pdf_ui", True)
        preview_href = card.locator('a:has-text("在线预览")').get_attribute("href")
        download_href = card.locator('a:has-text("下载 PDF")').get_attribute("href")
        p_resp = b_ctx.request.get(f"{base}{preview_href}", timeout=30000)
        d_resp = b_ctx.request.get(f"{base}{download_href}", timeout=30000)
        checker.step(
            "member_b_preview_and_download_shared_pdf",
            p_resp.status == 200 and d_resp.status == 200 and p_resp.body()[:5] == b"%PDF-" and d_resp.body()[:5] == b"%PDF-" and "attachment" in (d_resp.headers.get("content-disposition") or ""),
            {"preview_status": p_resp.status, "download_status": d_resp.status, "bytes": len(d_resp.body())},
        )
        b_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_shared_library.png"), full_page=True)

        # Report shared paper via UI
        card.locator("summary:has-text('举报错误或版权问题')").click()
        card.locator(".p6-report-box select").select_option("copyright")
        card.locator(".p6-report-box textarea").fill("UI E2E 版权复核测试")
        card.locator('button:has-text("提交举报")').click()
        b_page.wait_for_selector("#shared-message .p6-success", timeout=15000)
        checker.step("member_b_report_shared_pdf_ui", "举报已提交" in b_page.locator("#shared-message").inner_text())

        # Shared favorites in personal library
        b_page.goto(f"{base}/library", wait_until="networkidle")
        b_page.wait_for_selector("#library-dashboard:not([hidden])", timeout=15000)
        b_page.click('[data-library-tab="shared-favorites"]')
        b_page.wait_for_selector("#shared-favorites-list article.p6-card", timeout=15000)
        checker.step("member_b_shared_favorite_shown_in_library", title in b_page.locator("#shared-favorites-list").inner_text())
        b_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_shared_favorites.png"), full_page=True)

        # ---------------- Member B profile + password change ----------------
        b_page.goto(f"{base}/profile", wait_until="networkidle")
        b_page.wait_for_selector("#profile-display-name", timeout=10000)
        b_page.fill("#profile-display-name", "UI Reader B Updated")
        b_page.click("#profile-save")
        b_page.wait_for_selector("#profile-message .p6-success", timeout=15000)
        checker.step("member_b_profile_update_ui", "资料已保存" in b_page.locator("#profile-message").inner_text())
        b_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_profile.png"), full_page=True)

        b_page.fill("#password-current", b_password)
        b_page.fill("#password-new", b_new_password)
        b_page.fill("#password-confirm", b_new_password)
        b_page.click("#password-save")
        b_page.wait_for_selector("#password-message .p6-success", timeout=15000)
        checker.step("member_b_password_change_ui", "密码已修改" in b_page.locator("#password-message").inner_text())
        b_page.once("dialog", lambda dialog: dialog.accept())
        b_page.click("#header-logout")
        b_page.wait_for_url(f"{base}/", timeout=15000)
        b_page.goto(f"{base}/login", wait_until="networkidle")
        b_page.fill("#login-email", b_email)
        b_page.fill("#login-password", b_password)
        mark = len(checker.console_errors)
        b_page.click("#login-submit")
        b_page.wait_for_selector("#login-error:not([hidden])", timeout=15000)
        checker.step("member_b_old_password_rejected_ui", "不正确" in b_page.locator("#login-error").inner_text())
        b_page.wait_for_timeout(150)
        absorb_expected_console(checker, mark, "intentional wrong-password login 401")
        b_page.fill("#login-password", b_new_password)
        b_page.click("#login-submit")
        b_page.wait_for_url("**/library", timeout=30000)
        b_page.wait_for_selector("#library-dashboard:not([hidden])", timeout=15000)
        checker.step("member_b_login_with_new_password_ui", True)

        # ---------------- Admin resolves report + disables paper; B loses access ----------------
        admin_page.goto(f"{base}/admin/sharing", wait_until="networkidle")
        admin_page.wait_for_selector("table.p6-table", timeout=20000)
        report_row = admin_page.locator("tr", has_text="UI E2E 版权复核测试")
        if report_row.count() == 0:
            # report panel may render after request; wait for text
            admin_page.wait_for_selector("text=UI E2E 版权复核测试", timeout=15000)
            report_row = admin_page.locator("tr", has_text="UI E2E 版权复核测试")
        report_row.locator('input[type="checkbox"]').check()
        report_row.locator('button:has-text("标记已处理")').click()
        admin_page.wait_for_selector(".p6-success", timeout=15000)
        checker.step("admin_resolve_report_disable_paper_ui", "已处理" in admin_page.locator(".p6-success").first.inner_text())

        b_page.goto(f"{base}/shared-library", wait_until="networkidle")
        b_page.wait_for_selector("#shared-summary", timeout=15000)
        b_page.wait_for_timeout(800)
        checker.step("member_b_loses_access_after_disable", title not in b_page.locator("#shared-list").inner_text())
        old_link_resp = b_ctx.request.get(f"{base}{preview_href}", timeout=30000)
        checker.step("disabled_shared_old_signed_link_rejected", old_link_resp.status == 404, {"status": old_link_resp.status})

        # ---------------- Admin users UI: promote/demote Member B ----------------
        admin_page.goto(f"{base}/admin/users", wait_until="networkidle")
        admin_page.wait_for_selector("table.p6-table", timeout=15000)
        row_b = admin_page.locator("tr", has_text=b_username).first
        row_b.locator("select").select_option("admin")
        row_b.locator('button:has-text("保存角色")').click()
        admin_page.wait_for_selector(".p6-success", timeout=15000)
        checker.step("admin_promote_member_b_via_ui", "角色已更新" in admin_page.locator(".p6-success").first.inner_text())
        b_page.goto(f"{base}/profile", wait_until="networkidle")
        checker.step("member_b_sees_admin_role_after_promotion", "管理员" in b_page.locator("#profile-role").inner_text(), {"role": b_page.locator("#profile-role").inner_text()})
        admin_page.reload(wait_until="networkidle")
        admin_page.wait_for_selector("table.p6-table", timeout=15000)
        row_b = admin_page.locator("tr", has_text=b_username).first
        row_b.locator("select").select_option("user")
        row_b.locator('button:has-text("保存角色")').click()
        admin_page.wait_for_selector(".p6-success", timeout=15000)
        checker.step("admin_demote_member_b_via_ui", True)
        admin_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_admin_users.png"), full_page=True)

        # Audit logs page
        admin_page.goto(f"{base}/admin/audit-logs", wait_until="networkidle")
        admin_page.wait_for_selector("table.p6-table", timeout=15000)
        audit_text = admin_page.locator("#admin-main").inner_text()
        checker.step("admin_audit_log_page_ui", "user.role_change" in audit_text and "sharing.approve" in audit_text)
        admin_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_admin_audit.png"), full_page=True)

        # Admin overview page
        admin_page.goto(f"{base}/admin", wait_until="networkidle")
        admin_page.wait_for_selector(".p6-grid", timeout=15000)
        checker.step("admin_overview_page_ui", "系统概览" in admin_page.locator("#admin-main").inner_text())
        admin_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_admin_overview.png"), full_page=True)

        # Mobile-width smoke check on shared library page as B
        mobile_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN")
        mobile_page = mobile_ctx.new_page()
        mobile_page.on("console", lambda msg: checker.console_errors.append({"context": "mobile_b", "text": msg.text}) if msg.type == "error" else None)
        mobile_page.on("pageerror", lambda exc: checker.page_errors.append(f"mobile_b: {exc}"))
        mobile_page.goto(f"{base}/login", wait_until="networkidle")
        mobile_page.fill("#login-email", b_email)
        mobile_page.fill("#login-password", b_new_password)
        mobile_page.click("#login-submit")
        mobile_page.wait_for_url("**/library", timeout=30000)
        mobile_page.goto(f"{base}/shared-library", wait_until="networkidle")
        mobile_page.wait_for_selector("#shared-summary", timeout=15000)
        checker.step("mobile_shared_library_page_loads", mobile_page.locator("h1").inner_text().strip() == "共享文献库")
        mobile_page.screenshot(path=str(checker.evidence_dir / f"{prefix}_mobile_shared.png"), full_page=True)
        mobile_ctx.close()

        browser.close()

    checker.step("browser_console_errors_empty", len(checker.console_errors) == 0, checker.console_errors[:5])
    checker.step("browser_page_errors_empty", len(checker.page_errors) == 0, checker.page_errors[:5])

    passed = sum(1 for s in checker.steps if s["passed"])
    result = {
        "mode": prefix,
        "base_url": base,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total": len(checker.steps),
        "passed": passed,
        "failed": len(checker.steps) - passed,
        "steps": checker.steps,
        "console_errors": checker.console_errors,
        "expected_console_errors": checker.expected_console_errors,
        "page_errors": checker.page_errors,
        "evidence_dir": str(checker.evidence_dir),
    }
    out = Path(args.output) if args.output else Path(f"phase6_{prefix}_ui_results.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"RESULT: {passed}/{len(checker.steps)} passed -> {out}")
    if sample_pdf.exists():
        try:
            sample_pdf.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"UI CHECK FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)