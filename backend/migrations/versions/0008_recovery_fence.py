from alembic import op

revision = "0008_recovery_fence"
down_revision = "0007_knowledge_gaps"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE approved_safety_checkpoint (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            revision bigint NOT NULL CHECK (revision > 0),
            nonce uuid NOT NULL,
            reconciled_at timestamptz
        );
    """)


def downgrade():
    raise RuntimeError("Use a separate database for rollback to an earlier approved-serving schema.")
