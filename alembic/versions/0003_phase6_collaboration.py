"""Phase 6: RBAC, invitations, private PDFs, shared library and audit logs.

Revision ID: 0003_phase6
Revises: 0002_phase5
Create Date: 2026-12-21
"""

from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

from app.database import (
    AdminAuditLog,
    Base,
    FileAccessLog,
    Invitation,
    InvitationUsage,
    PdfBlob,
    Permission,
    Role,
    RolePermission,
    SharedPaper,
    SharedPaperFile,
    SharingRequest,
    SharingReview,
    SystemSetting,
    UserPdf,
    UserReport,
    UserRole,
    UserSharedFavorite,
)
from app.services.access_control import (
    PERMISSION_DEFINITIONS,
    ROLE_ADMIN,
    ROLE_PERMISSIONS,
    ROLE_SUPER_ADMIN,
    ROLE_LABELS,
    ROLE_USER,
)

revision = "0003_phase6"
down_revision = "0002_phase5"
branch_labels = None
depends_on = None

PHASE6_TABLES = [
    Role.__table__,
    Permission.__table__,
    RolePermission.__table__,
    UserRole.__table__,
    Invitation.__table__,
    InvitationUsage.__table__,
    AdminAuditLog.__table__,
    SystemSetting.__table__,
    PdfBlob.__table__,
    UserPdf.__table__,
    SharingRequest.__table__,
    SharedPaper.__table__,
    SharedPaperFile.__table__,
    SharingReview.__table__,
    FileAccessLog.__table__,
    UserReport.__table__,
    UserSharedFavorite.__table__,
]


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1) Add users.username without touching existing rows first.
    user_columns = {col["name"] for col in inspector.get_columns("users")}
    if "username" not in user_columns:
        op.add_column("users", sa.Column("username", sa.Text(), nullable=True))

    # 2) Create only new Phase 6 tables (checkfirst avoids touching existing tables/data).
    Base.metadata.create_all(bind=bind, checkfirst=True)

    # 3) Backfill deterministic usernames for pre-Phase-6 users, then enforce unique lower(username).
    bind.execute(
        sa.text("UPDATE users SET username = 'user_' || CAST(id AS TEXT) WHERE username IS NULL OR TRIM(username) = ''")
    )
    bind.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_users_username_lower "
            "ON users (lower(username)) WHERE username IS NOT NULL"
        )
    )

    # 4) Seed roles, permissions and role_permissions idempotently.
    now = datetime.now(timezone.utc)
    role_ids: dict[str, int] = {}
    for role_name in (ROLE_USER, ROLE_ADMIN, ROLE_SUPER_ADMIN):
        row = bind.execute(sa.text("SELECT id FROM roles WHERE name = :name"), {"name": role_name}).first()
        if row is None:
            bind.execute(
                sa.text("INSERT INTO roles (name, description, created_at) VALUES (:name, :description, :created_at)"),
                {"name": role_name, "description": ROLE_LABELS.get(role_name, role_name), "created_at": now},
            )
            row = bind.execute(sa.text("SELECT id FROM roles WHERE name = :name"), {"name": role_name}).first()
        role_ids[role_name] = int(row[0])

    permission_ids: dict[str, int] = {}
    for perm_name, desc in PERMISSION_DEFINITIONS.items():
        row = bind.execute(sa.text("SELECT id FROM permissions WHERE name = :name"), {"name": perm_name}).first()
        if row is None:
            bind.execute(
                sa.text(
                    "INSERT INTO permissions (name, description, created_at) "
                    "VALUES (:name, :description, :created_at)"
                ),
                {"name": perm_name, "description": desc, "created_at": now},
            )
            row = bind.execute(sa.text("SELECT id FROM permissions WHERE name = :name"), {"name": perm_name}).first()
        permission_ids[perm_name] = int(row[0])

    for role_name, perm_names in ROLE_PERMISSIONS.items():
        role_id = role_ids[role_name]
        for perm_name in perm_names:
            permission_id = permission_ids[perm_name]
            exists = bind.execute(
                sa.text(
                    "SELECT 1 FROM role_permissions WHERE role_id = :role_id AND permission_id = :permission_id"
                ),
                {"role_id": role_id, "permission_id": permission_id},
            ).first()
            if exists is None:
                bind.execute(
                    sa.text(
                        "INSERT INTO role_permissions (role_id, permission_id, created_at) "
                        "VALUES (:role_id, :permission_id, :created_at)"
                    ),
                    {"role_id": role_id, "permission_id": permission_id, "created_at": now},
                )

    # 5) Existing accounts default to the ordinary user role; super admin is created only via controlled bootstrap.
    bind.execute(
        sa.text(
            "INSERT INTO user_roles (user_id, role_id, assigned_by, created_at, updated_at) "
            "SELECT u.id, :role_id, NULL, :now, :now FROM users u "
            "WHERE NOT EXISTS (SELECT 1 FROM user_roles ur WHERE ur.user_id = u.id)"
        ),
        {"role_id": role_ids[ROLE_USER], "now": now},
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "user_roles" in inspector.get_table_names():
        bind.execute(sa.text("DELETE FROM user_roles"))
    for table in reversed(PHASE6_TABLES):
        table.drop(bind=bind, checkfirst=True)
    bind.execute(sa.text("DROP INDEX IF EXISTS ux_users_username_lower"))
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("users")}
    if "username" in columns:
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("username")