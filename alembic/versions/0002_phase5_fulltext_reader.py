"""Phase 5: PDF reader, fulltext extraction/search, structured parsing and AI analyses.

Revision ID: 0002_phase5
Revises: 0001_phase4
Create Date: 2026-12-21
"""

from __future__ import annotations

from alembic import op

from app.database import (
    Base,
    FulltextJob,
    PaperAnalysis,
    PaperChunk,
    PaperFulltext,
    PaperPage,
    PaperSection,
    ReadingProgress,
)

revision = "0002_phase5"
down_revision = "0001_phase4"
branch_labels = None
depends_on = None

PHASE5_TABLES = [
    PaperFulltext.__table__,
    PaperPage.__table__,
    PaperSection.__table__,
    PaperChunk.__table__,
    FulltextJob.__table__,
    ReadingProgress.__table__,
    PaperAnalysis.__table__,
]


def upgrade() -> None:
    bind = op.get_bind()
    # checkfirst only adds Phase 5 tables; Phase 4 tables and existing user data are untouched.
    Base.metadata.create_all(bind=bind, checkfirst=True)
    if bind.dialect.name == "postgresql":
        # Expression GIN index matching FulltextSearchService's to_tsvector('simple', text)
        # query for English/ASCII terms. Chinese queries use token fallback predicates.
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_paper_pages_fts_gin "
            "ON paper_pages USING gin (to_tsvector('simple', text))"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_paper_pages_fts_gin")
    for table in reversed(PHASE5_TABLES):
        table.drop(bind=bind, checkfirst=True)