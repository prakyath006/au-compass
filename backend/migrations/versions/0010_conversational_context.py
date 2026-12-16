from alembic import op

revision = "0010_conversational_context"
down_revision = "0009_provider_usage"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE customer_sessions
            ADD COLUMN active_products jsonb NOT NULL DEFAULT '[]',
            ADD COLUMN release_id text,
            ADD COLUMN last_attribute text,
            ADD COLUMN last_intent text;
    """)


def downgrade():
    raise RuntimeError("Conversational session context cannot be downgraded safely in-place.")
