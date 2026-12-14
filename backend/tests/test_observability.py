import json
import logging
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.db import database_engine
from app.main import QUERY_PATH, create_app
from app.model_adapters import ModelAdapter
from app.observability import (
    TelemetryCollector,
    corpus_operations_health,
    evaluate_alerts,
    model_usage_summary,
    record_model_usage,
    telemetry_window,
)

OPERATORS = {role: f"obs-test-{role}-" * 4 for role in ("monitor", "refresh", "review", "publish")}


def test_request_observability_aggregates_across_workers_and_redacts_logs(caplog):
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        admin_role_tokens=OPERATORS,
        simulated_test_provider=True,
        simulated_provider_latency_ms=5,
    )
    engine = database_engine(settings)
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM telemetry_buckets WHERE corpus='local'"))

        # Simulate two separate backend worker processes reporting into telemetry_buckets
        worker_a = TelemetryCollector(engine, "local", flush_seconds=60.0)
        worker_b = TelemetryCollector(engine, "local", flush_seconds=60.0)
        worker_a.record_request(status=200, outcome="answered", latency_ms=25.0, retrieval_ms=8.0, model_ms=5.0)
        worker_b.record_request(status=200, outcome="answered", latency_ms=35.0, rule_ms=11.0)
        worker_a.record_db_checkout(1.5)
        worker_b.record_db_checkout(2.5)
        assert worker_a.flush() and worker_b.flush()

        app = create_app(settings)
        caplog.set_level(logging.INFO, logger="uvicorn.error")
        sensitive_marker = "ABCDE1234F"
        secret_question = "What is the monthly minimum balance for Maple Savings?"
        with TestClient(app) as client:
            r1 = client.post(QUERY_PATH, json={"query": secret_question})
            assert r1.status_code == 200 and r1.headers.get("X-Request-ID")
            r2 = client.post(
                QUERY_PATH,
                json={
                    "query": "Am I eligible for Juniper Savings?",
                    "assessment": {"branch": "urban", "channel": "online", "monthly_balance": "5000"},
                },
            )
            assert r2.status_code == 200 and r2.json()["status"] == "clarification"
            r3 = client.post(QUERY_PATH, json={"query": "What is the overdraft interest rate for Maple Savings?"})
            assert r3.status_code == 200 and r3.json()["status"] == "abstained"
            r4 = client.post(QUERY_PATH, json={"query": f"My PAN is {sensitive_marker}"})
            assert r4.status_code == 422 and r4.json()["error"]["code"] == "sensitive_input"

        with engine.connect() as conn:
            summary = telemetry_window(conn, "local", minutes=15)
        assert summary["scope"] == "deployment_aggregate"
        assert summary["reporting_workers"] >= 2
        assert summary["requests_total"] >= 6
        assert summary["outcomes"]["answered"] >= 3
        assert summary["outcomes"]["clarification"] >= 1
        assert summary["outcomes"]["abstained"] >= 1
        assert summary["outcomes"]["sensitive_rejected"] >= 1
        assert summary["database_pool"]["checkouts"] >= 2
        assert summary["latency"]["avg_request_ms"] > 0

        combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
        assert sensitive_marker not in combined_logs
        assert secret_question not in combined_logs
        assert OPERATORS["monitor"] not in combined_logs
    finally:
        engine.dispose()


def test_knowledge_operations_monitoring_corpus_health_and_alerts():
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        admin_role_tokens=OPERATORS,
        worker_heartbeat_max_age_seconds=60,
        refresh_max_age_seconds=3600,
        alert_error_rate_threshold=0.05,
        model_spend_limit_usd=Decimal("10.00"),
    )
    engine = database_engine(settings)
    try:
        app = create_app(settings)
        with TestClient(app) as client:
            assert client.get("/api/v1/admin/alerts").status_code == 401
            headers = {"Authorization": "Bearer " + OPERATORS["monitor"]}
            res = client.get("/api/v1/admin/status", headers=headers)
            assert res.status_code == 200
            data = res.json()
            for key in (
                "worker_health",
                "last_attempted_refresh",
                "last_clean_refresh",
                "crawl_failures",
                "corpus_health",
                "telemetry",
                "model_usage",
                "alerts",
            ):
                assert key in data

        # Seed stale heartbeat, failed HTTP 403 crawl attempt, failed job, and spend near limit
        run_id = uuid4()
        job_id = uuid4()
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO worker_heartbeat(corpus, checked_at) VALUES ('local', now() - INTERVAL '10 minutes')
                ON CONFLICT(corpus) DO UPDATE SET checked_at = excluded.checked_at
            """)
            )
            conn.execute(
                text("INSERT INTO crawl_runs(id, corpus, manifest_hash) VALUES (:r, 'local', :h)"),
                {"r": run_id, "h": "a" * 64},
            )
            conn.execute(
                text("""
                INSERT INTO crawl_attempts(run_id, original_url, canonical_url, kind, status, reason)
                VALUES (:r, 'https://obs.example.invalid/blocked', 'https://obs.example.invalid/blocked', 'document', 'failed', 'HTTP 403')
            """),
                {"r": run_id},
            )
            conn.execute(
                text("""
                INSERT INTO refresh_jobs(id, scenario, trigger, state, corpus, crawl_run, fatal_reason)
                VALUES (:id, 'inventory', 'scheduled', 'failed', 'local', :r, 'CrawlError')
            """),
                {"id": job_id, "r": run_id},
            )
            conn.execute(
                text("DELETE FROM model_usage_events WHERE corpus='local'")
            )
            conn.execute(
                text("DELETE FROM model_usage_totals WHERE corpus='local'")
            )
        record_model_usage(
            engine,
            corpus="local",
            operation_type="customer_interaction",
            provider="openai",
            model_id="test-gen",
            usage_source="provider_reported",
            calls_ok=10,
            calls_failed=0,
            retries=0,
            input_tokens=1000,
            output_tokens=500,
            embedding_tokens=0,
            speech_requests=0,
            duration_ms=200,
            estimated_cost_usd="8.500000",
        )

        with engine.connect() as conn:
            from app.search import corpus_release

            active = corpus_release(conn, "local")
            health = corpus_operations_health(conn, "local", active, settings)
            assert health["worker_health"]["status"] == "stale"
            assert health["crawl_failures"]["http_403"] >= 1
            assert health["corpus_health"]["status"] == "degraded"
            assert health["last_attempted_refresh"]["state"] == "failed"

            synthetic_tel = {
                "requests_total": 20,
                "status_distribution": {"5xx": 4},
                "provider": {"failures": 1},
                "database_pool": {"timeouts": 1},
            }
            usage = model_usage_summary(conn, "local", settings)
            alerts = evaluate_alerts(conn, "local", settings, health, synthetic_tel, usage, provider_ready=False)
            codes = {a["code"] for a in alerts}
            assert {
                "worker_heartbeat_stale",
                "refresh_failed",
                "corpus_health_degraded",
                "provider_unavailable",
                "elevated_error_rate",
                "database_pool_exhausted",
                "model_spend_approaching_limit",
            }.issubset(codes)

        with TestClient(app) as client:
            headers = {"Authorization": "Bearer " + OPERATORS["monitor"]}
            alert_resp = client.get("/api/v1/admin/alerts", headers=headers)
            assert alert_resp.status_code == 200
            body = alert_resp.json()
            assert body["corpus_health"]["status"] == "degraded"
            assert any(a["code"] == "refresh_failed" for a in body["alerts"])
    finally:
        engine.dispose()


def test_model_usage_accounting_separates_operations_and_usage_sources():
    settings = Settings(
        retrieval_profile="g4-approved",
        provider_mode="live",
        provider="openai",
        allow_provider_calls=True,
        embedding_model="test-embed",
        generation_model="test-gen",
        embedding_dimensions=3,
        openai_api_key="synthetic-test-key",
        cost_input_per_million_usd=Decimal("1.00"),
        cost_output_per_million_usd=Decimal("2.00"),
        cost_embedding_per_million_usd=Decimal("0.50"),
    )
    engine = database_engine(Settings())
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM model_usage_events WHERE corpus='approved'"))
            conn.execute(text("DELETE FROM model_usage_totals WHERE corpus='approved'"))

        fake_usage = Mock(input_tokens=1000, output_tokens=500)
        fake_resp = Mock(output_text='{"evidence_ids":["1"]}', usage=fake_usage)
        with patch("app.model_adapters.OpenAI") as sdk:
            sdk.return_value.responses.create.return_value = fake_resp
            adapter = ModelAdapter(settings)
            selected = adapter.select_evidence("Balance?", [{"id": "1", "excerpt": "INR 1000"}])
            assert selected == ["1"]
            adapter.log_usage(engine=engine, corpus="approved", operation_type="customer_interaction")

        # Separate ingestion usage without provider-reported usage object -> usage_source='unavailable'
        no_usage_resp = Mock(output_text='{"definitions":[]}', usage=None)
        with patch("app.model_adapters.OpenAI") as sdk:
            sdk.return_value.responses.create.return_value = no_usage_resp
            adapter2 = ModelAdapter(settings)
            adapter2.complete("Extract", {"source": "test"})
            adapter2.log_usage(engine=engine, corpus="approved", operation_type="initial_ingestion")

        with engine.connect() as conn:
            summary = model_usage_summary(conn, "approved", settings)
        by_op = {(row["operation_type"], row["usage_source"]): row for row in summary["by_operation"]}
        assert ("customer_interaction", "provider_reported") in by_op
        cust = by_op[("customer_interaction", "provider_reported")]
        assert cust["input_tokens"] == 1000 and cust["output_tokens"] == 500
        assert Decimal(cust["estimated_cost_usd"]) == Decimal("0.002000")
        assert ("initial_ingestion", "unavailable") in by_op
    finally:
        engine.dispose()


def test_temporary_db_outage_and_recovery_preserves_safety(monkeypatch):
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        admin_role_tokens=OPERATORS,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer " + OPERATORS["monitor"]}
        assert client.get("/readyz").status_code == 200

        # Simulate transient database outage
        def fail_connect(*args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

        with monkeypatch.context() as m:
            m.setattr("app.main.database_engine", lambda s: database_engine(s))
            # Patch connect on the app's engine indirectly via ServingFence / engine failure
            with patch("sqlalchemy.engine.base.Engine.connect", side_effect=fail_connect):
                assert client.get("/readyz").status_code == 503
                q_fail = client.post(QUERY_PATH, json={"query": "What is the minimum balance?"})
                assert q_fail.status_code == 503 and q_fail.json()["status"] == "unavailable"
                a_fail = client.get("/api/v1/admin/alerts", headers=headers)
                assert a_fail.status_code == 503
                assert a_fail.json()["alerts"][0]["code"] == "database_unhealthy"

        # Immediate recovery once DB connectivity returns
        assert client.get("/readyz").status_code == 200
        q_ok = client.post(QUERY_PATH, json={"query": "What is the monthly minimum balance for Maple Savings?"})
        assert q_ok.status_code == 200 and q_ok.json()["status"] == "answered"
