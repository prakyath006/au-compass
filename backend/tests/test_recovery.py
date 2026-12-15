import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app import main
from app.config import Settings
from app.crawl import Crawler, FixtureTransport, Manifest
from app.db import database_engine
from app.evolve import TransitionError, activate, enqueue, review_item, work_once
from app.recovery import RecoveryStore, RecoveryUnavailable, begin_recovery, database_checkpoint


@pytest.mark.parametrize("failure", ["unconfigured", "missing", "corrupt", "inaccessible"])
def test_approved_readiness_and_query_fail_closed(tmp_path, failure):
    path = tmp_path / "safety.sqlite3"
    if failure == "corrupt":
        path.write_bytes(b"invalid SQLite data")
    elif failure == "inaccessible":
        path.mkdir()
    settings = Settings(
        retrieval_profile="g4-approved",
        provider_mode="deterministic-only",
        recovery_store=None if failure == "unconfigured" else path,
    )
    with TestClient(main.create_app(settings)) as client:
        assert client.get("/readyz").json()["reason"] == "recovery_fence"
        reply = client.post("/api/v1/query", json={"query": "Am I eligible for blue orchard?"})
        assert reply.status_code == 503 and not reply.json()["citations"]


def test_durable_store_serializes_independent_readers_and_writers(tmp_path):
    store = RecoveryStore(tmp_path / "safety.sqlite3")
    initial = store.initialise()
    replacement = initial.model_copy(update={"phase": "recovering"})
    with RecoveryStore(store.path).guard() as reader:
        assert reader == initial
        with pytest.raises(RecoveryUnavailable):
            store.replace(initial, replacement)
    store.replace(initial, replacement)
    with RecoveryStore(store.path).guard() as reader:
        assert reader == replacement
    with pytest.raises(RecoveryUnavailable):
        store.replace(initial, initial)
    with pytest.raises(RecoveryUnavailable):
        store.initialise()


def test_approved_backup_recovery_and_interrupted_transition(tmp_path, monkeypatch):
    path = tmp_path / "safety.sqlite3"
    settings = Settings(
        retrieval_profile="g4-approved", provider_mode="deterministic-only", recovery_store=path
    )
    engine = database_engine(settings)
    store = RecoveryStore(path)
    base = "https://recovery.example.invalid"
    manifest = Manifest.model_validate(
        {
            "corpus": "approved",
            "approval_reference": "In-process synthetic recovery fixture",
            "domains": ["recovery.example.invalid"],
            "sitemap_seeds": [base + "/catalog.xml"],
            "sitemap_rules": [{"url": base + "/catalog.xml"}],
            "document_rules": [
                {
                    "url": base + "/terms",
                    "product": "blue orchard",
                    "category": "deposit",
                    "authority": "published-terms",
                }
            ],
            "requests_per_second": 10,
        }
    )
    fixtures = Path(__file__).resolve().parents[2] / "fixtures" / "g4"
    original = (fixtures / "blue-orchard.html").read_text(encoding="utf-8")
    (tmp_path / "original.html").write_text(original, encoding="utf-8")
    (tmp_path / "updated.html").write_text(original.replace("7,500", "8,000"), encoding="utf-8")
    (tmp_path / "rejected.html").write_text(original.replace("7,500", "7,400"), encoding="utf-8")
    (tmp_path / "catalog.xml").write_text(
        f"<urlset><url><loc>{base}/terms</loc></url></urlset>", encoding="utf-8"
    )
    responses = {
        base + "/robots.txt": {"status": 404},
        base + "/catalog.xml": {"file": "catalog.xml", "headers": {"content-type": "application/xml"}},
        base + "/terms": {"file": "original.html", "headers": {"content-type": "text/html"}},
    }

    def supply(_):
        return Crawler(manifest, FixtureTransport(tmp_path, manifest.max_bytes, responses))

    def refresh(db):
        job = enqueue(db, "inventory", corpus="approved")
        assert work_once(db, supply, "approved", store=store) == job
        with db.connect() as conn:
            return conn.execute(
                text("SELECT candidate,state FROM refresh_jobs WHERE id=:job"), {"job": job}
            ).one()

    def required_reviews(db, release):
        with db.connect() as conn:
            items = conn.execute(
                text("SELECT required_reviews FROM release_lifecycle WHERE release_id=:r"), {"r": release}
            ).scalar_one()
        assert items
        return items

    def approve(db, release):
        for item in required_reviews(db, release):
            review_item(
                db, release, item, "approved", "Verified fictional terms.", corpus="approved", store=store
            )

    def query(client):
        return client.post(
            "/api/v1/query",
            json={
                "query": "Am I eligible for blue orchard?",
                "assessment": {
                    "age": 21,
                    "branch": "rural",
                    "channel": "branch",
                    "monthly_balance": 7800,
                    "fixed_deposit": 0,
                    "customer_category": "standard",
                },
            },
        )

    def blocked(cfg):
        with TestClient(main.create_app(cfg)) as client:
            assert client.get("/readyz").status_code == 503
            response = query(client)
            assert response.status_code == 503 and not response.json()["citations"]

    restored = engine
    try:
        begin_recovery(engine, store, initialise=True)
        blocked(settings)
        responses[base + "/terms"]["file"] = "rejected.html"
        rejected, state = refresh(engine)
        assert state == "complete"
        review_item(
            engine,
            rejected,
            required_reviews(engine, rejected)[0],
            "rejected",
            "Rejected fictional terms.",
            corpus="approved",
            store=store,
        )
        responses[base + "/terms"]["file"] = "original.html"
        first, state = refresh(engine)
        assert state == "complete"
        approve(engine, first)
        with pytest.raises(RecoveryUnavailable):
            activate(engine, first, corpus="approved", store=store)
        activate(engine, first, corpus="approved", store=store, recovery=True)
        with TestClient(main.create_app(settings)) as client:
            assert client.get("/readyz").status_code == 200
            answer = query(client).json()
            assert answer["execution_traces"][0]["outcome"] == "TRUE"
            old_citations = {c["id"] for c in answer["citations"]}
            assert old_citations
        with engine.connect() as conn:
            before = database_checkpoint(conn)
        container = os.getenv("COMPASS_TEST_RECOVERY_CONTAINER")
        if container:
            source = make_url(settings.database_url.get_secret_value())
            assert re.fullmatch(r"test_recovery_source[0-9]*", source.database)
            dump_path = f"/tmp/{source.database}.dump"
            subprocess.run(
                [
                    "docker",
                    "exec",
                    container,
                    "pg_dump",
                    "-U",
                    source.username,
                    "-Fc",
                    "-f",
                    dump_path,
                    source.database,
                ],
                check=True,
            )

        # Pause a legacy approved query after retrieval but before its shared final serving fence.
        entered = Event()
        proceed = Event()
        answer_g1 = main.answer_g1

        def delayed(*args):
            result = answer_g1(*args)
            assert result[1]
            entered.set()
            assert proceed.wait(12)
            return result

        with monkeypatch.context() as patch:
            patch.setattr(main, "answer_g1", delayed)
            legacy = settings.model_copy(update={"retrieval_profile": "g1-approved"})
            with TestClient(main.create_app(legacy)) as client, ThreadPoolExecutor(max_workers=1) as pool:
                inflight = pool.submit(
                    client.post,
                    "/api/v1/query",
                    json={
                        "query": "What is the rural monthly minimum balance for blue orchard?",
                    },
                )
                try:
                    assert entered.wait(8)
                    responses[base + "/terms"] = {"status": 410}
                    assert refresh(engine).state == "failed"  # No remaining inventory to activate.
                finally:
                    proceed.set()
                delayed_answer = inflight.result().json()
                assert (
                    delayed_answer["status"] in {"abstained", "unavailable"}
                    and not delayed_answer["citations"]
                )

        with store.guard() as record:
            assert len(record.invalidations) == 2 and record.revision > before.revision
            assert rejected in record.rejected_releases
        blocked(settings)
        if container:
            target = source.database.replace("_source", "_restored")
            subprocess.run(
                [
                    "docker",
                    "exec",
                    container,
                    "pg_restore",
                    "-U",
                    source.username,
                    "-e",
                    "-d",
                    target,
                    dump_path,
                ],
                check=True,
            )
            restored_url = source.set(database=target).render_as_string(hide_password=False)
            settings = settings.model_copy(update={"database_url": SecretStr(restored_url)})
            restored = database_engine(settings)
        else:
            # Recreate the relevant pre-quarantine PostgreSQL state in the disposable test database.
            with restored.begin() as conn:
                conn.execute(
                    text("""
                    DELETE FROM source_quarantine WHERE version_id IN
                    (SELECT source_version_id FROM release_members WHERE release_id=:r)
                """),
                    {"r": first},
                )
                conn.execute(
                    text("""
                    UPDATE approved_safety_checkpoint SET revision=:revision, nonce=:nonce WHERE singleton
                """),
                    {"revision": before.revision, "nonce": before.nonce},
                )
        with restored.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT count(*) FROM serving_release_members WHERE release_id=:r"), {"r": first}
                ).scalar_one()
                == 1
            )
        blocked(settings)
        blocked(settings)  # Independent app instances must observe the same fence.
        with pytest.raises(RecoveryUnavailable):
            begin_recovery(restored, RecoveryStore(tmp_path / "replacement.sqlite3"), initialise=True)

        real_replace = store.replace

        def interrupted(expected, record):
            if record.phase == "recovering":
                raise RecoveryUnavailable("Simulated interrupted persistence")
            real_replace(expected, record)

        with monkeypatch.context() as patch:
            patch.setattr(store, "replace", interrupted)
            with pytest.raises(RecoveryUnavailable, match="interrupted"):
                begin_recovery(restored, store)
        with store.guard() as record:
            assert record.phase == "pending"
        blocked(settings)
        begin_recovery(restored, store)
        blocked(settings)
        with pytest.raises(TransitionError, match="fresh authorised inventory"):
            activate(restored, first, corpus="approved", store=store, recovery=True)

        responses[base + "/terms"] = {"file": "updated.html", "headers": {"content-type": "text/html"}}
        updated, state = refresh(restored)
        assert state == "complete" and updated != first
        blocked(settings)
        approve(restored, updated)
        activate(restored, updated, corpus="approved", store=store, recovery=True)
        with pytest.raises(TransitionError, match="independently recorded rejection"):
            activate(restored, rejected, corpus="approved", store=store)
        with pytest.raises(TransitionError, match="obsolete evidence"):
            activate(restored, first, corpus="approved", store=store, rollback=True)
        with TestClient(main.create_app(settings)) as client:
            assert client.get("/readyz").status_code == 200
            answer = query(client).json()
            assert answer["knowledge_release"] == updated
            assert answer["execution_traces"][0]["outcome"] == "FALSE"
            assert answer["citations"] and old_citations.isdisjoint(c["id"] for c in answer["citations"])

        def interrupted_refresh(expected, record):
            if record.phase == "ready":
                raise RecoveryUnavailable("Simulated crash after PostgreSQL commit")
            real_replace(expected, record)

        with monkeypatch.context() as patch:
            patch.setattr(store, "replace", interrupted_refresh)
            assert refresh(restored).state == "failed"
        blocked(settings)
        assert (
            refresh(restored).state == "failed"
        )  # A restarted worker cannot clear an incomplete transition.
        begin_recovery(restored, store)
        candidate, state = refresh(restored)
        assert state == "complete" and candidate is None
        activate(restored, updated, corpus="approved", store=store, recovery=True)
        with TestClient(main.create_app(settings)) as client:
            assert client.get("/readyz").status_code == 200
            assert query(client).json()["execution_traces"][0]["outcome"] == "FALSE"
    finally:
        restored.dispose()
        if restored is not engine:
            engine.dispose()
