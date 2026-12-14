from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from app.banking import Assessment, Candidate, Expr, Truth, conjunction, disjunction, evaluate, execute
from app.compiler import citation_for, compile_candidates, evidence_row, review, validate_candidate
from app.config import Settings
from app.db import database_engine
from app.g2_query import values_from_text
from app.knowledge import MaterialClaim, expand, verify_claim, verify_excerpt
from app.main import create_app
from app.search import corpus_release

JUNIPER = "juniper savings"
SCOPE = {"branch": "urban", "channel": "online", "customer_category": "standard"}
ELIGIBLE = {**SCOPE, "age": 18, "existing_customer": True, "monthly_balance": "2500"}


@pytest.fixture(scope="module")
def engine():
    database = database_engine(Settings())
    yield database
    database.dispose()


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app(Settings(provider_mode="fixture", retrieval_profile="g2-local"))) as http:
        yield http


def source_candidate(connection, release, kind, product=JUNIPER):
    row = (
        connection.execute(
            text("""
        SELECT id,payload,evidence_id FROM knowledge_items
        WHERE release_id=:r AND product=:p AND kind=:k AND validation='valid'
        ORDER BY approval='approved' DESC LIMIT 1
    """),
            {"r": release, "p": product, "k": kind},
        )
        .mappings()
        .one()
    )
    return row, Candidate.model_validate(row["payload"])


def query(client, asked, values=None, intent=None):
    response = client.post("/api/v1/query", json={"query": asked, "assessment": values, "intent": intent})
    assert response.status_code == 200
    return response.json()


def test_dsl_rejects_invalid_operators_units_and_operands():
    for definition in (
        {"op": "call", "field": "age", "value": 18},
        {"op": "eq", "field": "pan", "value": "x"},
        {"op": "gte", "field": "existing_customer", "value": True},
        {"op": "gte", "field": "age", "value": "18.5"},
        {"op": "and", "args": [{"op": "unknown"}]},
    ):
        with pytest.raises(ValidationError):
            Expr.model_validate(definition)
    for unit_value in ("USD", "percent", "text"):
        with pytest.raises(ValidationError):
            from app.banking import Definition

            Definition.model_validate({"kind": "balance", "value": {"unit": unit_value, "amount": "20.00"}})
    assert values_from_text("monthly balance of inr 1,500.", None).monthly_balance == Decimal(1500)
    assert (
        values_from_text("monthly balance of inr 1,500", Assessment(monthly_balance="2200")).monthly_balance
        is None
    )


def test_three_valued_tables_and_strict_unknown():
    t, f, u = Truth.TRUE, Truth.FALSE, Truth.UNKNOWN
    vectors = [(t, t, t, t), (t, f, f, t), (t, u, u, t), (f, f, f, f), (f, u, f, u), (u, u, u, u)]
    for left, right, and_result, or_result in vectors:
        assert conjunction([left, right]) == conjunction([right, left]) == and_result
        assert disjunction([left, right]) == disjunction([right, left]) == or_result
    expression = Expr(op="in", field="channel", value=["online", "branch"])
    assert evaluate(expression, Assessment(channel="online"), []) == t
    assert evaluate(expression, Assessment(), []) == u
    assert (
        evaluate(
            Expr(op="eq", field="existing_customer", value=False), Assessment(existing_customer=False), []
        )
        == t
    )
    assert (
        evaluate(Expr(op="eq", field="monthly_balance", value="0"), Assessment(monthly_balance="0"), []) == t
    )


def test_compiler_rejects_amount_scope_omitted_exception_and_missing_evidence(engine):
    with engine.connect() as connection, connection.begin() as transaction:
        release = corpus_release(connection, "local")
        row, candidate = source_candidate(connection, release, "fee")
        evidence = evidence_row(connection, release, evidence_id=row["evidence_id"])
        assert validate_candidate(candidate, evidence) is None
        payload = candidate.model_dump(mode="json")
        checks = []
        for alteration in ({"percent": "7"}, {"cap": "79.99"}, {"exception": None}):
            checks.append(
                Candidate.model_validate(
                    {
                        **payload,
                        "definition": {
                            **payload["definition"],
                            "fee": {**payload["definition"]["fee"], **alteration},
                        },
                    }
                )
            )
        checks.append(
            Candidate.model_validate(
                {
                    **payload,
                    "definition": {
                        **payload["definition"],
                        "scope": {"branch": "rural", "channel": "online"},
                    },
                }
            )
        )
        checks.append(Candidate.model_validate({**payload, "locator": "missing evidence"}))
        results = compile_candidates(connection, release, checks)
        assert [result["status"] for result in results] == ["invalid"] * 5
        assert results[-1]["id"] is None
        with pytest.raises(ValueError, match="Only revalidated"):
            review(connection, release, results[0]["id"], "approved", "test", "invalid numeric mutation")
        transaction.rollback()


def test_approval_and_revocation_gate_graph(engine):
    with engine.connect() as connection, connection.begin() as transaction:
        release = corpus_release(connection, "local")
        row, _ = source_candidate(connection, release, "eligibility", "willow savings")
        approved = lambda: {
            item.identifier for item in expand(connection, release, ["willow savings"], Assessment()).items
        }
        assert row["id"] not in approved()
        review(connection, release, row["id"], "approved", "synthetic-test", "explicit fixture approval")
        assert row["id"] in approved()
        review(connection, release, row["id"], "revoked", "synthetic-test", "test revocation")
        assert row["id"] not in approved()
        with pytest.raises(ValueError):
            review(connection, release, row["id"], "approved", "synthetic-test", "must not bypass revocation")
        transaction.rollback()


def test_graph_limits_scope_release_and_cycle(engine):
    with engine.connect() as connection, connection.begin() as transaction:
        release = corpus_release(connection, "local")
        row, _ = source_candidate(connection, release, "fee")
        cases = [("product:" + JUNIPER, "item:" + row["id"]), ("item:" + row["id"], "product:" + JUNIPER)]
        for source, target in cases:
            connection.execute(
                text("""
                INSERT INTO knowledge_edges (release_id,source_node,target_node,relation,owner_id)
                VALUES (:r,:s,:t,'TEST_CYCLE',:id)
            """),
                {"r": release, "id": row["id"], "s": source, "t": target},
            )
        graph = expand(connection, release, [JUNIPER], Assessment(), max_depth=3, max_nodes=8, max_evidence=1)
        assert graph.nodes <= 8 and graph.depth <= 3 and len(graph.evidence_ids) <= 1
        assert not expand(connection, "missing-release", [JUNIPER], Assessment()).items
        rural = expand(connection, release, [JUNIPER], Assessment(branch="rural"))
        assert row["id"] not in {item.identifier for item in rural.items}
        transaction.rollback()


def test_claim_verification_rejects_forgery_scope_wrong_trace_and_unavailable_evidence(engine):
    with engine.connect() as connection:
        release = corpus_release(connection, "local")
        row, candidate = source_candidate(connection, release, "fee")
        values = Assessment(**{**SCOPE, "monthly_balance": "1250"})
        trace = execute(row["id"], JUNIPER, candidate.definition, values, release, str(row["evidence_id"]))
        claim = MaterialClaim(row["id"], JUNIPER, "fee", row["evidence_id"], candidate.definition, trace)
        available = frozenset({row["evidence_id"]})
        verified = verify_claim(connection, release, claim, values, available)
        assert verified and trace.amount == Decimal("62.50")
        assert (
            verify_claim(connection, release, replace(claim, attribute="interest"), values, available) is None
        )
        assert (
            verify_claim(connection, release, replace(claim, product="maple savings"), values, available)
            is None
        )
        assert verify_claim(connection, "inactive-release", claim, values, available) is None
        assert verify_claim(connection, release, claim, values, frozenset()) is None
        changed_scope = Assessment(**{**SCOPE, "channel": "branch", "monthly_balance": "1250"})
        assert verify_claim(connection, release, claim, changed_scope, available) is None
        assert (
            verify_claim(
                connection,
                release,
                replace(claim, trace=trace.model_copy(update={"amount": Decimal(0)})),
                values,
                available,
            )
            is None
        )
        actual = citation_for(evidence_row(connection, release, evidence_id=row["evidence_id"]))
        assert (
            verify_excerpt(connection, release, actual.model_copy(update={"excerpt": "forged"}), available)
            is None
        )


def test_integrated_assessment_fee_and_nonexecution(client):
    eligibility = "Am I eligible for Juniper Savings?"
    for values, desired in [
        (ELIGIBLE, "TRUE"),
        ({**ELIGIBLE, "age": 17}, "FALSE"),
        ({**ELIGIBLE, "monthly_balance": "0", "fixed_deposit": "20000"}, "TRUE"),
        ({**ELIGIBLE, "monthly_balance": "0", "fixed_deposit": "0"}, "FALSE"),
        ({**ELIGIBLE, "monthly_balance": "0", "customer_category": "salary"}, "TRUE"),
    ]:
        result = query(client, eligibility, values)
        assert result["status"] == "answered" and result["execution_traces"][0]["outcome"] == desired
        assert result["claims"][0]["citation_ids"] == [result["citations"][0]["id"]]
    unknown = query(client, eligibility, {**ELIGIBLE, "age": None})
    assert unknown["status"] == "clarification" and unknown["execution_traces"][0]["missing"] == ["age"]
    for balance, category, wanted in [
        ("0", "standard", "80.00"),
        ("2500", None, "0.00"),
        ("1", "salary", "0.00"),
        ("2499.90", "standard", "0.01"),
    ]:
        result = query(
            client,
            "Calculate the monthly fee for Juniper Savings",
            {**SCOPE, "monthly_balance": balance, "customer_category": category},
        )
        assert result["execution_traces"][0]["amount"] == wanted
    assert query(client, eligibility, {**ELIGIBLE, "branch": "rural"})["status"] == "abstained"
    assert query(client, "Am I eligible for Willow Savings?", ELIGIBLE)["status"] == "abstained"
    assert query(client, "What is the monthly minimum balance for Ash Savings?")["status"] == "abstained"


def test_discovery_comparison_and_permission_paraphrases(client):
    result = query(client, "Compare Juniper Savings and Maple Savings")
    assert len(result["product_matches"]) == 2 and len(result["citations"]) >= 4
    result = query(
        client,
        "Find products",
        {"max_minimum_balance": "1600", "channel": "online", "required_benefit": "digital statements"},
    )
    matches = {match["product"]: match for match in result["product_matches"]}
    assert "application channel" in matches["maple savings"]["unsatisfied"]
    assert "maximum monthly minimum balance" in matches["willow savings"]["satisfied"]
    assert "published eligibility conditions" in matches["willow savings"]["unknown"]
    for question in (
        "Does Alder Savings allow joint applications?",
        "Are joint applications permitted for Alder Savings?",
    ):
        answer = query(client, question)
        assert answer["answer"] == "Joint applications are unavailable."
        assert answer["citations"][0]["locator"] == "Alder Savings / Eligibility [1]"
    for question in (
        "Does Alder Savings allow joint overdrafts?",
        "What is the opening balance for Juniper Savings?",
        "What is the opening fee for Juniper Savings?",
        "What is the overdraft interest rate for Juniper Savings?",
        "Calculate the opening fee for Juniper Savings",
        "Compare overdraft interest for Juniper Savings and Maple Savings",
    ):
        result = query(client, question)
        assert result["status"] == "abstained" and not result["citations"]


def test_profile_isolation_and_sensitive_input(client):
    response = client.post("/api/v1/query", json={"query": "My account number is 98765432109"})
    assert response.status_code == 422 and "98765432109" not in response.text
    response = client.post(
        "/api/v1/query", json={"query": "Eligibility", "assessment": {"account_id": "synthetic"}}
    )
    assert response.status_code == 422 and "account_id" not in response.text
    with TestClient(create_app(Settings(provider_mode="live", retrieval_profile="g2-local"))) as http:
        ready = http.get("/readyz")
        assert ready.status_code == 503 and ready.json()["mode"] == "live"
