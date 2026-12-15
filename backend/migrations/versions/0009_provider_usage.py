from alembic import op

revision = "0009_provider_usage"
down_revision = "0008_recovery_fence"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("model_usage_events", "model_usage_totals"):
        op.execute(f"""
            ALTER TABLE {table}
                ADD COLUMN call_type text NOT NULL DEFAULT 'legacy'
                    CHECK (call_type IN ('legacy', 'generation', 'interpretation',
                                        'evidence_selection', 'embedding', 'transcription')),
                ADD COLUMN audio_duration_ms bigint NOT NULL DEFAULT 0 CHECK (audio_duration_ms >= 0),
                ADD COLUMN unpriced_calls bigint NOT NULL DEFAULT 0 CHECK (unpriced_calls >= 0),
                ALTER COLUMN estimated_cost_usd TYPE numeric(20, 12);
            UPDATE {table} SET unpriced_calls = calls_ok + calls_failed
                WHERE usage_source = 'provider_reported' AND estimated_cost_usd IS NULL;
        """)
    op.execute("""
        ALTER TABLE model_usage_events ADD COLUMN usage_event_id uuid UNIQUE;
        ALTER TABLE model_usage_totals DROP CONSTRAINT model_usage_totals_pkey;
        ALTER TABLE model_usage_totals ADD PRIMARY KEY
            (corpus, operation_type, call_type, provider, model_id, usage_source);
    """)


def downgrade():
    raise RuntimeError("Provider usage contains distinct call types and cannot be downgraded losslessly.")
