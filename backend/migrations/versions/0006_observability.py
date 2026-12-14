from alembic import op

revision = "0006_observability"
down_revision = "0005_g4"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE telemetry_buckets (
            bucket_minute bigint NOT NULL,
            worker_id text NOT NULL,
            corpus text NOT NULL CHECK (corpus IN ('local', 'approved')),
            requests_total bigint NOT NULL DEFAULT 0,
            status_2xx bigint NOT NULL DEFAULT 0,
            status_4xx bigint NOT NULL DEFAULT 0,
            status_5xx bigint NOT NULL DEFAULT 0,
            status_429 bigint NOT NULL DEFAULT 0,
            status_503 bigint NOT NULL DEFAULT 0,
            answered_count bigint NOT NULL DEFAULT 0,
            clarification_count bigint NOT NULL DEFAULT 0,
            abstained_count bigint NOT NULL DEFAULT 0,
            unavailable_count bigint NOT NULL DEFAULT 0,
            sensitive_rejected_count bigint NOT NULL DEFAULT 0,
            admission_rejected_count bigint NOT NULL DEFAULT 0,
            admission_timeout_count bigint NOT NULL DEFAULT 0,
            provider_failures bigint NOT NULL DEFAULT 0,
            provider_retries bigint NOT NULL DEFAULT 0,
            request_ms_sum double precision NOT NULL DEFAULT 0,
            request_ms_max integer NOT NULL DEFAULT 0,
            retrieval_ms_sum double precision NOT NULL DEFAULT 0,
            rule_ms_sum double precision NOT NULL DEFAULT 0,
            model_ms_sum double precision NOT NULL DEFAULT 0,
            db_checkout_count bigint NOT NULL DEFAULT 0,
            db_wait_ms_sum double precision NOT NULL DEFAULT 0,
            db_wait_ms_max double precision NOT NULL DEFAULT 0,
            db_pool_timeouts bigint NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (bucket_minute, worker_id, corpus)
        );
        CREATE INDEX telemetry_buckets_corpus_minute ON telemetry_buckets (corpus, bucket_minute DESC);

        CREATE TABLE model_usage_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            recorded_at timestamptz NOT NULL DEFAULT now(),
            corpus text NOT NULL CHECK (corpus IN ('local', 'approved')),
            operation_type text NOT NULL CHECK (
                operation_type IN (
                    'initial_ingestion',
                    'incremental_refresh',
                    'customer_interaction',
                    'voice_transcription',
                    'canary'
                )
            ),
            provider text NOT NULL,
            model_id text NOT NULL,
            usage_source text NOT NULL CHECK (
                usage_source IN ('provider_reported', 'synthetic', 'unavailable')
            ),
            calls_ok integer NOT NULL DEFAULT 0,
            calls_failed integer NOT NULL DEFAULT 0,
            retries integer NOT NULL DEFAULT 0,
            input_tokens bigint NOT NULL DEFAULT 0,
            output_tokens bigint NOT NULL DEFAULT 0,
            embedding_tokens bigint NOT NULL DEFAULT 0,
            speech_requests integer NOT NULL DEFAULT 0,
            duration_ms integer NOT NULL DEFAULT 0,
            estimated_cost_usd numeric(12, 6),
            request_id text
        );
        CREATE INDEX model_usage_corpus_time ON model_usage_events (corpus, recorded_at DESC);
    """)


def downgrade():
    op.execute("""
        DROP TABLE IF EXISTS model_usage_events;
        DROP TABLE IF EXISTS telemetry_buckets;
    """)
