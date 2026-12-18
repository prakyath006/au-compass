"""Focused tests for live spend budget reservation, explanation verification, and audio duration bounds."""

import json
import struct
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api import Citation, Claim
from app.banking import Execution
from app.config import Settings
from app.db import database_engine
from app.g2_query import Answer
from app.main import QUERY_PATH, create_app
from app.model_adapters import ModelAdapter, ProviderTimeout
from app.observability import BudgetExceeded, reserve_model_budget, settle_model_budget
from app.planner import QueryPlan, extract_operands, validate_model_plan, verify_generated_explanation


def _wav_bytes(seconds: float, rate: int = 8000) -> bytes:
    samples = int(seconds * rate)
    data_size = samples * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        rate,
        rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + b"\x00" * data_size


def test_atomic_budget_ledger_reserves_settles_and_fails_closed():
    settings = Settings(retrieval_profile="g4-local", provider_mode="fixture")
    engine = database_engine(settings)
    try:
        limit = Decimal("5.00")
        with engine.begin() as conn:
            from sqlalchemy import text

            conn.execute(text("DELETE FROM model_budget_ledger WHERE corpus = 'local'"))
            conn.execute(text("DELETE FROM model_usage_totals WHERE corpus = 'local'"))

        r1 = reserve_model_budget(engine, "local", Decimal("2.50"), limit)
        r2 = reserve_model_budget(engine, "local", Decimal("2.40"), limit)
        assert r1 == Decimal("2.50") and r2 == Decimal("2.40")

        # Next reservation exceeding $5.00 must fail closed BEFORE external dispatch.
        try:
            reserve_model_budget(engine, "local", Decimal("0.25"), limit)
            raise AssertionError("Expected BudgetExceeded")
        except BudgetExceeded:
            pass

        # Settle r1 with tiny actual cost -> remaining budget opens back up.
        settle_model_budget(engine, "local", r1, Decimal("0.01"))
        r3 = reserve_model_budget(engine, "local", Decimal("1.00"), limit)
        assert r3 == Decimal("1.00")
        settle_model_budget(engine, "local", r2 + r3, Decimal("0"))
    finally:
        engine.dispose()


def test_live_query_blocks_when_spend_limit_exhausted():
    settings = Settings(
        _env_file=None,
        database_url=Settings(retrieval_profile="g4-local", provider_mode="fixture").database_url,
        retrieval_profile="g4-local",
        provider_mode="live",
        allow_provider_calls=True,
        provider="openai",
        embedding_model="text-embedding-3-small",
        generation_model="gpt-6-luna",
        embedding_dimensions=3,
        openai_api_key="sk-test-budget-check",
        model_spend_limit_usd=Decimal("0.0001"),
        cost_input_per_million_usd=Decimal("100.00"),
        cost_output_per_million_usd=Decimal("100.00"),
    )
    engine = database_engine(settings)
    called = 0

    class FakeClient:
        class _Embed:
            @staticmethod
            def create(**kw):
                nonlocal called
                called += 1
                raise AssertionError("Must not call OpenAI once budget is exhausted")

        class _Resp:
            @staticmethod
            def create(**kw):
                nonlocal called
                called += 1
                raise AssertionError("Must not call OpenAI once budget is exhausted")

        embeddings = _Embed()
        responses = _Resp()

    with engine.begin() as conn:
        from sqlalchemy import text

        conn.execute(
            text(
                "INSERT INTO chunk_embeddings (chunk_id, model, dimensions, test_only, embedding) "
                "SELECT c.id, 'openai:text-embedding-3-small', 3, false, CAST('[1,0,0]' AS vector) "
                "FROM serving_release_members rm JOIN chunks c ON c.source_version_id=rm.source_version_id "
                "JOIN releases r ON r.id=rm.release_id WHERE r.corpus='local' AND r.active "
                "ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            text(
                "INSERT INTO model_budget_ledger (corpus, reserved_usd, spent_usd) "
                "VALUES ('local', 0, 0.0001) ON CONFLICT (corpus) DO UPDATE SET reserved_usd=0, spent_usd=0.0001"
            )
        )

    try:
        with patch("app.model_adapters.OpenAI", return_value=FakeClient()):
            with TestClient(create_app(settings)) as client:
                res = client.post(QUERY_PATH, json={"query": "Explain Maple benefits"})
                assert res.status_code == 503
                assert res.json()["status"] == "unavailable"
                assert called == 0
    finally:
        with engine.begin() as conn:
            from sqlalchemy import text

            conn.execute(text("DELETE FROM model_budget_ledger WHERE corpus = 'local'"))
            conn.execute(
                text(
                    "DELETE FROM chunk_embeddings WHERE model = 'openai:text-embedding-3-small' AND dimensions = 3"
                )
            )
        engine.dispose()


def test_verify_generated_explanation_rejects_hallucinated_numbers_and_bad_citations():
    cit = Citation(
        id="19",
        url="https://example.invalid/maple",
        title="Maple Savings",
        excerpt="Monthly minimum balance is INR 1200.",
        source_version="v1",
        locator="Maple Savings / Monthly minimum [1]",
        checked_at="2026-01-01T00:00:00Z",
    )
    sol = Answer(
        "answered",
        "Monthly minimum balance is INR 1200.",
        citations=[cit],
        claims=[Claim(text="Monthly minimum balance is INR 1200.", citation_ids=["19"])],
        traces=[
            Execution(
                rule_id="r1",
                knowledge_release="fixture-test",
                product="maple savings",
                kind="fee",
                applicable="TRUE",
                outcome="TRUE",
                conditions=[],
                provided={},
                missing=[],
                amount=Decimal("40.00"),
                currency="INR",
                evidence_ids=["19"],
            )
        ],
    )

    bad_num = json.dumps(
        {
            "summary_paragraphs": [
                {"text": "Maple Savings requires INR 1500 and has a fee of INR 40.00.", "citation_ids": ["19"]}
            ],
            "suggested_followups": [],
        }
    )
    assert verify_generated_explanation(bad_num, user_query="What is Maple balance?", release_products=["maple savings"], solution=sol) is None

    bad_cit = json.dumps(
        {
            "summary_paragraphs": [
                {"text": "Maple Savings requires INR 1200 with fee INR 40.00.", "citation_ids": ["999"]}
            ],
            "suggested_followups": [],
        }
    )
    assert verify_generated_explanation(bad_cit, user_query="What is Maple balance?", release_products=["maple savings"], solution=sol) is None

    valid = json.dumps(
        {
            "summary_paragraphs": [
                {"text": "Monthly minimum balance is INR 1200.", "citation_ids": ["19"]}
            ],
            "suggested_followups": ["Check eligibility for Maple Savings"],
        }
    )
    res = verify_generated_explanation(valid, user_query="What is Maple balance?", release_products=["maple savings"], solution=sol)
    assert res == (sol.claims, [])


def test_explanation_cannot_rebind_existing_claims_or_reverse_eligibility():
    claims = [
        Claim(text="Juniper Savings requires INR 2500.", citation_ids=["13"]),
        Claim(text="Maple Savings requires INR 1200.", citation_ids=["19"]),
        Claim(text="For an online application, the eligibility conditions are not satisfied.", citation_ids=["11"]),
    ]
    solution = Answer("answered", "", claims=claims)
    valid = [claim.model_dump(include={"text", "citation_ids"}) for claim in claims]
    for index, incorrect in (
        (0, {"text": "Juniper Savings requires INR 1200.", "citation_ids": ["13"]}),
        (0, {"text": claims[0].text, "citation_ids": ["19"]}),
        (2, {"text": "For an online application, the eligibility conditions are satisfied.", "citation_ids": ["11"]}),
        (2, {"text": "For a branch application, the eligibility conditions are not satisfied.", "citation_ids": ["11"]}),
    ):
        forged = list(valid)
        forged[index] = incorrect
        raw = json.dumps({"summary_paragraphs": forged, "suggested_followups": []})
        assert verify_generated_explanation(raw, user_query="", release_products=[], solution=solution) is None
    raw = json.dumps({"summary_paragraphs": valid[::-1], "suggested_followups": []})
    assert verify_generated_explanation(raw, user_query="", release_products=[], solution=solution) == (claims[::-1], [])


def test_model_plan_cannot_rebind_a_user_amount_or_swap_known_products():
    plan = QueryPlan(intent="eligibility", language="en", products=["maple savings"], english_query="Maple eligibility")
    base = {"intent": "eligibility", "language": "en", "english_query": "Maple eligibility", "operands": {"age": "25"}}
    products = ["maple savings", "juniper savings"]
    query = "Can I apply for Maple with a deposit of INR 25?"
    result = validate_model_plan(json.dumps(base | {"product_mentions": ["maple savings"]}), query, products, plan)
    assert result.source == "model_validated" and result.operands.age is None
    swapped = validate_model_plan(json.dumps(base | {"product_mentions": ["juniper savings"]}), query, products, plan)
    assert swapped.source == "rejected_model" and swapped.products == ["maple savings"]


def test_discovery_preserves_requested_statement_format():
    assert extract_operands("Find accounts with paper statements").required_benefit == "paper statements"
    assert extract_operands("Find accounts with digital statements").required_benefit == "digital statements"


@pytest.mark.parametrize("selector_times_out", [False, True])
def test_live_query_keeps_verified_claims_after_unsafe_generation_or_selector_timeout(selector_times_out):
    settings = Settings(
        retrieval_profile="g4-local", provider_mode="live", allow_provider_calls=True, provider="openai",
        embedding_model="text-embedding-3-small", generation_model="gpt-6-luna", embedding_dimensions=3,
        openai_api_key="fixture-only-explanation-key", enable_grounded_generation=True,
    )
    engine = database_engine(settings)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO chunk_embeddings (chunk_id, model, dimensions, test_only, embedding)
            SELECT c.id, 'openai:text-embedding-3-small', 3, false, CAST('[1,0,0]' AS vector)
            FROM serving_release_members rm JOIN chunks c ON c.source_version_id=rm.source_version_id
            JOIN releases r ON r.id=rm.release_id WHERE r.corpus='local' AND r.active
            ON CONFLICT DO NOTHING
        """))

    def select(_self, _query, excerpts, **_kwargs):
        if selector_times_out:
            raise ProviderTimeout("fixture selector timeout")
        return [row["id"] for row in excerpts]

    def explain(_self, *, verified_claims, **_kwargs):
        return json.dumps({"summary_paragraphs": [
            {"text": "Juniper Savings requires INR 1200.", "citation_ids": verified_claims[0]["citation_ids"]}
        ], "suggested_followups": []})

    try:
        question = "What is a bank statement?"
        plan = json.dumps({"intent": "information", "language": "en", "english_query": question})
        with (patch("app.model_adapters.OpenAI", return_value=object()),
              patch.object(ModelAdapter, "plan_query", return_value=plan),
              patch.object(ModelAdapter, "embed", return_value=[[1, 0, 0]]),
              patch.object(ModelAdapter, "select_evidence", autospec=True, side_effect=select) as selector,
              patch.object(ModelAdapter, "explain_answer", autospec=True, side_effect=explain) as generator):
            with TestClient(create_app(settings)) as client:
                response = client.post(QUERY_PATH, json={"query": question})
        assert response.status_code == 200 and response.json()["status"] == "answered"
        assert "posted transactions" in response.json()["answer"] and "Juniper" not in response.json()["answer"]
        assert response.json()["citations"] and selector.call_count == generator.call_count == 1
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM chunk_embeddings WHERE model='openai:text-embedding-3-small' AND dimensions=3"))
        engine.dispose()


def test_concurrent_budget_reservations_cannot_both_pass_cap():
    engine = database_engine(Settings())
    corpus = "approved"
    try:
        def reserve(_):
            try:
                reserve_model_budget(engine, corpus, Decimal("0.60"), Decimal("1.00"))
            except BudgetExceeded:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(reserve, range(2))) == [False, True]
    finally:
        from sqlalchemy import text

        with engine.begin() as conn:
            conn.execute(text("DELETE FROM model_budget_ledger WHERE corpus=:corpus"), {"corpus": corpus})
        engine.dispose()


def test_voice_duration_limit_rejects_oversized_wav_without_calling_openai():
    settings = Settings(
        retrieval_profile="g4-local",
        provider_mode="fixture",
        allow_speech_calls=True,
        max_audio_seconds=5.0,
    )
    with TestClient(create_app(settings)) as client:
        too_long = _wav_bytes(seconds=8.0)
        res = client.post("/api/v1/voice", content=too_long, headers={"Content-Type": "audio/wav"})
        assert res.status_code == 413 and res.json()["status"] == "audio_too_long"
