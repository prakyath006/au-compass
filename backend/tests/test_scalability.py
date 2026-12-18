import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import evolve
from app.banking import Scope
from app.config import Settings
from app.conversation import SharedSessions, cleanup_sessions
from app.db import database_engine
from app.g2_seed import fixture_crawler
from app.main import QUERY_PATH, RequestBoundary, create_app
from app.model_adapters import ProviderUnavailable, SimulatedTestProvider
from app.search import corpus_release

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def test_request_boundary_queues_within_bounds_and_recovers_after_overload():
    async def exercise():
        release_slots = asyncio.Event()
        entered = 0

        async def app(scope, receive, send):
            nonlocal entered
            entered += 1
            await release_slots.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        boundary = RequestBoundary(
            app, rate=60, max_in_flight=4, max_queue=4, wait_timeout=2.0
        )

        async def send_req(peer_ip: str = "198.51.100.1"):
            messages = []

            async def receive():
                return {"type": "http.request", "body": b"{}"}

            async def send(message):
                messages.append(message)

            scope = {"type": "http", "path": QUERY_PATH, "method": "POST", "client": (peer_ip, 9000)}
            await boundary(scope, receive, send)
            return messages

        # Fill 4 active slots + 4 queued slots = 8 admitted; 9th overflows queue -> 429.
        tasks = [asyncio.create_task(send_req(f"198.51.100.{i + 1}")) for i in range(8)]
        await asyncio.sleep(0.05)
        assert entered == 4
        assert boundary.waiting == 4

        overflow = await send_req("198.51.100.99")
        assert overflow[0]["status"] == 429
        assert json.loads(overflow[1]["body"])["error"]["code"] == "request_limit"

        release_slots.set()
        results = await asyncio.gather(*tasks)
        assert all(msg[0]["status"] == 200 for msg in results)
        assert boundary.waiting == 0
        # Recovery after overload
        assert (await send_req("198.51.100.100"))[0]["status"] == 200

    with patch("app.main.monotonic", return_value=0):
        asyncio.run(exercise())


def test_request_boundary_admission_timeout_returns_503_and_prevents_ip_spoofing():
    async def exercise():
        hold = asyncio.Event()

        async def app(scope, receive, send):
            await hold.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        boundary = RequestBoundary(
            app,
            rate=2,
            max_in_flight=1,
            max_queue=2,
            wait_timeout=0.08,
            trusted_proxies=["172.16.0.0/12"],
        )

        async def call(client_ip: str, forwarded: str | None = None):
            msgs = []
            headers = [(b"x-real-ip", forwarded.encode())] if forwarded else []

            async def receive():
                return {"type": "http.request", "body": b"{}"}

            async def send(msg):
                msgs.append(msg)

            scope = {
                "type": "http",
                "path": QUERY_PATH,
                "method": "POST",
                "client": (client_ip, 1234),
                "headers": headers,
            }
            await boundary(scope, receive, send)
            return msgs

        holder = asyncio.create_task(call("172.18.0.5", "198.51.100.10"))
        await asyncio.sleep(0.02)
        timed_out = await call("172.18.0.5", "198.51.100.11")
        assert timed_out[0]["status"] == 503
        assert json.loads(timed_out[1]["body"])["error"]["code"] == "admission_timeout"
        assert dict(timed_out[0]["headers"]).get(b"retry-after") == b"2"
        hold.set()
        assert (await holder)[0]["status"] == 200

        # Untrusted peer spoofing X-Real-IP cannot bypass per-peer limit (rate=2)
        assert (await call("203.0.113.9", "10.0.0.1"))[0]["status"] == 200
        assert (await call("203.0.113.9", "10.0.0.2"))[0]["status"] == 200
        spoof_blocked = await call("203.0.113.9", "10.0.0.3")
        assert spoof_blocked[0]["status"] == 429

        # Trusted proxy distributes separate client quotas by X-Real-IP
        assert (await call("172.18.0.5", "198.51.100.21"))[0]["status"] == 200
        assert (await call("172.18.0.5", "198.51.100.22"))[0]["status"] == 200

    with patch("app.main.monotonic", return_value=0):
        asyncio.run(exercise())


def test_shared_sessions_concurrent_identical_and_distinct_updates():
    engine = database_engine(Settings(), pool_size=8, max_overflow=2)
    try:
        replica_a = SharedSessions(engine, "local", capacity=4096, cleanup_interval=0)
        replica_b = SharedSessions(engine, "local", capacity=4096, cleanup_interval=0)
        shared_id, _, _ = replica_a.get(uuid4())
        distinct_ids = [uuid4() for _ in range(16)]

        def update_same(idx: int):
            scope = Scope(branch="urban") if idx % 2 == 0 else Scope(channel="online")
            target = replica_a if idx % 2 == 0 else replica_b
            target.remember(shared_id, "juniper savings", scope)

        def update_distinct(sid):
            replica_a.remember(sid, "maple savings", Scope(branch="rural"))

        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(update_same, range(12)))
            list(pool.map(update_distinct, distinct_ids))

        _, product, merged_scope = replica_b.get(shared_id)
        assert product == "juniper savings"
        assert merged_scope == Scope(branch="urban", channel="online")

        # Switching products resets prior product scope cleanly
        replica_a.remember(shared_id, "maple savings", Scope(channel="branch"))
        _, next_product, next_scope = replica_b.get(shared_id)
        assert next_product == "maple savings"
        assert next_scope == Scope(channel="branch")

        for sid in distinct_ids:
            _, p, s = replica_b.get(sid)
            assert p == "maple savings" and s == Scope(branch="rural")

        assert cleanup_sessions(engine, capacity=4096) is True
    finally:
        engine.dispose()


def test_simulated_slow_provider_does_not_starve_pool_and_recovers_from_failures():
    with pytest.raises(ProviderUnavailable):
        SimulatedTestProvider(Settings(retrieval_profile="g4-approved", provider_mode="fixture", simulated_test_provider=True))
    with pytest.raises(ProviderUnavailable):
        SimulatedTestProvider(Settings(retrieval_profile="g4-local", provider_mode="live", simulated_test_provider=True))
    with TestClient(create_app(Settings(retrieval_profile="g4-approved", provider_mode="fixture", simulated_test_provider=True))) as client:
        assert client.post(QUERY_PATH, json={"query": "What is the minimum balance?"}).status_code == 503

    # Tiny DB pool (2 connections) serving 10 concurrent slow requests (400ms model latency each)
    # If DB connections were held during model I/O, 10 requests on 2 connections would queue 2.0s (> 1.2s pool_timeout).
    slow_settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        simulated_test_provider=True,
        simulated_provider_latency_ms=400,
        db_pool_size=2,
        db_max_overflow=0,
        db_pool_timeout=1.2,
        max_in_flight_requests=16,
        max_queued_requests=16,
    )
    app = create_app(slow_settings)
    with TestClient(app) as client:
        def ask(_):
            return client.post(
                QUERY_PATH,
                json={"query": "What is the monthly minimum balance for Maple Savings?"},
            )

        with ThreadPoolExecutor(max_workers=10) as pool:
            responses = list(pool.map(ask, range(10)))
        details = [(r.status_code, r.json().get("status"), r.json().get("error")) for r in responses]
        assert all(r.status_code == 200 and r.json()["status"] == "answered" for r in responses), details

    # Timeout and transient failure + recovery
    timeout_settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        simulated_test_provider=True,
        simulated_provider_timeout=True,
    )
    with TestClient(create_app(timeout_settings)) as client:
        r = client.post(QUERY_PATH, json={"query": "What is the monthly minimum balance for Maple Savings?"})
        assert r.status_code == 200 and r.json()["citations"]

    SimulatedTestProvider._calls = 0
    flaky_settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        simulated_test_provider=True,
        simulated_provider_fail_every=2,
    )
    with TestClient(create_app(flaky_settings)) as client:
        r1 = client.post(QUERY_PATH, json={"query": "What is the monthly minimum balance for Maple Savings?"})
        r2 = client.post(QUERY_PATH, json={"query": "What is the monthly minimum balance for Maple Savings?"})
        r3 = client.post(QUERY_PATH, json={"query": "What is the monthly minimum balance for Maple Savings?"})
        assert r1.status_code == 200
        assert r2.status_code == 200 and r2.json()["citations"]
        assert r3.status_code == 200


def test_inflight_query_cannot_finalize_after_quarantine_or_release_activation():
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        simulated_test_provider=True,
        simulated_provider_latency_ms=0,
        db_pool_size=6,
        db_max_overflow=2,
    )
    engine = database_engine(settings)
    try:
        entered = threading.Event()
        proceed = threading.Event()

        def paused_select(self, query, excerpts):
            entered.set()
            assert proceed.wait(timeout=5)
            return [excerpt["id"] for excerpt in excerpts[:3]]

        with patch.object(SimulatedTestProvider, "select_evidence", paused_select):
            app = create_app(settings)
            with TestClient(app) as client:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(
                        client.post,
                        QUERY_PATH,
                        json={"query": "What is the monthly minimum balance for Juniper Savings?"},
                    )
                    assert entered.wait(timeout=5)
                    # While request is waiting on slow external model call, evolve detects an invalid change & quarantines Juniper!
                    job = evolve.enqueue(engine, "invalid")
                    evolve.work_once(engine, lambda scenario: fixture_crawler(FIXTURES, scenario))
                    proceed.set()
                    response = fut.result(timeout=5)
                assert response.status_code == 200
                body = response.json()
                assert body["status"] == "abstained"
                assert body["citations"] == []

        # Now activate a valid updated release while another query is mid-flight
        job2 = evolve.enqueue(engine, "updated")
        evolve.work_once(engine, lambda scenario: fixture_crawler(FIXTURES, scenario))
        with engine.connect() as conn:
            candidate = conn.execute(
                text("SELECT candidate FROM refresh_jobs WHERE id=:id"), {"id": job2}
            ).scalar_one()
            reqs = conn.execute(
                text("SELECT required_reviews FROM release_lifecycle WHERE release_id=:r"),
                {"r": candidate},
            ).scalar_one()
        for item_id in reqs:
            evolve.review_item(engine, candidate, item_id, "approved", "verified updated synthetic policy")

        entered.clear()
        proceed.clear()
        with patch.object(SimulatedTestProvider, "select_evidence", paused_select):
            app = create_app(settings)
            with TestClient(app) as client:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(
                        client.post,
                        QUERY_PATH,
                        json={"query": "What is the monthly minimum balance for Maple Savings?"},
                    )
                    assert entered.wait(timeout=5)
                    # Release activation completes immediately without waiting on slow model call!
                    evolve.activate(engine, candidate)
                    proceed.set()
                    response = fut.result(timeout=5)
                assert response.status_code == 200
                body = response.json()
                # Must abstain rather than returning claims pinned to the superseded release
                assert body["status"] == "abstained"
                assert body["citations"] == []
                with engine.connect() as conn:
                    assert corpus_release(conn, "local") == candidate
    finally:
        engine.dispose()


@pytest.mark.parametrize("simulated_test_provider", [True, False], ids=["model", "deterministic"])
def test_inflight_query_cannot_finalize_after_freshness_expiration(simulated_test_provider):
    import hashlib
    from time import sleep

    from app import main
    from app.content import activate_release_members

    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        simulated_test_provider=simulated_test_provider,
        simulated_provider_latency_ms=0,
        db_pool_size=6,
        db_max_overflow=2,
    )
    engine = database_engine(settings)
    try:
        # Create a clean release containing a fresh Maple Savings version plus an immutable
        # source version whose 24h freshness window expires during the delayed response.
        product_name = "expiring cedar" if simulated_test_provider else "expiring birch"
        excerpt = "Monthly minimum balance is INR 4500."
        locator = f"{product_name.title()} / Balance"
        snapshot = json.dumps(
            {
                "title": f"{product_name.title()} Terms",
                "product": product_name,
                "sections": [{"locator": locator, "excerpt": excerpt, "kind": "section"}],
            }
        )
        new_release = "local-" + hashlib.sha256(uuid4().bytes).hexdigest()
        with engine.begin() as conn:
            active_rel = corpus_release(conn, "local")
            src_id = conn.execute(
                text("""
                INSERT INTO sources(canonical_url, title, approved_scope)
                VALUES (:url, :title, 'local') RETURNING id
            """),
                {"url": f"https://expiry.example.invalid/{uuid4().hex}", "title": f"{product_name.title()} Terms"},
            ).scalar_one()
            ver_id = conn.execute(
                text("""
                INSERT INTO source_versions(source_id, content_hash, parser_version, snapshot, fetched_at)
                VALUES (:src, :digest, 'test', CAST(:snap AS jsonb), now() - INTERVAL '23 hours 59 minutes 57 seconds')
                RETURNING id
            """),
                {"src": src_id, "digest": hashlib.sha256(snapshot.encode()).hexdigest(), "snap": snapshot},
            ).scalar_one()
            chunk_id = conn.execute(
                text("""
                INSERT INTO chunks(source_version_id, product, attribute, locator, language, body, stable_key)
                VALUES (:ver, :prod, 'balance', :loc, 'en', :body, :skey) RETURNING id
            """),
                {
                    "ver": ver_id,
                    "prod": product_name,
                    "loc": locator,
                    "body": excerpt,
                    "skey": uuid4().hex,
                },
            ).scalar_one()
            conn.execute(
                text("INSERT INTO evidence(chunk_id) VALUES (:cid)"),
                {"cid": chunk_id},
            )
            conn.execute(
                text("INSERT INTO releases(id, corpus, active) VALUES (:r, 'local', false)"),
                {"r": new_release},
            )
            conn.execute(
                text("INSERT INTO release_members(release_id, source_version_id) SELECT :new, source_version_id FROM release_members WHERE release_id=:old"),
                {"new": new_release, "old": active_rel},
            )
            conn.execute(
                text("INSERT INTO release_members(release_id, source_version_id) VALUES (:r, :v)"),
                {"r": new_release, "v": ver_id},
            )
            activate_release_members(conn, "local", new_release)

        entered = threading.Event()

        def slow_select(self, query, excerpts):
            entered.set()
            sleep(3.2)
            return [excerpt_row["id"] for excerpt_row in excerpts[:3]]

        answer_g2 = main.answer_g2

        def slow_deterministic_answer(*args, **kwargs):
            release, solution = answer_g2(*args, **kwargs)
            assert solution.status == "answered" and solution.citations
            entered.set()
            sleep(3.2)
            return release, solution

        delayed_answer = (
            patch.object(SimulatedTestProvider, "select_evidence", slow_select)
            if simulated_test_provider
            else patch.object(main, "answer_g2", slow_deterministic_answer)
        )
        with delayed_answer:
            app = create_app(settings)
            with TestClient(app) as client:
                response = client.post(
                    QUERY_PATH,
                    json={"query": f"What is the monthly minimum balance for {product_name}?"},
                )
        assert entered.is_set()
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "abstained"
        assert body["citations"] == []
        assert body["answer_ref"] is None
        with engine.connect() as conn:
            assert not conn.execute(
                text("SELECT EXISTS(SELECT 1 FROM customer_sessions WHERE id=:id)"),
                {"id": body["session_id"]},
            ).scalar_one()
    finally:
        with engine.begin() as conn:
            activate_release_members(conn, "local", active_rel)
        engine.dispose()
