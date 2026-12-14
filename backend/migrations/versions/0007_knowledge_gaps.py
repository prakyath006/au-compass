from alembic import op

revision = "0007_knowledge_gaps"
down_revision = "0006_observability"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE model_usage_totals (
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
            calls_ok bigint NOT NULL DEFAULT 0,
            calls_failed bigint NOT NULL DEFAULT 0,
            retries bigint NOT NULL DEFAULT 0,
            input_tokens bigint NOT NULL DEFAULT 0,
            output_tokens bigint NOT NULL DEFAULT 0,
            embedding_tokens bigint NOT NULL DEFAULT 0,
            speech_requests bigint NOT NULL DEFAULT 0,
            duration_ms bigint NOT NULL DEFAULT 0,
            estimated_cost_usd numeric(14, 6),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (corpus, operation_type, provider, model_id, usage_source)
        );

        INSERT INTO model_usage_totals (
            corpus, operation_type, provider, model_id, usage_source,
            calls_ok, calls_failed, retries,
            input_tokens, output_tokens, embedding_tokens, speech_requests,
            duration_ms, estimated_cost_usd
        )
        SELECT
            corpus, operation_type, provider, model_id, usage_source,
            COALESCE(SUM(calls_ok), 0),
            COALESCE(SUM(calls_failed), 0),
            COALESCE(SUM(retries), 0),
            COALESCE(SUM(input_tokens), 0),
            COALESCE(SUM(output_tokens), 0),
            COALESCE(SUM(embedding_tokens), 0),
            COALESCE(SUM(speech_requests), 0),
            COALESCE(SUM(duration_ms), 0),
            SUM(estimated_cost_usd)
        FROM model_usage_events
        GROUP BY corpus, operation_type, provider, model_id, usage_source
        ON CONFLICT DO NOTHING;

        CREATE TABLE knowledge_gap_buckets (
            bucket_minute bigint NOT NULL,
            worker_id text NOT NULL,
            corpus text NOT NULL CHECK (corpus IN ('local', 'approved')),
            release_id text NOT NULL DEFAULT 'none',
            category text NOT NULL CHECK (
                category IN (
                    'missing_source',
                    'insufficient_evidence',
                    'conflicting_knowledge',
                    'stale_or_quarantined',
                    'ambiguous_intent',
                    'missing_parameters',
                    'out_of_scope',
                    'infrastructure_error',
                    'sensitive_input'
                )
            ),
            product text NOT NULL DEFAULT 'unknown',
            intent text NOT NULL DEFAULT 'unknown',
            reason_code text NOT NULL,
            event_count bigint NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (bucket_minute, worker_id, corpus, release_id, category, product, intent, reason_code)
        );
        CREATE INDEX knowledge_gap_buckets_corpus_minute ON knowledge_gap_buckets (corpus, bucket_minute DESC);

        CREATE TABLE answer_feedback_tokens (
            token_id uuid PRIMARY KEY,
            session_id uuid NOT NULL,
            corpus text NOT NULL CHECK (corpus IN ('local', 'approved')),
            release_id text NOT NULL DEFAULT 'none',
            product text NOT NULL DEFAULT 'unknown',
            intent text NOT NULL DEFAULT 'unknown',
            response_status text NOT NULL CHECK (response_status IN ('answered', 'partial')),
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            used_at timestamptz
        );
        CREATE INDEX answer_feedback_tokens_expiry ON answer_feedback_tokens (expires_at);

        CREATE TABLE answer_feedback_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            token_id uuid UNIQUE NOT NULL,
            corpus text NOT NULL CHECK (corpus IN ('local', 'approved')),
            release_id text NOT NULL DEFAULT 'none',
            product text NOT NULL DEFAULT 'unknown',
            intent text NOT NULL DEFAULT 'unknown',
            rating text NOT NULL CHECK (rating IN ('helpful', 'not_helpful')),
            reason text NOT NULL CHECK (
                reason IN (
                    'none',
                    'outdated_information',
                    'did_not_address_question',
                    'source_or_citation_issue',
                    'other'
                )
            ),
            bucket_minute bigint NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX answer_feedback_corpus_time ON answer_feedback_events (corpus, recorded_at DESC);
    """)


def downgrade():
    op.execute("""
        DROP TABLE IF EXISTS answer_feedback_events;
        DROP TABLE IF EXISTS answer_feedback_tokens;
        DROP TABLE IF EXISTS knowledge_gap_buckets;
        DROP TABLE IF EXISTS model_usage_totals;
    """)
