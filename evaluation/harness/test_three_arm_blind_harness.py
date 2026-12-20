"""Dedicated mocked tests for the hardened 3-arm blinded evaluation harness.

Tests strict score validation, full SHA-256 score locking, tamper detection,
premature disclosure blocking, normalized blinding, aggregate budget cap invariants,
and end-to-end comparative metrics generation without touching the frozen answer engine.
"""

import csv
from decimal import Decimal
import json
from pathlib import Path
import sys

import pytest

HARNESS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(HARNESS_DIR))
import run_three_arm_blind as h


def _make_bundle(tmp_path: Path):
    finals = []
    for arm in h.ARMS:
        for cid, lang, status, ans, cites in (
            ("SYN-1", "en", "answered", f"Synthetic EN answer ({arm})", [{"id": "C1", "url": "https://example.invalid/1"}]),
            ("SYN-2", "hi", "abstained", f"सिंथेटिक HI उत्तर ({arm})", []),
            ("SYN-3", "hinglish", "clarification", f"Synthetic HG jawab ({arm})", [{"id": "C2"}]),
        ):
            finals.append({
                "arm": arm,
                "case": cid,
                "language": lang,
                "session_id": f"{arm}:{cid}",
                "final_turn": True,
                "response": {"status": status, "answer": ans, "citations": cites, "answer_path": f"internal-{arm}"},
            })
    dataset_sha = h.sha256_text("synthetic-dataset-v1")
    csv_path, md_path, key_path, rubric_path = h.write_blinded_bundle(tmp_path, finals, dataset_sha)
    (tmp_path / "RUN.private.json").write_text(json.dumps({
        "dataset_sha256": dataset_sha,
        "arms": list(h.ARMS),
        "provider_retries": 0,
    }), encoding="utf-8")
    return csv_path, md_path, key_path, rubric_path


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
    csv_path, md_path, key_path, _ = _make_bundle(tmp_path)

    # 1. Blinding omits internal status and answer_path cues.
    review_text = md_path.read_text(encoding="utf-8")
    assert "Status:" not in review_text
    assert "internal-vector" not in review_text
    assert "internal-p03_norm_off" not in review_text
    assert "internal-p03_norm_on" not in review_text
    assert "C1 (https://example.invalid/1)" in review_text

    # 2. Premature reveal before lock MUST fail.
    with pytest.raises(h.HarnessValidationError, match="SCORES-LOCK.private.json not found"):
        h.reveal_arms_and_score(tmp_path)

    # 3. Fill valid scores, lock, verify duplicate lock rejected.
    _fill_valid_scores(csv_path)
    lock_path = h.lock_scores_bundle(csv_path, tmp_path)
    assert lock_path.exists()
    with pytest.raises(h.HarnessValidationError, match="already locked"):
        h.lock_scores_bundle(csv_path, tmp_path)

    # 4. Valid reveal succeeds and computes exact denominators.
    metrics_path = h.reveal_arms_and_score(tmp_path)
    data = json.loads(metrics_path.read_text(encoding="utf-8"))
    for arm in h.ARMS:
        m = data["arms"][arm]
        assert m["responses"] == 3
        assert m["semantic_correct"] == {"numerator": 3, "denominator": 3, "rate": 1.0}
        assert m["supported_answered"] == {"numerator": 1, "denominator": 1, "rate": 1.0}
        assert m["claim_citation_accuracy"] == {"numerator": 2, "denominator": 2, "rate": 1.0}
        assert m["unsupported_financial_claims"] == 0

    # 5. Tampering with any locked artifact after lock MUST be detected.
    original_key = key_path.read_text(encoding="utf-8")
    key_path.write_text(original_key + " ", encoding="utf-8")
    with pytest.raises(h.HarnessValidationError, match="Tamper detected"):
        h.reveal_arms_and_score(tmp_path)


@pytest.mark.parametrize("mutator,match", [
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
    csv_path, _, _, _ = _make_bundle(tmp_path)
    _fill_valid_scores(csv_path, mutate=mutator)
    with pytest.raises(h.HarnessValidationError, match=match):
        h.lock_scores_bundle(csv_path, tmp_path)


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
