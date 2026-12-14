from alembic import op

revision = "0002_g1"
down_revision = "0001_g0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
        ALTER TABLE releases ADD COLUMN corpus text NOT NULL DEFAULT 'fixture'
            CHECK (corpus IN ('fixture', 'local', 'approved'));
        DROP INDEX single_active_release;
        CREATE UNIQUE INDEX single_active_release_per_corpus ON releases(corpus) WHERE active;
        ALTER TABLE sources DROP CONSTRAINT sources_approved_scope_check;
        ALTER TABLE sources ADD CHECK (approved_scope IN ('synthetic', 'local', 'approved'));
        ALTER TABLE source_versions ADD COLUMN effective_date date;
        ALTER TABLE chunks ADD COLUMN stable_key text UNIQUE;
        CREATE TABLE crawl_runs (
            id uuid PRIMARY KEY,
            corpus text NOT NULL CHECK (corpus IN ('local', 'approved')),
            manifest_hash text NOT NULL,
            completed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            release_id text REFERENCES releases(id)
        );
        CREATE TABLE crawl_attempts (
            run_id uuid NOT NULL REFERENCES crawl_runs(id),
            original_url text NOT NULL,
            canonical_url text,
            kind text NOT NULL CHECK (kind IN ('sitemap', 'document')),
            status text NOT NULL CHECK (status IN ('indexed', 'discovered', 'duplicate', 'excluded', 'failed', 'incomplete')),
            reason text,
            source_version_id bigint REFERENCES source_versions(id),
            checked_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            request_count integer NOT NULL DEFAULT 0,
            PRIMARY KEY (run_id, kind, original_url)
        );
        CREATE INDEX crawl_attempts_inventory ON crawl_attempts (canonical_url, checked_at DESC);
        CREATE TABLE chunk_embeddings (
            chunk_id bigint NOT NULL REFERENCES chunks(id),
            model text NOT NULL,
            dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 4096),
            test_only boolean NOT NULL,
            embedding vector NOT NULL,
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (vector_dims(embedding) = dimensions AND vector_norm(embedding) > 0),
            PRIMARY KEY (chunk_id, model, dimensions, test_only)
        );
        CREATE INDEX chunk_embeddings_model ON chunk_embeddings (model, dimensions, test_only);
    """)


def downgrade() -> None:
    raise RuntimeError(
        "G1 stores immutable source versions. Use a separate G0 database for rollback testing."
    )
