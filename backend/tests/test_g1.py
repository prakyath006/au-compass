import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import Settings
from app.content import ingest_content
from app.crawl import (
    Crawler,
    CrawlError,
    FixtureTransport,
    Manifest,
    NetworkTransport,
    Response,
    canonical_url,
    public_ip,
    sitemap_entries,
)
from app.db import database_engine
from app.extraction import IncompleteDocument, parse_html, parse_pdf
from app.main import create_app
from app.model_adapters import validate_selection
from app.search import corpus_release, reciprocal_rank_fusion, search, similarity, store_embedding

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "g1"
ORIGIN = "https://banking.example.invalid"


@pytest.fixture(scope="module")
def manifest():
    return Manifest.model_validate_json((FIXTURES / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def engine():
    connection = database_engine(Settings())
    yield connection
    connection.dispose()


def ingest(engine, manifest, directory=FIXTURES):
    return ingest_content(
        engine, manifest, Crawler(manifest, FixtureTransport(directory, manifest.max_bytes))
    )


def test_discovery_canonicalizes_and_respects_crawl_boundaries(manifest, monkeypatch):
    assert sitemap_entries((FIXTURES / "sitemap.xml").read_bytes())[0] == "sitemapindex"
    assert len(sitemap_entries((FIXTURES / "products.xml").read_bytes())[1]) == 9
    assert (
        canonical_url("https://BANKING.example.invalid:443/support/%73tatements#faq")
        == ORIGIN + "/support/statements"
    )
    with pytest.raises(CrawlError):
        canonical_url(ORIGIN + "/support/%2e%2e/private")
    with pytest.raises(CrawlError):
        manifest.permit("https://evil.example.invalid/support/statements", "document")
    with pytest.raises(CrawlError):
        manifest.permit(ORIGIN + "/support/statements?next=private", "document")
    with pytest.raises(CrawlError):
        NetworkTransport(manifest, enabled=True)
    with pytest.raises(CrawlError):
        sitemap_entries(b'<!DOCTYPE a [<!ENTITY b "hello">]><urlset>&b;</urlset>')
    monkeypatch.setattr("app.crawl.socket.getaddrinfo", lambda *_, **__: [(0, 0, 0, "", ("127.0.0.1", 443))])
    with pytest.raises(CrawlError, match="non-public"):
        public_ip("banking.example.invalid")


def test_redirects_are_checked_before_destination_is_fetched(manifest):
    transport = FixtureTransport(FIXTURES, manifest.max_bytes)
    crawler = Crawler(manifest, transport)
    crawler.prepare_robots()
    assert crawler.fetch(ORIGIN + "/support/application", "document").requests == 0
    original = ORIGIN + "/accounts/cedar/fees"
    allowed = crawler.fetch(original, "document")
    assert allowed.canonical.endswith("/charges") and allowed.requests == 2
    for dest in (
        "http://banking.example.invalid/support/statements",
        "https://127.0.0.1/admin",
        "https://other.example.invalid/support/statements",
        ORIGIN + "/accounts/alder/terms",
    ):
        transport.responses[original]["headers"]["location"] = dest
        denied = crawler.fetch(original, "document")
        assert denied.status == "failed" and denied.requests == 1


def test_robots_access_denial_survives_discovery_without_fetching_scoped_urls(manifest):
    transport = FixtureTransport(FIXTURES, manifest.max_bytes, {ORIGIN + "/robots.txt": {"status": 403}})
    crawler = Crawler(manifest, transport)

    attempts, urls = crawler.discover()

    assert not urls and len(attempts) == 1
    assert attempts[0].status == "failed" and attempts[0].requests == 0
    assert attempts[0].reason == "robots policy unavailable (HTTP 403)"


@pytest.mark.parametrize(
    ("status", "retry_after", "requests", "delay"),
    [(403, None, 1, None), (429, "7", 2, 7), (503, "120", 1, None)],
)
def test_http_failures_respect_bounded_retry_and_keep_failure_status(
    manifest, monkeypatch, status, retry_after, requests, delay
):
    waits = []
    monkeypatch.setattr("app.crawl.time.sleep", waits.append)
    response = Response(status, {"retry-after": retry_after} if retry_after else {}, b"Denied")
    crawler = Crawler(
        manifest.model_copy(update={"retries": 1}),
        lambda url: Response(404, {}) if url.endswith("/robots.txt") else response,
    )
    crawler.prepare_robots()

    attempt = crawler.fetch(ORIGIN + "/support/statements", "document")

    assert (attempt.status, attempt.reason, attempt.requests, attempt.body) == (
        "failed",
        f"HTTP {status}",
        requests,
        b"",
    )
    assert [wait for wait in waits if wait >= 7] == ([delay] if delay is not None else [])


def test_html_preserves_financial_table_rows_faqs_links_and_explicit_dates():
    table = parse_html((FIXTURES / "cedar-balance.html").read_bytes(), ORIGIN)
    urban, rural, footnote = table.sections
    assert (
        urban.headers == rural.headers == ("Branch category", "Minimum monthly average balance", "Exception")
    )
    assert urban.cells[:2] == ("Urban", "INR 3,600") and rural.cells[:2] == ("Rural", "INR 1,800")
    assert urban.headings == ("Cedar Current", "Monthly balance") and footnote.kind == "footnote"
    assert table.effective_date is None
    charges = parse_html((FIXTURES / "cedar-charges.html").read_bytes(), ORIGIN)
    assert charges.effective_date.isoformat() == "2026-11-01"
    faq = parse_html((FIXTURES / "statements.html").read_bytes(), ORIGIN + "/support/statements")
    assert faq.sections[0].kind == "faq" and "A bank statement" in faq.sections[0].excerpt
    assert faq.sections[1].links == (("dispute guide", ORIGIN + "/support/disputes.pdf"),)
    with pytest.raises(IncompleteDocument, match="merged-cell"):
        parse_html(b"<h1>Test</h1><table><tr><th colspan='2'>Terms</th></tr></table>", ORIGIN)


def test_text_pdf_uses_page_locator_and_rejects_invalid_documents():
    doc = parse_pdf((FIXTURES / "disputes.pdf").read_bytes())
    assert doc.sections[0].locator == "PDF page 1" and "disputed debit" in doc.sections[0].excerpt
    assert doc.effective_date.isoformat() == "2026-11-06"
    with pytest.raises(IncompleteDocument):
        parse_pdf(b"not a PDF")


def test_versioned_ingestion_keeps_old_evidence_and_refuses_incomplete_release(engine, manifest, tmp_path):
    first = ingest(engine, manifest)
    second = ingest(engine, manifest)
    assert first["release"] == second["release"]
    assert second["statuses"] == {"discovered": 2, "duplicate": 2, "indexed": 5, "excluded": 2}
    with engine.connect() as connection:
        prior = search(connection, first["release"], "urban monthly balance for Cedar Current")[0].citation
    directory = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, directory)
    file = directory / "cedar-balance.html"
    file.write_text(file.read_text(encoding="utf-8").replace("INR 3,600", "INR 3,610"), encoding="utf-8")
    try:
        changed = ingest(engine, manifest, directory)
        assert changed["release"] != first["release"]
        with engine.connect() as connection:
            assert corpus_release(connection, "local") == changed["release"]
            fresh = search(connection, changed["release"], "urban monthly balance for Cedar Current")[
                0
            ].citation
            old = search(connection, first["release"], "urban monthly balance for Cedar Current")[0].citation
        assert "INR 3,610" in fresh.excerpt and fresh.source_version != prior.source_version
        assert prior == old and "INR 3,600" in old.excerpt
        overrides = directory / "responses.json"
        entries = json.loads(overrides.read_text(encoding="utf-8"))
        entries[ORIGIN + "/support/disputes.pdf"] = {
            "status": 200,
            "headers": {"content-type": "image/png"},
            "file": "disputes.pdf",
        }
        overrides.write_text(json.dumps(entries), encoding="utf-8")
        incomplete = ingest(engine, manifest, directory)
        assert incomplete["release"] is None and incomplete["statuses"]["incomplete"] == 1
        with engine.connect() as connection:
            assert corpus_release(connection, "local") == changed["release"]
    finally:
        assert ingest(engine, manifest)["release"] == first["release"]


def test_vector_storage_model_isolation_and_fusion(engine, manifest):
    release = ingest(engine, manifest)["release"]
    with engine.begin() as connection:
        top, second = connection.execute(
            text("""
            SELECT c.id AS chunk, e.id AS evidence FROM release_members rm
            JOIN chunks c ON rm.source_version_id=c.source_version_id JOIN evidence e ON e.chunk_id=c.id
            WHERE rm.release_id=:release ORDER BY e.id LIMIT 2
        """),
            {"release": release},
        ).all()
        store_embedding(connection, top.chunk, "integration-only", 3, [1, 0, 0], test_only=True)
        store_embedding(connection, second.chunk, "integration-only", 3, [0, 1, 0], test_only=True)
        store_embedding(connection, second.chunk, "integration-only", 2, [1, 0], test_only=True)
        store_embedding(connection, second.chunk, "other-model", 3, [1, 0, 0], test_only=True)
        found = similarity(connection, release, "integration-only", 3, [1, 0, 0], 5, test_only=True)
        assert found == [top.evidence, second.evidence]
        assert not similarity(connection, release, "integration-only", 3, [1, 0, 0], 5)
        assert not similarity(
            connection, "absent-release", "integration-only", 3, [1, 0, 0], 5, test_only=True
        )
    assert reciprocal_rank_fusion([[3, 2], [2, 1]]) == [2, 3, 1]


def test_g1_api_returns_persisted_table_scope_and_abstains(engine, manifest):
    release = ingest(engine, manifest)["release"]
    settings = Settings(provider_mode="fixture", retrieval_profile="g1-local")
    with TestClient(create_app(settings)) as client:
        cited = client.post(
            "/api/v1/query", json={"query": "What is the rural monthly balance for Cedar Current?"}
        ).json()
        assert cited["status"] == "answered" and cited["knowledge_release"] == release
        for question in [
            "What is the opening fee for Cedar Current?",
            "What is the opening balance for Cedar Current?",
        ]:
            result = client.post("/api/v1/query", json={"query": question}).json()
            assert result["status"] == "abstained" and not result["citations"]
    [citation] = cited["citations"]
    with engine.connect() as connection:
        row = connection.execute(
            text("""
            SELECT c.body, c.stable_key, v.content_hash, v.snapshot FROM evidence e JOIN chunks c ON e.chunk_id=c.id
            JOIN source_versions v ON v.id=c.source_version_id JOIN release_members rm ON rm.source_version_id=v.id
            WHERE e.id=:evidence AND rm.release_id=:release
        """),
            {"evidence": int(citation["id"]), "release": release},
        ).one()
    assert (
        row.body == citation["excerpt"]
        and row.content_hash == citation["source_version"]
        and len(row.stable_key) == 64
    )
    assert any(
        section["locator"] == citation["locator"]
        and section["excerpt"] == row.body
        and section["cells"][:2] == ["Rural", "INR 1,800"]
        for section in row.snapshot["sections"]
    )


def test_provider_configuration_and_citation_guard():
    settings = Settings(
        provider_mode="live",
        retrieval_profile="g1-approved",
        provider="openai",
        allow_provider_calls=True,
        embedding_model="test-provider",
        generation_model="test-provider",
        embedding_dimensions=3,
        openai_api_key=None,
    )
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/query", json={"query": "What is the Cedar Current monthly balance?"})
        assert response.status_code == 503 and response.json()["mode"] == "live"
        assert not response.json()["citations"]
    assert validate_selection('{"evidence_ids":["5"]}', {"5"}) == ["5"]
    assert not validate_selection('{"evidence_ids":["5","9"]}', {"5"})
