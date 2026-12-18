import json
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.banking import Assessment, Candidate, Scope, Truth, execute
from app.compiler import exact_provenance, validate_candidate
from app.config import Settings
from app.content import ingest_content
from app.conversation import SharedSessions
from app.crawl import Crawler, FixtureTransport, Manifest
from app.db import database_engine
from app.evolve import TransitionError, activate, enqueue, review_item, work_once
from app.extraction import parse_pdf
from app.intake import compile_page, proposes
from app.main import create_app
from app.model_adapters import ModelAdapter, ProviderUnavailable
from app.recovery import RecoveryStore, begin_recovery
from app.structured import table_definitions

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "g4"
BASE = "https://inventory.example.invalid"
OPERATORS = {role: f"test-only-{role}-" * 4 for role in ("monitor", "refresh", "review", "publish")}


def test_extracts_bordered_pdf_table_and_preserves_row_evidence():
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 45), "Fictional Kestrel account schedule")
        for y in (100, 130, 160):
            page.draw_line((40, y), (380, y))
        for x in (40, 180, 380):
            page.draw_line((x, 100), (x, 160))
        page.insert_text((45, 120), "Branch type")
        page.insert_text((185, 120), "Minimum monthly balance")
        page.insert_text((45, 150), "urban")
        page.insert_text((185, 150), "INR 3,400")
        parsed = parse_pdf(pdf.tobytes())
    row = next(section for section in parsed.sections if section.kind == "table-row")
    assert row.locator == "PDF page 1 / Table 1 / Row 1"
    assert row.cells == ("urban", "INR 3,400")
    assert row.excerpt == "Branch type: urban | Minimum monthly balance: INR 3,400"
    from dataclasses import asdict

    [definition] = table_definitions(asdict(row), None)
    assert definition.value.amount == 3400 and definition.scope.branch == "urban"


def test_roles_configuration_and_rate_limits(monkeypatch):
    monkeypatch.setattr("app.main.monotonic", lambda: 60.0)
    config = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        admin_role_tokens=OPERATORS,
        query_requests_per_minute=5,
    )
    with TestClient(create_app(config)) as client:
        headers = {"Authorization": "Bearer " + OPERATORS["monitor"]}
        assert client.get("/api/v1/admin/status", headers=headers).json()["role"] == "monitor"
        assert (
            client.post("/api/v1/admin/refresh", headers=headers, json={"scenario": "original"}).status_code
            == 403
        )
        assert (
            client.post("/api/v1/admin/releases/other/activate", headers=headers, json={}).status_code == 403
        )
        assert client.post("/api/v1/admin/refresh", json={"scenario": "original"}).status_code == 401
        assert client.post("/api/v1/admin/refresh", content=b"x" * 8200).status_code == 413
        blocked = client.post("/api/v1/query", json={"query": "What are the conditions?"})
        assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "60"
        assert client.get("/healthz").status_code == 200
    with TestClient(create_app(Settings(retrieval_profile="g4-approved", provider_mode="live"))) as client:
        assert client.get("/readyz").status_code == 503
        assert client.post("/api/v1/query", json={"query": "What are the conditions?"}).status_code == 503


def test_provider_interfaces_propose_typed_data_and_fail_closed_without_credentials():
    with pytest.raises(ProviderUnavailable):
        ModelAdapter(Settings(retrieval_profile="g4-approved", provider_mode="live"))
    row = {
        "corpus": "approved",
        "snapshot": {
            "category": "deposit",
            "product": "paper kite",
            "sections": [
                {"locator": "Custom caption", "excerpt": "Starting amount is INR 2,100.", "kind": "section"}
            ],
        },
        "product": "paper kite",
        "body": "Starting amount is INR 2,100.",
        "canonical_url": BASE + "/kite",
        "locator": "Custom caption",
        "effective_date": None,
    }
    response = Mock(
        output_text=json.dumps(
            {"definitions": [{"kind": "balance", "value": {"unit": "INR", "amount": 2100}}]}
        ),
        usage=None,
    )
    with patch("app.model_adapters.OpenAI") as sdk:
        sdk.return_value.responses.create.return_value = response
        config = Settings(
            retrieval_profile="g4-approved",
            provider_mode="live",
            provider="openai",
            allow_provider_calls=True,
            embedding_model="test-embed",
            generation_model="test-text",
            embedding_dimensions=3,
            openai_api_key="synthetic-sdk-test-value",
        )
        model = ModelAdapter(config)
        [proposal] = proposes(row, model)
    assert (
        proposal.extraction == "structured-model" and proposal.quote == row["body"] and exact_provenance(row)
    )
    assert model.usage.requests == 1
    assert validate_candidate(proposal, row) is None
    wrong = proposal.definition.value.model_copy(update={"amount": 2200})
    assert validate_candidate(
        proposal.model_copy(update={"definition": proposal.definition.model_copy(update={"value": wrong})}),
        row,
    )


@pytest.mark.parametrize("corpus", ["local", "approved"])
def test_inventory_review_freshness_and_replica_context(tmp_path, corpus):
    original = (FIXTURES / "blue-orchard.html").read_text(encoding="utf-8")
    (tmp_path / "product.html").write_text(original, encoding="utf-8")
    products = {"product": "blue orchard", "north": "north crane", "south": "south comet"}
    domain = f"{corpus}.inventory.example.invalid"
    base = "https://" + domain
    documents = "".join(f"<url><loc>{base}/{path}</loc></url>" for path in products)
    (tmp_path / "catalog.xml").write_text(f"<urlset>{documents}</urlset>", encoding="utf-8")
    scope = Manifest.model_validate(
        {
            "corpus": corpus,
            "approval_reference": "Test-only in-process reserved host fixture",
            "domains": [domain],
            "sitemap_seeds": [base + "/catalog.xml"],
            "sitemap_rules": [{"url": base + "/catalog.xml"}],
            "document_rules": [
                {
                    "url": base + "/" + path,
                    "product": product,
                    "category": "deposit",
                    "authority": "published-terms",
                }
                for path, product in products.items()
            ],
            "requests_per_second": 10,
        }
    )
    responses = {
        base + "/robots.txt": {"status": 404},
        base + "/catalog.xml": {"file": "catalog.xml", "headers": {"content-type": "application/xml"}},
        base + "/product": {"file": "product.html", "headers": {"content-type": "text/html"}},
    }
    responses.update({base + "/" + path: responses[base + "/product"] for path in ("north", "south")})
    engine = database_engine(Settings())
    recovery_path = tmp_path / "approved.sqlite3"
    store = RecoveryStore(recovery_path) if corpus == "approved" else None

    def supplier(_):
        return Crawler(scope, FixtureTransport(tmp_path, scope.max_bytes, responses))

    try:
        if store:
            begin_recovery(engine, store, initialise=True)
        removed = responses[base + "/south"]
        responses[base + "/south"] = {"status": 503}
        incomplete = ingest_content(engine, scope, supplier("inventory"), stage_only=True)
        assert (
            incomplete["document_coverage"]["indexed"] == 2 and incomplete["document_coverage"]["failed"] == 1
        )
        responses[base + "/south"] = removed
        from uuid import UUID

        resumed = ingest_content(
            engine, scope, supplier("inventory"), stage_only=True, resume=UUID(incomplete["run_id"])
        )
        assert resumed["document_coverage"] == {
            "discovered": 3,
            "fetched": 1,
            "reused": 2,
            "extracted": 3,
            "indexed": 3,
            "pending_review": 0,
            "failed": 0,
            "excluded": 0,
        }
        job = enqueue(engine, "inventory", corpus=corpus)
        assert work_once(engine, supplier, corpus, store=store) == job
        with engine.connect() as conn:
            result = conn.execute(
                text("SELECT state,candidate,impact FROM refresh_jobs WHERE id=:id"), {"id": job}
            ).one()
            assert (
                result.state == "complete"
                and result.candidate
                and result.impact["changes"][0]["kind"] == "added"
            )
            rows = conn.execute(
                text(
                    "SELECT id,product,payload,evidence_id,approval FROM knowledge_items WHERE release_id=:r ORDER BY product"
                ),
                {"r": result.candidate},
            ).all()
            assert len(rows) == 3
            row = rows[0]
            assert row.approval == "pending"
            rule = Candidate.model_validate(row.payload)
            assert rule.product == "blue orchard" and rule.category == "deposit"
            check = Assessment(
                age=21, branch="rural", channel="branch", monthly_balance=0, fixed_deposit=25000
            )
            assert (
                execute(
                    row.id, rule.product, rule.definition, check, result.candidate, str(row.evidence_id)
                ).outcome
                == Truth.TRUE
            )
        page = compile_page(engine, result.candidate, limit=2)
        assert page["examined"] == 2 and page["outcomes"]["proposed"] == 1
        with pytest.raises(TransitionError, match="approvals"):
            activate(engine, result.candidate, corpus=corpus, store=store, recovery=bool(store))
        for record in rows:
            review_item(
                engine,
                result.candidate,
                record.id,
                "approved",
                "Independently reviewed fictional table and scope",
                corpus=corpus,
                store=store,
            )
        activate(engine, result.candidate, corpus=corpus, store=store, recovery=bool(store))
        with TestClient(
            create_app(
                Settings(
                    retrieval_profile=f"g4-{corpus}",
                    provider_mode="fixture" if corpus == "local" else "deterministic-only",
                    recovery_store=recovery_path if store else None,
                )
            )
        ) as client:
            response = client.post(
                "/api/v1/query",
                json={
                    "query": "Am I eligible for blue orchard?",
                    "assessment": check.model_dump(mode="json"),
                },
            )
            assert response.json()["execution_traces"][0]["outcome"] == "TRUE"
        issuer, replica = SharedSessions(engine, corpus), SharedSessions(engine, corpus)
        key, _, _ = issuer.get(uuid4())
        issuer.remember(key, "blue orchard", Scope(channel="branch"))
        assert replica.get(key)[1] == "blue orchard"
        other = "approved" if corpus == "local" else "local"
        assert SharedSessions(engine, other).get(key)[1] == "" and replica.get(uuid4())[1] == ""
        with engine.begin() as conn:
            conn.execute(text("UPDATE customer_sessions SET expires_at=now() WHERE id=:id"), {"id": key})
            conn.execute(
                text("""INSERT INTO knowledge_edges(release_id,source_node,target_node,relation,owner_id)
                         VALUES (:r,'item:'||:child,'item:'||:parent,'DEPENDS_ON_FACT',:child)"""),
                [
                    {"r": result.candidate, "parent": parent.id, "child": child.id}
                    for parent, child in zip(rows, [rows[1], rows[2], rows[0]], strict=True)
                ],
            )
        assert replica.get(key)[1] == ""
        (tmp_path / "changed.html").write_text(original.replace("7,500", "8,000"), encoding="utf-8")
        responses[base + "/product"] = {"file": "changed.html", "headers": {"content-type": "text/html"}}
        changed = enqueue(engine, "inventory", corpus=corpus)
        assert work_once(engine, supplier, corpus, store=store) == changed
        with engine.connect() as conn:
            impact = conn.execute(
                text("SELECT impact FROM refresh_jobs WHERE id=:id"), {"id": changed}
            ).scalar_one()
            assert [entry["kind"] for entry in impact["changes"]] == ["material"]
            assert {item["product"] for item in impact["affected"]} == set(products.values())
            assert len(impact["quarantined_versions"]) == 3
            assert (
                conn.execute(
                    text("SELECT count(*) FROM serving_release_members WHERE release_id=:r"),
                    {"r": result.candidate},
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_expired_evidence_reenters_only_after_successful_check():
    engine = database_engine(Settings())
    try:
        with engine.begin() as conn:
            source = conn.execute(
                text("""
                INSERT INTO sources(canonical_url,title,approved_scope) VALUES (:url,'Fictional archived terms','local') RETURNING id
            """),
                {"url": BASE + "/" + uuid4().hex},
            ).scalar_one()
            version = conn.execute(
                text("""
                INSERT INTO source_versions(source_id,content_hash,parser_version,snapshot,fetched_at)
                VALUES(:source,:digest,'test','{}',now()-INTERVAL '25 hours') RETURNING id
            """),
                {"source": source, "digest": uuid4().hex * 2},
            ).scalar_one()
            freshness = text("SELECT 1 FROM fresh_source_versions WHERE id=:version")
            assert conn.execute(freshness, {"version": version}).scalar() is None
            run = uuid4()
            conn.execute(
                text("INSERT INTO crawl_runs(id,corpus,manifest_hash) VALUES (:run,'local',:hash)"),
                {"run": run, "hash": uuid4().hex * 2},
            )
            attempt = text("""
                INSERT INTO crawl_attempts(run_id,original_url,kind,status,source_version_id,fetched_at)
                VALUES(:run,:url,'document',:status,:version,now())
            """)
            conn.execute(
                attempt, {"run": run, "url": BASE + "/failed", "version": version, "status": "failed"}
            )
            assert conn.execute(freshness, {"version": version}).scalar() is None
            conn.execute(
                attempt, {"run": run, "url": BASE + "/indexed", "version": version, "status": "indexed"}
            )
            assert conn.execute(freshness, {"version": version}).scalar() == 1
    finally:
        engine.dispose()
