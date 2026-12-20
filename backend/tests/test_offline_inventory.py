import csv
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.config import Settings
from app.crawl import CrawlError, Manifest
from app.db import database_engine
from app.evolve import TransitionError, activate, work_once
from app.extraction import IncompleteDocument, parse_html
from app.main import create_app
from app.offline_refresh import prepare as prepare_refresh
from app.recovery import RecoveryStore, begin_recovery
from app.search import store_embedding
from app.snapshot_crawl import CSV_COLUMNS, CsvSnapshotInventory

BASE = "https://offline-docs.example.invalid"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SOURCES = [
    ("orchard", "blue orchard", "savings", "savings", "text/html"),
    ("kite", "indigo kite", "deposit", "fixed_deposits", "text/html"),
    ("card", "dove card", None, "credit_cards", "text/html"),
    ("charges.pdf", "", None, "charges", "application/pdf"),
    ("faq", "", None, "faqs", "text/html"),
]
OPERATORS = {role: f"synthetic-test-token-only-{role}-offline" for role in ("monitor", "refresh", "review", "publish")}


def prepare(root):
    (root / "snapshots").mkdir()
    (root / "sitemaps").mkdir()
    rows = []
    rules = []
    for index, (name, product, rule_category, group, media) in enumerate(SOURCES):
        url = f"{BASE}/{name}"
        filename = name if name.endswith(".pdf") else name + ".html"
        if index < 2:
            amount = (2300, 4200)[index]
            body = (f'<html><head><title>{product.title()} synthetic terms</title>'
                    '<meta name="effective-date" content="2025-07-01"></head><main><h1>Balances</h1>'
                    '<table><caption>Monthly requirements</caption><tr><th>Minimum monthly balance</th></tr>'
                    f'<tr><td>INR {amount}</td></tr></table></main></html>')
        elif index != 3:
            body = (f"<html><title>{group} synthetic terms</title><main><h1>Published information</h1>"
                    "<p>A bank statement summarises posted transactions.</p></main></html>")
        if index == 3:
            (root / "snapshots" / filename).write_bytes((FIXTURES / "g1" / "disputes.pdf").read_bytes())
        else:
            (root / "snapshots" / filename).write_text(body, encoding="utf-8")
        rows.append({"url": url, "local_path": "snapshots/" + filename,
                     "retrieved_at": (datetime.now(UTC) - timedelta(minutes=30)).replace(microsecond=0).isoformat(),
                     "category": group, "content_type": media})
        rules.append({"url": url, "product": product, "category": rule_category, "authority": "published-terms"})
    manifest = Manifest.model_validate({
        "corpus": "approved", "approval_reference": "Synthetic offline regression",
        "domains": ["offline-docs.example.invalid"], "document_seeds": [row["url"] for row in rows],
        "document_rules": rules, "workers": 1, "retries": 0,
    })
    write_inventory(root, rows)
    return manifest, rows


def write_inventory(root, rows):
    with (root / "manifest.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def test_saved_faq_ignores_precursor_script_and_withholds_unmapped_tables(tmp_path):
    manifest, rows = prepare(tmp_path)
    source = rows[-1]
    path = tmp_path / source["local_path"]
    html = """
    <html><head><title>Synthetic questions</title><script>
    var src = '/cdn-cgi/challenge-platform/scripts/precursor/main.js?ray=aaaaaaaaaaaaaaaa';
    </script></head><main>
    <div class="faq-question">Can I change the date?</div>
    <div class="faq-answer" hidden><p>Use the published servicing request.</p></div>
    <div class="faq-question">What are the charges?</div>
    <div class="faq-answer" hidden><table><tr><td>Unmapped table</td></tr></table></div>
    </main></html>
    """
    path.write_text(html, encoding="utf-8")
    inventory = CsvSnapshotInventory(manifest, tmp_path)
    attempt = inventory.fetch(source["url"], "document")
    assert attempt.status == "discovered"
    parsed = parse_html(attempt.body, source["url"], saved_category="faqs")
    assert parsed.omitted_sections == 1
    assert [section.excerpt for section in parsed.sections] == [
        "Can I change the date?\nUse the published servicing request."
    ]
    path.write_text(html.replace("scripts/precursor/main.js", "orchestrate/chl_page/v1"), encoding="utf-8")
    assert inventory.fetch(source["url"], "document").status == "failed"


def test_saved_rate_table_keeps_tenor_scope_date_and_rate_in_same_evidence():
    document = b"""
    <html><title>Synthetic term rates</title><main>
    <h2>Resident Fixed Deposit rates below INR 500,000</h2>
    <p>Applicable Interest Rates on Fixed Deposits w.e.f. 5th June, 2025</p>
    <table><tr><td>Tenures</td><td>Interest Rates (per annum)</td></tr>
    <tr><td>12 months</td><td>4.2%</td></tr></table>
    </main></html>
    """
    with pytest.raises(IncompleteDocument, match="ambiguous"):
        parse_html(document, BASE)
    parsed = parse_html(document, BASE, saved_category="fixed_deposits")
    assert parsed.effective_date.isoformat() == "2025-06-05"
    row = next(section for section in parsed.sections if section.kind == "table-row")
    assert row.excerpt == (
        "Resident Fixed Deposit rates below INR 500,000\n"
        "Applicable Interest Rates on Fixed Deposits w.e.f. 5th June, 2025\n"
        "Tenures: 12 months | Interest Rates (per annum): 4.2%"
    )


def test_saved_accordion_preserves_list_boundaries_without_duplicating_the_heading():
    plain = b"""<html><title>Fixture</title><main><h3>Eligibility</h3>
    <p>Requirements:</p><ul><li>Keep the stated balance</li><li>Meet the minimum age</li></ul>
    </main></html>"""
    saved = plain.replace(b"<h3>Eligibility</h3>", b'<h3><p class="MsoNormal">Eligibility</p></h3>')
    saved = saved.replace(b"<p>Requirements", b"<p><p>Requirements").replace(b"</ul>", b"</ul></p>")
    assert parse_html(saved, BASE, saved_category="savings") == parse_html(plain, BASE, saved_category="savings")


def test_local_xml_is_only_a_hint_and_missing_files_are_reported(tmp_path):
    manifest, rows = prepare(tmp_path)
    (tmp_path / "sitemaps" / "parent.xml").write_text(
        "<sitemapindex><sitemap><loc>https://external.example.invalid/map.xml</loc></sitemap></sitemapindex>"
    )
    (tmp_path / "sitemaps" / "entries.xml").write_text(
        f"<urlset><url><loc>{BASE}/orchard</loc></url><url><loc>{BASE}/outside</loc></url></urlset>"
    )
    write_inventory(tmp_path, rows + [rows[0]])
    inventory = CsvSnapshotInventory(manifest, tmp_path)
    attempts, seeds = inventory.discover()
    assert len(seeds) == 5 and len(attempts) == 1 and attempts[0].status == "duplicate"
    assert inventory.discovery == {"files": 2, "matched_manifest_urls": 1, "outside_manifest_entries": 1,
                                   "invalid_files": 0, "unfollowed_index_entries": 1}
    (tmp_path / rows[0]["local_path"]).unlink()
    assert inventory.fetch(rows[0]["url"], "document").status == "failed"
    write_inventory(tmp_path, rows + [rows[0] | {"local_path": "snapshots/other.html"}])
    with pytest.raises(CrawlError, match="Conflicting inventory rows"):
        CsvSnapshotInventory(manifest, tmp_path)


def test_refresh_staging_pins_bytes_and_reports_material_evidence(tmp_path):
    previous, incoming = tmp_path / "previous", tmp_path / "incoming"
    previous.mkdir()
    incoming.mkdir()
    manifest, rows = prepare(previous)
    entries = []
    for row in rows:
        old = previous / row["local_path"]
        payload = old.read_bytes()
        if old.name == "orchard.html":
            payload = payload.replace(b"2300", b"2700")
        if old.name == "kite.html":
            payload += b"<!-- only formatting -->"
        (incoming / old.name).write_bytes(payload)
        entries.append(dict(url=row["url"], file=old.name, captured_at=row["retrieved_at"],
                            media_type=row["content_type"], sha256=sha256(payload).hexdigest()))
    record = incoming / "captures.json"
    bundle = {"approval_reference": manifest.approval_reference, "entries": entries}
    record.write_text(json.dumps(bundle), encoding="utf-8")
    output = tmp_path / "staged"
    with pytest.raises(CrawlError, match="genuine later capture"):
        prepare_refresh(manifest, previous, record, output)
    for entry in entries:
        entry["captured_at"] = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    record.write_text(json.dumps(bundle), encoding="utf-8")
    result = {row["url"]: row for row in prepare_refresh(manifest, previous, record, output)}
    assert result[rows[0]["url"]]["classification"] == "material"
    assert result[rows[0]["url"]]["changed_sections"] == 1
    assert result[rows[1]["url"]]["classification"] == "formatting"
    assert result[rows[2]["url"]]["classification"] == "unchanged"
    inventory = CsvSnapshotInventory(manifest, output)
    assert inventory.fetch(rows[0]["url"], "document").status == "discovered"
    (output / rows[0]["local_path"]).write_bytes(b"tampered")
    assert inventory.fetch(rows[0]["url"], "document").status == "failed"


@pytest.mark.skipif(os.getenv("COMPASS_TEST_OFFLINE_DB") != "1", reason="requires a pristine disposable PostgreSQL database")
def test_admin_import_reviews_activation_and_reimport(tmp_path):
    manifest, rows = prepare(tmp_path)
    cfg = Settings(retrieval_profile="g4-approved", provider_mode="deterministic-only",
                   offline_data_dir=tmp_path, recovery_store=tmp_path / "fence.sqlite3",
                   admin_role_tokens=OPERATORS)
    engine = database_engine(cfg)
    store = RecoveryStore(cfg.recovery_store)

    def auth(role):
        return {"Authorization": "Bearer " + OPERATORS[role]}

    def refresh(client):
        result = client.post("/api/v1/admin/refresh", headers=auth("refresh"), json={"scenario": "inventory"})
        assert result.status_code == 202
        job = result.json()["job_id"]
        assert work_once(engine, lambda _: CsvSnapshotInventory(manifest, tmp_path), "approved", store=store) == job
        with engine.connect() as connection:
            return connection.execute(text("SELECT candidate,state,impact FROM refresh_jobs WHERE id=:id"), {"id": job}).one()

    def review_release(client, release):
        with engine.connect() as connection:
            review_ids = connection.execute(text("SELECT required_reviews FROM release_lifecycle WHERE release_id=:r"),
                                            {"r": release}).scalar_one()
        assert review_ids
        for identifier in review_ids:
            reply = client.post(f"/api/v1/admin/releases/{release}/review", headers=auth("review"),
                                json={"item_id": identifier, "decision": "approved", "rationale": "Checked synthetic document"})
            assert reply.status_code == 200, reply.text
        return len(review_ids)

    def publish(client, release):
        return client.post(f"/api/v1/admin/releases/{release}/activate", headers=auth("publish"))

    def ask(client, query):
        return client.post("/api/v1/query", json={"query": query}).json()

    try:
        begin_recovery(engine, store, initialise=True, offline=True)
        with (patch("app.crawl.NetworkTransport.__call__", side_effect=AssertionError("offline")),
              patch("app.model_adapters.ModelAdapter.__init__", side_effect=AssertionError("offline")),
              TestClient(create_app(cfg)) as client):
            assert client.get("/readyz").status_code == 503
            assert client.post("/api/v1/admin/refresh", json={"scenario": "inventory"}).status_code == 401
            release, state, impact = refresh(client)
            assert state == "complete" and impact["coverage"]["supplied"] == 5 and impact["coverage"]["fetched"] == 0
            assert set(impact["by_category"]) == {"savings", "fixed_deposits", "credit_cards", "charges", "faqs"}
            assert publish(client, release).status_code == 409
            review_release(client, release)
            assert publish(client, release).status_code == 200
            original = ask(client, "Blue Orchard का मासिक न्यूनतम बैलेंस कितना है?")
            assert original["language"] == "hi" and "2300" in original["answer"], original
            assert original["citations"][0]["url"] == rows[0]["url"]
            comparison = ask(client, "Compare Blue Orchard and Indigo Kite by monthly minimum balance.")
            assert comparison["status"] == "answered" and {row["url"] for row in comparison["citations"]} == {
                rows[0]["url"], rows[1]["url"]
            }
            path = tmp_path / rows[0]["local_path"]
            with engine.begin() as connection:
                chunk = connection.execute(text("SELECT chunk_id FROM evidence WHERE id=:id"),
                                           {"id": int(original["citations"][0]["id"])}).scalar_one()
                store_embedding(connection, chunk, "synthetic-vector-reuse", 2, [1.0, 0.0])
                store_embedding(connection, chunk, "synthetic-test-only", 2, [1.0, 0.0], test_only=True)
            path.write_bytes(path.read_bytes() + b"<!-- layout changed only -->")
            rows[0]["retrieved_at"] = (datetime.now(UTC) - timedelta(minutes=15)).replace(microsecond=0).isoformat()
            write_inventory(tmp_path, rows)
            formatting, state, impact = refresh(client)
            assert state == "complete" and formatting != release and not impact["quarantined_versions"]
            with engine.connect() as connection:
                lifecycle = connection.execute(text("SELECT required_reviews,checks FROM release_lifecycle WHERE release_id=:r"),
                                               {"r": formatting}).one()
                assert not lifecycle.required_reviews
                reuse = next(check for check in lifecycle.checks if check["name"] == "equivalent offline evidence reuse")
                assert reuse["details"]["reviewed_items"] > 0 and reuse["details"]["verified_vectors"] == 1
            assert publish(client, formatting).status_code == 200
            formatted = ask(client, "What is the monthly minimum balance for Blue Orchard?")
            assert "2300" in formatted["answer"]
            assert formatted["citations"][0]["source_version"] != original["citations"][0]["source_version"]
            path.write_text(path.read_text(encoding="utf-8").replace("2300", "2700"), encoding="utf-8")
            stale, state, stale_impact = refresh(client)
            assert stale is None and state == "failed" and stale_impact["coverage"]["failed"] == 1
            rows[0]["retrieved_at"] = (datetime.now(UTC) - timedelta(minutes=5)).replace(microsecond=0).isoformat()
            write_inventory(tmp_path, rows)
            changed, state, impact = refresh(client)
            assert state == "complete" and changed != release and impact["quarantined_versions"]
            withheld = ask(client, "What is the monthly minimum balance for Blue Orchard?")
            assert withheld["status"] == "abstained" and not withheld["citations"]
            assert publish(client, changed).status_code == 409
            review_release(client, changed)
            assert publish(client, changed).status_code == 200
            answer = ask(client, "Blue Orchard ka minimum balance kitna hai?")
            assert answer["language"] == "hinglish" and "2700" in answer["answer"], answer
            assert answer["citations"][0]["source_version"] != original["citations"][0]["source_version"]
            assert answer["citations"][0]["url"] == rows[0]["url"]
            unchanged, state, _ = refresh(client)
            assert unchanged is None and state == "complete"
            with engine.connect() as connection:
                checked = connection.execute(text("""
                    SELECT max(fetched_at) FROM crawl_attempts WHERE canonical_url=:url AND status='indexed'
                """), {"url": rows[0]["url"]}).scalar_one()
                assert checked.isoformat() == rows[0]["retrieved_at"]
            path.write_text(
                path.read_text(encoding="utf-8").replace("</table>", "<tr><td>INR 8100</td></tr></table>"),
                encoding="utf-8",
            )
            rows[0]["retrieved_at"] = (datetime.now(UTC) - timedelta(minutes=1)).replace(microsecond=0).isoformat()
            write_inventory(tmp_path, rows)
            conflict, state, impact = refresh(client)
            assert state == "complete" and conflict and impact["quarantined_versions"]
            with engine.connect() as connection:
                assert connection.execute(text("SELECT state FROM release_lifecycle WHERE release_id=:r"),
                                          {"r": conflict}).scalar_one() == "quarantined"
            assert publish(client, conflict).status_code == 409
            begin_recovery(engine, store)
            with pytest.raises(TransitionError, match="Offline activation"):
                activate(engine, changed, corpus="approved", store=store, recovery=True)
            assert client.get("/readyz").status_code == 503
    finally:
        engine.dispose()
