from alembic import op

revision = "0001_g0"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
                CREATE EXTENSION IF NOT EXISTS vector;
            END IF;
        END $$
    """)
    op.execute("""
        CREATE TABLE sources (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            canonical_url text UNIQUE NOT NULL,
            title text NOT NULL,
            approved_scope text NOT NULL CHECK (approved_scope = 'synthetic')
        );
        CREATE TABLE source_versions (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source_id bigint NOT NULL REFERENCES sources(id),
            content_hash text NOT NULL CHECK (content_hash ~ '^[a-f0-9]{64}$'),
            fetched_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            parser_version text NOT NULL,
            snapshot jsonb NOT NULL,
            UNIQUE (source_id, content_hash)
        );
        CREATE TABLE chunks (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source_version_id bigint NOT NULL REFERENCES source_versions(id),
            product text NOT NULL,
            attribute text NOT NULL,
            locator text NOT NULL,
            language text NOT NULL CHECK (language = 'en'),
            body text NOT NULL CHECK (length(body) > 0),
            search_vector tsvector GENERATED ALWAYS AS (
                to_tsvector('pg_catalog.english', body)
            ) STORED,
            UNIQUE (source_version_id, locator)
        );
        CREATE INDEX chunks_search ON chunks USING gin(search_vector);
        CREATE INDEX chunks_product_attribute ON chunks (product, attribute);
        CREATE TABLE evidence (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            chunk_id bigint UNIQUE NOT NULL REFERENCES chunks(id)
        );
        CREATE TABLE releases (
            id text PRIMARY KEY,
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            activated_at timestamptz,
            active boolean NOT NULL DEFAULT false,
            CHECK (NOT active OR activated_at IS NOT NULL)
        );
        CREATE UNIQUE INDEX single_active_release ON releases (active) WHERE active;
        CREATE TABLE release_members (
            release_id text NOT NULL REFERENCES releases(id),
            source_version_id bigint NOT NULL REFERENCES source_versions(id),
            PRIMARY KEY (release_id, source_version_id)
        );
    """)
    op.execute("""
        CREATE FUNCTION reject_g0_artifact_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'G0 knowledge artifacts are immutable';
        END;
        $$;
        CREATE FUNCTION reject_published_membership_insert() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM 1 FROM releases WHERE id = NEW.release_id AND activated_at IS NULL FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'G0 release membership is sealed on publication';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE FUNCTION reject_published_content_insert() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            version_id bigint;
        BEGIN
            IF TG_TABLE_NAME = 'chunks' THEN
                version_id := NEW.source_version_id;
            ELSE
                SELECT source_version_id INTO version_id FROM chunks WHERE id = NEW.chunk_id;
            END IF;
            IF EXISTS (
                SELECT 1 FROM release_members rm JOIN releases r ON r.id = rm.release_id
                WHERE rm.source_version_id = version_id AND r.activated_at IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'G0 release content is sealed on publication';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    for table in ("sources", "source_versions", "chunks", "evidence", "release_members"):
        op.execute(f"""
            CREATE TRIGGER reject_mutation BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_g0_artifact_mutation()
        """)
    op.execute("""
        CREATE TRIGGER seal_membership BEFORE INSERT ON release_members
        FOR EACH ROW EXECUTE FUNCTION reject_published_membership_insert()
    """)
    for table in ("chunks", "evidence"):
        op.execute(f"""
            CREATE TRIGGER seal_content BEFORE INSERT ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_published_content_insert()
        """)


def downgrade() -> None:
    op.execute("DROP TABLE release_members, releases, evidence, chunks, source_versions, sources")
    op.execute("""
        DROP FUNCTION reject_g0_artifact_mutation(), reject_published_membership_insert(),
                      reject_published_content_insert()
    """)
