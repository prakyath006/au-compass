from alembic import op

revision = "0005_g4"
down_revision = "0004_g3"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE crawl_attempts ADD COLUMN fetched_at timestamptz,
            ADD COLUMN extracted boolean NOT NULL DEFAULT false;
        ALTER TABLE refresh_jobs ADD COLUMN corpus text NOT NULL DEFAULT 'local' CHECK(corpus IN ('local','approved'));
        ALTER TABLE operations_audit ADD COLUMN corpus text NOT NULL DEFAULT 'local' CHECK(corpus IN ('local','approved'));
        DROP INDEX one_refresh_job;
        CREATE UNIQUE INDEX one_refresh_job ON refresh_jobs(corpus) WHERE state IN ('queued','running');
        CREATE INDEX crawl_success_by_version ON crawl_attempts(source_version_id,checked_at DESC)
            WHERE status='indexed' AND kind='document';
        CREATE INDEX incoming_fact_dependencies ON knowledge_edges(release_id,target_node)
            WHERE relation='DEPENDS_ON_FACT';
        CREATE VIEW fresh_source_versions AS
            SELECT v.id FROM source_versions v JOIN sources s ON s.id=v.source_id
            WHERE s.approved_scope='synthetic' OR GREATEST(v.fetched_at,(
                SELECT max(COALESCE(a.fetched_at,a.checked_at)) FROM crawl_attempts a WHERE a.source_version_id=v.id
                AND a.status='indexed' AND a.kind='document'
            )) >= now()-INTERVAL '24 hours';
        CREATE OR REPLACE VIEW serving_release_members AS
            SELECT rm.* FROM release_members rm JOIN fresh_source_versions f ON f.id=rm.source_version_id
            WHERE NOT EXISTS (SELECT 1 FROM source_quarantine q WHERE q.version_id=rm.source_version_id);
        CREATE TABLE customer_sessions (
            id uuid PRIMARY KEY, corpus text NOT NULL, product text NOT NULL, scope jsonb NOT NULL,
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX customer_session_expiry ON customer_sessions(expires_at);
        CREATE TABLE worker_heartbeat(corpus text PRIMARY KEY, checked_at timestamptz NOT NULL);
    """)


def downgrade():
    op.execute("""
        CREATE OR REPLACE VIEW serving_release_members AS
            SELECT rm.* FROM release_members rm WHERE NOT EXISTS
                (SELECT 1 FROM source_quarantine q WHERE q.version_id=rm.source_version_id);
        DROP TABLE customer_sessions;
        DROP TABLE worker_heartbeat;
        DROP VIEW fresh_source_versions;
        DROP INDEX incoming_fact_dependencies;
        DROP INDEX crawl_success_by_version;
        DROP INDEX one_refresh_job;
        CREATE UNIQUE INDEX one_refresh_job ON refresh_jobs ((true)) WHERE state IN ('queued','running');
        ALTER TABLE refresh_jobs DROP COLUMN corpus;
        ALTER TABLE operations_audit DROP COLUMN corpus;
        ALTER TABLE crawl_attempts DROP COLUMN fetched_at, DROP COLUMN extracted;
    """)
