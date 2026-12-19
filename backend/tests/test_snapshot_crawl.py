from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import text

from app.config import Settings
from app.crawl import CrawlError, Crawler, FixtureTransport, Manifest, NetworkTransport
from app.db import database_engine
from app.evolve import TransitionError, activate, enqueue, review_item, work_once
from app.main import create_app
from app.recovery import RecoveryStore, begin_recovery
from app.snapshot_crawl import SnapshotInventory


BASE = "https://snapshot.example.invalid"
HTML = BASE + "/terms"
PDF = BASE + "/schedule.pdf"
REFERENCE = "Test-only synthetic snapshot authorisation"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def prepare(tmp_path, *, pdf=False):
    rules = [{"url": HTML, "product": "blue orchard", "category": "deposit", "authority": "published-terms"}]
    files = [(HTML, "terms.html", "text/html", FIXTURES / "g4" / "blue-orchard.html")]
    if pdf:
        rules.append({"url": PDF, "authority": "policy"})
        files.append((PDF, "schedule.pdf", "application/pdf", FIXTURES / "g1" / "disputes.pdf"))
    manifest = Manifest.model_validate({
        "corpus": "approved", "approval_reference": REFERENCE, "domains": ["snapshot.example.invalid"],
        "document_seeds": [rule["url"] for rule in rules], "document_rules": rules,
        "max_urls": len(rules), "workers": 1, "retries": 0, "requests_per_second": 0.5,
    })
    captured = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    rows = []
    for url, name, media, fixture in files:
        payload = fixture.read_bytes()
        (tmp_path / name).write_bytes(payload)
        rows.append({"url": url, "file": name, "media_type": media, "captured_at": captured.isoformat(),
                     "sha256": sha256(payload).hexdigest()})
    index = tmp_path / "bundle.json"
    index.write_text(json.dumps({"approval_reference": REFERENCE, "entries": rows}), encoding="utf-8")
    return manifest, index, captured


def test_direct_manifest_skips_sitemap_and_applies_robots(tmp_path, monkeypatch):
    manifest, _, _ = prepare(tmp_path)
    (tmp_path / "robots.txt").write_text("User-agent: *\nDisallow: /terms\n", encoding="utf-8")
    monkeypatch.setattr("app.crawl.time.sleep", lambda _: None)
    transport = FixtureTransport(tmp_path, 6_000_000, {
        BASE + "/robots.txt": {"file": "robots.txt", "headers": {"content-type": "text/plain"}},
    })
    calls = []

    def fetch(url):
        calls.append(url)
        return transport(url)

    crawler = Crawler(manifest, fetch)
    attempts, paths = crawler.discover()
    assert attempts == [] and paths == [HTML]
    assert crawler.fetch(HTML, "document").status == "excluded"
    assert calls == [BASE + "/robots.txt"]


def test_direct_http_inventory_stops_on_first_rate_limit(tmp_path, monkeypatch):
    manifest, _, _ = prepare(tmp_path)
    calls = []

    def reply(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "10"})

    client = httpx.Client(transport=httpx.MockTransport(reply))
    monkeypatch.setattr("app.crawl.httpx.Client", lambda **_: client)
    monkeypatch.setattr("app.crawl.public_ip", lambda _: "192.0.2.1")
    transport = NetworkTransport(manifest, enabled=True)
    assert transport(HTML).status == 429
    with pytest.raises(CrawlError, match="stopped"):
        transport(HTML)
    assert calls == ["/terms"]


def test_snapshot_preserves_time_and_rejects_file_tampering(tmp_path):
    manifest, index, captured = prepare(tmp_path)
    inventory = SnapshotInventory(manifest, index)
    attempt = inventory.fetch(HTML, "document")
    assert attempt.canonical == HTML and attempt.retrieved_at == captured and attempt.requests == 0
    (tmp_path / "terms.html").write_text("modified contents", encoding="utf-8")
    with pytest.raises(CrawlError, match="SHA-256"):
        inventory.fetch(HTML, "document")


@pytest.mark.parametrize("text_value", [
    '<html><title>Just a moment</title></html>',
    '<html><link rel="canonical" href="/unapproved"><main>Wrong canonical</main></html>',
])
def test_snapshot_checks_challenge_and_canonical_even_with_valid_hash(tmp_path, text_value):
    manifest, index, _ = prepare(tmp_path)
    body = text_value.encode()
    (tmp_path / "terms.html").write_bytes(body)
    bundle = json.loads(index.read_text(encoding="utf-8"))
    bundle["entries"][0]["sha256"] = sha256(body).hexdigest()
    index.write_text(json.dumps(bundle), encoding="utf-8")
    with pytest.raises(CrawlError, match="challenge|canonical"):
        SnapshotInventory(manifest, index).fetch(HTML, "document")


@pytest.mark.skipif(os.getenv("COMPASS_TEST_SNAPSHOT_DB") != "1", reason="requires a pristine disposable approved database")
def test_snapshot_compiles_for_review_without_satisfying_recovery(tmp_path):
    manifest, index, captured = prepare(tmp_path, pdf=True)
    settings = Settings(retrieval_profile="g4-approved", provider_mode="deterministic-only",
                        recovery_store=tmp_path / "fence.sqlite3")
    engine = database_engine(settings)
    store = RecoveryStore(settings.recovery_store)
    try:
        begin_recovery(engine, store, initialise=True)
        job = enqueue(engine, "inventory", corpus="approved")
        assert work_once(engine, lambda _: SnapshotInventory(manifest, index), "approved", store=store) == job
        with engine.connect() as conn:
            release, state, impact = conn.execute(text("""
                SELECT candidate,state,impact FROM refresh_jobs WHERE id=:id
            """), {"id": job}).one()
            assert state == "complete" and impact["coverage"]["supplied"] == 2 and impact["coverage"]["fetched"] == 0
            items = conn.execute(text("SELECT required_reviews FROM release_lifecycle WHERE release_id=:r"),
                                 {"r": release}).scalar_one()
            assert items
            rows = conn.execute(text("""
                SELECT s.canonical_url,v.content_hash,v.effective_date,v.fetched_at,a.request_count
                FROM source_versions v JOIN sources s ON s.id=v.source_id
                JOIN crawl_attempts a ON a.source_version_id=v.id ORDER BY s.canonical_url
            """)).all()
            assert {row.canonical_url for row in rows} == {HTML, PDF}
            assert all(row.fetched_at == captured and row.request_count == 0 for row in rows)
            assert {row.content_hash for row in rows} == {
                sha256((tmp_path / name).read_bytes()).hexdigest() for name in ("terms.html", "schedule.pdf")
            }
            assert any(row.effective_date is not None for row in rows)
        for item in items:
            review_item(engine, release, item, "approved", "Reviewed synthetic test evidence", corpus="approved", store=store)
        with pytest.raises(TransitionError, match="complete fresh authorised inventory"):
            activate(engine, release, corpus="approved", store=store, recovery=True)
        with TestClient(create_app(settings)) as client:
            reply = client.post("/api/v1/query", json={"query": "What is blue orchard's monthly minimum balance?"})
            assert reply.status_code == 503 and not reply.json()["citations"]
    finally:
        engine.dispose()
