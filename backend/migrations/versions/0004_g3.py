from alembic import op

revision = "0004_g3"
down_revision = "0003_g2"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE release_lifecycle (
            release_id text PRIMARY KEY REFERENCES releases(id),
            parent_id text REFERENCES releases(id),
            state text NOT NULL CHECK (state IN ('candidate','validating','pending_approval','quarantined','active','superseded')),
            required_reviews text[] NOT NULL DEFAULT '{}',
            scenario text NOT NULL,
            checks jsonb NOT NULL DEFAULT '[]',
            created_at timestamptz NOT NULL DEFAULT now()
        );
        INSERT INTO release_lifecycle(release_id,state,scenario)
            SELECT id,'active','original' FROM releases WHERE active AND corpus='local';
        CREATE TABLE source_quarantine (
            version_id bigint PRIMARY KEY REFERENCES source_versions(id),
            reason text NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE VIEW serving_release_members AS
            SELECT rm.* FROM release_members rm WHERE NOT EXISTS
                (SELECT 1 FROM source_quarantine q WHERE q.version_id=rm.source_version_id);
        CREATE TABLE refresh_jobs (
            id uuid PRIMARY KEY,
            scenario text NOT NULL,
            trigger text NOT NULL CHECK (trigger IN ('manual','scheduled')),
            state text NOT NULL CHECK (state IN ('queued','running','complete','failed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            finished_at timestamptz,
            crawl_run uuid REFERENCES crawl_runs(id),
            candidate text REFERENCES releases(id),
            impact jsonb NOT NULL DEFAULT '{}',
            fatal_reason text
        );
        CREATE UNIQUE INDEX one_refresh_job ON refresh_jobs ((true)) WHERE state IN ('queued','running');
        CREATE TABLE operations_audit (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            action text NOT NULL,
            actor text NOT NULL,
            target text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
    """)


def downgrade():
    raise RuntimeError("Use an isolated earlier database to avoid losing quarantine history.")
