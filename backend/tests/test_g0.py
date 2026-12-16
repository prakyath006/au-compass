import logging
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.config import Settings
from app.db import database_engine
from app.ingestion import ingest
from app.main import create_app

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic"


@pytest.fixture(scope="module")
def settings():
    return Settings(provider_mode="fixture", retrieval_profile="g0")


@pytest.fixture(scope="module")
def engine(settings):
    engine = database_engine(settings)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def test_initial_release_is_idempotent_and_sealed(engine):
    before = ingest(engine, FIXTURES)
    after = ingest(engine, FIXTURES)
    assert before[0] == after[0] and not after[1]
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() in {
            "0001_g0",
            "0002_g1",
            "0003_g2",
            "0004_g3",
            "0005_g4",
            "0006_observability",
            "0007_knowledge_gaps",
            "0008_recovery_fence",
            "0009_provider_usage",
            "0010_conversational_context",
            "0011_live_budget",
        }
        counts = connection.execute(
            text("""
            WITH versions AS (
                SELECT v.id FROM source_versions v JOIN sources s ON s.id = v.source_id
                WHERE s.approved_scope = 'synthetic'
            ), fixture_chunks AS (
                SELECT id FROM chunks WHERE source_version_id IN (SELECT id FROM versions)
            )
            SELECT (SELECT count(*) FROM sources WHERE approved_scope = 'synthetic'),
                   (SELECT count(*) FROM versions), (SELECT count(*) FROM fixture_chunks),
                   (SELECT count(*) FROM evidence WHERE chunk_id IN (SELECT id FROM fixture_chunks)),
                   (SELECT count(*) FROM releases WHERE active AND id LIKE 'fixture-%'),
                   (SELECT count(*) FROM release_members WHERE release_id LIKE 'fixture-%')
        """)
        ).one()
        assert tuple(counts) == (5, 5, 10, 10, 1, 5)
    with pytest.raises(DBAPIError, match="immutable"), engine.begin() as connection:
        connection.execute(text("UPDATE source_versions SET parser_version = 'changed'"))
    with pytest.raises(DBAPIError, match="sealed"), engine.begin() as connection:
        connection.execute(text("INSERT INTO release_members SELECT * FROM release_members LIMIT 1"))
    with pytest.raises(DBAPIError, match="sealed"), engine.begin() as connection:
        connection.execute(
            text("""
            INSERT INTO chunks (source_version_id, product, attribute, locator, language, body)
            SELECT source_version_id, product, attribute, 'Unexpected section', language, body FROM chunks LIMIT 1
        """)
        )


def test_health_and_readiness(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    response = client.get("/readyz")
    assert response.status_code == 200
    readiness = response.json()
    assert readiness["database"] == "ready" and readiness["mode"] == "fixture"
    assert readiness["knowledge_release"].startswith("fixture-")


@pytest.mark.parametrize(
    "query,amount",
    [
        ("What is the minimum balance for Bramble Savings?", "INR 1,200"),
        ("How much balance do I need to maintain in Bramble Savings?", "INR 1,200"),
        ("What is the monthly service fee for Lantern Savings?", "INR 20"),
    ],
)
def test_supported_queries_have_database_traceable_citations(client, engine, query, amount):
    response = client.post("/api/v1/query", json={"query": query})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered" and body["mode"] == "fixture"
    assert amount in body["answer"]
    assert body["request_id"] == response.headers["x-request-id"]
    assert UUID(body["session_id"]).version == 4
    [citation] = body["citations"]
    assert body["claims"] == [
        {"text": citation["excerpt"], "citation_ids": [citation["id"]], "kind": "informational"}
    ]
    with engine.connect() as connection:
        source = connection.execute(
            text("""
            SELECT s.canonical_url, c.locator, c.body, v.content_hash, v.snapshot
            FROM evidence e JOIN chunks c ON c.id = e.chunk_id
            JOIN source_versions v ON v.id = c.source_version_id JOIN sources s ON s.id = v.source_id
            JOIN release_members rm ON rm.source_version_id = v.id
            WHERE e.id = :id AND rm.release_id = :release
        """),
            {"id": int(citation["id"]), "release": body["knowledge_release"]},
        ).one()
    assert (citation["url"], citation["locator"], citation["excerpt"], citation["source_version"]) == tuple(
        source[:4]
    )
    assert body["answer"] == citation["excerpt"]
    assert citation["checked_at"].endswith("Z")
    assert any(
        section["locator"] == source.locator and section["excerpt"] == source.body
        for section in source.snapshot["sections"]
    )


@pytest.mark.parametrize(
    "query",
    [
        "Will it rain tomorrow?",
        "What is the overdraft interest rate for Bramble Savings?",
        "What is the balance transfer fee for Bramble Savings?",
        "What fees apply to international transfers for Lantern Savings?",
        "What is the opening balance for Bramble Savings?",
        "What is the opening fee for Bramble Savings?",
    ],
)
def test_unsupported_and_qualified_questions_abstain(client, query):
    response = client.post("/api/v1/query", json={"query": query})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "abstained"
    assert not body["citations"] and not body["claims"]


def test_validation_and_request_size_are_controlled(client):
    for payload in ({"query": "   "}, {"query": "a" * 501}, {"query": "balance", "session_id": "raw-id"}):
        response = client.post("/api/v1/query", json=payload)
        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_request"
        assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    malformed = client.post("/api/v1/query", content="{broken", headers={"content-type": "application/json"})
    assert malformed.status_code == 422
    oversized = client.post("/api/v1/query", json={"query": "a" * 8200})
    assert oversized.status_code == 413 and oversized.json()["error"]["code"] == "payload_too_large"


def test_sensitive_input_is_rejected_before_retrieval_and_omitted_from_logs(
    client, engine, caplog, monkeypatch
):
    marker = "987654321234"
    with monkeypatch.context() as patch:

        def forbidden(*args):
            pytest.fail("Sensitive input reached database retrieval")

        patch.setattr("app.main.active_release", forbidden)
        with caplog.at_level(logging.INFO, logger="uvicorn.error.compass"):
            response = client.post("/api/v1/query", json={"query": f"My account number is {marker}"})
    assert response.status_code == 422 and response.json()["error"]["code"] == "sensitive_input"
    assert "request_complete" in caplog.text and marker not in caplog.text and marker not in response.text
    with engine.connect() as connection:
        assert connection.execute(
            text("""
            SELECT NOT EXISTS (SELECT 1 FROM source_versions WHERE CAST(snapshot AS text) LIKE :pattern)
               AND NOT EXISTS (SELECT 1 FROM chunks WHERE body LIKE :pattern)
        """),
            {"pattern": f"%{marker}%"},
        ).scalar_one()


def test_live_mode_does_not_fall_back(settings):
    strict = settings.model_copy(update={"provider_mode": "live"})
    with TestClient(create_app(strict)) as live:
        ready = live.get("/readyz")
        answer = live.post(
            "/api/v1/query", json={"query": "What is the minimum balance for Bramble Savings?"}
        )
    assert ready.status_code == answer.status_code == 503
    assert ready.json()["reason"] == "live_provider_unavailable"
    assert answer.json()["mode"] == "live" and not answer.json()["citations"]


def test_cors_allows_only_configured_origins(client):
    headers = {"access-control-request-method": "POST", "access-control-request-headers": "content-type"}
    allowed = client.options("/api/v1/query", headers={**headers, "origin": "http://localhost:5173"})
    denied = client.options(
        "/api/v1/query", headers={**headers, "origin": "https://untrusted.example.invalid"}
    )
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert denied.status_code == 400 and "access-control-allow-origin" not in denied.headers


def test_unexpected_error_does_not_disclose_details(client, monkeypatch, caplog):
    marker = "synthetic-internal-error-detail"

    def fail(*args):
        raise RuntimeError(marker)

    monkeypatch.setattr("app.main.active_release", fail)
    response = client.post(
        "/api/v1/query", json={"query": "What is the minimum balance for Bramble Savings?"}
    )
    assert response.status_code == 500 and response.json()["error"]["code"] == "internal_error"
    assert marker not in response.text and marker not in caplog.text
