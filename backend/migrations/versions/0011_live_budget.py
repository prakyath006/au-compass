from alembic import op

revision = "0011_live_budget"
down_revision = "0010_conversational_context"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS model_budget_ledger (
            corpus text PRIMARY KEY CHECK (corpus IN ('local', 'approved')),
            reserved_usd numeric(20, 12) NOT NULL DEFAULT 0 CHECK (reserved_usd >= 0),
            spent_usd numeric(20, 12) NOT NULL DEFAULT 0 CHECK (spent_usd >= 0),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
    """)


def downgrade():
    op.execute("DROP TABLE IF EXISTS model_budget_ledger;")
