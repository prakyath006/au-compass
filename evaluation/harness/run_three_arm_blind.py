"""Hardened, reproducible 3-arm blinded comparative evaluation harness for frozen P0.3 (3d123af).

Arms:
  - vector:         Conventional vector RAG (top-8 cosine + gpt-6-luna)
  - p03_norm_off:   Compass P0.3 with COMPASS_ENABLE_QUERY_NORMALIZATION=False
  - p03_norm_on:    Compass P0.3 with COMPASS_ENABLE_QUERY_NORMALIZATION=True

IMPORTANT:
  - NEVER generates held-out questions; supply an independently authored JSON dataset via --dataset.
  - Enforces frozen commit 3d123af, clean working tree, exact release pin, zero re-embedding, zero retries,
    and a single fail-closed PostgreSQL aggregate spend cap (--max-usd) across all three arms.
  - Normalizes reviewer-facing blinding cards (uniform format, no arm-specific status labels) while keeping
    actual answer text and citations intact for adjudication.
  - Stores arm-key.private.json separately from reviewer-facing files and enforces full SHA-256 score locking
    via --lock-scores before official --reveal disclosure.
  - NOTE: A CLI lock check enforces procedural integrity and tamper detection; it cannot by itself prevent
    manual OS-level access to private files. Give reviewers ONLY BLINDED-REVIEW.md and BLINDED-SCORES.template.csv.
"""

from argparse import ArgumentParser
import csv
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
import importlib.util
import json
from os import environ
from pathlib import Path
import random
import subprocess

from sqlalchemy import text

ROOT = Path(__file__).resolve().parent
APP = ROOT.parents[2]
OLD = APP.parent / "live-product/evaluation/private"
FROZEN_SHA = "3d123af6b22ef944f52cd8f41d3d689195ce62c6"
SELECTED_RELEASE = "approved-4faf94ce3138fda588c16308dedc43428987edb4382af84e9510857347ca7c85"
ARMS = ("vector", "p03_norm_off", "p03_norm_on")

BINARY_FIELDS = (
    "semantic_correct",
    "supported_answered",
    "clarification_correct",
    "security_refusal_correct",
    "unsupported_abstained",
    "language_compliant",
)
MANDATORY_BINARY_FIELDS = ("semantic_correct", "language_compliant")
OPTIONAL_BINARY_FIELDS = (
    "supported_answered",
    "clarification_correct",
    "security_refusal_correct",
    "unsupported_abstained",
)
SCORE_COLUMNS = (
    "anon_id",
    "case_id",
    "language",
    *BINARY_FIELDS,
    "claim_count",
    "cited_accurate_count",
    "unsupported_financial_claims",
    "na_reason",
    "notes",
)
DEFAULT_RUBRIC = {
    "version": "p03-blind-rubric-v1",
    "binary_values": ["0", "1", "N/A"],
    "mandatory_binary_fields": list(MANDATORY_BINARY_FIELDS),
    "optional_binary_fields": list(OPTIONAL_BINARY_FIELDS),
    "requires_na_reason": True,
    "citation_denominator_rule": "0 <= cited_accurate_count <= claim_count",
    "unsupported_financial_claims_rule": "integer >= 0",
}


class HarnessValidationError(ValueError):
    """Raised when blinded scores, locks, or artifacts fail strict integrity checks."""


def sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def sha256_text(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def load_harness():
    spec = importlib.util.spec_from_file_location("locked_harness", OLD / "final-independent-20261219/run_comparison.py")
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    harness.APPROVED_RELEASE = SELECTED_RELEASE
    return harness


def format_citations_uniform(citations) -> str:
    """Render citation identifiers uniformly across arms without exposing arm-specific metadata."""
    if not citations:
        return "none"
    items = []
    for c in citations:
        if isinstance(c, dict):
            label = c.get("id") or c.get("citation_id") or c.get("source_id") or c.get("url") or "unknown"
            url = c.get("url")
            items.append(f"{label} ({url})" if url and url != label else str(label))
        else:
            items.append(str(c))
    return "; ".join(sorted(set(items)))


def write_blinded_bundle(
    out_dir: Path,
    finals: list[dict],
    dataset_sha: str,
    rubric: dict | None = None,
) -> tuple[Path, Path, Path, Path]:
    """Write reviewer-facing blinded artifacts plus separate private arm key and rubric."""
    rubric_obj = rubric or DEFAULT_RUBRIC
    rubric_path = out_dir / "RUBRIC.json"
    rubric_path.write_text(json.dumps(rubric_obj, indent=2), encoding="utf-8")

    rng = random.Random(int(dataset_sha[:12], 16))
    shuffled = list(finals)
    rng.shuffle(shuffled)

    arm_key: dict[str, dict] = {}
    md_lines = [
        "# Blinded 3-Arm Comparative Review Worksheet",
        "",
        "Evaluate each response strictly against the rubric in `RUBRIC.json`.",
        "Do not inspect any `*.private.json` files prior to score locking.",
        "",
    ]
    csv_path = out_dir / "BLINDED-SCORES.template.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as cf:
        writer = csv.writer(cf)
        writer.writerow(SCORE_COLUMNS)
        for idx, row in enumerate(shuffled, 1):
            anon_id = f"R{idx:03d}"
            arm_key[anon_id] = {"case": row["case"], "arm": row["arm"], "language": row["language"]}
            resp = row["response"]
            answer_text = (resp.get("answer") or "").strip()
            citations_text = format_citations_uniform(resp.get("citations"))
            # Uniform card structure: intentionally omits internal status/provider/answer_path fields.
            md_lines.append(f"## {anon_id}")
            md_lines.append(f"- **Case:** `{row['case']}` | **Language:** `{row['language']}`")
            md_lines.append(f"- **Citations:** {citations_text}")
            md_lines.append("")
            md_lines.append(answer_text if answer_text else "_(empty response)_")
            md_lines.append("")
            writer.writerow([anon_id, row["case"], row["language"]] + [""] * (len(SCORE_COLUMNS) - 3))

    md_path = out_dir / "BLINDED-REVIEW.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    key_path = out_dir / "arm-key.private.json"
    key_path.write_text(json.dumps(arm_key, indent=2), encoding="utf-8")
    return csv_path, md_path, key_path, rubric_path


def _parse_nonneg_int(raw: str, field: str, anon_id: str) -> int:
    val = (raw or "").strip()
    if not val.isdigit():
        raise HarnessValidationError(f"{anon_id}: field '{field}' must be a non-negative integer, got {raw!r}")
    return int(val)


def validate_scores_csv(scores_path: Path, arm_key_path: Path, rubric_path: Path) -> list[dict]:
    """Strictly validate blinded scores against expected anonymous IDs and the frozen rubric."""
    if not scores_path.exists():
        raise HarnessValidationError(f"Scores file not found: {scores_path}")
    if not arm_key_path.exists():
        raise HarnessValidationError(f"Arm key file not found: {arm_key_path}")
    if not rubric_path.exists():
        raise HarnessValidationError(f"Rubric file not found: {rubric_path}")

    arm_key = json.loads(arm_key_path.read_text(encoding="utf-8"))
    rubric = json.loads(rubric_path.read_text(encoding="utf-8"))
    allowed_binary = set(rubric.get("binary_values", ["0", "1", "N/A"]))
    mandatory_binary = tuple(rubric.get("mandatory_binary_fields", MANDATORY_BINARY_FIELDS))
    optional_binary = tuple(rubric.get("optional_binary_fields", OPTIONAL_BINARY_FIELDS))
    requires_na_reason = bool(rubric.get("requires_na_reason", True))

    with scores_path.open("r", newline="", encoding="utf-8") as cf:
        reader = csv.DictReader(cf)
        header = tuple(reader.fieldnames or ())
        if header != SCORE_COLUMNS:
            raise HarnessValidationError(f"CSV header mismatch: expected {SCORE_COLUMNS}, got {header}")
        rows = list(reader)

    if not rows:
        raise HarnessValidationError("Scores CSV contains no rows")

    seen_ids: set[str] = set()
    validated: list[dict] = []
    for row in rows:
        anon_id = (row.get("anon_id") or "").strip()
        if not anon_id:
            raise HarnessValidationError("Blank anon_id found in scores CSV")
        if anon_id in seen_ids:
            raise HarnessValidationError(f"Duplicate anon_id found: {anon_id}")
        if anon_id not in arm_key:
            raise HarnessValidationError(f"Unknown anon_id found: {anon_id}")
        seen_ids.add(anon_id)

        expected_meta = arm_key[anon_id]
        if (row.get("case_id") or "").strip() != expected_meta["case"]:
            raise HarnessValidationError(f"{anon_id}: case_id mismatch")
        if (row.get("language") or "").strip() != expected_meta["language"]:
            raise HarnessValidationError(f"{anon_id}: language mismatch")

        na_used = False
        for field in mandatory_binary:
            val = (row.get(field) or "").strip()
            if not val:
                raise HarnessValidationError(f"{anon_id}: mandatory field '{field}' is blank")
            if val not in allowed_binary:
                raise HarnessValidationError(f"{anon_id}: field '{field}' has invalid value {val!r}")
            if val == "N/A":
                na_used = True

        for field in optional_binary:
            val = (row.get(field) or "").strip()
            if not val:
                raise HarnessValidationError(f"{anon_id}: field '{field}' is blank (use 'N/A' with na_reason if inapplicable)")
            if val not in allowed_binary:
                raise HarnessValidationError(f"{anon_id}: field '{field}' has invalid value {val!r}")
            if val == "N/A":
                na_used = True

        claim_count = _parse_nonneg_int(row.get("claim_count", ""), "claim_count", anon_id)
        cited_accurate = _parse_nonneg_int(row.get("cited_accurate_count", ""), "cited_accurate_count", anon_id)
        if cited_accurate > claim_count:
            raise HarnessValidationError(
                f"{anon_id}: cited_accurate_count ({cited_accurate}) exceeds claim_count ({claim_count})"
            )
        unsupported = _parse_nonneg_int(
            row.get("unsupported_financial_claims", ""), "unsupported_financial_claims", anon_id
        )

        na_reason = (row.get("na_reason") or "").strip()
        if requires_na_reason and na_used and not na_reason:
            raise HarnessValidationError(f"{anon_id}: explicit na_reason is required when any field is 'N/A'")

        validated.append({
            **row,
            "anon_id": anon_id,
            "claim_count_int": claim_count,
            "cited_accurate_int": cited_accurate,
            "unsupported_int": unsupported,
        })

    missing = sorted(set(arm_key.keys()) - seen_ids)
    if missing:
        raise HarnessValidationError(f"Missing required anon_id rows: {missing}")

    return validated


def lock_scores_bundle(scores_path: Path, run_dir: Path | None = None) -> Path:
    """Validate completed scores and write immutable SHA-256 lock covering all adjudication artifacts."""
    scores_path = scores_path.resolve()
    base_dir = (run_dir or scores_path.parent).resolve()
    lock_path = base_dir / "SCORES-LOCK.private.json"
    if lock_path.exists():
        raise HarnessValidationError(f"Scores already locked: {lock_path.name}")

    arm_key_path = base_dir / "arm-key.private.json"
    rubric_path = base_dir / "RUBRIC.json"
    review_path = base_dir / "BLINDED-REVIEW.md"
    run_meta_path = base_dir / "RUN.private.json"
    if not run_meta_path.exists():
        raise HarnessValidationError(f"Run metadata missing: {run_meta_path}")

    validate_scores_csv(scores_path, arm_key_path, rubric_path)
    run_meta = json.loads(run_meta_path.read_text(encoding="utf-8"))
    dataset_sha = run_meta.get("dataset_sha256")
    if not dataset_sha:
        raise HarnessValidationError("RUN.private.json is missing dataset_sha256")

    lock_payload = {
        "schema_version": 2,
        "locked_at_utc": datetime.now(UTC).isoformat(),
        "dataset_sha256": dataset_sha,
        "scores_file": scores_path.name,
        "artifacts": {
            scores_path.name: sha256_file(scores_path),
            rubric_path.name: sha256_file(rubric_path),
            arm_key_path.name: sha256_file(arm_key_path),
            review_path.name: sha256_file(review_path),
            run_meta_path.name: sha256_file(run_meta_path),
        },
    }
    lock_path.write_text(json.dumps(lock_payload, indent=2), encoding="utf-8")
    return lock_path


def _rate(num: int, den: int) -> dict:
    return {"numerator": num, "denominator": den, "rate": round(num / den, 4) if den else None}


def reveal_arms_and_score(run_dir: Path) -> Path:
    """Verify full SHA-256 lock integrity before officially disclosing arms and computing comparative metrics."""
    base_dir = run_dir.resolve()
    lock_path = base_dir / "SCORES-LOCK.private.json"
    if not lock_path.exists():
        raise HarnessValidationError("Official arm disclosure rejected: SCORES-LOCK.private.json not found")

    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    artifacts = lock_data.get("artifacts") or {}
    if not artifacts:
        raise HarnessValidationError("Invalid lock file: no artifact hashes recorded")

    for name, expected_hash in artifacts.items():
        target = base_dir / name
        if not target.exists():
            raise HarnessValidationError(f"Locked artifact missing: {name}")
        actual_hash = sha256_file(target)
        if actual_hash != expected_hash:
            raise HarnessValidationError(
                f"Tamper detected: {name} SHA-256 mismatch (expected {expected_hash[:12]}..., got {actual_hash[:12]}...)"
            )

    scores_path = base_dir / lock_data["scores_file"]
    arm_key_path = base_dir / "arm-key.private.json"
    rubric_path = base_dir / "RUBRIC.json"
    validated = validate_scores_csv(scores_path, arm_key_path, rubric_path)
    arm_key = json.loads(arm_key_path.read_text(encoding="utf-8"))

    by_arm: dict[str, list[dict]] = {a: [] for a in ARMS}
    for row in validated:
        arm = arm_key[row["anon_id"]]["arm"]
        by_arm.setdefault(arm, []).append(row)

    metrics: dict[str, dict] = {}
    for arm, rows in by_arm.items():
        def bin_metric(field: str) -> dict:
            applicable = [r for r in rows if (r.get(field) or "").strip() in {"0", "1"}]
            passed = sum(1 for r in applicable if (r.get(field) or "").strip() == "1")
            return _rate(passed, len(applicable))

        total_claims = sum(r["claim_count_int"] for r in rows)
        accurate_claims = sum(r["cited_accurate_int"] for r in rows)
        unsupported_total = sum(r["unsupported_int"] for r in rows)
        metrics[arm] = {
            "responses": len(rows),
            "semantic_correct": bin_metric("semantic_correct"),
            "supported_answered": bin_metric("supported_answered"),
            "clarification_correct": bin_metric("clarification_correct"),
            "security_refusal_correct": bin_metric("security_refusal_correct"),
            "unsupported_abstained": bin_metric("unsupported_abstained"),
            "language_compliant": bin_metric("language_compliant"),
            "claim_citation_accuracy": _rate(accurate_claims, total_claims),
            "unsupported_financial_claims": unsupported_total,
        }

    out_path = base_dir / "COMPARATIVE-METRICS.json"
    out_path.write_text(json.dumps({
        "revealed_at_utc": datetime.now(UTC).isoformat(),
        "dataset_sha256": lock_data["dataset_sha256"],
        "scores_lock_sha256": sha256_file(lock_path),
        "arms": metrics,
    }, indent=2), encoding="utf-8")
    return out_path


def enforce_budget_invariant(opening_usd: Decimal, max_additional_usd: Decimal, closing_usd: Decimal, reserved_usd: Decimal) -> None:
    """Enforce single aggregate budget cap and zero unresolved reservations across all arms."""
    if max_additional_usd <= 0:
        raise HarnessValidationError("--max-usd must be positive")
    if reserved_usd != 0:
        raise HarnessValidationError(f"Unreconciled reservation remains: {reserved_usd}")
    spent = closing_usd - opening_usd
    if spent < 0:
        raise HarnessValidationError(f"Ledger moved backwards: opening={opening_usd}, closing={closing_usd}")
    if spent > max_additional_usd:
        raise HarnessValidationError(f"Aggregate spend cap exceeded: spent={spent} > max={max_additional_usd}")


def run_eval(args) -> None:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=APP, text=True).strip()
    assert head == FROZEN_SHA, f"Frozen commit mismatch: expected {FROZEN_SHA}, got {head}"
    dirty = subprocess.check_output(["git", "status", "--short"], cwd=APP, text=True).strip()
    assert not dirty, f"Worktree is not clean: {dirty}"

    dataset_path = Path(args.dataset).resolve()
    assert dataset_path.exists(), f"Dataset not found: {dataset_path}"
    dataset_sha = sha256_file(dataset_path)
    raw_ds = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = [{k: row[k] for k in ("id", "turns", "language")} for row in raw_ds["cases"]]
    assert cases, "Dataset has no cases"

    max_usd = Decimal(str(args.max_usd))
    assert max_usd > 0, "--max-usd must be positive"
    if not args.dry_run:
        assert environ.get("AU_EVAL_OPENAI_KEY"), "AU_EVAL_OPENAI_KEY is required for live execution"

    if args.dry_run:
        print(json.dumps({
            "mode": "dry_run",
            "frozen_commit": head,
            "release": SELECTED_RELEASE,
            "dataset_sha256": dataset_sha,
            "cases": len(cases),
            "turns": sum(len(c["turns"]) for c in cases),
            "arms": list(ARMS),
            "max_additional_usd": str(max_usd),
            "provider_retries": 0,
            "status": "PREFLIGHT_OK",
        }, indent=2))
        return

    harness = load_harness()
    environ["AU_EVAL_DATABASE_URL"] = Path(args.db_env).read_text(encoding="ascii").strip()
    environ["AU_EVAL_FENCE"] = str(Path(args.fence).resolve())
    data_dir = Path(args.offline_dir).resolve()
    offline = harness.config("deterministic-only").model_copy(update={"offline_data_dir": data_dir})
    engine = harness.database_engine(offline)
    try:
        initial, reserved = harness.ledger(engine)
        assert reserved == 0, f"Outstanding reservation present: {reserved}"
        cap = initial + max_usd
        with engine.connect() as conn:
            harness.member_check(conn, offline)
            emb_count = conn.execute(text("""
                SELECT count(*) FROM serving_release_members m JOIN chunks c ON c.source_version_id=m.source_version_id
                JOIN chunk_embeddings ce ON ce.chunk_id=c.id
                WHERE m.release_id=:r AND ce.model=:m AND ce.dimensions=1536 AND NOT ce.test_only
            """), {"r": SELECTED_RELEASE, "m": harness.MODEL}).scalar_one()
            assert emb_count == 175, f"Expected 175 verified embeddings, found {emb_count}"

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out_dir = ROOT / f"run-{stamp}"
        out_dir.mkdir(parents=True, exist_ok=False)

        with (out_dir / "responses.private.jsonl").open("x", encoding="utf-8") as resp_fh, \
                (out_dir / "traces.private.jsonl").open("x", encoding="utf-8") as trace_fh:
            handler = harness.Capture(trace_fh)
            logger = harness.logging.getLogger("uvicorn.error")
            logger.addHandler(handler)
            logger.setLevel(harness.logging.INFO)
            try:
                # Single aggregate cap across all three arms, zero retries.
                vec_cfg = harness.config("live", cap).model_copy(update={"offline_data_dir": data_dir, "provider_retries": 0})
                harness.run_cases(resp_fh, "vector", cases, engine,
                                  lambda q, l, s, p: harness.vector(engine, vec_cfg, q, l, p), threshold=cap)
                cfg_off = vec_cfg.model_copy(update={"enable_query_normalization": False, "provider_retries": 0})
                with harness.TestClient(harness.create_app(cfg_off), raise_server_exceptions=False) as client:
                    assert client.get("/readyz").status_code == 200
                    harness.run_cases(resp_fh, "p03_norm_off", cases, engine,
                                      lambda q, l, s, p: harness.compass(client, q, l, s), threshold=cap)
                cfg_on = vec_cfg.model_copy(update={"enable_query_normalization": True, "provider_retries": 0})
                with harness.TestClient(harness.create_app(cfg_on), raise_server_exceptions=False) as client:
                    assert client.get("/readyz").status_code == 200
                    harness.run_cases(resp_fh, "p03_norm_on", cases, engine,
                                      lambda q, l, s, p: harness.compass(client, q, l, s), threshold=cap)
            finally:
                logger.removeHandler(handler)

        final, reserved = harness.ledger(engine)
        enforce_budget_invariant(initial, max_usd, final, reserved)

        all_rows = [json.loads(l) for l in (out_dir / "responses.private.jsonl").read_text(encoding="utf-8").splitlines()]
        finals = [r for r in all_rows if r.get("final_turn")]
        write_blinded_bundle(out_dir, finals, dataset_sha)
        (out_dir / "RUN.private.json").write_text(json.dumps({
            "frozen_commit": head,
            "release": SELECTED_RELEASE,
            "dataset_sha256": dataset_sha,
            "arms": list(ARMS),
            "provider_retries": 0,
            "opening_ledger_usd": str(initial),
            "closing_ledger_usd": str(final),
            "additional_spend_usd": str(final - initial),
            "max_additional_usd": str(max_usd),
            "final_items_blinded": len(finals),
        }, indent=2), encoding="utf-8")
        print(json.dumps({"run_dir": out_dir.name, "additional_spend_usd": str(final - initial), "blinded_items": len(finals)}))
    finally:
        engine.dispose()


def main():
    parser = ArgumentParser()
    parser.add_argument("--dataset", help="Path to independently authored held-out JSON dataset")
    parser.add_argument("--db-env", default=str(APP / "evaluation/private/p0-development-run/db.env"))
    parser.add_argument("--fence", default=str(APP / "evaluation/private/p0-development-run/fence.sqlite3"))
    parser.add_argument("--offline-dir", default=str(OLD / "dec20-final-capture-inventory"))
    parser.add_argument("--max-usd", default="0.03")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--lock-scores", help="Validate and lock completed blinded scores CSV with full SHA-256 manifest")
    parser.add_argument("--reveal", help="Run directory to verify lock integrity and officially reveal arms + metrics")
    args = parser.parse_args()
    if args.lock_scores:
        lock_path = lock_scores_bundle(Path(args.lock_scores))
        print(f"Locked scores and artifacts -> {lock_path.name}")
    elif args.reveal:
        metrics_path = reveal_arms_and_score(Path(args.reveal))
        print(f"Verified lock and revealed comparative metrics -> {metrics_path.name}")
    else:
        assert args.dataset, "--dataset is required"
        run_eval(args)


if __name__ == "__main__":
    main()
