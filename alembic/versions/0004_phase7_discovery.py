"""Phase 7: global full-text discovery, versions, verification records and author profiles.

Revision ID: 0004_phase7
Revises: 0003_phase6
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from app.database import (
    AuthorPublicProfile,
    Base,
    FulltextVerificationRecord,
    PaperFulltextSource,
    PaperVersion,
    PaperVersionFile,
    RepositorySearchLog,
    RepositorySource,
)

revision = "0004_phase7"
down_revision = "0003_phase6"
branch_labels = None
depends_on = None

PHASE7_TABLES = [
    PaperFulltextSource.__table__,
    PaperVersion.__table__,
    PaperVersionFile.__table__,
    FulltextVerificationRecord.__table__,
    RepositorySource.__table__,
    RepositorySearchLog.__table__,
    AuthorPublicProfile.__table__,
]


def upgrade() -> None:
    bind = op.get_bind()
    # Only adds tables that do not exist yet; never drops or rewrites Phase 1-6 data.
    Base.metadata.create_all(bind=bind, checkfirst=True, tables=PHASE7_TABLES)
    for table in PHASE7_TABLES:
        for index in table.indexes:
            index.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for table in reversed(PHASE7_TABLES):
        table.drop(bind=bind, checkfirst=True)