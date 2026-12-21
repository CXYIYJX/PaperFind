from __future__ import annotations

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import fakeredis.aioredis
import httpx
import pytest

from app.database import Base, Invitation, Role, User, UserRole
from app.errors import InvalidInvitationError
from app.services.access_control import hash_invitation_code
from tests.helpers import make_test_client

ROOT_EMAIL = "root@example.com"
ROOT_PASSWORD = "RootPass-12345!"
ROOT_USERNAME = "rootadmin"


def init_p6_db(tmp_path: Path) -> str:
    from sqlalchemy import create_engine

    tmp_path.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{(tmp_path / 'phase6.db').as_posix()}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    return url


def p6_handler(requests_seen: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if requests_seen is not None:
            requests_seen.append(request)
        return httpx.Response(404)

    return handler


def make_p6_client(tmp_path: Path, *, bootstrap: bool = True, **overrides: Any):
    url = init_p6_db(tmp_path)
    settings: dict[str, Any] = {
        "database_url": url,
        "redis_client": fakeredis.aioredis.FakeRedis(decode_responses=True),
        "fulltext_worker_enabled": False,
        "app_secret_key": "phase6-test-secret-key-0123456789",
        "auth_rate_limit_per_minute": 100,
        "library_rate_limit_per_minute": 1000,
    }
    if bootstrap:
        settings.update(
            bootstrap_super_admin_email=ROOT_EMAIL,
            bootstrap_super_admin_password=ROOT_PASSWORD,
            bootstrap_super_admin_username=ROOT_USERNAME,
            bootstrap_super_admin_name="Root Admin",
        )
    settings.update(overrides)
    return make_test_client(tmp_path, p6_handler(), **settings)


def login(client: httpx.Client, email: str, password: str) -> httpx.Response:
    return client.post("/api/auth/login", json={"email": email, "password": password})


def create_invite(client: httpx.Client, **payload: Any) -> dict[str, Any]:
    body = {"count": 1, "max_uses": 1, "note": "test invite"}
    body.update(payload)
    response = client.post("/api/invitations", json=body)
    assert response.status_code == 200, response.text
    return response.json()["items"][0]


def register_via_api(
    client: httpx.Client,
    *,
    email: str,
    username: str,
    password: str = "member-pass-123",
    invitation_code: str,
) -> httpx.Response:
    return client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": username,
            "password": password,
            "display_name": username.title(),
            "invitation_code": invitation_code,
        },
    )


# ---------------------------------------------------------------------------
# Stage 1: RBAC, invitations and invite-only registration
# ---------------------------------------------------------------------------


def test_bootstrap_super_admin_from_controlled_env_only(tmp_path: Path) -> None:
    client, app = make_p6_client(tmp_path)
    with client:
        me = client.get("/api/auth/me").json()
        assert me["authenticated"] is False
        response = login(client, ROOT_EMAIL, ROOT_PASSWORD)
        assert response.status_code == 200, response.text
        user = response.json()["user"]
        assert user["role"] == "super_admin"
        assert "admin:users:role" in user["permissions"]
        assert "admin:invitations:manage" in user["permissions"]
        assert user["username"] == ROOT_USERNAME

    # A second startup with the same env is idempotent and never duplicates the super admin.
    client2, app2 = make_p6_client(tmp_path / "second")
    with client2:
        login(client2, ROOT_EMAIL, ROOT_PASSWORD)
        with app2.state.deps.database.session() as session:
            super_rows = session.query(UserRole).join(Role, Role.id == UserRole.role_id).filter(Role.name == "super_admin").all()
            assert len(super_rows) == 1

    # Without bootstrap env there is no default/public administrator account.
    no_boot_dir = tmp_path / "no_bootstrap"
    no_boot_dir.mkdir()
    client3, app3 = make_p6_client(no_boot_dir, bootstrap=False)
    with client3:
        assert app3.state.deps.collaboration.has_super_admin_sync() is False
        assert login(client3, "admin@example.com", "admin123").status_code == 401


def test_invitation_lifecycle_and_invite_only_registration(tmp_path: Path) -> None:
    client, app = make_p6_client(tmp_path)
    with client:
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200

        # missing / wrong invitation must fail (no open self-registration)
        missing = client.post(
            "/api/auth/register",
            json={"email": "nobody@example.com", "username": "nobody", "password": "member-pass-123"},
        )
        assert missing.status_code == 400
        wrong = register_via_api(client, email="wrong@example.com", username="wronguser", invitation_code="PF-WRONG-CODE")
        assert wrong.status_code == 400
        assert wrong.json()["error"]["code"] == "invalid_invitation"

        # single-use invitation
        inv = create_invite(client, max_uses=1, note="single use")
        assert inv["code"].startswith("PF-")
        assert inv["status"] == "active"
        assert inv["single_use"] is True
        assert hash_invitation_code(inv["code"]) != inv["code"]

        # plaintext invitation is not stored or exposed by listing
        with app.state.deps.database.session() as session:
            row = session.query(Invitation).filter(Invitation.id == inv["id"]).one()
            assert row.code_hash == hash_invitation_code(inv["code"])
            assert inv["code"] not in (row.code_hash or "")
        listing = client.get("/api/invitations").json()
        listed = next(item for item in listing["items"] if item["id"] == inv["id"])
        assert "code" not in listed
        assert "••••" in listed["code_masked"]

        first = register_via_api(
            client, email="member1@example.com", username="member_one", invitation_code=inv["code"]
        )
        assert first.status_code == 200, first.text
        assert first.json()["user"]["role"] == "user"
        assert "admin:access" not in first.json()["user"]["permissions"]
        # Client cannot self-select admin/super_admin fields.
        assert first.json()["user"]["role"] == "user"

        second = register_via_api(
            client, email="member2@example.com", username="member_two", invitation_code=inv["code"]
        )
        assert second.status_code == 400
        assert second.json()["error"]["code"] == "invalid_invitation"

        # ordinary member cannot manage invitations (successful registration switched session to member1)
        assert client.get("/api/invitations").status_code == 403
        assert client.post("/api/invitations", json={"max_uses": 1}).status_code == 403
        assert client.delete(f"/api/invitations/{inv['id']}").status_code == 403

        # switch back to super admin for administrative checks
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        usages = client.get(f"/api/invitations/{inv['id']}/usages")
        assert usages.status_code == 200
        usage_data = usages.json()
        assert usage_data["used_count"] == 1
        assert usage_data["remaining_uses"] == 0
        assert usage_data["status"] == "exhausted"
        assert len(usage_data["usages"]) == 1
        assert usage_data["usages"][0]["email"] == "member1@example.com"

        # duplicate email / username are rejected while preserving invitation quota (rollback)
        inv_multi = create_invite(client, max_uses=3)
        duplicate_email = client.post(
            "/api/auth/register",
            json={
                "email": "member1@example.com",
                "username": "unique_name",
                "password": "member-pass-123",
                "invitation_code": inv_multi["code"],
            },
        )
        assert duplicate_email.status_code == 409
        duplicate_username = client.post(
            "/api/auth/register",
            json={
                "email": "unique@example.com",
                "username": "member_one",
                "password": "member-pass-123",
                "invitation_code": inv_multi["code"],
            },
        )
        assert duplicate_username.status_code == 409
        detail = client.get(f"/api/invitations/{inv_multi['id']}/usages").json()
        assert detail["used_count"] == 0
        ok_register = register_via_api(
            client, email="unique@example.com", username="unique_name", invitation_code=inv_multi["code"]
        )
        assert ok_register.status_code == 200
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        detail = client.get(f"/api/invitations/{inv_multi['id']}/usages").json()
        assert detail["used_count"] == 1


def test_invitation_expiry_disable_revoke_and_batch_generation(tmp_path: Path) -> None:
    client, app = make_p6_client(tmp_path)
    with client:
        login(client, ROOT_EMAIL, ROOT_PASSWORD)
        batch = client.post("/api/invitations", json={"count": 3, "max_uses": 2, "expires_in_days": 2, "note": "batch"})
        assert batch.status_code == 200
        items = batch.json()["items"]
        assert len(items) == 3
        assert len({item["code"] for item in items}) == 3

        disabled_inv = create_invite(client, max_uses=2)
        assert client.patch(f"/api/invitations/{disabled_inv['id']}", json={"status": "disabled"}).status_code == 200
        blocked = register_via_api(
            client, email="disabled@example.com", username="disabled_user", invitation_code=disabled_inv["code"]
        )
        assert blocked.status_code == 400
        assert "禁用" in blocked.json()["error"]["message"]
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        assert client.patch(f"/api/invitations/{disabled_inv['id']}", json={"status": "active"}).status_code == 200
        assert register_via_api(
            client, email="disabled@example.com", username="disabled_user", invitation_code=disabled_inv["code"]
        ).status_code == 200
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200

        revoked_inv = create_invite(client, max_uses=2)
        revoke = client.delete(f"/api/invitations/{revoked_inv['id']}")
        assert revoke.status_code == 200
        assert revoke.json()["status"] == "revoked"
        assert register_via_api(
            client, email="revoked@example.com", username="revoked_user", invitation_code=revoked_inv["code"]
        ).status_code == 400
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        # revoked invitation cannot be reactivated
        assert client.patch(f"/api/invitations/{revoked_inv['id']}", json={"status": "active"}).status_code == 409

        expired_inv = create_invite(client, max_uses=2)
        with app.state.deps.database.session() as session:
            row = session.query(Invitation).filter(Invitation.id == expired_inv["id"]).one()
            row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        expired = register_via_api(
            client, email="expired@example.com", username="expired_user", invitation_code=expired_inv["code"]
        )
        assert expired.status_code == 400
        assert "过期" in expired.json()["error"]["message"]
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        listing = client.get("/api/invitations", params={"status": "expired"}).json()
        assert any(item["id"] == expired_inv["id"] for item in listing["items"])


def test_invitation_concurrent_registration_respects_max_uses(tmp_path: Path) -> None:
    client, app = make_p6_client(tmp_path)
    with client:
        login(client, ROOT_EMAIL, ROOT_PASSWORD)
        inv = create_invite(client, max_uses=2)
        code = inv["code"]
        password_hash = app.state.deps.auth.hash_password("concurrent-pass-123")
        barrier = threading.Barrier(5)
        outcomes: list[str] = []

        def worker(index: int) -> None:
            barrier.wait(timeout=10)
            try:
                app.state.deps.collaboration.register_with_invitation_sync(
                    email=f"concurrent{index}@example.com",
                    password_hash=password_hash,
                    username=f"concurrent_{index}",
                    display_name=f"Concurrent {index}",
                    invitation_code=code,
                )
                outcomes.append("ok")
            except InvalidInvitationError:
                outcomes.append("invalid")
            except Exception as exc:  # noqa: BLE001
                outcomes.append(f"error:{type(exc).__name__}")

        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(worker, range(5)))

        assert outcomes.count("ok") == 2, outcomes
        assert outcomes.count("invalid") == 3, outcomes
        with app.state.deps.database.session() as session:
            row = session.query(Invitation).filter(Invitation.id == inv["id"]).one()
            assert row.used_count == 2
            assert session.query(User).filter(User.email.like("concurrent%")).count() == 2


def test_profile_update_and_password_change(tmp_path: Path) -> None:
    client, _app = make_p6_client(tmp_path)
    with client:
        login(client, ROOT_EMAIL, ROOT_PASSWORD)
        updated = client.patch("/api/auth/profile", json={"username": "root_renamed", "display_name": "Root Renamed"})
        assert updated.status_code == 200
        assert updated.json()["user"]["username"] == "root_renamed"
        assert updated.json()["user"]["display_name"] == "Root Renamed"
        wrong = client.post("/api/auth/password", json={"current_password": "wrong-pass", "new_password": "NewRootPass-12345!"})
        assert wrong.status_code == 401
        changed = client.post(
            "/api/auth/password",
            json={"current_password": ROOT_PASSWORD, "new_password": "NewRootPass-12345!"},
        )
        assert changed.status_code == 200
        assert changed.json()["ok"] is True
        client.post("/api/auth/logout")
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 401
        assert login(client, ROOT_EMAIL, "NewRootPass-12345!").status_code == 200


def register_member(client: httpx.Client, email: str, username: str, invitation_code: str) -> httpx.Response:
    return register_via_api(client, email=email, username=username, invitation_code=invitation_code)


def login_root(client: httpx.Client) -> None:
    response = login(client, ROOT_EMAIL, ROOT_PASSWORD)
    assert response.status_code == 200, response.text


def test_admin_permissions_audit_and_system_settings(tmp_path: Path) -> None:
    from app.database import Paper, UserNote

    client, app = make_p6_client(tmp_path)
    with client:
        login_root(client)
        invite = create_invite(client, max_uses=4)
        assert register_member(client, "alice@example.com", "alice", invite["code"]).status_code == 200
        assert register_member(client, "bob@example.com", "bob", invite["code"]).status_code == 200
        assert register_member(client, "carol@example.com", "carol", invite["code"]).status_code == 200

        # Ordinary user cannot access admin pages/APIs.
        assert login(client, "alice@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/admin/overview").status_code == 403
        assert client.get("/api/admin/users").status_code == 403
        assert client.patch("/api/admin/users/1/role", json={"role": "admin"}).status_code == 403
        assert client.get("/admin", follow_redirects=False).status_code == 403

        # Anonymous page access redirects to login.
        anon_client = httpx.Client(transport=client._transport, base_url="http://testserver")
        assert anon_client.get("/admin", follow_redirects=False).status_code == 302
        anon_client.close()

        # Insert a private note for bob directly; admin user listing must never expose it.
        with app.state.deps.database.session() as session:
            paper = Paper(doi="10.5555/p6.private", title="Private note paper", authors_json=[], created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
            session.add(paper)
            session.flush()
            session.add(UserNote(user_id=3, paper_id=paper.id, content="TOP-SECRET-PRIVATE-NOTE", created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc)))
            session.flush()

        login_root(client)
        users = client.get("/api/admin/users", params={"page_size": 100})
        assert users.status_code == 200
        by_username = {u["username"]: u for u in users.json()["items"]}
        alice_id = by_username["alice"]["id"]
        bob_id = by_username["bob"]["id"]
        carol_id = by_username["carol"]["id"]
        root_id = by_username[ROOT_USERNAME]["id"]
        assert "TOP-SECRET-PRIVATE-NOTE" not in users.text
        assert "private_note" not in users.text
        assert "content" not in by_username["bob"]

        # Direct creation of ordinary user by super admin (audited; admin cannot).
        created_direct = client.post(
            "/api/admin/users",
            json={"email": "direct@example.com", "username": "direct_user", "password": "DirectPass-12345!", "display_name": "Direct User"},
        )
        assert created_direct.status_code == 200, created_direct.text
        assert created_direct.json()["user"]["role"] == "user"
        assert "password_hash" not in created_direct.text
        assert login(client, "direct@example.com", "DirectPass-12345!").status_code == 200
        assert client.post("/api/admin/users", json={"email": "x@example.com", "username": "xuser", "password": "DirectPass-12345!"}).status_code == 403
        login_root(client)
        assert client.post(
            "/api/admin/users",
            json={"email": "direct@example.com", "username": "direct2", "password": "DirectPass-12345!"},
        ).status_code == 409
        assert any(log["action"] == "user.create" for log in client.get("/api/admin/audit-logs", params={"page_size": 200}).json()["items"])

        # Promote alice to admin; super_admin promotion through API is forbidden.
        promoted = client.patch(f"/api/admin/users/{alice_id}/role", json={"role": "admin"})
        assert promoted.status_code == 200
        assert promoted.json()["user"]["role"] == "admin"
        assert client.patch(f"/api/admin/users/{bob_id}/role", json={"role": "super_admin"}).status_code == 403
        assert client.patch(f"/api/admin/users/{root_id}/role", json={"role": "user"}).status_code == 403
        assert client.patch(f"/api/admin/users/{root_id}/status", json={"is_active": False}).status_code == 403

        # Admin role boundaries.
        assert login(client, "alice@example.com", "member-pass-123").status_code == 200
        admin_overview = client.get("/api/admin/overview")
        assert admin_overview.status_code == 200
        overview_body = admin_overview.json()
        assert overview_body["actor"]["role"] == "admin"
        assert "system" not in overview_body
        assert client.get("/api/admin/system-status").status_code == 403
        assert client.patch(f"/api/admin/users/{bob_id}/role", json={"role": "admin"}).status_code == 403
        assert client.patch(f"/api/admin/users/{alice_id}/role", json={"role": "admin"}).status_code == 403
        assert client.delete(f"/api/admin/users/{bob_id}").status_code == 403
        assert client.patch(f"/api/admin/users/{root_id}/status", json={"is_active": False}).status_code == 403
        assert client.patch("/api/admin/settings", json={"site_notice": "hacked"}).status_code == 403
        assert client.get("/api/admin/settings").status_code == 200
        assert client.get("/admin").status_code == 200
        assert client.post("/api/invitations", json={"count": 1, "max_uses": 1}).status_code == 200

        # Admin can disable an ordinary user, but not another admin or super admin.
        disabled = client.patch(f"/api/admin/users/{bob_id}/status", json={"is_active": False})
        assert disabled.status_code == 200
        assert disabled.json()["user"]["is_active"] is False
        admin2 = client.post("/api/invitations", json={"count": 1, "max_uses": 1}).json()["items"][0]
        client.post("/api/auth/logout")
        assert login(client, "bob@example.com", "member-pass-123").status_code == 401
        login_root(client)
        assert client.patch(f"/api/admin/users/{bob_id}/role", json={"role": "admin"}).status_code == 200
        assert login(client, "alice@example.com", "member-pass-123").status_code == 200
        assert client.patch(f"/api/admin/users/{bob_id}/status", json={"is_active": False}).status_code == 403

        # Super admin can enable/re-enable and demote admin, delete only ordinary users.
        login_root(client)
        assert client.patch(f"/api/admin/users/{bob_id}/status", json={"is_active": True}).status_code == 200
        assert client.patch(f"/api/admin/users/{bob_id}/role", json={"role": "user"}).status_code == 200
        assert client.delete(f"/api/admin/users/{bob_id}").status_code == 200
        assert client.delete(f"/api/admin/users/{alice_id}").status_code == 403
        assert client.delete(f"/api/admin/users/{root_id}").status_code == 403
        remaining = {u["username"] for u in client.get("/api/admin/users").json()["items"]}
        assert "bob" not in remaining and "alice" in remaining and "carol" in remaining

        # Audit trail: actor, role, action, target, result, IP and safe detail; no secrets.
        logs = client.get("/api/admin/audit-logs", params={"page_size": 200})
        assert logs.status_code == 200
        log_items = logs.json()["items"]
        actions = {log["action"] for log in log_items}
        assert {"permission.denied", "user.role_change", "user.disable", "user.enable", "user.delete"} <= actions
        perm_denied = [log for log in log_items if log["action"] == "permission.denied"]
        assert any(log["target_id"] == "admin:overview" or log["target_id"] == "admin:stats:view" or log["target_id"] == "admin:users:view" for log in perm_denied)
        denied = [log for log in log_items if log["action"] == "user.disable" and log["result"] == "denied"]
        assert len(denied) >= 1
        assert denied[0]["ip_address"]
        assert denied[0]["created_at"]
        serialized = json.dumps(log_items, ensure_ascii=False)
        assert ROOT_PASSWORD not in serialized
        assert "member-pass-123" not in serialized
        assert "paperfind_session" not in serialized
        assert "TOP-SECRET-PRIVATE-NOTE" not in serialized
        for item in log_items:
            assert item["actor_role"] in {"super_admin", "admin", "user", "system"}

        # System settings are super_admin-only for writes; admin can read.
        assert client.get("/api/admin/settings").json()["settings"]["site_notice"] == ""
        patched = client.patch(
            "/api/admin/settings",
            json={"site_notice": "欢迎使用 PaperFind 私人协作版", "shared_download_enabled": False},
        )
        assert patched.status_code == 200
        assert patched.json()["settings"]["site_notice"] == "欢迎使用 PaperFind 私人协作版"
        assert patched.json()["settings"]["shared_download_enabled"] is False
        assert client.patch("/api/admin/settings", json={"unknown_key": True}).status_code == 400
        assert client.get("/api/admin/system-status").status_code == 200
        assert client.get("/api/admin/system-status").json()["ai"]["mode"] in {"llm", "extractive_fallback"}

        # Admin pages render for admin/super_admin; ordinary user gets 403.
        for path in ("/admin", "/admin/users", "/admin/invitations", "/admin/sharing", "/admin/audit-logs"):
            page = client.get(path)
            assert page.status_code == 200, path
            assert 'id="admin-app"' in page.text
        assert login(client, "carol@example.com", "member-pass-123").status_code == 200
        assert client.get("/admin/users").status_code == 403


def test_multiple_admins_concurrent_operations_do_not_conflict(tmp_path: Path) -> None:
    client, app = make_p6_client(tmp_path)
    with client:
        login_root(client)
        invite = create_invite(client, max_uses=3)
        for index in range(3):
            assert register_member(client, f"u{index}@example.com", f"user_{index}", invite["code"]).status_code == 200
        login_root(client)
        users = {u["username"]: u for u in client.get("/api/admin/users", params={"page_size": 100}).json()["items"]}
        admin_a = users["user_0"]["id"]
        admin_b = users["user_1"]["id"]
        target = users["user_2"]["id"]
        assert client.patch(f"/api/admin/users/{admin_a}/role", json={"role": "admin"}).status_code == 200
        assert client.patch(f"/api/admin/users/{admin_b}/role", json={"role": "admin"}).status_code == 200
        store = app.state.deps.collaboration
        actor_a = store.get_user_by_id_sync(admin_a)
        actor_b = store.get_user_by_id_sync(admin_b)
        barrier = threading.Barrier(2)
        results: list[str] = []

        def worker(actor: dict[str, Any], active: bool) -> None:
            barrier.wait(timeout=10)
            try:
                store.update_user_status_sync(actor=actor, target_id=target, is_active=active, ip_address="127.0.0.1", user_agent="concurrency-test")
                results.append("ok")
            except Exception as exc:  # noqa: BLE001
                results.append(f"error:{type(exc).__name__}:{exc}")

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(worker, actor_a, False)
            f2 = pool.submit(worker, actor_b, True)
            f1.result(); f2.result()
        assert results == ["ok", "ok"], results
        final_user = store.get_user_by_id_sync(target)
        assert isinstance(final_user["is_active"], bool)
        with app.state.deps.database.session() as session:
            from app.database import AdminAuditLog

            rows = session.query(AdminAuditLog).filter(AdminAuditLog.target_id == str(target), AdminAuditLog.action.in_(["user.disable", "user.enable"])).all()
            assert len(rows) >= 2
            assert {row.actor_user_id for row in rows} == {admin_a, admin_b}

        # One admin cannot disable/demote another admin; super admin can demote.
        denied = False
        try:
            store.update_user_status_sync(actor=actor_a, target_id=admin_b, is_active=False)
        except Exception as exc:  # noqa: BLE001
            from app.errors import PermissionDeniedError

            denied = isinstance(exc, PermissionDeniedError)
        assert denied


# ---------------------------------------------------------------------------
# Stage 3: private PDF storage, sharing requests, review and authorized access
# ---------------------------------------------------------------------------


def make_pdf_bytes(pages: list[str] | None = None) -> bytes:
    import pymupdf

    pages = pages or ["Private PDF page one: introduction and methods.", "Private PDF page two: results and conclusion."]
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((50, 70), text[:100], fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def upload_pdf(
    client: httpx.Client,
    data: bytes,
    *,
    filename: str = "author_manuscript.pdf",
    content_type: str = "application/pdf",
    title: str = "Author Manuscript on Shared PDF Access",
    doi: str = "10.5555/p6.upload",
    authors: str = "Alice Zhang, Bob Li",
    year: str = "2026",
    source_info: str = "作者个人主页公开存档（作者合法公开版本）",
    license_info: str = "作者授权（Author permission）",
    version_type: str = "acceptedVersion",
    reading_status: str = "unread",
    private_note: str = "PRIVATE-NOTE-DO-NOT-LEAK",
) -> httpx.Response:
    form: dict[str, str] = {
        "title": title,
        "doi": doi,
        "authors": authors,
        "year": year,
        "source_info": source_info,
        "license_info": license_info,
        "version_type": version_type,
        "reading_status": reading_status,
        "private_note": private_note,
    }
    return client.post(
        "/api/files/upload",
        files={"file": (filename, data, content_type)},
        data=form,
    )


def setup_stage3_users(client: httpx.Client, app: Any) -> dict[str, int]:
    login_root(client)
    invite = create_invite(client, max_uses=10)
    for email, username in (
        ("a@example.com", "author_a"),
        ("b@example.com", "reader_b"),
        ("c@example.com", "reader_c"),
    ):
        assert register_via_api(client, email=email, username=username, invitation_code=invite["code"]).status_code == 200
    login_root(client)
    users = {u["username"]: u for u in client.get("/api/admin/users", params={"page_size": 100}).json()["items"]}
    return {name: users[name]["id"] for name in ("author_a", "reader_b", "reader_c", ROOT_USERNAME)}


def test_private_pdf_upload_validation_ownership_and_tokens(tmp_path: Path) -> None:
    pdf_bytes = make_pdf_bytes()
    client, app = make_p6_client(tmp_path)
    with client:
        ids = setup_stage3_users(client, app)
        assert login(client, "a@example.com", "member-pass-123").status_code == 200

        # Happy-path upload: metadata, checksum, private note and signed links.
        created = upload_pdf(client, pdf_bytes, filename="../../etc/passwd.pdf")
        assert created.status_code == 200, created.text
        item = created.json()["pdf"]
        pdf_id = item["id"]
        assert item["title"] == "Author Manuscript on Shared PDF Access"
        assert item["authors"] == ["Alice Zhang", "Bob Li"]
        assert item["year"] == 2026
        assert item["reading_status"] == "unread"
        assert item["private_note"] == "PRIVATE-NOTE-DO-NOT-LEAK"
        assert item["share_status"] == "not_shared"
        assert item["original_filename"] == "passwd.pdf"  # path stripped, stored in private blob, never on static disk
        assert len(item["sha256"]) == 64
        assert item["page_count"] == 2
        assert item["preview_path"].startswith(f"/api/files/{pdf_id}/preview?token=")
        assert item["download_path"].startswith(f"/api/files/{pdf_id}/download?token=")

        # Same user cannot upload identical bytes again (SHA-256 duplicate).
        duplicate = upload_pdf(client, pdf_bytes)
        assert duplicate.status_code == 409
        assert "SHA-256" in duplicate.json()["error"]["message"]

        # Invalid extension / MIME / header / corrupted / dangerous PDFs.
        assert upload_pdf(client, pdf_bytes, filename="paper.txt").status_code == 400
        assert upload_pdf(client, pdf_bytes, content_type="text/plain").status_code == 400
        assert upload_pdf(client, b"not a pdf at all", filename="fake.pdf").status_code == 400
        assert upload_pdf(client, b"%PDF-1.4\nthis is broken\n%%EOF\n", filename="broken.pdf").status_code == 400
        js_pdf = b"%PDF-1.4\n1 0 obj << /JavaScript 1 >> endobj\n%%EOF\n"
        dangerous = upload_pdf(client, js_pdf, filename="evil.pdf")
        assert dangerous.status_code == 400

        # Owner preview/download works with signed links and valid PDF response headers.
        preview = client.get(item["preview_path"])
        assert preview.status_code == 200, preview.text
        assert preview.headers["content-type"].startswith("application/pdf")
        assert preview.content.startswith(b"%PDF-")
        assert "inline" in preview.headers["content-disposition"]
        assert preview.headers["cache-control"] == "private, no-store"
        download = client.get(item["download_path"])
        assert download.status_code == 200
        assert "attachment" in download.headers["content-disposition"]
        assert download.content == pdf_bytes

        # Another user cannot list, read, preview, download, update or delete A's private PDF (even guessing IDs).
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/files").json()["total"] == 0
        assert client.get(f"/api/files/{pdf_id}").status_code == 404
        assert client.patch(f"/api/files/{pdf_id}", json={"private_note": "stolen"}).status_code == 404
        assert client.delete(f"/api/files/{pdf_id}").status_code == 404
        assert client.get(f"/api/files/{pdf_id}/preview").status_code == 404
        assert client.get(f"/api/files/{pdf_id}/download").status_code == 404
        # Signed link copied from owner is bound to owner user id and rejected for B.
        assert client.get(item["preview_path"]).status_code == 403

        # Admin/super admin has no implicit access to a private PDF or its private note.
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        assert client.get(f"/api/files/{pdf_id}").status_code == 404
        assert client.get(f"/api/files/{pdf_id}/preview").status_code == 404
        users_text = client.get("/api/admin/users", params={"page_size": 100}).text
        assert "PRIVATE-NOTE-DO-NOT-LEAK" not in users_text
        # Ordinary admin also cannot access private file via admin APIs (no such route).
        assert login(client, "c@example.com", "member-pass-123").status_code == 200
        uploaded_c = upload_pdf(client, pdf_bytes, title="C's copy", doi="10.5555/p6.c")
        assert uploaded_c.status_code == 200  # same bytes can exist in another user's private library (blob reused)
        c_pdf_id = uploaded_c.json()["pdf"]["id"]
        with app.state.deps.database.session() as session:
            from app.database import PdfBlob

            blobs = session.query(PdfBlob).all()
            assert len(blobs) == 1  # content-addressed dedupe; per-user records remain independent

        # Update own metadata/note/status; other user's id cannot be touched.
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        updated = client.patch(
            f"/api/files/{pdf_id}",
            json={"private_note": "updated private note", "reading_status": "key", "title": "Updated Title"},
        )
        assert updated.status_code == 200
        assert updated.json()["private_note"] == "updated private note"
        assert updated.json()["reading_status"] == "key"
        assert updated.json()["title"] == "Updated Title"

        # Expired / tampered signed token is rejected even for the owner.
        import time as _time

        expired = app.state.deps.file_signer.sign(
            file_type="user_pdf", file_id=pdf_id, user_id=ids["author_a"], action="preview", now=_time.time() - 10_000
        )
        assert client.get(f"/api/files/{pdf_id}/preview?token={expired}").status_code == 403
        assert client.get(f"/api/files/{pdf_id}/preview?token=bad.token").status_code == 403

        # Delete: owner can delete an unshared PDF; deleting C's copy must not remove A's blob.
        assert login(client, "c@example.com", "member-pass-123").status_code == 200
        deleted_c = client.delete(f"/api/files/{c_pdf_id}")
        assert deleted_c.status_code == 200
        assert client.get(f"/api/files/{c_pdf_id}").status_code == 404
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        assert client.get(f"/api/files/{pdf_id}/preview").status_code == 200
        deleted_a = client.delete(f"/api/files/{pdf_id}")
        assert deleted_a.status_code == 200
        assert client.get(f"/api/files/{pdf_id}").status_code == 404

    # Oversize limit returns 413 (dedicated client with 1 MB test limit).
    big_dir = tmp_path / "big"
    client_big, app_big = make_p6_client(big_dir, private_pdf_max_bytes=1024 * 1024)
    with client_big:
        login_root(client_big)
        inv = create_invite(client_big, max_uses=2)
        assert register_via_api(client_big, email="big@example.com", username="big_uploader", invitation_code=inv["code"]).status_code == 200
        oversized = upload_pdf(client_big, b"%PDF-1.7\n" + b"0" * (1024 * 1024 + 10))
        assert oversized.status_code == 413


def test_sharing_request_validation_review_visibility_and_access_control(tmp_path: Path) -> None:
    pdf1 = make_pdf_bytes(["Shared paper one page A", "Shared paper one page B"])
    pdf2 = make_pdf_bytes(["Shared paper two"])
    pdf3 = make_pdf_bytes(["Shared paper three"])
    client, app = make_p6_client(tmp_path)
    with client:
        ids = setup_stage3_users(client, app)

        # A uploads three PDFs while logged in as A.
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        up1 = upload_pdf(client, pdf1, title="Shared Paper One", doi="10.5555/p6.one", license_info="CC BY 4.0", source_info="作者个人主页（作者授权公开）").json()["pdf"]
        up2 = upload_pdf(client, pdf2, title="Shared Paper Two", doi="10.5555/p6.two", license_info="CC BY 4.0", source_info="机构知识库公开存档").json()["pdf"]
        up3 = upload_pdf(client, pdf3, title="Shared Paper Three", doi="10.5555/p6.three", license_info="CC BY 4.0", source_info="机构知识库公开存档").json()["pdf"]

        # B cannot submit a sharing request for A's private PDF id.
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.post("/api/shared-library/requests", json={
            "user_pdf_id": up1["id"], "source_info": "作者主页", "license_info": "CC BY 4.0",
            "version_type": "acceptedVersion", "copyright_confirmed": True,
        }).status_code == 404

        # A's submission validation: copyright confirmation, unknown/disallowed license, missing source.
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        base = {"user_pdf_id": up1["id"], "source_info": "作者主页", "license_info": "CC BY 4.0", "version_type": "acceptedVersion", "copyright_confirmed": True}
        assert client.post("/api/shared-library/requests", json={**base, "copyright_confirmed": False}).status_code == 400
        assert client.post("/api/shared-library/requests", json={**base, "license_info": "许可不明 unknown"}).status_code == 400
        assert client.post("/api/shared-library/requests", json={**base, "license_info": "All rights reserved"}).status_code == 400
        assert client.post("/api/shared-library/requests", json={**base, "license_info": "随便写的许可"}).status_code == 400
        assert client.post("/api/shared-library/requests", json={**base, "source_info": ""}).status_code == 400

        req1 = client.post("/api/shared-library/requests", json=base)
        assert req1.status_code == 200, req1.text
        request1 = req1.json()
        assert request1["status"] == "pending"
        assert "review_preview_path" not in request1
        # Duplicate pending request rejected.
        assert client.post("/api/shared-library/requests", json=base).status_code == 409
        # Pending shared content must not be visible to B.
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/shared-library").json()["total"] == 0
        assert client.get("/api/shared-library/requests", params={"scope": "all"}).status_code == 403

        # Admin review queue includes preview path; normal user cannot open it.
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        queue = client.get("/api/admin/sharing/requests", params={"status": "pending"}).json()
        assert queue["total"] == 1
        review_item = queue["items"][0]
        assert review_item["review_preview_path"]
        preview_review = client.get(review_item["review_preview_path"])
        assert preview_review.status_code == 200
        assert preview_review.content == pdf1
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get(review_item["review_preview_path"]).status_code == 403

        # Reject requires a reason and never enters the shared library.
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        assert client.post(f"/api/shared-library/requests/{request1['id']}/reject", json={"review_note": ""}).status_code == 400
        rejected = client.post(f"/api/shared-library/requests/{request1['id']}/reject", json={"review_note": "许可说明不足，暂不通过"})
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"
        # Second review decision on already processed request conflicts (no duplicate approval).
        assert client.post(f"/api/shared-library/requests/{request1['id']}/approve", json={"download_allowed": True}).status_code == 409
        assert client.get("/api/shared-library").json()["total"] == 0

        # A can resubmit after rejection.
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        req1b = client.post("/api/shared-library/requests", json=base)
        assert req1b.status_code == 200
        request1b = req1b.json()

        # Admin approves with download allowed.
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        approved = client.post(
            f"/api/shared-library/requests/{request1b['id']}/approve",
            json={"download_allowed": True, "review_note": "来源与 CC BY 许可已核验"},
        )
        assert approved.status_code == 200, approved.text
        shared = approved.json()
        shared_id = shared["id"]
        assert shared["status"] == "approved"
        assert shared["download_allowed"] is True
        assert shared["license_info"] == "CC BY 4.0"
        assert shared["version_type"] == "acceptedVersion"
        assert shared["owner_username"] == "author_a"

        # Sharing history blocks deleting the underlying personal PDF.
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        assert client.delete(f"/api/files/{up1['id']}").status_code == 409

        # B sees approved shared item, can preview/download with own signed links, favorite and report.
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        library = client.get("/api/shared-library").json()
        assert library["total"] == 1
        shared_b = library["items"][0]
        assert shared_b["id"] == shared_id
        assert shared_b["favorite"] is False
        assert shared_b["preview_path"] and shared_b["download_path"]
        assert client.get(shared_b["preview_path"]).status_code == 200
        dl = client.get(shared_b["download_path"])
        assert dl.status_code == 200 and dl.content == pdf1 and "attachment" in dl.headers["content-disposition"]
        # C cannot reuse B's signed link (token is bound to user B).
        assert login(client, "c@example.com", "member-pass-123").status_code == 200
        assert client.get(shared_b["preview_path"]).status_code == 403
        assert client.get(shared_b["download_path"]).status_code == 403
        # C can still preview/download directly as a logged-in member (approved + download allowed).
        assert client.get(f"/api/shared-library/{shared_id}/preview").status_code == 200
        assert client.get(f"/api/shared-library/{shared_id}/download").status_code == 200

        # Favorites are personal and appear in the personal library.
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.post(f"/api/shared-library/{shared_id}/favorite").status_code == 200
        assert client.get("/api/shared-library").json()["items"][0]["favorite"] is True
        assert client.get("/api/library/shared-favorites").json()["total"] == 1
        assert client.get("/api/library/overview").json()["overview"]["shared_favorites"] == 1
        assert login(client, "c@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/library/shared-favorites").json()["total"] == 0
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.delete(f"/api/shared-library/{shared_id}/favorite").status_code == 200
        assert client.get("/api/library/shared-favorites").json()["total"] == 0

        # Reports: duplicate open report rejected; admin can dismiss or resolve + disable paper.
        report = client.post(f"/api/shared-library/{shared_id}/report", json={"reason": "copyright", "details": "请核对许可"})
        assert report.status_code == 200
        report_id = report.json()["id"]
        assert client.post(f"/api/shared-library/{shared_id}/report", json={"reason": "wrong_file"}).status_code == 409
        assert client.get("/api/admin/reports").status_code == 403  # normal user has no admin permission
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        reports = client.get("/api/admin/reports", params={"status": "open"}).json()
        assert reports["total"] == 1
        dismissed = client.post(f"/api/admin/reports/{report_id}/resolve", json={"status": "dismissed", "resolution_note": "许可有效"})
        assert dismissed.status_code == 200
        assert dismissed.json()["status"] == "dismissed"
        assert client.post(f"/api/admin/reports/{report_id}/resolve", json={"status": "resolved"}).status_code == 409

        # Admin disables shared paper: existing signed links and direct access stop working immediately.
        disabled = client.post(f"/api/shared-library/{shared_id}/disable", json={"note": "版权复核期间暂停"})
        assert disabled.status_code == 200
        assert disabled.json()["status"] == "disabled"
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/shared-library").json()["total"] == 0
        assert client.get(shared_b["preview_path"]).status_code == 404
        assert client.get(f"/api/shared-library/{shared_id}/preview").status_code == 404
        assert client.get(f"/api/shared-library/{shared_id}/download").status_code == 404

        # Admin re-enables, then owner withdraws; ordinary users lose shared access immediately.
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        assert client.post(f"/api/shared-library/{shared_id}/enable", json={"note": "复核通过"}).status_code == 200
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        withdrawn = client.post(f"/api/shared-library/{shared_id}/withdraw")
        assert withdrawn.status_code == 200
        assert withdrawn.json()["status"] == "withdrawn"
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/shared-library").json()["total"] == 0
        assert client.get(f"/api/shared-library/{shared_id}/preview").status_code == 404
        assert client.get(shared_b["preview_path"]).status_code == 404
        # B cannot withdraw A's shared paper or request.
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.post(f"/api/shared-library/{shared_id}/withdraw").status_code == 404
        assert client.post(f"/api/shared-library/requests/{request1b['id']}/withdraw").status_code == 404

        # Admin approves upload #2 with preview-only (download not allowed).
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        req2 = client.post("/api/shared-library/requests", json={
            **base, "user_pdf_id": up2["id"], "source_info": "机构知识库公开存档", "license_info": "CC BY 4.0",
        })
        assert req2.status_code == 200
        request2 = req2.json()
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        preview_only = client.post(f"/api/shared-library/requests/{request2['id']}/approve", json={"download_allowed": False, "review_note": "仅在线预览"})
        assert preview_only.status_code == 200
        shared2_id = preview_only.json()["id"]
        assert preview_only.json()["download_allowed"] is False
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        p2 = client.get("/api/shared-library").json()["items"][0]
        assert p2["id"] == shared2_id
        assert p2["preview_path"]
        assert p2["download_path"] is None
        assert client.get(p2["preview_path"]).status_code == 200
        assert client.get(f"/api/shared-library/{shared2_id}/download").status_code == 403

        # Report followed by resolution that disables the paper.
        report2 = client.post(f"/api/shared-library/{shared2_id}/report", json={"reason": "copyright", "details": "要求暂停"})
        assert report2.status_code == 200
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        resolved = client.post(f"/api/admin/reports/{report2.json()['id']}/resolve", json={"status": "resolved", "resolution_note": "暂停共享", "disable_paper": True})
        assert resolved.status_code == 200
        assert resolved.json()["shared_status"] == "disabled"
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get(f"/api/shared-library/{shared2_id}/preview").status_code == 404

        # Admin can withdraw a pending request on behalf of no one? Owner-only: test A withdraws pending #3.
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        req3 = client.post("/api/shared-library/requests", json={**base, "user_pdf_id": up3["id"]})
        assert req3.status_code == 200
        request3_id = req3.json()["id"]
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.post(f"/api/shared-library/requests/{request3_id}/withdraw").status_code == 404
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        w3 = client.post(f"/api/shared-library/requests/{request3_id}/withdraw")
        assert w3.status_code == 200 and w3.json()["status"] == "withdrawn"
        # Withdrawn pending request never appears in shared library.
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/shared-library").json()["total"] == 0

        # Super-admin policy switches gate shared upload, library browsing and download.
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        client.patch("/api/admin/settings", json={"shared_upload_enabled": False, "shared_library_enabled": False, "shared_download_enabled": False})
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        assert client.post("/api/shared-library/requests", json={**base, "user_pdf_id": up2["id"]}).status_code == 403
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        assert client.get("/api/shared-library").status_code == 403
        assert client.get(f"/api/shared-library/{shared_id}/preview").status_code == 403
        assert login(client, ROOT_EMAIL, ROOT_PASSWORD).status_code == 200
        client.patch("/api/admin/settings", json={"shared_upload_enabled": True, "shared_library_enabled": True, "shared_download_enabled": True})

        # Admin/super admin audit + file access logs; ordinary admin cannot see private upload logs.
        logs = client.get("/api/admin/audit-logs", params={"page_size": 200}).json()["items"]
        actions = {log["action"] for log in logs}
        assert {"sharing.approve", "sharing.reject", "sharing.disable", "sharing.enable", "sharing.withdraw", "report.resolve"} <= actions
        assert "PRIVATE-NOTE-DO-NOT-LEAK" not in json.dumps(logs, ensure_ascii=False)
        root_access_logs = client.get("/api/admin/file-access-logs", params={"page_size": 200}).json()["items"]
        assert any(log["action"] == "upload" for log in root_access_logs)
        assert any(log["action"] == "download" and log["file_type"] == "shared_pdf" for log in root_access_logs)
        # Promote C to admin and verify file-access-log privacy filter.
        users = {u["username"]: u for u in client.get("/api/admin/users", params={"page_size": 100}).json()["items"]}
        assert client.patch(f"/api/admin/users/{ids['reader_c']}/role", json={"role": "admin"}).status_code == 200
        assert login(client, "c@example.com", "member-pass-123").status_code == 200
        admin_logs = client.get("/api/admin/file-access-logs", params={"page_size": 200})
        assert admin_logs.status_code == 200
        assert all(not (log["file_type"] == "user_pdf" and log["action"] in {"upload", "preview", "download", "delete"}) for log in admin_logs.json()["items"])
        admin_audit = client.get("/api/admin/audit-logs", params={"page_size": 200})
        assert admin_audit.status_code == 200


def test_concurrent_review_conflict_and_malformed_pdf_rejections(tmp_path: Path) -> None:
    from app.errors import ConflictError as PFConflictError

    client, app = make_p6_client(tmp_path)
    with client:
        ids = setup_stage3_users(client, app)
        # Promote C to admin so we have a super_admin and a normal admin reviewer.
        login_root(client)
        assert client.patch(f"/api/admin/users/{ids['reader_c']}/role", json={"role": "admin"}).status_code == 200
        assert login(client, "a@example.com", "member-pass-123").status_code == 200
        pdf = make_pdf_bytes(["Concurrent review paper"])
        uploaded = upload_pdf(client, pdf, title="Concurrent Review Paper", doi="10.5555/p6.concurrent").json()["pdf"]
        req = client.post("/api/shared-library/requests", json={
            "user_pdf_id": uploaded["id"],
            "source_info": "作者个人主页公开存档",
            "license_info": "CC BY 4.0",
            "version_type": "acceptedVersion",
            "copyright_confirmed": True,
        })
        assert req.status_code == 200
        request_id = req.json()["id"]

        store = app.state.deps.shared_library
        collab = app.state.deps.collaboration
        actor_super = collab.get_user_by_id_sync(ids[ROOT_USERNAME])
        actor_admin = collab.get_user_by_id_sync(ids["reader_c"])
        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def approve_worker() -> None:
            barrier.wait(timeout=10)
            try:
                store.approve_request_sync(actor=actor_super, request_id=request_id, download_allowed=True, review_note="approve")
                outcomes.append("approved")
            except PFConflictError:
                outcomes.append("conflict")
            except Exception as exc:  # noqa: BLE001
                outcomes.append(f"error:{type(exc).__name__}:{exc}")

        def reject_worker() -> None:
            barrier.wait(timeout=10)
            try:
                store.reject_request_sync(actor=actor_admin, request_id=request_id, review_note="reject")
                outcomes.append("rejected")
            except PFConflictError:
                outcomes.append("conflict")
            except Exception as exc:  # noqa: BLE001
                outcomes.append(f"error:{type(exc).__name__}:{exc}")

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(approve_worker)
            f2 = pool.submit(reject_worker)
            f1.result(); f2.result()
        assert outcomes.count("conflict") == 1, outcomes
        assert len([o for o in outcomes if o in {"approved", "rejected"}]) == 1, outcomes
        with app.state.deps.database.session() as session:
            from app.database import SharedPaper, SharingRequest, SharingReview

            request_row = session.get(SharingRequest, request_id)
            assert request_row.status in {"approved", "rejected"}
            shared_rows = session.query(SharedPaper).filter(SharedPaper.user_pdf_id == uploaded["id"]).all()
            if request_row.status == "approved":
                assert len(shared_rows) == 1
            else:
                assert len(shared_rows) == 0
            reviews = session.query(SharingReview).filter(SharingReview.request_id == request_id).all()
            assert len(reviews) == 1
            assert reviews[0].decision == request_row.status

        # Malformed / masquerading files and token-action tampering must be rejected.
        assert login(client, "b@example.com", "member-pass-123").status_code == 200
        html_pdf = b"<html><body>Not a PDF login page</body></html>"
        assert upload_pdf(client, html_pdf, filename="fake.pdf").status_code == 400
        no_eof = make_pdf_bytes(["eof test"])[:-6]
        assert upload_pdf(client, no_eof, filename="noeof.pdf").status_code == 400
        pdf2 = make_pdf_bytes(["Token action binding test"])
        up_b = upload_pdf(client, pdf2, title="B private token test", doi="10.5555/p6.btoken").json()["pdf"]
        preview_token = up_b["preview_path"].split("token=", 1)[1]
        # Using a preview token on the download endpoint must fail.
        assert client.get(f"/api/files/{up_b['id']}/download?token={preview_token}").status_code == 403
        # Token issued for another user id cannot be used by B.
        forged_user_token = app.state.deps.file_signer.sign(
            file_type="user_pdf", file_id=up_b["id"], user_id=ids["reader_c"], action="preview"
        )
        assert client.get(f"/api/files/{up_b['id']}/preview?token={forged_user_token}").status_code == 403


def test_phase6_frontend_pages_navigation_and_protected_routes(tmp_path: Path) -> None:
    client, app = make_p6_client(tmp_path)
    with client:
        # Anonymous access to protected pages redirects to login.
        assert client.get("/profile", follow_redirects=False).status_code == 302
        assert client.get("/shared-library", follow_redirects=False).status_code == 302
        for path in ("/login", "/register"):
            page = client.get(path)
            assert page.status_code == 200
            assert 'id="standalone-login-form"' in page.text or 'id="standalone-register-form"' in page.text

        # Super admin pages & navigation contain admin/shared/profile links.
        login_root(client)
        page = client.get("/profile")
        assert page.status_code == 200
        assert "个人中心" in page.text
        assert "超级管理员" in page.text
        assert 'href="/admin"' in page.text
        shared_page = client.get("/shared-library")
        assert shared_page.status_code == 200
        assert 'id="shared-list"' in shared_page.text
        assert "管理后台" in shared_page.text
        library_page = client.get("/library")
        assert library_page.status_code == 200
        assert 'id="auth-username"' in library_page.text
        assert 'id="auth-invitation"' in library_page.text
        assert 'data-library-tab="pdfs"' in library_page.text
        assert 'data-library-tab="shared-favorites"' in library_page.text
        assert 'id="pdf-upload-form"' in library_page.text

        # Ordinary user pages render without the admin navigation entry.
        inv = create_invite(client, max_uses=2)
        assert register_via_api(client, email="normal@example.com", username="normal_member", invitation_code=inv["code"]).status_code == 200
        profile = client.get("/profile")
        assert profile.status_code == 200
        assert "普通用户" in profile.text
        assert 'href="/admin"' not in profile.text
        assert client.get("/shared-library").status_code == 200
        assert client.get("/admin", follow_redirects=False).status_code == 403

        # Previously stale /advanced hint has been corrected and dead constant removed.
        advanced = client.get("/advanced")
        assert advanced.status_code == 200
        assert "只对候选集中前 20 条" not in advanced.text
        assert "不再只查前 20 条" in advanced.text
        from app.services import advanced_search as _advanced_search

        assert not hasattr(_advanced_search, "MAX_PDF_CHECKS")


def test_phase6_migration_backfills_existing_users_and_is_repeatable(tmp_path: Path, monkeypatch) -> None:
    from alembic import command
    from alembic.config import Config

    db_file = tmp_path / "p6_migration.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    config = Config("alembic.ini")
    config.set_main_option("script_location", "alembic")
    command.upgrade(config, "0002_phase5")
    con = sqlite3.connect(db_file)
    try:
        con.execute(
            "INSERT INTO users (email, password_hash, display_name, is_active, created_at, updated_at) "
            "VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            ("legacy@example.com", "$argon2id$legacy", "Legacy User"),
        )
        con.commit()
    finally:
        con.close()

    command.upgrade(config, "head")
    command.upgrade(config, "head")  # repeatable
    con = sqlite3.connect(db_file)
    try:
        version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert version == "0004_phase7"
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in (
            "roles", "permissions", "role_permissions", "user_roles", "invitations", "invitation_usages",
            "admin_audit_logs", "system_settings", "pdf_blobs", "user_pdfs", "sharing_requests", "shared_papers",
            "shared_paper_files", "sharing_reviews", "file_access_logs", "user_reports", "user_shared_favorites",
            "paper_fulltext_sources", "paper_versions", "paper_version_files", "fulltext_verification_records",
            "repository_sources", "repository_search_logs", "author_public_profiles",
        ):
            assert name in tables, name
        username = con.execute("SELECT username FROM users WHERE email='legacy@example.com'").fetchone()[0]
        assert username == "user_1"
        role = con.execute(
            "SELECT r.name FROM user_roles ur JOIN roles r ON r.id = ur.role_id "
            "JOIN users u ON u.id = ur.user_id WHERE u.email='legacy@example.com'"
        ).fetchone()[0]
        assert role == "user"
        assert con.execute("SELECT COUNT(*) FROM roles").fetchone()[0] == 3
        assert con.execute("SELECT COUNT(*) FROM permissions").fetchone()[0] >= 12
    finally:
        con.close()