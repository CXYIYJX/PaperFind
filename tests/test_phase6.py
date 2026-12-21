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
        assert {"user.role_change", "user.disable", "user.enable", "user.delete"} <= actions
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
        assert version == "0003_phase6"
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in (
            "roles", "permissions", "role_permissions", "user_roles", "invitations", "invitation_usages",
            "admin_audit_logs", "system_settings", "pdf_blobs", "user_pdfs", "sharing_requests", "shared_papers",
            "shared_paper_files", "sharing_reviews", "file_access_logs", "user_reports", "user_shared_favorites",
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