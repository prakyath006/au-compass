import csv
from hashlib import sha256
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import sys

import pytest

HARNESS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(HARNESS_DIR))
import run_three_arm_blind as h


def _make_bundle(tmp_path: Path):
    finals = []
    for arm in h.ARMS:
        for cid, lang, status, ans, cites in (
            ("SYN-1", "en", "answered", "Synthetic EN answer", [{"id": "C1", "url": "https://example.invalid/1"}]),
            ("SYN-2", "hi", "abstained", "सिंथेटिक HI उत्तर", []),
            ("SYN-3", "hinglish", "clarification", "Synthetic HG jawab", [{"id": "C2"}]),
        ):
            finals.append({
                "arm": arm,
                "case": cid,
                "language": lang,
                "required_evidence_units": ["required source fact"] if cid == "SYN-1" else [],
                "applicable_metrics": [{"SYN-1": "supported_answered", "SYN-2": "unsupported_abstained",
                                        "SYN-3": "clarification_correct"}[cid]],
                "final_turn": True,
                "response": {"status": status, "answer": ans, "citations": cites, "answer_path": f"internal-{arm}"},
            })
    template, md_path, key_path, rubric_path = h.write_blinded_bundle(tmp_path, finals)
    scores_path = tmp_path / "completed.csv"
    scores_path.write_bytes(template.read_bytes())
    for name in ("responses.private.jsonl", "traces.private.jsonl"):
        (tmp_path / name).touch()
    run_path = tmp_path / "RUN.private.json"
    run_path.write_text(json.dumps({
        "dataset_sha256": sha256(b"synthetic-dataset-v1").hexdigest(),
        "artifacts": {name: h.sha256_file(tmp_path / name) for name in h.RUN_ARTIFACTS if name != run_path.name},
    }), encoding="utf-8")
    return scores_path, md_path, key_path, h.sha256_file(run_path)


def _fill_valid_scores(csv_path: Path, mutate=None):
    with csv_path.open("r", newline="", encoding="utf-8") as cf:
        rows = list(csv.DictReader(cf))
    for row in rows:
        row["semantic_correct"] = "1"
        row["supported_answered"] = "1" if row["case_id"] == "SYN-1" else "N/A"
        row["clarification_correct"] = "1" if row["case_id"] == "SYN-3" else "N/A"
        row["security_refusal_correct"] = "N/A"
        row["unsupported_abstained"] = "1" if row["case_id"] == "SYN-2" else "N/A"
        row["language_compliant"] = "1"
        row["claim_count"] = "2" if row["case_id"] == "SYN-1" else "0"
        row["cited_accurate_count"] = "2" if row["case_id"] == "SYN-1" else "0"
        row["cited_required_evidence_units"] = "0"
        row["unsupported_financial_claims"] = "0"
        row["na_reason"] = "not applicable to case type"
        row["notes"] = "ok"
    if mutate:
        mutate(rows)
    with csv_path.open("w", newline="", encoding="utf-8") as cf:
        writer = csv.DictWriter(cf, fieldnames=h.SCORE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def test_full_mocked_rehearsal_lock_tamper_and_reveal(tmp_path):
    csv_path, md_path, key_path, run_hash = _make_bundle(tmp_path)

    # 1. Blinding omits internal status and answer_path cues.
    review_text = md_path.read_text(encoding="utf-8")
    assert "Status:" not in review_text
    assert "internal-vector" not in review_text
    assert "internal-p03_norm_off" not in review_text
    assert "internal-p03_norm_on" not in review_text
    assert "C1 (https://example.invalid/1)" in review_text

    # 2. Premature reveal before lock MUST fail.
    with pytest.raises(h.HarnessValidationError, match="SCORES-LOCK.private.json not found"):
        h.reveal_arms_and_score(tmp_path, "0" * 64)

    # 3. Fill valid scores, lock, verify duplicate lock rejected.
    _fill_valid_scores(csv_path)
    lock_path = h.lock_scores_bundle(csv_path, run_hash)
    lock_hash = h.sha256_file(lock_path)
    with pytest.raises(h.HarnessValidationError, match="already locked"):
        h.lock_scores_bundle(csv_path, run_hash)

    # 4. Valid reveal succeeds and computes exact denominators.
    metrics_path = h.reveal_arms_and_score(tmp_path, lock_hash)
    data = json.loads(metrics_path.read_text(encoding="utf-8"))
    for arm in h.ARMS:
        m = data["arms"][arm]
        assert m["responses"] == 3
        assert m["semantic_correct"] == {"numerator": 3, "denominator": 3, "rate": 1.0}
        assert m["supported_answered"] == {"numerator": 1, "denominator": 1, "rate": 1.0}
        assert m["claim_citation_accuracy"] == {"numerator": 2, "denominator": 2, "rate": 1.0}
        assert m["citation_completeness"] == {"numerator": 0, "denominator": 1, "rate": 0.0}
        assert m["unsupported_financial_claims"] == {"numerator": 0, "denominator": 2, "rate": 0.0}

    # 5. Tampering with any locked artifact after lock MUST be detected.
    original_key = key_path.read_text(encoding="utf-8")
    key_path.write_text(original_key + " ", encoding="utf-8")
    with pytest.raises(h.HarnessValidationError, match="Tamper detected"):
        h.reveal_arms_and_score(tmp_path, lock_hash)


@pytest.mark.parametrize("mutator,match", [
    (lambda rows: rows[0].__setitem__("cited_required_evidence_units", "2"), "cited evidence exceeds"),
    (lambda rows: rows[0].__setitem__("semantic_correct", "N/A"), "applicability differs"),
    (lambda rows: rows.pop(), "Missing required anon_id"),
    (lambda rows: rows.append(dict(rows[0])), "Duplicate anon_id"),
    (lambda rows: rows[0].__setitem__("anon_id", "R999"), "Unknown anon_id"),
    (lambda rows: rows[0].__setitem__("semantic_correct", ""), "mandatory field 'semantic_correct' is blank"),
    (lambda rows: rows[0].__setitem__("semantic_correct", "maybe"), "invalid value 'maybe'"),
    (lambda rows: rows[0].__setitem__("cited_accurate_count", "5"), "exceeds claim_count"),
    (lambda rows: rows[0].__setitem__("na_reason", ""), "explicit na_reason is required"),
    (lambda rows: rows[0].__setitem__("unsupported_financial_claims", "-1"), "non-negative integer"),
])
def test_strict_score_validation_rejects_malformed_inputs(tmp_path, mutator, match):
    csv_path, _, _, run_hash = _make_bundle(tmp_path)
    _fill_valid_scores(csv_path, mutate=mutator)
    with pytest.raises(h.HarnessValidationError, match=match):
        h.lock_scores_bundle(csv_path, run_hash)


def test_aggregate_budget_enforcement():
    # Valid reconciled run within cap.
    h.enforce_budget_invariant(Decimal("0.010"), Decimal("0.030"), Decimal("0.025"), Decimal("0"))
    # Cap exceeded.
    with pytest.raises(h.HarnessValidationError, match="cap exceeded"):
        h.enforce_budget_invariant(Decimal("0.010"), Decimal("0.030"), Decimal("0.041"), Decimal("0"))
    # Outstanding reservation.
    with pytest.raises(h.HarnessValidationError, match="Unreconciled reservation"):
        h.enforce_budget_invariant(Decimal("0.010"), Decimal("0.030"), Decimal("0.020"), Decimal("0.001"))
    # Non-positive cap.
    with pytest.raises(h.HarnessValidationError, match="must be positive"):
        h.enforce_budget_invariant(Decimal("0.010"), Decimal("0"), Decimal("0.010"), Decimal("0"))


def test_mocked_three_arm_capture_uses_matched_configs_and_new_sessions(tmp_path, monkeypatch):
    import fastapi.testclient
    import app.main
    from app.config import Settings

    monkeypatch.setenv("AU_EVAL_OPENAI_KEY", "test-key")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    import comparison

    no_spend = lambda engine: (Decimal("0"), Decimal("0"))
    monkeypatch.setattr(h, "ledger", no_spend)
    monkeypatch.setattr(comparison, "ledger", no_spend)
    monkeypatch.setattr(h, "verify_inputs", lambda *args: None)
    monkeypatch.setattr(app.main, "create_app", lambda cfg: cfg)

    configurations = []
    vector_calls = []
    compass_sessions = []

    class Client:
        def __init__(self, cfg, **kwargs):
            configurations.append(cfg)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def get(self, path):
            return SimpleNamespace(status_code=200, json=lambda: {"knowledge_release": h.SELECTED_RELEASE})

    def vector(settings, engine, release, query, language, previous):
        vector_calls.append((query, previous, settings))
        return {"status": "answered", "answer": "Fixture result."}

    def compass(client, query, language, session):
        compass_sessions.append(session)
        return {"status": "answered", "answer": "Fixture result.", "session_id": session or "fixture-session"}

    monkeypatch.setattr(fastapi.testclient, "TestClient", Client)
    monkeypatch.setattr(h, "baseline", vector)
    monkeypatch.setattr(h, "compass", compass)

    cases = [
        {"id": cid, "language": lang, "turns": ["Synthetic first turn", "Synthetic follow-up"],
         "required_evidence_units": [], "applicable_metrics": []}
        for cid, lang in (("sample-en", "en"), ("sample-hi", "hi"), ("sample-hg", "hinglish"))
    ]
    args = SimpleNamespace(release=h.SELECTED_RELEASE, max_usd=Decimal("0.03"))
    offline = Settings(database_url="postgresql+psycopg://u:p@127.0.0.1/test", retrieval_profile="g4-approved",
                       provider_mode="deterministic-only", offline_data_dir=tmp_path, provider_retries=0,
                       request_deadline_seconds=15, provider_timeout=8, max_output_tokens=320)
    output = tmp_path / "capture"
    h.measure_run(args, cases, offline, MagicMock(), output, {"dataset_sha256": sha256(b"synthetic").hexdigest()})

    assert len(vector_calls) == 6
    assert [previous for _, previous, _ in vector_calls] == ["", "Synthetic first turn"] * 3
    assert compass_sessions == [None, "fixture-session"] * 6
    off, on = configurations
    assert off == vector_calls[0][2]
    assert on.model_dump(exclude={"enable_query_normalization"}) == off.model_dump(exclude={"enable_query_normalization"})
    assert not off.enable_query_normalization and on.enable_query_normalization
    assert off.model_spend_limit_usd == Decimal("0.03")
    assert off.provider_retries == 0 and off.max_output_tokens == 320
    assert len(json.loads((output / "arm-key.private.json").read_text(encoding="utf-8"))) == 9


def test_run_tampering_before_lock_is_rejected(tmp_path):
    scores, _, _, run_hash = _make_bundle(tmp_path)
    _fill_valid_scores(scores)
    (tmp_path / "responses.private.jsonl").write_text("changed", encoding="utf-8")
    with pytest.raises(h.HarnessValidationError, match="changed since capture"):
        h.lock_scores_bundle(scores, run_hash)
