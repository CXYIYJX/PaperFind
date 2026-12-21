"""Phase 8: persistent source metrics and repository metadata fields.

Revision ID: 0005_phase8
Revises: 0004_phase7
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_phase8"
down_revision = "0004_phase7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "source_metric_events" not in tables:
        op.create_table(
            "source_metric_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("source_key", sa.String(length=64), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False, server_default="fulltext"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="ok"),
            sa.Column("candidates", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("matched", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("verified", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error_category", sa.String(length=32), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index(
            "ix_source_metric_events_source_created",
            "source_metric_events",
            ["source_key", "created_at"],
        )
        op.create_index(
            "ix_source_metric_events_role_created",
            "source_metric_events",
            ["role", "created_at"],
        )

    if "repository_sources" in tables:
        existing = {column["name"] for column in inspector.get_columns("repository_sources")}
        additions = [
            ("country", sa.Column("country", sa.String(length=80), nullable=True)),
            ("institution_name", sa.Column("institution_name", sa.String(length=200), nullable=True)),
            ("search_count", sa.Column("search_count", sa.Integer(), nullable=False, server_default="0")),
            ("valid_pdf_count", sa.Column("valid_pdf_count", sa.Integer(), nullable=False, server_default="0")),
            ("error_reason", sa.Column("error_reason", sa.Text(), nullable=True)),
        ]
        for name, column in additions:
            if name not in existing:
                op.add_column("repository_sources", column)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "repository_sources" in tables:
        existing = {column["name"] for column in inspector.get_columns("repository_sources")}
        for name in ("error_reason", "valid_pdf_count", "search_count", "institution_name", "country"):
            if name in existing:
                op.drop_column("repository_sources", name)
    if "source_metric_events" in tables:
        op.drop_index("ix_source_metric_events_role_created", table_name="source_metric_events")
        op.drop_index("ix_source_metric_events_source_created", table_name="source_metric_events")
        op.drop_table("source_metric_events")