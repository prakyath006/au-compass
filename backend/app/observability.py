import json
import logging
import os
import socket
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from threading import Lock
from time import monotonic
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError


from app.config import Settings

logger = logging.getLogger("uvicorn.error.compass.telemetry")
_USAGE_OPERATIONS = {
    "initial_ingestion", "incremental_refresh", "customer_interaction", "voice_transcription", "canary",
}


class BudgetExceeded(Exception):
    """Raised before dispatch when the configured model spend ceiling would be exceeded."""


def reserve_model_budget(
    engine: Engine | None,
    corpus: str,
    reserve_usd: Decimal,
    limit_usd: Decimal | None,
) -> Decimal:
    """Atomically check and reserve worst-case model spend before an external API call."""
    if limit_usd is None:
        return Decimal("0")
    if engine is None:
        raise BudgetExceeded("Live spend limit requires a configured PostgreSQL ledger")
    reserve = max(Decimal("0"), reserve_usd)
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO model_budget_ledger (corpus) VALUES (:corpus) ON CONFLICT DO NOTHING"),
            {"corpus": corpus},
        )
        row = (
            conn.execute(
                text("SELECT reserved_usd, spent_usd FROM model_budget_ledger WHERE corpus = :corpus FOR UPDATE"),
                {"corpus": corpus},
            )
            .mappings()
            .one()
        )
        totals_spent = conn.execute(
            text(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0) FROM model_usage_totals "
                "WHERE corpus = :corpus AND usage_source = 'provider_reported'"
            ),
            {"corpus": corpus},
        ).scalar_one()
        effective_spent = max(Decimal(row["spent_usd"]), Decimal(totals_spent or 0))
        reserved = Decimal(row["reserved_usd"])
        if effective_spent + reserved + reserve > limit_usd:
            raise BudgetExceeded("Configured model spend budget reached")
        conn.execute(
            text(
                "UPDATE model_budget_ledger SET reserved_usd = :reserved, spent_usd = :spent, updated_at = now() "
                "WHERE corpus = :corpus"
            ),
            {"corpus": corpus, "reserved": reserved + reserve, "spent": effective_spent},
        )
    return reserve


def settle_model_budget(
    engine: Engine | None,
    corpus: str,
    reserved_usd: Decimal,
    actual_usd: Decimal,
) -> None:
    """Release an unused pre-dispatch reservation and record actual cost atomically."""
    if engine is None or (reserved_usd <= 0 and actual_usd <= 0):
        return
    with engine.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO model_budget_ledger (corpus, reserved_usd, spent_usd)
                VALUES (:corpus, 0, :actual)
                ON CONFLICT (corpus) DO UPDATE SET
                    reserved_usd = GREATEST(0, model_budget_ledger.reserved_usd - :reserved),
                    spent_usd = model_budget_ledger.spent_usd + :actual,
                    updated_at = now()
            """),
            {"corpus": corpus, "reserved": max(Decimal("0"), reserved_usd), "actual": max(Decimal("0"), actual_usd)},
        )

_NUMERIC_FIELDS = (
    "requests_total",
    "status_2xx",
    "status_4xx",
    "status_5xx",
    "status_429",
    "status_503",
    "answered_count",
    "clarification_count",
    "abstained_count",
    "unavailable_count",
    "sensitive_rejected_count",
    "admission_rejected_count",
    "admission_timeout_count",
    "provider_failures",
    "provider_retries",
    "request_ms_sum",
    "retrieval_ms_sum",
    "rule_ms_sum",
    "model_ms_sum",
    "db_checkout_count",
    "db_wait_ms_sum",
    "db_pool_timeouts",
)


_MAX_BUFFERED_BUCKETS = 120
_MAX_BUFFERED_GAP_BUCKETS = 250
_MAX_BUFFERED_USAGE_EVENTS = 5_000


def _empty_bucket() -> dict[str, float | int]:
    data: dict[str, float | int] = {field: 0 for field in _NUMERIC_FIELDS}
    data["request_ms_max"] = 0
    data["db_wait_ms_max"] = 0.0
    return data


class TelemetryCollector:
    """Thread-safe per-worker telemetry buffer flushed periodically to PostgreSQL."""

    def __init__(self, engine: Engine, corpus: str, flush_seconds: float = 2.0) -> None:
        self.engine = engine
        self.corpus = corpus
        self.flush_seconds = flush_seconds
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:6]}"
        self._lock = Lock()
        self._buckets: dict[int, dict[str, float | int]] = defaultdict(_empty_bucket)
        self._gap_buckets: dict[tuple[int, str, str, str, str, str], int] = defaultdict(int)
        self._usage_events: list[dict[str, object]] = []
        self._dropped_buckets = 0
        self._dropped_gap_buckets = 0
        self._dropped_usage_events = 0
        self._last_flush = monotonic()

    def _trim_buckets_locked(self) -> None:
        while len(self._buckets) > _MAX_BUFFERED_BUCKETS:
            oldest = min(self._buckets)
            del self._buckets[oldest]
            self._dropped_buckets += 1
        while len(self._gap_buckets) > _MAX_BUFFERED_GAP_BUCKETS:
            oldest_key = min(self._gap_buckets, key=lambda item: item[0])
            del self._gap_buckets[oldest_key]
            self._dropped_gap_buckets += 1

    def dropped_metrics(self) -> dict[str, int | bool]:
        with self._lock:
            return {
                "dropped_buckets": self._dropped_buckets,
                "dropped_gap_buckets": self._dropped_gap_buckets,
                "dropped_usage_events": self._dropped_usage_events,
                "telemetry_incomplete": bool(
                    self._dropped_buckets or self._dropped_gap_buckets or self._dropped_usage_events
                ),
            }

    def record_request(
        self,
        *,
        status: int,
        outcome: str,
        latency_ms: float,
        retrieval_ms: float = 0.0,
        rule_ms: float = 0.0,
        model_ms: float = 0.0,
        provider_failures: int = 0,
        provider_retries: int = 0,
    ) -> None:
        minute = int(datetime.now(UTC).timestamp() // 60)
        with self._lock:
            bucket = self._buckets[minute]
            bucket["requests_total"] += 1
            if 200 <= status < 300:
                bucket["status_2xx"] += 1
            elif 400 <= status < 500:
                bucket["status_4xx"] += 1
            elif status >= 500:
                bucket["status_5xx"] += 1
            if status == 429:
                bucket["status_429"] += 1
            if status == 503:
                bucket["status_503"] += 1

            outcome_key = {
                "answered": "answered_count",
                "partial": "answered_count",
                "clarification": "clarification_count",
                "abstained": "abstained_count",
                "unavailable": "unavailable_count",
                "sensitive_input": "sensitive_rejected_count",
                "request_limit": "admission_rejected_count",
                "admission_timeout": "admission_timeout_count",
            }.get(outcome)
            if outcome_key:
                bucket[outcome_key] += 1

            bucket["provider_failures"] += provider_failures
            bucket["provider_retries"] += provider_retries
            bucket["request_ms_sum"] += latency_ms
            bucket["request_ms_max"] = max(int(bucket["request_ms_max"]), int(round(latency_ms)))
            bucket["retrieval_ms_sum"] += retrieval_ms
            bucket["rule_ms_sum"] += rule_ms
            bucket["model_ms_sum"] += model_ms
            self._trim_buckets_locked()

    def record_db_checkout(self, wait_ms: float, *, timed_out: bool = False) -> None:
        minute = int(datetime.now(UTC).timestamp() // 60)
        with self._lock:
            bucket = self._buckets[minute]
            bucket["db_checkout_count"] += 1
            bucket["db_wait_ms_sum"] += wait_ms
            bucket["db_wait_ms_max"] = max(float(bucket["db_wait_ms_max"]), wait_ms)
            if timed_out:
                bucket["db_pool_timeouts"] += 1
            self._trim_buckets_locked()

    def record_gap(
        self,
        *,
        release_id: str | None,
        category: str,
        product: str | None,
        intent: str | None,
        reason_code: str,
    ) -> None:
        minute = int(datetime.now(UTC).timestamp() // 60)
        key = (
            minute,
            release_id or "none",
            category,
            product or "unknown",
            intent or "unknown",
            reason_code,
        )
        with self._lock:
            self._gap_buckets[key] += 1
            self._trim_buckets_locked()

    def record_usage(self, **event: object) -> None:
        if int(event.get("calls_ok") or 0) == 0 and int(event.get("calls_failed") or 0) == 0:
            return
        with self._lock:
            if (
                event.get("operation_type") in _USAGE_OPERATIONS
                and len(self._usage_events) < _MAX_BUFFERED_USAGE_EVENTS
            ):
                self._usage_events.append(event | {"usage_event_id": uuid4().hex})
            else:
                self._dropped_usage_events += 1

    def flush(self) -> bool:
        with self._lock:
            if not self._buckets and not self._gap_buckets and not self._usage_events:
                self._last_flush = monotonic()
                return True
            pending = self._buckets
            pending_gaps = self._gap_buckets
            pending_usage = self._usage_events
            self._buckets = defaultdict(_empty_bucket)
            self._gap_buckets = defaultdict(int)
            self._usage_events = []
            self._last_flush = monotonic()
        try:
            with self.engine.begin() as conn:
                for minute, data in pending.items():
                    conn.execute(
                        text("""
                        INSERT INTO telemetry_buckets (
                            bucket_minute, worker_id, corpus,
                            requests_total, status_2xx, status_4xx, status_5xx, status_429, status_503,
                            answered_count, clarification_count, abstained_count, unavailable_count,
                            sensitive_rejected_count, admission_rejected_count, admission_timeout_count,
                            provider_failures, provider_retries,
                            request_ms_sum, request_ms_max, retrieval_ms_sum, rule_ms_sum, model_ms_sum,
                            db_checkout_count, db_wait_ms_sum, db_wait_ms_max, db_pool_timeouts, updated_at
                        ) VALUES (
                            :bucket_minute, :worker_id, :corpus,
                            :requests_total, :status_2xx, :status_4xx, :status_5xx, :status_429, :status_503,
                            :answered_count, :clarification_count, :abstained_count, :unavailable_count,
                            :sensitive_rejected_count, :admission_rejected_count, :admission_timeout_count,
                            :provider_failures, :provider_retries,
                            :request_ms_sum, :request_ms_max, :retrieval_ms_sum, :rule_ms_sum, :model_ms_sum,
                            :db_checkout_count, :db_wait_ms_sum, :db_wait_ms_max, :db_pool_timeouts, now()
                        )
                        ON CONFLICT (bucket_minute, worker_id, corpus) DO UPDATE SET
                            requests_total = telemetry_buckets.requests_total + excluded.requests_total,
                            status_2xx = telemetry_buckets.status_2xx + excluded.status_2xx,
                            status_4xx = telemetry_buckets.status_4xx + excluded.status_4xx,
                            status_5xx = telemetry_buckets.status_5xx + excluded.status_503 * 0 + excluded.status_5xx,
                            status_429 = telemetry_buckets.status_429 + excluded.status_429,
                            status_503 = telemetry_buckets.status_503 + excluded.status_503,
                            answered_count = telemetry_buckets.answered_count + excluded.answered_count,
                            clarification_count = telemetry_buckets.clarification_count + excluded.clarification_count,
                            abstained_count = telemetry_buckets.abstained_count + excluded.abstained_count,
                            unavailable_count = telemetry_buckets.unavailable_count + excluded.unavailable_count,
                            sensitive_rejected_count = telemetry_buckets.sensitive_rejected_count + excluded.sensitive_rejected_count,
                            admission_rejected_count = telemetry_buckets.admission_rejected_count + excluded.admission_rejected_count,
                            admission_timeout_count = telemetry_buckets.admission_timeout_count + excluded.admission_timeout_count,
                            provider_failures = telemetry_buckets.provider_failures + excluded.provider_failures,
                            provider_retries = telemetry_buckets.provider_retries + excluded.provider_retries,
                            request_ms_sum = telemetry_buckets.request_ms_sum + excluded.request_ms_sum,
                            request_ms_max = GREATEST(telemetry_buckets.request_ms_max, excluded.request_ms_max),
                            retrieval_ms_sum = telemetry_buckets.retrieval_ms_sum + excluded.retrieval_ms_sum,
                            rule_ms_sum = telemetry_buckets.rule_ms_sum + excluded.rule_ms_sum,
                            model_ms_sum = telemetry_buckets.model_ms_sum + excluded.model_ms_sum,
                            db_checkout_count = telemetry_buckets.db_checkout_count + excluded.db_checkout_count,
                            db_wait_ms_sum = telemetry_buckets.db_wait_ms_sum + excluded.db_wait_ms_sum,
                            db_wait_ms_max = GREATEST(telemetry_buckets.db_wait_ms_max, excluded.db_wait_ms_max),
                            db_pool_timeouts = telemetry_buckets.db_pool_timeouts + excluded.db_pool_timeouts,
                            updated_at = now()
                    """),
                        {"bucket_minute": minute, "worker_id": self.worker_id, "corpus": self.corpus, **data},
                    )
                if pending_gaps:
                    conn.execute(
                        text("""
                        INSERT INTO knowledge_gap_buckets (
                            bucket_minute, worker_id, corpus, release_id, category, product, intent, reason_code, event_count, updated_at
                        ) VALUES (
                            :bucket_minute, :worker_id, :corpus, :release_id, :category, :product, :intent, :reason_code, :event_count, now()
                        )
                        ON CONFLICT (bucket_minute, worker_id, corpus, release_id, category, product, intent, reason_code)
                        DO UPDATE SET
                            event_count = knowledge_gap_buckets.event_count + excluded.event_count,
                            updated_at = now()
                    """),
                        [
                            {
                                "bucket_minute": key[0],
                                "worker_id": self.worker_id,
                                "corpus": self.corpus,
                                "release_id": key[1],
                                "category": key[2],
                                "product": key[3],
                                "intent": key[4],
                                "reason_code": key[5],
                                "event_count": count,
                            }
                            for key, count in pending_gaps.items()
                        ],
                    )
                if pending_usage:
                    _insert_model_usage_events(conn, pending_usage)
            return True
        except SQLAlchemyError:
            # Re-queue counts on transient DB outage while keeping in-memory buffers bounded.
            with self._lock:
                for minute, data in pending.items():
                    target = self._buckets[minute]
                    for field in _NUMERIC_FIELDS:
                        target[field] += data[field]
                    target["request_ms_max"] = max(int(target["request_ms_max"]), int(data["request_ms_max"]))
                    target["db_wait_ms_max"] = max(float(target["db_wait_ms_max"]), float(data["db_wait_ms_max"]))
                for gap_key, count in pending_gaps.items():
                    self._gap_buckets[gap_key] += count
                self._trim_buckets_locked()
                remaining = max(0, _MAX_BUFFERED_USAGE_EVENTS - len(self._usage_events))
                if remaining and pending_usage:
                    self._usage_events = pending_usage[:remaining] + self._usage_events
                    self._dropped_usage_events += max(0, len(pending_usage) - remaining)
                elif pending_usage:
                    self._dropped_usage_events += len(pending_usage)
            return False


def cleanup_observability(
    conn: Connection,
    *,
    retain_minutes: int = 1440,
    gap_retain_minutes: int = 10_080,
    max_usage_rows: int = 10_000,
    max_feedback_rows: int = 10_000,
) -> None:
    if not conn.execute(text("SELECT pg_try_advisory_xact_lock(7260336)")).scalar_one():
        return
    now_minute = int(datetime.now(UTC).timestamp() // 60)
    conn.execute(text("DELETE FROM telemetry_buckets WHERE bucket_minute < :cutoff"), {"cutoff": now_minute - retain_minutes})
    conn.execute(text("DELETE FROM knowledge_gap_buckets WHERE bucket_minute < :cutoff"), {"cutoff": now_minute - gap_retain_minutes})
    conn.execute(
        text("""
        DELETE FROM model_usage_events WHERE id IN (
            SELECT id FROM model_usage_events ORDER BY recorded_at DESC, id DESC OFFSET :limit
        )
    """),
        {"limit": max_usage_rows},
    )
    conn.execute(text("DELETE FROM answer_feedback_tokens WHERE expires_at <= now()"))
    conn.execute(
        text("""
        DELETE FROM answer_feedback_tokens WHERE token_id IN (
            SELECT token_id FROM answer_feedback_tokens ORDER BY created_at DESC, token_id DESC OFFSET :limit
        )
    """),
        {"limit": max_feedback_rows},
    )
    conn.execute(
        text("""
        DELETE FROM answer_feedback_events WHERE id IN (
            SELECT id FROM answer_feedback_events ORDER BY recorded_at DESC, id DESC OFFSET :limit
        )
    """),
        {"limit": max_feedback_rows},
    )


def _insert_model_usage_events(conn: Connection, rows: list[dict[str, object]]) -> None:
    # Only newly inserted events feed the totals. A buffered flush can safely retry the same IDs.
    conn.execute(
        text("""
        WITH incoming AS (
            SELECT * FROM jsonb_to_recordset(CAST(:events AS jsonb)) AS row(
                usage_event_id uuid, corpus text, operation_type text, call_type text,
                provider text, model_id text, usage_source text, calls_ok integer, calls_failed integer,
                retries integer, input_tokens bigint, output_tokens bigint, embedding_tokens bigint,
                speech_requests integer, audio_duration_ms bigint, duration_ms integer,
                unpriced_calls bigint, estimated_cost_usd numeric, request_id text
            )
        ), inserted AS (
            INSERT INTO model_usage_events (
                usage_event_id, corpus, operation_type, call_type, provider, model_id, usage_source,
                calls_ok, calls_failed, retries, input_tokens, output_tokens, embedding_tokens,
                speech_requests, audio_duration_ms, duration_ms, unpriced_calls, estimated_cost_usd, request_id
            )
            SELECT usage_event_id, corpus, operation_type, COALESCE(call_type, 'legacy'),
                provider, model_id, usage_source, calls_ok, calls_failed, retries, input_tokens,
                output_tokens, embedding_tokens, speech_requests, COALESCE(audio_duration_ms, 0), duration_ms,
                COALESCE(unpriced_calls, CASE WHEN usage_source = 'provider_reported' AND estimated_cost_usd IS NULL
                    THEN calls_ok + calls_failed ELSE 0 END),
                estimated_cost_usd, request_id
            FROM incoming
            ON CONFLICT (usage_event_id) DO NOTHING
            RETURNING *
        )
        INSERT INTO model_usage_totals (
            corpus, operation_type, call_type, provider, model_id, usage_source,
            calls_ok, calls_failed, retries, input_tokens, output_tokens, embedding_tokens,
            speech_requests, audio_duration_ms, duration_ms, unpriced_calls, estimated_cost_usd
        )
        SELECT corpus, operation_type, call_type, provider, model_id, usage_source,
            SUM(calls_ok), SUM(calls_failed), SUM(retries), SUM(input_tokens), SUM(output_tokens),
            SUM(embedding_tokens), SUM(speech_requests), SUM(audio_duration_ms), SUM(duration_ms),
            SUM(unpriced_calls), SUM(estimated_cost_usd)
        FROM inserted
        GROUP BY corpus, operation_type, call_type, provider, model_id, usage_source
        ORDER BY corpus, operation_type, call_type, provider, model_id, usage_source
        ON CONFLICT (corpus, operation_type, call_type, provider, model_id, usage_source) DO UPDATE SET
            calls_ok = model_usage_totals.calls_ok + excluded.calls_ok,
            calls_failed = model_usage_totals.calls_failed + excluded.calls_failed,
            retries = model_usage_totals.retries + excluded.retries,
            input_tokens = model_usage_totals.input_tokens + excluded.input_tokens,
            output_tokens = model_usage_totals.output_tokens + excluded.output_tokens,
            embedding_tokens = model_usage_totals.embedding_tokens + excluded.embedding_tokens,
            speech_requests = model_usage_totals.speech_requests + excluded.speech_requests,
            audio_duration_ms = model_usage_totals.audio_duration_ms + excluded.audio_duration_ms,
            duration_ms = model_usage_totals.duration_ms + excluded.duration_ms,
            unpriced_calls = model_usage_totals.unpriced_calls + excluded.unpriced_calls,
            estimated_cost_usd = CASE
                WHEN model_usage_totals.estimated_cost_usd IS NULL AND excluded.estimated_cost_usd IS NULL THEN NULL
                ELSE COALESCE(model_usage_totals.estimated_cost_usd, 0) + COALESCE(excluded.estimated_cost_usd, 0)
            END,
            updated_at = now()
        """),
        {"events": json.dumps(rows, default=str)},
    )


def record_model_usage(
    engine: Engine,
    *,
    corpus: str,
    operation_type: str,
    provider: str,
    model_id: str,
    usage_source: str,
    calls_ok: int,
    calls_failed: int,
    retries: int,
    input_tokens: int,
    output_tokens: int,
    embedding_tokens: int,
    speech_requests: int,
    duration_ms: int,
    estimated_cost_usd: str | Decimal | None,
    request_id: str | None = None,
    call_type: str = "legacy",
    audio_duration_ms: int = 0,
    unpriced_calls: int | None = None,
) -> bool:
    if calls_ok == 0 and calls_failed == 0:
        return True
    if operation_type not in _USAGE_OPERATIONS:
        logger.warning("Provider usage incomplete: unsupported operation type")
        return False
    try:
        with engine.begin() as conn:
            _insert_model_usage_events(
                conn,
                [{
                    "usage_event_id": uuid4().hex,
                    "corpus": corpus,
                    "operation_type": operation_type,
                    "call_type": call_type,
                    "provider": provider,
                    "model_id": model_id,
                    "usage_source": usage_source,
                    "calls_ok": calls_ok,
                    "calls_failed": calls_failed,
                    "retries": retries,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "embedding_tokens": embedding_tokens,
                    "speech_requests": speech_requests,
                    "audio_duration_ms": audio_duration_ms,
                    "duration_ms": duration_ms,
                    "unpriced_calls": unpriced_calls,
                    "estimated_cost_usd": estimated_cost_usd,
                    "request_id": request_id,
                }],
            )
        return True
    except SQLAlchemyError:
        logger.warning("Provider usage incomplete: database recording failed")
        return False


def telemetry_window(conn: Connection, corpus: str, minutes: int = 15) -> dict:
    cutoff = int(datetime.now(UTC).timestamp() // 60) - minutes
    row = (
        conn.execute(
            text("""
            SELECT
                COALESCE(SUM(requests_total), 0) AS requests_total,
                COALESCE(SUM(status_2xx), 0) AS status_2xx,
                COALESCE(SUM(status_4xx), 0) AS status_4xx,
                COALESCE(SUM(status_5xx), 0) AS status_5xx,
                COALESCE(SUM(status_429), 0) AS status_429,
                COALESCE(SUM(status_503), 0) AS status_503,
                COALESCE(SUM(answered_count), 0) AS answered_count,
                COALESCE(SUM(clarification_count), 0) AS clarification_count,
                COALESCE(SUM(abstained_count), 0) AS abstained_count,
                COALESCE(SUM(unavailable_count), 0) AS unavailable_count,
                COALESCE(SUM(sensitive_rejected_count), 0) AS sensitive_rejected_count,
                COALESCE(SUM(admission_rejected_count), 0) AS admission_rejected_count,
                COALESCE(SUM(admission_timeout_count), 0) AS admission_timeout_count,
                COALESCE(SUM(provider_failures), 0) AS provider_failures,
                COALESCE(SUM(provider_retries), 0) AS provider_retries,
                COALESCE(SUM(request_ms_sum), 0) AS request_ms_sum,
                COALESCE(MAX(request_ms_max), 0) AS request_ms_max,
                COALESCE(SUM(retrieval_ms_sum), 0) AS retrieval_ms_sum,
                COALESCE(SUM(rule_ms_sum), 0) AS rule_ms_sum,
                COALESCE(SUM(model_ms_sum), 0) AS model_ms_sum,
                COALESCE(SUM(db_checkout_count), 0) AS db_checkout_count,
                COALESCE(SUM(db_wait_ms_sum), 0) AS db_wait_ms_sum,
                COALESCE(MAX(db_wait_ms_max), 0) AS db_wait_ms_max,
                COALESCE(SUM(db_pool_timeouts), 0) AS db_pool_timeouts,
                COUNT(DISTINCT worker_id) AS reporting_workers
            FROM telemetry_buckets
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
        """),
            {"corpus": corpus, "cutoff": cutoff},
        )
        .mappings()
        .one()
    )
    p503 = int(
        conn.execute(
            text("""
            SELECT COALESCE(SUM(event_count), 0)
            FROM knowledge_gap_buckets
            WHERE corpus = :corpus
              AND bucket_minute >= :cutoff
              AND category = 'infrastructure_error'
              AND reason_code = 'provider_failure'
        """),
            {"corpus": corpus, "cutoff": cutoff},
        ).scalar_one()
    )
    total = int(row["requests_total"])
    checkouts = int(row["db_checkout_count"])
    s_5xx = int(row["status_5xx"])
    p_fail = int(row["provider_failures"])
    overlapping = min(s_5xx, p_fail, p503)
    independent_failures = max(0, p_fail - overlapping)
    return {
        "window_minutes": minutes,
        "scope": "deployment_aggregate",
        "reporting_workers": int(row["reporting_workers"]),
        "requests_total": total,
        "status_distribution": {
            "2xx": int(row["status_2xx"]),
            "4xx": int(row["status_4xx"]),
            "5xx": s_5xx,
            "429": int(row["status_429"]),
            "503": int(row["status_503"]),
        },
        "outcomes": {
            "answered": int(row["answered_count"]),
            "clarification": int(row["clarification_count"]),
            "abstained": int(row["abstained_count"]),
            "unavailable": int(row["unavailable_count"]),
            "sensitive_rejected": int(row["sensitive_rejected_count"]),
            "admission_rejected": int(row["admission_rejected_count"]),
            "admission_timeout": int(row["admission_timeout_count"]),
        },
        "provider": {
            "failures": p_fail,
            "overlapping_with_5xx": overlapping,
            "independent_failures": independent_failures,
            "retries": int(row["provider_retries"]),
            "avg_model_ms": round(float(row["model_ms_sum"]) / total, 2) if total else 0.0,
        },
        "latency": {
            "avg_request_ms": round(float(row["request_ms_sum"]) / total, 2) if total else 0.0,
            "max_request_ms": int(row["request_ms_max"]),
            "avg_retrieval_ms": round(float(row["retrieval_ms_sum"]) / total, 2) if total else 0.0,
            "avg_rule_ms": round(float(row["rule_ms_sum"]) / total, 2) if total else 0.0,
        },
        "database_pool": {
            "checkouts": checkouts,
            "avg_wait_ms": round(float(row["db_wait_ms_sum"]) / checkouts, 3) if checkouts else 0.0,
            "max_wait_ms": round(float(row["db_wait_ms_max"]), 3),
            "timeouts": int(row["db_pool_timeouts"]),
        },
    }


def model_usage_summary(
    conn: Connection,
    corpus: str,
    settings: Settings,
    *,
    dropped_usage_events: int = 0,
) -> dict:
    rows = (
        conn.execute(
            text("""
            SELECT
                operation_type,
                call_type,
                provider,
                model_id,
                usage_source,
                COALESCE(SUM(calls_ok), 0) AS calls_ok,
                COALESCE(SUM(calls_failed), 0) AS calls_failed,
                COALESCE(SUM(retries), 0) AS retries,
                COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(embedding_tokens), 0) AS embedding_tokens,
                COALESCE(SUM(speech_requests), 0) AS speech_requests,
                COALESCE(SUM(audio_duration_ms), 0) AS audio_duration_ms,
                COALESCE(SUM(unpriced_calls), 0) AS unpriced_calls,
                COALESCE(SUM(duration_ms), 0) AS duration_ms,
                SUM(estimated_cost_usd) AS estimated_cost_usd
            FROM model_usage_totals
            WHERE corpus = :corpus
            GROUP BY operation_type, call_type, provider, model_id, usage_source
            ORDER BY operation_type, call_type, provider, model_id, usage_source
        """),
            {"corpus": corpus},
        )
        .mappings()
        .all()
    )
    by_operation = [
        {
            "operation_type": r["operation_type"],
            "call_type": r["call_type"],
            "provider": r["provider"],
            "model_id": r["model_id"],
            "usage_source": r["usage_source"],
            "calls_ok": int(r["calls_ok"]),
            "calls_failed": int(r["calls_failed"]),
            "retries": int(r["retries"]),
            "input_tokens": int(r["input_tokens"]),
            "output_tokens": int(r["output_tokens"]),
            "embedding_tokens": int(r["embedding_tokens"]),
            "speech_requests": int(r["speech_requests"]),
            "audio_duration_ms": int(r["audio_duration_ms"]),
            "unpriced_calls": int(r["unpriced_calls"]),
            "duration_ms": int(r["duration_ms"]),
            "estimated_cost_usd": str(r["estimated_cost_usd"])
            if r["estimated_cost_usd"] is not None
            else None,
        }
        for r in rows
    ]
    provider_reported_cost = sum(
        (r["estimated_cost_usd"] for r in rows if r["usage_source"] == "provider_reported" and r["estimated_cost_usd"] is not None),
        Decimal("0"),
    )
    has_priced_provider_events = any(
        r["usage_source"] == "provider_reported" and r["estimated_cost_usd"] is not None for r in rows
    )
    unavailable_calls = sum(
        int(r["calls_ok"]) + int(r["calls_failed"])
        for r in rows
        if r["usage_source"] == "unavailable"
    )
    unpriced_provider_groups = sum(1 for r in rows if r["unpriced_calls"])
    unpriced_provider_calls = sum(int(r["unpriced_calls"]) for r in rows)
    ledger = (
        conn.execute(
            text("SELECT reserved_usd, spent_usd FROM model_budget_ledger WHERE corpus = :corpus"),
            {"corpus": corpus},
        )
        .mappings()
        .one_or_none()
    )
    spent_total = max(provider_reported_cost, Decimal(ledger["spent_usd"])) if ledger else provider_reported_cost
    reserved_total = Decimal(ledger["reserved_usd"]) if ledger else Decimal("0")
    remaining = (
        max(Decimal("0"), settings.model_spend_limit_usd - spent_total - reserved_total)
        if settings.model_spend_limit_usd is not None
        else None
    )
    return {
        "by_operation": by_operation,
        "estimated_provider_cost_usd": str(provider_reported_cost) if has_priced_provider_events else None,
        "spend_limit_usd": str(settings.model_spend_limit_usd)
        if settings.model_spend_limit_usd is not None
        else None,
        "budget_ledger": {
            "spent_usd": str(spent_total),
            "reserved_usd": str(reserved_total),
            "remaining_usd": str(remaining) if remaining is not None else None,
        },
        "spending_completeness": {
            "complete": dropped_usage_events == 0 and unavailable_calls == 0 and unpriced_provider_groups == 0,
            "dropped_usage_events": dropped_usage_events,
            "unavailable_usage_calls": unavailable_calls,
            "unpriced_provider_groups": unpriced_provider_groups,
            "unpriced_provider_calls": unpriced_provider_calls,
        },
    }


def corpus_operations_health(conn: Connection, corpus: str, active: str | None, settings: Settings) -> dict:
    now = datetime.now(UTC)
    poll_at = conn.execute(
        text("SELECT checked_at FROM worker_heartbeat WHERE corpus = :corpus"), {"corpus": corpus}
    ).scalar()
    poll_age = round((now - poll_at).total_seconds(), 1) if poll_at else None
    worker_status = (
        "missing"
        if poll_at is None
        else "stale"
        if poll_age > settings.worker_heartbeat_max_age_seconds
        else "healthy"
    )
    worker_health = {"status": worker_status, "last_poll": poll_at, "age_seconds": poll_age}

    last_job = (
        conn.execute(
            text("""
            SELECT id, scenario, trigger, state, created_at, started_at, finished_at, crawl_run, fatal_reason
            FROM refresh_jobs WHERE corpus = :corpus ORDER BY created_at DESC LIMIT 1
        """),
            {"corpus": corpus},
        )
        .mappings()
        .one_or_none()
    )
    clean_refresh_at = conn.execute(
        text("""
        SELECT MAX(j.finished_at)
        FROM refresh_jobs j
        WHERE j.corpus = :corpus AND j.state = 'complete'
          AND (
              j.crawl_run IS NULL OR NOT EXISTS (
                  SELECT 1 FROM crawl_attempts a
                  WHERE a.run_id = j.crawl_run AND a.kind = 'document' AND a.status IN ('failed', 'incomplete')
              )
          )
    """),
        {"corpus": corpus},
    ).scalar()

    latest_run_id = last_job["crawl_run"] if last_job else None
    crawl_failures = {"http_403": 0, "http_429": 0, "timeout": 0, "other_failed": 0, "excluded": 0, "incomplete": 0}
    if latest_run_id:
        attempt_rows = conn.execute(
            text("SELECT status, reason FROM crawl_attempts WHERE run_id = :run"),
            {"run": latest_run_id},
        ).all()
        for row in attempt_rows:
            reason = (row.reason or "").lower()
            if row.status == "excluded":
                crawl_failures["excluded"] += 1
            elif row.status == "incomplete":
                crawl_failures["incomplete"] += 1
            elif row.status == "failed":
                if "403" in reason:
                    crawl_failures["http_403"] += 1
                elif "429" in reason:
                    crawl_failures["http_429"] += 1
                elif "timed out" in reason or "timeout" in reason:
                    crawl_failures["timeout"] += 1
                else:
                    crawl_failures["other_failed"] += 1

    counts = (
        conn.execute(
            text("""
            SELECT
                COUNT(*) AS indexed_sources,
                COUNT(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM fresh_source_versions f WHERE f.id = v.id)) AS stale_sources,
                COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM source_quarantine q WHERE q.version_id = v.id)) AS quarantined_sources
            FROM release_members rm
            JOIN source_versions v ON v.id = rm.source_version_id
            WHERE rm.release_id = :active
        """),
            {"active": active},
        )
        .mappings()
        .one()
        if active
        else {"indexed_sources": 0, "stale_sources": 0, "quarantined_sources": 0}
    )
    pending_reviews = int(
        conn.execute(
            text("""
            SELECT COALESCE(SUM(CARDINALITY(l.required_reviews)), 0)
            FROM release_lifecycle l JOIN releases r ON r.id = l.release_id
            WHERE r.corpus = :corpus AND l.state IN ('pending_approval', 'quarantined')
        """),
            {"corpus": corpus},
        ).scalar_one()
    )

    indexed = int(counts["indexed_sources"])
    stale = int(counts["stale_sources"])
    quarantined = int(counts["quarantined_sources"])
    failed_attempts = (
        crawl_failures["http_403"]
        + crawl_failures["http_429"]
        + crawl_failures["timeout"]
        + crawl_failures["other_failed"]
        + crawl_failures["incomplete"]
    )
    if not active or indexed == 0 or (stale + quarantined >= indexed):
        corpus_status = "unhealthy"
    elif stale > 0 or quarantined > 0 or failed_attempts > 0 or (last_job and last_job["state"] == "failed"):
        corpus_status = "degraded"
    else:
        corpus_status = "healthy"

    corpus_health = {
        "status": corpus_status,
        "active_release": active,
        "indexed_sources": indexed,
        "stale_sources": stale,
        "quarantined_sources": quarantined,
        "failed_attempts": failed_attempts,
        "http_403_count": crawl_failures["http_403"],
        "http_429_count": crawl_failures["http_429"],
        "excluded_count": crawl_failures["excluded"],
        "pending_reviews": pending_reviews,
    }
    return {
        "worker_health": worker_health,
        "last_attempted_refresh": dict(last_job) if last_job else None,
        "last_clean_refresh": clean_refresh_at,
        "crawl_failures": crawl_failures,
        "corpus_health": corpus_health,
    }


def evaluate_alerts(
    conn: Connection,
    corpus: str,
    settings: Settings,
    health: dict,
    telemetry: dict,
    usage: dict,
    provider_ready: bool,
    *,
    dropped_metrics: dict[str, int | bool] | None = None,
) -> list[dict]:
    alerts: list[dict] = []
    now = datetime.now(UTC)

    wh = health["worker_health"]
    if wh["status"] == "missing":
        alerts.append(
            {
                "code": "worker_heartbeat_missing",
                "severity": "critical",
                "message": "Refresh worker heartbeat has never been recorded.",
                "metric_value": None,
                "threshold": settings.worker_heartbeat_max_age_seconds,
            }
        )
    elif wh["status"] == "stale":
        severity = (
            "critical"
            if (wh["age_seconds"] or 0) > settings.worker_heartbeat_max_age_seconds * 2
            else "warning"
        )
        alerts.append(
            {
                "code": "worker_heartbeat_stale",
                "severity": severity,
                "message": "Refresh worker heartbeat exceeds configured polling interval.",
                "metric_value": wh["age_seconds"],
                "threshold": settings.worker_heartbeat_max_age_seconds,
            }
        )

    last_job = health["last_attempted_refresh"]
    if last_job and last_job["state"] == "failed":
        alerts.append(
            {
                "code": "refresh_failed",
                "severity": "critical",
                "message": "Latest knowledge refresh job failed.",
                "metric_value": last_job.get("fatal_reason") or "failed",
                "threshold": "complete",
            }
        )
    clean_at = health["last_clean_refresh"]
    if clean_at is not None and (now - clean_at).total_seconds() > settings.refresh_max_age_seconds:
        alerts.append(
            {
                "code": "refresh_overdue",
                "severity": "critical",
                "message": "Last clean knowledge refresh exceeds the maximum freshness age.",
                "metric_value": round((now - clean_at).total_seconds(), 1),
                "threshold": settings.refresh_max_age_seconds,
            }
        )
    ch = health["corpus_health"]
    if ch["status"] in {"degraded", "unhealthy"}:
        alerts.append(
            {
                "code": "corpus_health_" + ch["status"],
                "severity": "critical" if ch["status"] == "unhealthy" else "warning",
                "message": "Active corpus has stale, quarantined, or inaccessible sources.",
                "metric_value": {
                    "stale": ch["stale_sources"],
                    "quarantined": ch["quarantined_sources"],
                    "failed_attempts": ch["failed_attempts"],
                    "http_403": ch["http_403_count"],
                },
                "threshold": 0,
            }
        )

    if not provider_ready:
        alerts.append(
            {
                "code": "provider_unavailable",
                "severity": "critical",
                "message": "Configured model provider is unavailable or misconfigured.",
                "metric_value": settings.provider_mode,
                "threshold": "ready",
            }
        )

    reqs = telemetry["requests_total"]
    if "independent_failures" in telemetry["provider"]:
        err_count = telemetry["status_distribution"]["5xx"] + telemetry["provider"]["independent_failures"]
    else:
        err_count = max(telemetry["status_distribution"]["5xx"], telemetry["provider"]["failures"])
    if reqs >= 10 and (err_count / reqs) > settings.alert_error_rate_threshold:
        alerts.append(
            {
                "code": "elevated_error_rate",
                "severity": "critical" if (err_count / reqs) >= 0.25 else "warning",
                "message": "Sustained request or provider error rate exceeds threshold.",
                "metric_value": round(err_count / reqs, 4),
                "threshold": settings.alert_error_rate_threshold,
            }
        )

    pool = telemetry["database_pool"]
    if pool["timeouts"] > 0:
        alerts.append(
            {
                "code": "database_pool_exhausted",
                "severity": "critical",
                "message": "Database connection pool experienced checkout timeouts.",
                "metric_value": pool["timeouts"],
                "threshold": 0,
            }
        )

    if settings.model_spend_limit_usd is not None and settings.model_spend_limit_usd > 0:
        spent_str = usage.get("estimated_provider_cost_usd")
        if spent_str is not None:
            spent = Decimal(spent_str)
            ratio = float(spent / settings.model_spend_limit_usd)
            if ratio >= 0.8:
                alerts.append(
                    {
                        "code": "model_spend_approaching_limit",
                        "severity": "critical" if ratio >= 1.0 else "warning",
                        "message": "Estimated provider spend is approaching or exceeding configured limit.",
                        "metric_value": str(spent),
                        "threshold": str(settings.model_spend_limit_usd),
                    }
                )

    if dropped_metrics and dropped_metrics.get("telemetry_incomplete"):
        alerts.append(
            {
                "code": "telemetry_incomplete",
                "severity": "warning",
                "message": "In-memory telemetry buffers overflowed or usage events were dropped.",
                "metric_value": dropped_metrics,
                "threshold": 0,
            }
        )

    return alerts
