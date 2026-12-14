import logging
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import Settings
from app.db import database_engine
from app.gaps import issue_feedback_token, record_feedback
from app.main import QUERY_PATH, create_app
from app.observability import (
    TelemetryCollector,
    cleanup_observability,
    evaluate_alerts,
    model_usage_summary,
    record_model_usage,
)
from app.search import corpus_release

OPERATORS = {role: f"gap-test-{role}-" * 4 for role in ("monitor", "refresh", "review", "publish")}


def _reset_gap_tables(engine, corpus="local"):
    with engine.begin() as conn:
        for table in (
            "telemetry_buckets",
            "knowledge_gap_buckets",
            "answer_feedback_events",
            "answer_feedback_tokens",
        ):
            conn.execute(text(f"DELETE FROM {table} WHERE corpus = :c"), {"c": corpus})


def test_gap_categorization_distinguishes_gaps_from_clarifications_refusals_and_infra(caplog):
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        admin_role_tokens=OPERATORS,
        gap_privacy_min_count=1,
    )
    engine = database_engine(settings)
    try:
        _reset_gap_tables(engine, "local")
        sensitive_marker = "ABCDE9876Z"
        app = create_app(settings)
        caplog.set_level(logging.INFO, logger="uvicorn.error")

        with TestClient(app) as client:
            # 1. Ordinary clarification (missing non-sensitive fields + ambiguous product)
            r_param = client.post(
                QUERY_PATH,
                json={
                    "query": "Am I eligible for Juniper Savings?",
                    "assessment": {"branch": "urban", "channel": "online", "monthly_balance": "5000"},
                },
            )
            assert r_param.status_code == 200 and r_param.json()["status"] == "clarification"

            r_ambig = client.post(QUERY_PATH, json={"query": "Am I eligible?"})
            assert r_ambig.status_code == 200 and r_ambig.json()["status"] == "clarification"

            # 2. Out-of-scope domain vs genuine insufficient_evidence vs genuine missing_source
            r_oos = client.post(
                QUERY_PATH, json={"query": "What is the overdraft interest rate for Maple Savings?"}
            )
            assert r_oos.status_code == 200 and r_oos.json()["status"] == "abstained"

            r_insuff = client.post(
                QUERY_PATH, json={"query": "What are the safe deposit locker fees for Maple Savings?"}
            )
            assert r_insuff.status_code == 200 and r_insuff.json()["status"] == "abstained"

            r_missing_src = client.post(
                QUERY_PATH, json={"query": "What is cryptocurrency custody?"}
            )
            assert r_missing_src.status_code == 200 and r_missing_src.json()["status"] == "abstained"

            # 3. Sensitive input refusal
            r_sens = client.post(QUERY_PATH, json={"query": f"My PAN is {sensitive_marker}"})
            assert r_sens.status_code == 422

        # 4. Simulated provider timeout -> infrastructure_error (distinct from missing_source)
        timeout_settings = Settings(
            retrieval_profile="g4-local",
            provider_mode="fixture",
            admin_role_tokens=OPERATORS,
            simulated_test_provider=True,
            simulated_provider_timeout=True,
            gap_privacy_min_count=1,
        )
        with TestClient(create_app(timeout_settings)) as t_client:
            r_tout = t_client.post(
                QUERY_PATH, json={"query": "What is the monthly minimum balance for Maple Savings?"}
            )
            assert r_tout.status_code == 503

        # Inspect authenticated admin endpoint and verify RBAC + separation
        with TestClient(app) as admin_client:
            assert admin_client.get("/api/v1/admin/gaps").status_code == 401
            headers = {"Authorization": "Bearer " + OPERATORS["monitor"]}
            gaps_resp = admin_client.get("/api/v1/admin/gaps", headers=headers)
            assert gaps_resp.status_code == 200
            data = gaps_resp.json()

            assert data["measurement_scope"] == "fixture"
            assert data["interactions"]["total_eligible_interactions"] == 5
            assert data["interactions"]["clarification"] == 2
            assert data["interactions"]["abstained"] == 3
            # Only missing_source + insufficient_evidence count as genuine_knowledge_gaps
            assert data["interactions"]["genuine_knowledge_gaps"] == 2
            cats = {row["category"]: row for row in data["categories"]}
            assert cats["missing_source"]["count"] == 1 and cats["missing_source"]["is_genuine_gap"]
            assert cats["insufficient_evidence"]["count"] == 1 and cats["insufficient_evidence"]["is_genuine_gap"]
            assert cats["out_of_scope"]["count"] == 1 and not cats["out_of_scope"]["is_genuine_gap"]
            assert cats["missing_parameters"]["count"] == 1 and not cats["missing_parameters"]["is_genuine_gap"]
            assert cats["ambiguous_intent"]["count"] == 1 and not cats["ambiguous_intent"]["is_genuine_gap"]
            assert cats["sensitive_input"]["count"] == 1 and not cats["sensitive_input"]["is_genuine_gap"]
            assert cats["infrastructure_error"]["count"] == 1 and not cats["infrastructure_error"]["is_genuine_gap"]
            assert data["advisory_workflow"]["auto_apply_permitted"] is False
            assert data["advisory_workflow"]["items"][0]["product"] == "maple savings"

            # Verify approved corpus remains strictly separated from fixture measurements
            sep = admin_client.get("/api/v1/admin/gaps?corpus=approved", headers=headers).json()
            assert sep["measurement_scope"] == "approved_corpus"
            assert sep["interactions"]["total_eligible_interactions"] == 0

        # Ensure sensitive query & text never leaked into logs or gap table
        logs_text = "\n".join(rec.getMessage() for rec in caplog.records)
        assert sensitive_marker not in logs_text
        assert "locker fees" not in logs_text
    finally:
        engine.dispose()


def test_customer_feedback_security_denominators_and_cross_worker_aggregation():
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        admin_role_tokens=OPERATORS,
        gap_privacy_min_count=3,
    )
    engine = database_engine(settings)
    try:
        _reset_gap_tables(engine, "local")
        with engine.connect() as conn:
            before_release = corpus_release(conn, "local")
            before_items = conn.execute(
                text("SELECT count(*) FROM knowledge_items WHERE release_id = :r"), {"r": before_release}
            ).scalar_one()

        # Verify cross-worker gap aggregation across two independent collectors
        w1 = TelemetryCollector(engine, "local", flush_seconds=60.0)
        w2 = TelemetryCollector(engine, "local", flush_seconds=60.0)
        w1.record_gap(
            release_id=before_release,
            category="missing_source",
            product="maple savings",
            intent="information",
            reason_code="missing_source",
        )
        w2.record_gap(
            release_id=before_release,
            category="missing_source",
            product="juniper savings",
            intent="information",
            reason_code="missing_source",
        )
        assert w1.flush() and w2.flush()

        app = create_app(settings)
        with TestClient(app) as client:
            headers = {"Authorization": "Bearer " + OPERATORS["monitor"]}
            q1 = client.post(
                QUERY_PATH, json={"query": "What is the monthly minimum balance for Maple Savings?"}
            ).json()
            q2 = client.post(
                QUERY_PATH, json={"query": "What is the monthly minimum balance for Juniper Savings?"}
            ).json()
            # Unrated completed answer -> must NOT inflate helpful_rate denominator
            q3 = client.post(
                QUERY_PATH, json={"query": "What is the monthly minimum balance for Willow Savings?"}
            ).json()
            assert q1["answer_ref"] and q2["answer_ref"] and q3["answer_ref"]

            # 1. Valid helpful feedback
            ok1 = client.post(
                "/api/v1/feedback",
                json={
                    "session_id": q1["session_id"],
                    "answer_ref": q1["answer_ref"],
                    "rating": "helpful",
                    "reason": "none",
                },
            )
            assert ok1.status_code == 201

            # 2. Duplicate / replay blocked
            dup = client.post(
                "/api/v1/feedback",
                json={
                    "session_id": q1["session_id"],
                    "answer_ref": q1["answer_ref"],
                    "rating": "helpful",
                    "reason": "none",
                },
            )
            assert dup.status_code == 409 and dup.json()["error"]["code"] == "feedback_duplicate"

            # 3. Cross-session manipulation blocked
            cross = client.post(
                "/api/v1/feedback",
                json={
                    "session_id": str(uuid4()),
                    "answer_ref": q2["answer_ref"],
                    "rating": "not_helpful",
                    "reason": "outdated_information",
                },
            )
            assert cross.status_code == 403 and cross.json()["error"]["code"] == "feedback_forbidden"

            # 4. Nonexistent reference blocked & free-text rejected
            missing = client.post(
                "/api/v1/feedback",
                json={
                    "session_id": q2["session_id"],
                    "answer_ref": str(uuid4()),
                    "rating": "helpful",
                },
            )
            assert missing.status_code == 404
            freetext = client.post(
                "/api/v1/feedback",
                json={
                    "session_id": q2["session_id"],
                    "answer_ref": q2["answer_ref"],
                    "rating": "helpful",
                    "comment": "free text not allowed",
                },
            )
            assert freetext.status_code == 422
            bad_combo = client.post(
                "/api/v1/feedback",
                json={
                    "session_id": q2["session_id"],
                    "answer_ref": q2["answer_ref"],
                    "rating": "helpful",
                    "reason": "outdated_information",
                },
            )
            assert bad_combo.status_code == 422

            # 5. Legitimate negative feedback with predefined reason
            neg = client.post(
                "/api/v1/feedback",
                json={
                    "session_id": q2["session_id"],
                    "answer_ref": q2["answer_ref"],
                    "rating": "not_helpful",
                    "reason": "outdated_information",
                },
            )
            assert neg.status_code == 201

            # 6. Admin analytics checks denominators & small-cell privacy suppression (min_count=3)
            assert client.get("/api/v1/admin/feedback").status_code == 401
            client.app.state.telemetry.flush()
            fb = client.get("/api/v1/admin/feedback", headers=headers).json()
            assert fb["authoritative"] is False
            assert fb["completed_answers"] >= 3
            assert fb["feedback_submitted"] == 2
            assert fb["helpful_count"] == 1 and fb["not_helpful_count"] == 1
            # Must use submitted feedback (1/2 = 0.5), never completed_answers (1/3 = 0.3333)
            assert fb["helpful_rate"] == 0.5
            # Small product cells (<3) aggregated into privacy bucket
            assert all(row["product"] == "aggregated_small_groups" for row in fb["by_product"])

            gaps = client.get("/api/v1/admin/gaps", headers=headers).json()
            assert all(row["product"] == "aggregated_small_groups" for row in gaps["product_gaps"])

        with engine.connect() as conn:
            assert corpus_release(conn, "local") == before_release
            after_items = conn.execute(
                text("SELECT count(*) FROM knowledge_items WHERE release_id = :r"), {"r": before_release}
            ).scalar_one()
            assert after_items == before_items
    finally:
        engine.dispose()


def test_package_b_safety_bounds_spend_retention_and_no_double_counting():
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        alert_error_rate_threshold=0.05,
        model_spend_limit_usd=Decimal("10.00"),
    )
    engine = database_engine(settings)
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM model_usage_events WHERE corpus='approved'"))
            conn.execute(text("DELETE FROM model_usage_totals WHERE corpus='approved'"))

        # 1. Prolonged outage bounds in-memory TelemetryCollector buffers
        collector = TelemetryCollector(engine, "local", flush_seconds=60.0)
        base_dt = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
        for idx in range(150):
            ts = datetime.fromtimestamp(base_dt.timestamp() + idx * 60, tz=UTC)
            with patch("app.observability.datetime") as mock_dt:
                mock_dt.now.return_value = ts
                collector.record_request(status=503, outcome="unavailable", latency_ms=10.0)
        assert len(collector._buckets) <= 120
        assert collector._dropped_buckets == 30

        # 2. Cumulative spend survives model_usage_events retention cleanup
        for _ in range(3):
            record_model_usage(
                engine,
                corpus="approved",
                operation_type="customer_interaction",
                provider="openai",
                model_id="test-gen",
                usage_source="provider_reported",
                calls_ok=1,
                calls_failed=0,
                retries=0,
                input_tokens=1000,
                output_tokens=500,
                embedding_tokens=0,
                speech_requests=0,
                duration_ms=50,
                estimated_cost_usd="3.000000",
            )
        with engine.begin() as conn:
            cleanup_observability(conn, max_usage_rows=1)
            retained_rows = conn.execute(
                text("SELECT count(*) FROM model_usage_events WHERE corpus='approved'")
            ).scalar_one()
            assert retained_rows == 1
            usage = model_usage_summary(conn, "approved", settings)
            assert Decimal(usage["estimated_provider_cost_usd"]) == Decimal("9.000000")
            assert usage["spending_completeness"]["complete"] is True
            incomplete_usage = model_usage_summary(conn, "approved", settings, dropped_usage_events=2)
            assert incomplete_usage["spending_completeness"]["complete"] is False
            assert incomplete_usage["spending_completeness"]["dropped_usage_events"] == 2

        # 3. Single 503 provider failure is not double-counted as 2/20 = 10% error rate
        health = {
            "worker_health": {"status": "healthy", "last_poll": datetime.now(UTC), "age_seconds": 1.0},
            "last_attempted_refresh": {"state": "complete"},
            "last_clean_refresh": datetime.now(UTC),
            "corpus_health": {
                "status": "healthy",
                "stale_sources": 0,
                "quarantined_sources": 0,
                "failed_attempts": 0,
                "http_403_count": 0,
            },
        }
        one_fail_tel = {
            "requests_total": 20,
            "status_distribution": {"5xx": 1},
            "provider": {"failures": 1},
            "database_pool": {"timeouts": 0},
        }
        alerts_single = evaluate_alerts(engine.connect(), "approved", settings, health, one_fail_tel, usage, True)
        codes_single = {a["code"] for a in alerts_single}
        assert "model_spend_approaching_limit" in codes_single
        assert "elevated_error_rate" not in codes_single

        two_fail_tel = {
            "requests_total": 20,
            "status_distribution": {"5xx": 2},
            "provider": {"failures": 2},
            "database_pool": {"timeouts": 0},
        }
        alerts_double = evaluate_alerts(
            engine.connect(),
            "approved",
            settings,
            health,
            two_fail_tel,
            usage,
            True,
            dropped_metrics=collector.dropped_metrics(),
        )
        assert any(a["code"] == "elevated_error_rate" and a["metric_value"] == 0.1 for a in alerts_double)
        assert any(a["code"] == "telemetry_incomplete" for a in alerts_double)

        # 4. Overlapping vs independent 5xx and provider failures + partial outcome denominator
        indep_tel = {
            "requests_total": 20,
            "status_distribution": {"5xx": 1},
            "provider": {"failures": 1, "independent_failures": 1},
            "database_pool": {"timeouts": 0},
        }
        alerts_indep = evaluate_alerts(engine.connect(), "approved", settings, health, indep_tel, usage, True)
        assert any(a["code"] == "elevated_error_rate" and a["metric_value"] == 0.1 for a in alerts_indep)

        partial_collector = TelemetryCollector(engine, "local", flush_seconds=60.0)
        now_min = int(datetime.now(UTC).timestamp() // 60)
        partial_collector.record_request(status=200, outcome="partial", latency_ms=5.0)
        assert partial_collector._buckets[now_min]["answered_count"] == 1
    finally:
        engine.dispose()


def test_bounded_feedback_and_gap_retention():
    settings = Settings(retrieval_profile="g4-local", provider_mode="fixture")
    engine = database_engine(settings)
    try:
        _reset_gap_tables(engine, "local")
        now_minute = int(datetime.now(UTC).timestamp() // 60)
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO knowledge_gap_buckets (
                    bucket_minute, worker_id, corpus, release_id, category, product, intent, reason_code, event_count
                ) VALUES (:old_min, 'w1', 'local', 'none', 'missing_source', 'unknown', 'unknown', 'missing_source', 5)
            """),
                {"old_min": now_minute - 20_000},
            )
            sess = uuid4()
            for idx in range(4):
                tok = issue_feedback_token(
                    conn,
                    session_id=sess,
                    corpus="local",
                    release_id="rel-1",
                    product="maple savings",
                    intent="information",
                    status="answered",
                )
                if idx < 3:
                    conn.execute(
                        text("""
                        INSERT INTO answer_feedback_events (
                            token_id, corpus, release_id, product, intent, rating, reason, bucket_minute
                        ) VALUES (:t, 'local', 'rel-1', 'maple savings', 'information', 'helpful', 'none', :m)
                    """),
                        {"t": tok, "m": now_minute},
                    )
            cleanup_observability(conn, max_feedback_rows=2)
            assert (
                conn.execute(
                    text("SELECT count(*) FROM knowledge_gap_buckets WHERE bucket_minute < :c"),
                    {"c": now_minute - 10_080},
                ).scalar_one()
                == 0
            )
            assert conn.execute(text("SELECT count(*) FROM answer_feedback_tokens")).scalar_one() <= 2
            assert conn.execute(text("SELECT count(*) FROM answer_feedback_events")).scalar_one() <= 2

        # Verify record_feedback handles expired tokens cleanly when simulated directly
        with engine.begin() as conn:
            expired_id = uuid4()
            sess_id = uuid4()
            conn.execute(
                text("""
                INSERT INTO answer_feedback_tokens (
                    token_id, session_id, corpus, release_id, product, intent, response_status, expires_at
                ) VALUES (:t, :s, 'local', 'rel-1', 'maple savings', 'information', 'answered', now() - INTERVAL '1 minute')
            """),
                {"t": expired_id, "s": sess_id},
            )
        code, code_name, _ = record_feedback(
            engine,
            corpus="local",
            session_id=sess_id,
            answer_ref=expired_id,
            rating="helpful",
            reason="none",
        )
        assert code == 410 and code_name == "feedback_expired"
    finally:
        engine.dispose()
