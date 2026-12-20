-- PaperFind Phase 3 incremental schema (PostgreSQL 14+)
-- Scope: authors / paper_authors / author_affiliations / references / citations
-- plus papers and per-source citation metrics needed by the author & citation network.
--
-- Design notes:
-- 1. This file is additive. PaperFind's current FastAPI runtime still reads live
--    OpenAlex / ORCID / Crossref records and does not require a database to start.
--    When a PostgreSQL instance is attached later, apply this schema with:
--        psql "$DATABASE_URL" -f database/phase3_schema.sql
-- 2. Same-name author disambiguation:
--    authors.display_name is explicitly NOT unique. Each author row must have at
--    least one verifiable external identity (OpenAlex Author ID or ORCID).
--    OpenAlex IDs and ORCIDs are each unique (partial unique indexes because
--    ORCID-only / OpenAlex-only records are both allowed).
-- 3. Citation counts from OpenAlex and Crossref use different counting policies.
--    They are stored separately in paper_citation_metrics (one row per source)
--    and must never be summed together.

BEGIN;

-- ---------------------------------------------------------------------------
-- papers
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS papers (
    id                  BIGSERIAL PRIMARY KEY,
    doi                 TEXT,
    openalex_id         TEXT,
    pmid                TEXT,
    arxiv_id            TEXT,
    title               TEXT NOT NULL,
    authors_json        JSONB NOT NULL DEFAULT '[]'::jsonb,
    journal             TEXT,
    year                INTEGER CHECK (year IS NULL OR (year BETWEEN 1400 AND 2200)),
    abstract            TEXT,
    is_oa               BOOLEAN,
    oa_status           TEXT,
    document_type       TEXT,
    language            TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_papers_doi_lower
    ON papers (LOWER(doi)) WHERE doi IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_papers_openalex_id
    ON papers (openalex_id) WHERE openalex_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_papers_pmid
    ON papers (pmid) WHERE pmid IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_papers_arxiv_id
    ON papers (arxiv_id) WHERE arxiv_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_papers_year ON papers (year);
CREATE INDEX IF NOT EXISTS ix_papers_title_trgm
    ON papers USING GIN (to_tsvector('simple', COALESCE(title, '')));

-- ---------------------------------------------------------------------------
-- authors
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS authors (
    id                      BIGSERIAL PRIMARY KEY,
    openalex_id             TEXT,
    orcid                   TEXT,
    display_name            TEXT NOT NULL,
    display_name_alt        TEXT[] NOT NULL DEFAULT '{}',
    biography               TEXT,
    homepage_url            TEXT,
    profile_url             TEXT,
    works_count             INTEGER,
    cited_by_count          INTEGER,
    cited_by_source         TEXT,
    h_index                 INTEGER,
    i10_index               INTEGER,
    last_known_institutions JSONB NOT NULL DEFAULT '[]'::jsonb,
    topics                  JSONB NOT NULL DEFAULT '[]'::jsonb,
    keywords                JSONB NOT NULL DEFAULT '[]'::jsonb,
    source                  TEXT NOT NULL DEFAULT 'OpenAlex',
    raw_payload             JSONB,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT authors_identity_check
        CHECK (openalex_id IS NOT NULL OR orcid IS NOT NULL)
);

-- Identity keys: one person per OpenAlex ID / per ORCID.
-- display_name is intentionally NOT unique so same-name scholars stay separate.
CREATE UNIQUE INDEX IF NOT EXISTS ux_authors_openalex_id
    ON authors (openalex_id) WHERE openalex_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_authors_orcid
    ON authors (orcid) WHERE orcid IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_authors_display_name
    ON authors (LOWER(display_name));
CREATE INDEX IF NOT EXISTS ix_authors_display_name_alt
    ON authors USING GIN (display_name_alt);

-- Disambiguation helper log: records why two identity clusters were merged
-- (or explicitly kept apart). Only verifiable evidence may merge clusters.
CREATE TABLE IF NOT EXISTS author_identity_links (
    id                  BIGSERIAL PRIMARY KEY,
    author_id           BIGINT NOT NULL REFERENCES authors(id) ON DELETE CASCADE,
    linked_author_id    BIGINT REFERENCES authors(id) ON DELETE SET NULL,
    identifier_type     TEXT NOT NULL CHECK (identifier_type IN ('openalex_id', 'orcid', 'same_name_review', 'manual')),
    identifier_value    TEXT,
    confidence          TEXT NOT NULL DEFAULT 'exact'
                        CHECK (confidence IN ('exact', 'probable', 'unverified')),
    evidence            TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_author_identity_links_author
    ON author_identity_links (author_id);

-- ---------------------------------------------------------------------------
-- author_affiliations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS author_affiliations (
    id                  BIGSERIAL PRIMARY KEY,
    author_id           BIGINT NOT NULL REFERENCES authors(id) ON DELETE CASCADE,
    institution_name    TEXT NOT NULL,
    ror                 TEXT,
    country_code        TEXT,
    start_year          INTEGER CHECK (start_year IS NULL OR (start_year BETWEEN 1400 AND 2200)),
    end_year            INTEGER CHECK (end_year IS NULL OR (end_year BETWEEN 1400 AND 2200)),
    is_primary          BOOLEAN NOT NULL DEFAULT FALSE,
    source              TEXT NOT NULL DEFAULT 'OpenAlex',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT author_affiliations_year_check
        CHECK (start_year IS NULL OR end_year IS NULL OR start_year <= end_year)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_author_affiliations_identity
    ON author_affiliations (
        author_id,
        LOWER(institution_name),
        COALESCE(start_year, -1),
        COALESCE(end_year, -1)
    );
CREATE INDEX IF NOT EXISTS ix_author_affiliations_author
    ON author_affiliations (author_id);

-- ---------------------------------------------------------------------------
-- paper_authors
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS paper_authors (
    id                      BIGSERIAL PRIMARY KEY,
    paper_id                BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    author_id               BIGINT REFERENCES authors(id) ON DELETE SET NULL,
    raw_author_name         TEXT,
    author_position         INTEGER NOT NULL CHECK (author_position >= 1),
    is_first_author         BOOLEAN NOT NULL DEFAULT FALSE,
    is_corresponding_author BOOLEAN NOT NULL DEFAULT FALSE,
    affiliation_text        TEXT,
    source                  TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT paper_authors_author_check
        CHECK (author_id IS NOT NULL OR raw_author_name IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_paper_authors_order
    ON paper_authors (paper_id, author_position);
CREATE INDEX IF NOT EXISTS ix_paper_authors_author
    ON paper_authors (author_id);
CREATE INDEX IF NOT EXISTS ix_paper_authors_raw_name
    ON paper_authors (LOWER(raw_author_name));

-- ---------------------------------------------------------------------------
-- references (bibliography of a source paper)
-- NOTE: REFERENCES is a reserved keyword in PostgreSQL, so the table name is
-- quoted as "references". A convenience view paper_references is provided below.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS "references" (
    id                      BIGSERIAL PRIMARY KEY,
    source_paper_id         BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    cited_paper_id          BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    source                  TEXT NOT NULL CHECK (source IN ('OpenAlex', 'Crossref', 'Publisher', 'Other')),
    source_reference_id     TEXT,
    doi                     TEXT,
    title                   TEXT,
    authors_json            JSONB NOT NULL DEFAULT '[]'::jsonb,
    journal                 TEXT,
    year                    INTEGER CHECK (year IS NULL OR (year BETWEEN 1400 AND 2200)),
    unstructured            TEXT,
    match_status            TEXT NOT NULL DEFAULT 'unmatched'
                            CHECK (match_status IN ('matched', 'unmatched', 'ambiguous')),
    retrieved_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_references_source_external_id
    ON "references" (source_paper_id, source, source_reference_id)
    WHERE source_reference_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_references_source_doi
    ON "references" (source_paper_id, source, LOWER(doi))
    WHERE doi IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_references_source_paper
    ON "references" (source_paper_id);
CREATE INDEX IF NOT EXISTS ix_references_cited_paper
    ON "references" (cited_paper_id);

-- Unquoted convenience view for queries that prefer not to quote the reserved word.
CREATE OR REPLACE VIEW paper_references AS
SELECT * FROM "references";

-- ---------------------------------------------------------------------------
-- citations (a citing paper pointing to a cited paper)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS citations (
    id                      BIGSERIAL PRIMARY KEY,
    citing_paper_id         BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    cited_paper_id          BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    source                  TEXT NOT NULL CHECK (source IN ('OpenAlex', 'Crossref', 'Other')),
    source_citation_id      TEXT,
    citing_doi              TEXT,
    citing_title            TEXT,
    citing_year             INTEGER CHECK (citing_year IS NULL OR (citing_year BETWEEN 1400 AND 2200)),
    match_status            TEXT NOT NULL DEFAULT 'matched'
                            CHECK (match_status IN ('matched', 'unmatched', 'ambiguous')),
    retrieved_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT citations_no_self_loop CHECK (citing_paper_id <> cited_paper_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_citations_pair_source
    ON citations (citing_paper_id, cited_paper_id, source);
CREATE INDEX IF NOT EXISTS ix_citations_cited_paper
    ON citations (cited_paper_id, citing_year);
CREATE INDEX IF NOT EXISTS ix_citations_citing_paper
    ON citations (citing_paper_id);

-- ---------------------------------------------------------------------------
-- paper_citation_metrics (per-source counts; NEVER summed across sources)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS paper_citation_metrics (
    paper_id                BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    source                  TEXT NOT NULL CHECK (source IN ('OpenAlex', 'Crossref')),
    cited_by_count          INTEGER CHECK (cited_by_count IS NULL OR cited_by_count >= 0),
    references_count        INTEGER CHECK (references_count IS NULL OR references_count >= 0),
    source_updated_at       TIMESTAMPTZ,
    retrieved_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    raw_extra               JSONB,
    PRIMARY KEY (paper_id, source)
);

-- ---------------------------------------------------------------------------
-- Optional search history / lightweight analytics for citation & author queries
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS search_history (
    id                  BIGSERIAL PRIMARY KEY,
    query_type          TEXT NOT NULL CHECK (query_type IN ('doi', 'title', 'keywords', 'author', 'pmid', 'arxiv', 'advanced', 'author_search', 'citation')),
    query_text          TEXT NOT NULL,
    result_count        INTEGER,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_search_history_created_at
    ON search_history (created_at DESC);

COMMIT;