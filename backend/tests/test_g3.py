from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import evolve
from app.banking import Scope
from app.config import Settings
from app.conversation import Sessions
from app.db import database_engine
from app.g2_seed import fixture_crawler
from app.main import create_app
from app.search import corpus_release

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def test_sessions_expire_and_reject_unissued_identifiers():
    registry = Sessions(ttl=5, capacity=2)
    supplied = uuid4()
    with patch("app.conversation.monotonic", return_value=10):
        issued, _, _ = registry.get(supplied)
        assert issued != supplied
        registry.remember(issued, "alder savings", Scope(channel="online"))
        assert registry.get(issued) == (issued, "alder savings", Scope(channel="online"))
        assert registry.get(uuid4())[1] == ""
    with patch("app.conversation.monotonic", return_value=16):
        assert registry.get(issued)[0] != issued


def test_admin_and_voice_boundaries():
    settings = Settings(
        retrieval_profile="g3-local", provider_mode="fixture", admin_token="synthetic-integration-" * 4
    )
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/v1/admin/refresh", json={"scenario": "updated"}).status_code == 401
        assert (
            client.get("/api/v1/admin/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
        )
        voice = "/api/v1/voice"
        assert client.post(voice, content=b"a", headers={"Content-Type": "text/plain"}).status_code == 415
        assert client.post(voice, content=b"a", headers={"Content-Type": "audio/webm"}).status_code == 422
        assert (
            client.post(
                voice, content=b"\x1a\x45\xdf\xa3" + b"0" * 1_000_000, headers={"Content-Type": "audio/webm"}
            ).status_code
            == 413
        )
        assert (
            client.post(
                voice, content=b"\x1a\x45\xdf\xa3fixture", headers={"Content-Type": "audio/webm"}
            ).json()["status"]
            == "transcription_unavailable"
        )


def test_abandoned_run_recovery_and_activation_failure_are_atomic(monkeypatch):
    engine = database_engine(Settings())
    try:
        with engine.connect() as conn:
            previous = corpus_release(conn, "local")
        job = evolve.enqueue(engine, "baseline")
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE refresh_jobs SET state='running',started_at=now() WHERE id=:id"), {"id": job}
            )
        with pytest.raises(evolve.TransitionError, match="queued or running"):
            evolve.enqueue(engine, "updated")
        assert evolve.work_once(engine, lambda scenario: fixture_crawler(FIXTURES, scenario)) == job
        with engine.connect() as conn:
            candidate = conn.execute(
                text("SELECT candidate FROM refresh_jobs WHERE id=:id"), {"id": job}
            ).scalar_one()
            state = conn.execute(
                text("SELECT state,required_reviews FROM release_lifecycle WHERE release_id=:r"),
                {"r": candidate},
            ).one()
            assert state.state == "pending_approval" and state.required_reviews
        for item in state.required_reviews:
            evolve.review_item(
                engine, candidate, item, "approved", "reviewed synthetic fault injection scenario"
            )

        def crash(*args):
            raise RuntimeError("injected pre-commit error")

        with monkeypatch.context() as injection:
            injection.setattr(evolve, "audit", crash)
            with pytest.raises(RuntimeError, match="injected pre-commit"):
                evolve.activate(engine, candidate)
        with engine.connect() as conn:
            assert corpus_release(conn, "local") == previous
            assert (
                conn.execute(
                    text("SELECT state FROM release_lifecycle WHERE release_id=:r"), {"r": candidate}
                ).scalar_one()
                == "pending_approval"
            )
            assert conn.execute(text("SELECT count(*) FROM source_quarantine")).scalar_one() > 0
        evolve.activate(engine, candidate)
        with pytest.raises(evolve.TransitionError, match="confirmed obsolete"):
            evolve.activate(engine, previous, rollback=True)
    finally:
        engine.dispose()
