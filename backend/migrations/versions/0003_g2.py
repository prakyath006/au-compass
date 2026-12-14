from alembic import op

revision = "0003_g2"
down_revision = "0002_g1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE knowledge_products (
            release_id text NOT NULL REFERENCES releases(id),
            product text NOT NULL,
            category text NOT NULL,
            PRIMARY KEY (release_id, product)
        );
        CREATE TABLE knowledge_items (
            release_id text NOT NULL,
            id text NOT NULL,
            product text NOT NULL,
            kind text NOT NULL,
            payload jsonb NOT NULL,
            evidence_id bigint NOT NULL REFERENCES evidence(id),
            validation text NOT NULL CHECK (validation IN ('valid','invalid','conflict')),
            approval text NOT NULL DEFAULT 'pending' CHECK (approval IN ('pending','approved','rejected','revoked')),
            validation_reason text,
            PRIMARY KEY (release_id, id),
            FOREIGN KEY (release_id, product) REFERENCES knowledge_products(release_id, product)
        );
        CREATE INDEX knowledge_lookup ON knowledge_items(release_id, product, kind, validation, approval);
        CREATE TABLE knowledge_reviews (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            release_id text NOT NULL,
            item_id text NOT NULL,
            decision text NOT NULL CHECK (decision IN ('approved','rejected','revoked')),
            reviewer text NOT NULL,
            rationale text NOT NULL,
            reviewed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (release_id, item_id) REFERENCES knowledge_items(release_id, id)
        );
        CREATE TABLE knowledge_edges (
            release_id text NOT NULL,
            source_node text NOT NULL,
            target_node text NOT NULL,
            relation text NOT NULL,
            owner_id text NOT NULL,
            PRIMARY KEY (release_id, source_node, target_node, relation, owner_id),
            FOREIGN KEY (release_id, owner_id) REFERENCES knowledge_items(release_id, id)
        );
    """)


def downgrade() -> None:
    raise RuntimeError("Use an isolated G1 database for rollback verification.")
