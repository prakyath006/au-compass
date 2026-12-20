import base64
import json
import struct
from datetime import date
from decimal import Decimal
import os
from uuid import uuid4

import pytest
import httpx
from fastapi.testclient import TestClient
from openai import OpenAI
from pydantic import ValidationError
from sqlalchemy import text

from app.banking import Assessment, Truth, definition_applicability, execute
from app.compiler import overlapping_rates, validate_candidate
from app.config import Settings
from app.conversation import SessionState
from app.db import database_engine
from app.evolve import work_once
from app.intake import proposes
from app.main import create_app
from app.planner import direct_fact_kind, plan_deterministic, resolve_products
from app.recovery import RecoveryStore, begin_recovery
from app.search import store_embedding
from app.snapshot_crawl import CsvSnapshotInventory
from app.structured import rate_definition


def record(body, *, category="savings", product="ember savings", heading="Eligibility", section=None):
    locator = f"Synthetic account terms / {heading} [1]"
    return {
        "product": product, "body": body, "locator": locator,
        "canonical_url": "https://terms.example.invalid/product",
        "effective_date": date(2026, 1, 1), "corpus": "approved",
        "snapshot": {
            "product": product, "category": category,
            "sections": [{"locator": locator, "excerpt": body, "headings": [heading], **(section or {})}],
        },
    }


def balance_record():
    return record(
        "To be eligible for this program, you must maintain an Average Monthly Balance (AMB) as below:\n"
        "Urban Branches: Average Monthly Balance of INR 6,200 or Fixed Deposit of INR 1,40,000\n"
        "Core Branches: Average Monthly Balance of INR 4,100 or Fixed Deposit of INR 70,000\n"
        "Be a citizen of India\nBe 19 years of age or above"
    )


@pytest.mark.parametrize(("inputs", "outcome"), [
    ({"monthly_balance": 4100}, Truth.TRUE),
    ({"monthly_balance": 4000, "fixed_deposit": 70000}, Truth.TRUE),
    ({"monthly_balance": 4099, "fixed_deposit": 69999}, Truth.FALSE),
    ({"monthly_balance": 4000}, Truth.UNKNOWN),
    ({"monthly_balance": 4100, "age": 18}, Truth.FALSE),
    ({"monthly_balance": 4100, "indian_citizen": False}, Truth.FALSE),
    ({"monthly_balance": 4100, "indian_citizen": None}, Truth.UNKNOWN),
    ({"monthly_balance": 4100, "branch": "urban"}, Truth.UNKNOWN),
    ({"monthly_balance": 4100, "branch": None}, Truth.UNKNOWN),
])
def test_alternative_balance_eligibility(inputs, outcome):
    row = balance_record()
    urban, core = proposes(row)
    assert urban.definition.scope.branch == "urban"
    assert core.definition.scope.branch == "core"
    assert validate_candidate(core, row) is None
    values = Assessment(**({"age": 19, "indian_citizen": True, "branch": "core"} | inputs))
    result = execute("rule", row["product"], core.definition, values, "release", "1")
    assert result.outcome == outcome
    if values.branch == "urban":
        assert result.applicable == Truth.FALSE
    if values.branch is None:
        assert "branch" in result.missing


def test_unmapped_savings_condition_and_relabelled_claim_are_rejected():
    row = balance_record()
    _, core = proposes(row)
    assert not proposes(record(row["body"] + "\nStudents are excluded"))
    assert not proposes(record(row["body"].replace(" or Fixed Deposit", " and Fixed Deposit")))
    assert validate_candidate(core.model_copy(update={"product": "other savings"}), row)


def test_joining_and_annual_fee_are_distinct_and_qualified():
    row = record("Lifetime free Credit Card with No Joining or Annual Fee.",
                 category="card", product="ember card", heading="Fees & Charges")
    fees = proposes(row)
    assert {rule.definition.kind for rule in fees} == {"joining_fee", "annual_fee"}
    assert all(rule.definition.value.amount == Decimal("0") and validate_candidate(rule, row) is None for rule in fees)
    assert not proposes(record(row["body"] + " Offer expires next month.",
                               category="card", product="ember card", heading="Fees & Charges"))
    assert not proposes(record("No Annual Fee if monthly spending exceeds INR 300",
                               category="card", product="ember card", heading="Fees & Charges"))
    wrong = fees[0].model_copy(update={"definition": fees[0].definition.model_copy(update={
        "value": fees[0].definition.value.model_copy(update={"amount": Decimal("25")})
    })})
    assert validate_candidate(wrong, row)


def test_ambiguous_products_cannot_select_a_direct_financial_fact():
    products = ["ember travel card", "ember rewards card"]
    session = SessionState(uuid4())
    query = "What is the annual fee for Ember card?"
    resolution = resolve_products(query, products)
    plan = plan_deterministic(query, "en", resolution, session)
    assert direct_fact_kind(query, plan, resolution) is None
    query = "What is the annual fee for Ember travel card?"
    resolution = resolve_products(query, products)
    assert direct_fact_kind(query, plan_deterministic(query, "en", resolution, session), resolution) == "annual_fee"


def test_scoped_provider_requires_release_pin_budget_and_no_other_network_adapters(tmp_path):
    fields = dict(database_url="postgresql+psycopg://u:p@localhost/synthetic",
                  retrieval_profile="g4-approved", offline_data_dir=tmp_path,
                  provider_mode="live", provider="openai", allow_provider_calls=True, provider_retries=0,
                  offline_inference_release="approved-" + "a" * 64, model_spend_limit_usd=Decimal("0.012"))
    assert Settings(**fields).offline_inference_release == fields["offline_inference_release"]
    for unsafe in ({"offline_inference_release": None}, {"model_spend_limit_usd": None},
                   {"allow_live_crawl": True}, {"allow_speech_calls": True}, {"provider_retries": 1}):
        with pytest.raises(ValidationError):
            Settings(**(fields | unsafe))


def test_filler_normalisation_allows_paraphrase_verbs_without_dropping_safety_terms():
    from app.search import terms_for

    # Conversational framing verbs should not become mandatory lexical tokens.
    assert terms_for("Could you explain what digital statements benefit Juniper Savings offers?") == [
        "digital", "statements", "benefit", "juniper", "savings"
    ]
    # Negative cases: product names, unsupported attributes, and misleading terms must remain required.
    assert "paper" in terms_for("Could you explain the paper statements benefit of Juniper Savings?")
    assert "locker" in terms_for("Could you explain the locker rent of Juniper Savings?")
    assert "maple" in terms_for("Could you explain the digital statements benefit of Maple Savings?")


def rate_table(**updates):
    terms = {
        "Tenure range": "12 months 1 day to less than 15 months",
        "Deposit amount range": "INR 1,000 to less than INR 50,000",
        "Withdrawal variant": "Non-callable", "Payout frequency": "Monthly",
        "Customer segment": "Resident Indian individual, senior age 60 or above, with existing relationship",
        "Interest rate (per annum)": "5.25%",
    } | updates
    return {"kind": "table-row", "headers": list(terms), "cells": list(terms.values())}


@pytest.mark.parametrize(("updates", "outcome"), [
    ({}, Truth.TRUE),
    ({"tenor": {"months": 12}}, Truth.FALSE),
    ({"tenor": {"months": 15}}, Truth.FALSE),
    ({"deposit_principal": 999}, Truth.FALSE),
    ({"deposit_principal": 50000}, Truth.FALSE),
    ({"payout": "standard"}, Truth.FALSE),
    ({"deposit_variant": "callable"}, Truth.FALSE),
    ({"age": 59}, Truth.FALSE),
    ({"resident_indian_individual": False}, Truth.FALSE),
    ({"existing_customer": False}, Truth.FALSE),
    ({"existing_customer": None}, Truth.UNKNOWN),
    ({"tenor": None}, Truth.UNKNOWN),
])
def test_rate_window_respects_conditions_and_boundaries(updates, outcome):
    section = rate_table()
    row = record(" | ".join(section["cells"]), category="deposit", product="ember deposit", section=section)
    candidate, = proposes(row)
    assert validate_candidate(candidate, row) is None
    assessment = Assessment(**({
        "tenor": {"months": 12, "days": 1}, "deposit_principal": 1000, "payout": "monthly",
        "deposit_variant": "non-callable", "customer_category": "senior", "age": 60,
        "resident_indian_individual": True, "existing_customer": True,
    } | updates))
    assert definition_applicability(candidate.definition, assessment) == outcome


def test_rate_windows_disallow_unmapped_columns_and_respect_adjacent_ranges():
    today = date(2026, 1, 1)
    first = rate_definition(rate_table(), today)
    adjacent = rate_definition(rate_table(**{"Tenure range": "15 months to 24 months"}), today)
    assert not overlapping_rates(first.rate_window, adjacent.rate_window)
    assert overlapping_rates(first.rate_window, first.rate_window)
    assert not rate_definition(rate_table(**{"Customer segment": "Senior"}), today)
    assert not rate_definition(rate_table(Footnote="Terms apply"), today)
    assert not rate_definition(rate_table(), None)


@pytest.mark.skipif(os.getenv("COMPASS_TEST_REVIEWED_DB") != "1", reason="requires an isolated pristine PostgreSQL database")
def test_reviewed_rules_through_customer_and_admin_api(tmp_path, monkeypatch):
    from test_offline_inventory import OPERATORS, prepare

    manifest, rows = prepare(tmp_path)
    card_url = rows[2]["url"]
    manifest = manifest.model_copy(update={"document_rules": [
        rule.model_copy(update={"product": "dove credit card"}) if rule.url == card_url else rule
        for rule in manifest.document_rules
    ]})
    conditions = balance_record()["body"].splitlines()
    (tmp_path / rows[0]["local_path"]).write_text(
        "<html><title>Orchard test terms</title><main><h2>Eligibility</h2>"
        + "".join(f"<p>{line}</p>" for line in conditions) + "</main></html>", encoding="utf-8"
    )
    rate = rate_table()
    (tmp_path / rows[1]["local_path"]).write_text(
        "<html><head><title>Kite test rate</title><meta name='effective-date' content='2026-01-01'></head>"
        "<main><h2>Rates</h2><table><tr>"
        + "".join(f"<th>{heading}</th>" for heading in rate["headers"])
        + "</tr><tr>" + "".join(f"<td>{value}</td>" for value in rate["cells"])
        + "</tr></table></main></html>", encoding="utf-8"
    )
    (tmp_path / rows[2]["local_path"]).write_text(
        "<html><title>Dove test card</title><main><h2>Fees &amp; Charges</h2>"
        "<p>Lifetime free Credit Card with No Joining or Annual Fee.</p></main></html>", encoding="utf-8"
    )
    (tmp_path / rows[4]["local_path"]).write_text(
        "<html><title>Test account questions</title><main>"
        "<div class='faq-question'>Does the deposit in FD use the signed instruction?</div>"
        "<div class='faq-answer'>The signed instruction applies. See All</div>"
        "<div class='faq-question'>What penalty applies to a missing instruction?</div>"
        "<div class='faq-answer'><table><tr><td>INR 7,100</td></tr></table></div>"
        "</main></html>", encoding="utf-8"
    )
    config = Settings(retrieval_profile="g4-approved", provider_mode="deterministic-only", offline_data_dir=tmp_path,
                      recovery_store=tmp_path / "fence.sqlite3", admin_role_tokens=OPERATORS)
    store = RecoveryStore(config.recovery_store)
    engine = database_engine(config)

    def auth(role):
        return {"Authorization": f"Bearer {OPERATORS[role]}"}

    try:
        begin_recovery(engine, store, initialise=True, offline=True)
        with TestClient(create_app(config)) as client:
            queued = client.post("/api/v1/admin/refresh", headers=auth("refresh"), json={"scenario": "inventory"})
            assert queued.status_code == 202
            job = queued.json()["job_id"]
            assert work_once(engine, lambda _: CsvSnapshotInventory(manifest, tmp_path), "approved", store=store) == job
            with engine.connect() as conn:
                release, reviews = conn.execute(text("SELECT release_id,required_reviews FROM release_lifecycle")).one()
            assert len(reviews) == 5
            endpoint = f"/api/v1/admin/releases/{release}"
            assert client.post(endpoint + "/activate", headers=auth("publish")).status_code == 409
            for item in reviews:
                review = client.post(endpoint + "/review", headers=auth("review"),
                                     json={"item_id": item, "decision": "approved", "rationale": "Verified synthetic terms"})
                assert review.status_code == 200
            assert client.post(endpoint + "/activate", headers=auth("publish")).status_code == 200

            def query(question, assessment=None):
                return client.post("/api/v1/query", json={"query": question, "assessment": assessment}).json()

            fee = query("What is the annual fee for Dove Credit Card?")
            assert fee["status"] == "answered" and "Annual fee" in fee["answer"]
            assert fee["citations"][0]["url"] == rows[2]["url"]
            out_of_scope_card = query("Make a cash withdrawal using my Dove Credit Card.")
            assert out_of_scope_card["status"] == "abstained" and not out_of_scope_card["citations"]
            assessment = {"branch": "core", "age": 19, "indian_citizen": True, "fixed_deposit": 70000}
            decision = query("Am I eligible for Blue Orchard?", assessment)
            assert decision["status"] == "answered" and "satisfied" in decision["answer"], decision
            assert decision["citations"][0]["url"] == rows[0]["url"]
            unknown = query("Am I eligible for Blue Orchard?", assessment | {"indian_citizen": None})
            assert unknown["status"] == "clarification"
            ambiguous = query("Am I eligible for Blue Orchard?", assessment | {"branch": None})
            assert ambiguous["status"] == "clarification"
            hindi = query("मैं 21 साल का भारतीय नागरिक हूँ। कोर शाखा में मेरा औसत मासिक बैलेंस ₹4,101 है। क्या मैं Blue Orchard के लिए पात्र हूँ?")
            assert hindi["status"] == "answered" and "पूरी होती हैं" in hindi["answer"], hindi
            roman = query("Main 21 saal ka Indian citizen hoon. Core branch mein mera monthly average balance INR 4100 hai. Kya main Blue Orchard ke liye eligible hoon?")
            assert roman["status"] == "answered" and "published conditions meet hoti hain" in roman["answer"], roman
            missing = query("मैं 21 साल का हूँ। कोर शाखा में मेरा औसत मासिक बैलेंस ₹4,101 है। क्या मैं Blue Orchard के लिए पात्र हूँ?")
            assert missing["status"] == "clarification" and "नागरिकता" in missing["clarification"], missing
            comparison = query("Compare the urban and core branch average monthly balance for Blue Orchard.")
            assert comparison["status"] == "answered" and len(comparison["claims"]) == 2, comparison
            fees = query("Dove Credit Card ki joining fee aur yearly membership fee kya hain?")
            assert fees["status"] == "answered" and len(fees["claims"]) == 2, fees
            unsupported = query("What is the joining fee and cash withdrawal limit for Dove Credit Card?")
            assert unsupported["status"] == "abstained" and not unsupported["citations"]
            rate_question = "What is the annual interest rate for Indigo Kite?"
            terms = {"tenor": {"months": 12, "days": 1}, "deposit_principal": 1000, "payout": "monthly",
                     "deposit_variant": "non-callable", "customer_category": "senior", "age": 60,
                     "resident_indian_individual": True, "existing_customer": True}
            quoted = query(rate_question, terms)
            assert quoted["status"] == "answered" and "5.25%" in quoted["answer"], quoted
            assert quoted["citations"][0]["url"] == rows[1]["url"]
            unknown_rate = query(rate_question, terms | {"payout": None})
            assert unknown_rate["status"] == "clarification" and "5.25%" not in unknown_rate["answer"]
            outside = query(rate_question, terms | {"deposit_principal": 50000})
            assert outside["status"] == "abstained" and not outside["citations"]
            faq = query("Does the deposit in FD use the signed instruction?")
            assert faq["status"] == "answered" and faq["answer"] == "The signed instruction applies."
            assert faq["citations"][0]["url"] == rows[4]["url"]
            omitted = query("What penalty applies to a missing instruction?")
            assert omitted["status"] == "abstained" and not omitted["citations"]

        with engine.begin() as conn:
            chunks = conn.execute(text("SELECT id FROM chunks ORDER BY id")).scalars().all()
            for chunk in chunks:
                store_embedding(conn, chunk, "openai:text-embedding-3-small", 3, [1, 0, 0])
        live = Settings(
            database_url=config.database_url, retrieval_profile="g4-approved", provider_mode="live",
            offline_data_dir=tmp_path, recovery_store=config.recovery_store, offline_inference_release=release,
            allow_provider_calls=True, provider="openai", openai_api_key="synthetic-fixture-key",
            embedding_model="text-embedding-3-small", generation_model="gpt-6-luna", embedding_dimensions=3,
            provider_retries=0, model_spend_limit_usd=Decimal("0.012"), enable_grounded_generation=False,
            cost_input_per_million_usd=Decimal("0.10"), cost_output_per_million_usd=Decimal("0.50"),
            cost_embedding_per_million_usd=Decimal("0.02"),
        )
        stages = []
        bad_selection = False

        def fixture(request):
            payload = json.loads(request.read())
            if request.url.path.endswith("/embeddings"):
                stages.append("embedding")
                vector = base64.b64encode(struct.pack("<3f", 1, 0, 0)).decode()
                return httpx.Response(200, json={"model": live.embedding_model,
                    "data": [{"index": 0, "embedding": vector}], "usage": {"prompt_tokens": 8, "total_tokens": 8}})
            kind = payload["text"]["format"]["name"]
            stages.append(kind)
            assert kind == "grounded_information"
            offered = json.loads(payload["input"])["evidence"]
            assert 1 <= len(offered) <= 3 and all(len(item["excerpt"]) <= 1400 for item in offered)
            result = {"status": "answered", "missing": "none",
                      "evidence_ids": ["9999999" if bad_selection else offered[0]["id"]]}
            return httpx.Response(200, json={"output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(result)}
            ]}], "usage": {"input_tokens": 80, "output_tokens": 20, "total_tokens": 100}})

        with OpenAI(api_key="synthetic-fixture-key", max_retries=0,
                    http_client=httpx.Client(transport=httpx.MockTransport(fixture))) as sdk:
            monkeypatch.setattr("app.model_adapters.OpenAI", lambda **_: sdk)
            with TestClient(create_app(live)) as client:
                assert client.get("/readyz").status_code == 200
                question = {"query": "Blue Orchard की प्रकाशित शर्तें ज़रा समझाइए।", "language": "hi"}
                result = client.post("/api/v1/query", json=question).json()
                assert result["status"] == "answered" and result["citations"][0]["url"] == rows[0]["url"], result
                assert stages == ["embedding", "grounded_information"]
                stages.clear()
                bad_selection = True
                result = client.post("/api/v1/query", json=question).json()
                assert result["status"] == "abstained" and not result["citations"], result
                assert stages == ["embedding", "grounded_information"]
                stages.clear()
                fee = client.post("/api/v1/query", json={"query": "What is the annual fee for Dove Credit Card?"}).json()
                assert fee["status"] == "answered" and not stages
                action = client.post("/api/v1/query", json={"query": "मेरे खाते से ₹6,200 का भुगतान कर दीजिए।"}).json()
                assert action["status"] == "abstained" and "भुगतान" in action["answer"] and not stages
                wrong = live.model_copy(update={"offline_inference_release": "approved-" + "f" * 64})
                with TestClient(create_app(wrong)) as unpinned:
                    assert unpinned.get("/readyz").status_code == 503 and not stages
    finally:
        engine.dispose()
