"""Run and score a blind three-arm comparison against a pinned application and corpus."""

from argparse import ArgumentParser
import csv
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
import json
from os import environ
from pathlib import Path
from random import SystemRandom
import subprocess

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from comparison import Capture, baseline, compass, ledger, member_check, run_cases

ROOT = Path(__file__).resolve().parent
APP = ROOT.parents[1]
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
    "cited_required_evidence_units",
    "unsupported_financial_claims",
    "na_reason",
    "notes",
)
DEFAULT_RUBRIC = {
    "version": "p03-blind-rubric-v2",
    "binary_values": ["0", "1", "N/A"],
    "mandatory_binary_fields": list(MANDATORY_BINARY_FIELDS),
    "optional_binary_fields": list(OPTIONAL_BINARY_FIELDS),
    "requires_na_reason": True,
    "citation_denominator_rule": "0 <= cited_accurate_count <= claim_count",
    "unsupported_financial_claims_rule": "0 <= unsupported_financial_claims <= claim_count",
    "citation_completeness_rule": "Count distinct prespecified evidence units supported by emitted citations. Score zero for missing citations.",
    "language_rule": "A localized prefix followed by English source excerpts does not qualify as Hindi or Hinglish.",
    "scored_turns": "final turn per case",
}


class HarnessValidationError(ValueError):
    """Raised when blinded scores, locks, or artifacts fail strict integrity checks."""


def sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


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
) -> tuple[Path, Path, Path, Path]:
    """Write reviewer-facing blinded artifacts plus separate private arm key and rubric."""
    rubric_path = out_dir / "RUBRIC.json"
    rubric_path.write_text(json.dumps(DEFAULT_RUBRIC, indent=2), encoding="utf-8")

    shuffled = list(finals)
    SystemRandom().shuffle(shuffled)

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
            arm_key[anon_id] = {
                "case": row["case"], "arm": row["arm"], "language": row["language"],
                "required_units": len(row["required_evidence_units"]),
                "applicable_metrics": row["applicable_metrics"],
            }
            resp = row["response"]
            answer_text = (resp.get("answer") or "").strip()
            citations_text = format_citations_uniform(resp.get("citations"))
            # Uniform card structure: intentionally omits internal status/provider/answer_path fields.
            md_lines.append(f"## {anon_id}")
            md_lines.append(f"- **Case:** `{row['case']}` | **Language:** `{row['language']}`")
            md_lines.append(f"- **Citations:** {citations_text}")
            units = row["required_evidence_units"]
            md_lines.append(f"- **Required evidence units:** {json.dumps(units, ensure_ascii=False)}")
            md_lines.append("")
            md_lines.append(answer_text if answer_text else "_(empty response)_")
            md_lines.append("")
            writer.writerow([anon_id, row["case"], row["language"]] + [""] * (len(SCORE_COLUMNS) - 3))

    md_path = out_dir / "BLINDED-REVIEW.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    key_path = out_dir / "arm-key.private.json"
    with key_path.open("x", encoding="utf-8") as key_file:
        json.dump(arm_key, key_file, indent=2)
    return csv_path, md_path, key_path, rubric_path


def _parse_nonneg_int(raw: str, field: str, anon_id: str) -> int:
    val = (raw or "").strip()
    if not val.isascii() or not val.isdecimal():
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
    if rubric != DEFAULT_RUBRIC:
        raise HarnessValidationError("Rubric differs from the frozen scoring specification")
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
        if None in row:
            raise HarnessValidationError("Unexpected fields in scores CSV")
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
        cited_required = _parse_nonneg_int(row.get("cited_required_evidence_units", ""), "cited_required_evidence_units", anon_id)
        if cited_required > expected_meta["required_units"]:
            raise HarnessValidationError(f"{anon_id}: cited evidence exceeds required units")
        if cited_accurate > claim_count:
            raise HarnessValidationError(
                f"{anon_id}: cited_accurate_count ({cited_accurate}) exceeds claim_count ({claim_count})"
            )
        unsupported = _parse_nonneg_int(
            row.get("unsupported_financial_claims", ""), "unsupported_financial_claims", anon_id
        )

        if unsupported > claim_count:
            raise HarnessValidationError(f"{anon_id}: unsupported_financial_claims exceeds claim_count")
        applicable = set(MANDATORY_BINARY_FIELDS) | set(expected_meta["applicable_metrics"])
        if any((row[field].strip() != "N/A") != (field in applicable) for field in BINARY_FIELDS):
            raise HarnessValidationError(f"{anon_id}: score applicability differs from the frozen case plan")
        na_reason = (row.get("na_reason") or "").strip()
        if requires_na_reason and na_used and not na_reason:
            raise HarnessValidationError(f"{anon_id}: explicit na_reason is required when any field is 'N/A'")

        validated.append({
            **row,
            "anon_id": anon_id,
            "claim_count_int": claim_count,
            "cited_accurate_int": cited_accurate,
            "cited_required_int": cited_required,
            "required_units": expected_meta["required_units"],
            "unsupported_int": unsupported,
        })

    missing = sorted(set(arm_key.keys()) - seen_ids)
    if missing:
        raise HarnessValidationError(f"Missing required anon_id rows: {missing}")

    return validated


RUN_ARTIFACTS = (
    "RUBRIC.json", "arm-key.private.json", "BLINDED-REVIEW.md", "RUN.private.json",
    "responses.private.jsonl", "traces.private.jsonl",
)


def lock_scores_bundle(scores_path: Path, expected_run_sha256: str) -> Path:
    """Validate completed scores and write immutable SHA-256 lock covering all adjudication artifacts."""
    scores_path = scores_path.resolve()
    base_dir = scores_path.parent
    lock_path = base_dir / "SCORES-LOCK.private.json"
    if lock_path.exists():
        raise HarnessValidationError(f"Scores already locked: {lock_path.name}")

    arm_key_path = base_dir / "arm-key.private.json"
    rubric_path = base_dir / "RUBRIC.json"
    run_meta_path = base_dir / "RUN.private.json"
    if not run_meta_path.exists() or sha256_file(run_meta_path) != expected_run_sha256.lower():
        raise HarnessValidationError("Run manifest SHA-256 differs from the independently recorded value")

    if scores_path.parent != base_dir or scores_path.name in (*RUN_ARTIFACTS, lock_path.name):
        raise HarnessValidationError("Use a completed scores CSV in the run directory")
    if not all((base_dir / name).is_file() for name in RUN_ARTIFACTS):
        raise HarnessValidationError("Run artifacts are incomplete")
    run_meta = json.loads(run_meta_path.read_text(encoding="utf-8"))
    expected_artifacts = run_meta.get("artifacts", {})
    original_files = set(RUN_ARTIFACTS) - {run_meta_path.name}
    if set(expected_artifacts) != original_files or any(
        sha256_file(base_dir / name) != expected_artifacts[name] for name in original_files
    ):
        raise HarnessValidationError("Run artifacts have changed since capture")
    validate_scores_csv(scores_path, arm_key_path, rubric_path)
    dataset_sha = run_meta.get("dataset_sha256")
    if not dataset_sha:
        raise HarnessValidationError("RUN.private.json is missing dataset_sha256")

    lock_payload = {
        "schema_version": 3,
        "locked_at_utc": datetime.now(UTC).isoformat(),
        "dataset_sha256": dataset_sha,
        "scores_file": scores_path.name,
        "artifacts": {name: sha256_file(base_dir / name) for name in (*RUN_ARTIFACTS, scores_path.name)},
    }
    with lock_path.open("x", encoding="utf-8") as lock_file:
        json.dump(lock_payload, lock_file, indent=2)
    return lock_path


def _rate(num: int, den: int) -> dict:
    return {"numerator": num, "denominator": den, "rate": round(num / den, 4) if den else None}


def reveal_arms_and_score(run_dir: Path, expected_lock_sha256: str) -> Path:
    """Verify full SHA-256 lock integrity before officially disclosing arms and computing comparative metrics."""
    base_dir = run_dir.resolve()
    lock_path = base_dir / "SCORES-LOCK.private.json"
    if not lock_path.exists():
        raise HarnessValidationError("Official arm disclosure rejected: SCORES-LOCK.private.json not found")

    if sha256_file(lock_path) != expected_lock_sha256.lower():
        raise HarnessValidationError("Score lock SHA-256 differs from the independently recorded value")
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    artifacts = lock_data.get("artifacts") or {}
    scores_file = lock_data.get("scores_file", "")
    if Path(scores_file).name != scores_file or set(artifacts) != {*RUN_ARTIFACTS, scores_file}:
        raise HarnessValidationError("Invalid lock file: expected exact artifact coverage")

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

    run_summary = json.loads((base_dir / "RUN.private.json").read_text(encoding="utf-8"))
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
            "citation_completeness": _rate(sum(r["cited_required_int"] for r in rows),
                                           sum(r["required_units"] for r in rows)),
            "unsupported_financial_claims": _rate(unsupported_total, total_claims),
            "by_language": {
                language: _rate(
                    sum(r["semantic_correct"].strip() == "1" for r in rows if r["language"] == language),
                    sum(r["language"] == language for r in rows),
                )
                for language in ("en", "hi", "hinglish")
            },
        }

    out_path = base_dir / "COMPARATIVE-METRICS.json"
    with out_path.open("x", encoding="utf-8") as output:
        json.dump({
            "revealed_at_utc": datetime.now(UTC).isoformat(),
            "dataset_sha256": lock_data["dataset_sha256"],
            "scores_lock_sha256": expected_lock_sha256.lower(),
            "arms": metrics,
            "mechanical": {
                arm: {key: value for key, value in summary.items() if key != "provider_calls"}
                for arm, summary in run_summary.get("mechanical", {}).items()
            },
            "additional_spend_usd": run_summary.get("additional_spend_usd"),
        }, output, indent=2)
    return out_path


def enforce_budget_invariant(opening_usd: Decimal, max_additional_usd: Decimal, closing_usd: Decimal, reserved_usd: Decimal) -> None:
    """Enforce single aggregate budget cap and zero unresolved reservations across all arms."""
    if not max_additional_usd.is_finite() or max_additional_usd <= 0:
        raise HarnessValidationError("--max-usd must be positive")
    if reserved_usd != 0:
        raise HarnessValidationError(f"Unreconciled reservation remains: {reserved_usd}")
    spent = closing_usd - opening_usd
    if spent < 0:
        raise HarnessValidationError(f"Ledger moved backwards: opening={opening_usd}, closing={closing_usd}")
    if spent > max_additional_usd:
        raise HarnessValidationError(f"Aggregate spend cap exceeded: spent={spent} > max={max_additional_usd}")



def require_checkpoint(checkpoint: str, *, clean: bool) -> str:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=APP, text=True).strip()
    if head != checkpoint:
        raise HarnessValidationError(f"Expected checkpoint {checkpoint}, found {head}")
    if clean and subprocess.check_output(["git", "status", "--porcelain"], cwd=APP, text=True).strip():
        raise HarnessValidationError("Run from a clean worktree")
    return head


def load_cases(path: Path, expected_sha256: str, release: str) -> list[dict]:
    from app.security import contains_sensitive_data, sanitize

    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected_sha256.lower():
        raise HarnessValidationError("Dataset SHA-256 differs from the independently approved value")
    dataset = json.loads(raw)
    if dataset.get("release") != release:
        raise HarnessValidationError("Dataset release differs from the approved corpus")
    cases = dataset.get("cases")
    if not isinstance(cases, list) or not cases or any(not isinstance(case, dict) for case in cases):
        raise HarnessValidationError("Expected a nonempty cases list")
    ids = set()
    for case in cases:
        cid, language, turns = case.get("id"), case.get("language"), case.get("turns")
        units, metrics = case.get("required_evidence_units"), case.get("applicable_metrics")
        if (not isinstance(cid, str) or not cid.strip() or cid in ids
                or language not in {"en", "hi", "hinglish"}
                or not isinstance(turns, list) or not 1 <= len(turns) <= 2
                or any(not isinstance(turn, str) or not 1 <= len(sanitize(turn)) <= 500
                       or contains_sensitive_data(sanitize(turn)) for turn in turns)
                or not isinstance(units, list) or any(not isinstance(unit, str) or not unit.strip() for unit in units)
                or len(units) != len(set(units))
                or not isinstance(metrics, list) or any(metric not in OPTIONAL_BINARY_FIELDS for metric in metrics)
                or len(metrics) != len(set(metrics))):
            raise HarnessValidationError("Invalid case shape, duplicate ID, or unsafe turn")
        ids.add(cid)
    if {case["language"] for case in cases} != {"en", "hi", "hinglish"}:
        raise HarnessValidationError("All three evaluation languages must be represented")
    return cases


def evaluation_settings(args):
    from sqlalchemy.engine import make_url
    from app.config import Settings

    url = Path(args.db_env).read_text(encoding="ascii").strip()
    if make_url(url).host != "127.0.0.1":
        raise HarnessValidationError("Use an isolated loopback-only evaluation database")
    fence, offline_dir = Path(args.fence).resolve(), Path(args.offline_dir).resolve()
    if not fence.is_file() or not offline_dir.is_dir():
        raise HarnessValidationError("Supply an existing recovery fence and private offline inventory directory")
    return Settings(
        _env_file=None, database_url=url, retrieval_profile="g4-approved", provider_mode="deterministic-only",
        offline_data_dir=offline_dir, recovery_store=fence, allow_provider_calls=False,
        allow_speech_calls=False, allow_live_crawl=False, simulated_test_provider=False,
        offline_inference_release=None, provider_retries=0, max_provider_attempts_per_request=3,
        request_deadline_seconds=15, provider_timeout=8, retrieval_k=8, max_output_tokens=320,
        reasoning_effort="none", enable_query_normalization=False, enable_grounded_generation=False,
        query_requests_per_minute=300,
    )


def verify_inputs(conn, offline, release):
    member_check(conn, offline, release)
    counts = conn.execute(text("""
        SELECT count(DISTINCT c.id), count(ce.chunk_id)
        FROM serving_release_members m JOIN chunks c ON c.source_version_id=m.source_version_id
        JOIN source_versions v ON v.id=c.source_version_id
        LEFT JOIN chunk_embeddings ce ON ce.chunk_id=c.id AND ce.model='openai:text-embedding-3-small'
          AND ce.dimensions=1536 AND NOT ce.test_only
        WHERE m.release_id=:release AND (v.effective_date IS NULL OR v.effective_date <= CURRENT_DATE)
    """), {"release": release}).one()
    if tuple(counts) != (175, 175):
        raise HarnessValidationError("Expected 175 eligible chunks with one matching pre-existing vector each")


def measure_run(args, cases, offline, engine, out_dir, run_meta):
    from fastapi.testclient import TestClient
    from app.api import Citation
    from app.config import Settings
    from app.main import create_app
    from app.knowledge import verify_excerpt
    from app.recovery import SAFETY_LOCK
    import logging
    from math import ceil
    from statistics import median

    key = environ.get("AU_EVAL_OPENAI_KEY", "").strip()
    if not key or environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") != "https://api.openai.com/v1":
        raise HarnessValidationError("Supply the authorized provider key and standard OpenAI endpoint")
    opening, reserved = ledger(engine)
    enforce_budget_invariant(opening, args.max_usd, opening, reserved)
    cap = opening + args.max_usd
    common = offline.model_dump() | {
        "provider_mode": "live", "offline_inference_release": args.release, "allow_provider_calls": True,
        "provider": "openai", "openai_api_key": key, "generation_model": "gpt-6-luna",
        "embedding_model": "text-embedding-3-small", "embedding_dimensions": 1536,
        "model_spend_limit_usd": cap, "cost_input_per_million_usd": Decimal("0.10"),
        "cost_output_per_million_usd": Decimal("0.50"), "cost_embedding_per_million_usd": Decimal("0.02"),
    }
    cfg_off = Settings(_env_file=None, **common)
    cfg_on = Settings(_env_file=None, **(common | {"enable_query_normalization": True}))
    out_dir.mkdir(parents=True, exist_ok=False)
    responses_path = out_dir / "responses.private.jsonl"
    traces_path = out_dir / "traces.private.jsonl"
    with responses_path.open("x", encoding="utf-8") as responses, traces_path.open("x", encoding="utf-8") as traces:
        logger = logging.getLogger("uvicorn.error")
        handler = Capture(traces)
        old_level = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            run_cases(responses, "vector", cases, engine, args.release,
                      lambda q, l, s, p: baseline(cfg_off, engine, args.release, q, l, p), threshold=cap)
            for arm, cfg in zip(ARMS[1:], (cfg_off, cfg_on), strict=True):
                with TestClient(create_app(cfg), raise_server_exceptions=False) as client:
                    ready = client.get("/readyz")
                    if ready.status_code != 200 or ready.json().get("knowledge_release") != args.release:
                        raise HarnessValidationError(f"{arm} cannot serve the pinned release")
                    run_cases(responses, arm, cases, engine, args.release,
                              lambda q, l, s, p: compass(client, q, l, s), threshold=cap)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)

    closing, reserved = ledger(engine)
    enforce_budget_invariant(opening, args.max_usd, closing, reserved)
    rows = [json.loads(line) for line in responses_path.read_text(encoding="utf-8").splitlines()]
    expected = {(arm, case["id"], turn) for arm in ARMS for case in cases for turn in range(1, len(case["turns"]) + 1)}
    observed = {(row["arm"], row["case"], row["turn"]) for row in rows}
    if observed != expected or len(rows) != len(expected):
        raise HarnessValidationError("The run did not complete every planned turn exactly once")

    traces = [json.loads(line) for line in traces_path.read_text(encoding="utf-8").splitlines()]
    if any(trace.get("event") == "provider_budget_denied" for trace in traces):
        raise HarnessValidationError("A provider stage was blocked by the aggregate cap. The run cannot be scored.")
    arm_by_request = {
        row["response"]["request_id"]: row["arm"] for row in rows if row["response"].get("request_id")
    }
    mechanical = {}
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": SAFETY_LOCK})
        verify_inputs(conn, offline, args.release)
        for arm in ARMS:
            arm_rows = [row for row in rows if row["arm"] == arm]
            latency = sorted(row["latency_ms"] for row in arm_rows)
            emitted = [citation for row in arm_rows for citation in row["response"].get("citations", [])]
            valid = 0
            for value in emitted:
                citation = Citation.model_validate(value)
                if citation.id.isdecimal():
                    valid += bool(verify_excerpt(conn, args.release, citation, frozenset({int(citation.id)})))
            calls = [trace for trace in traces if trace.get("event") == "model_usage"
                     and arm_by_request.get(trace.get("request_id")) == arm]
            mechanical[arm] = {
                "latency_p50_ms": median(latency), "latency_p95_ms": latency[ceil(len(latency) * .95) - 1],
                "mechanical_citation_validity": _rate(valid, len(emitted)),
                "provider_reported_usd": str(sum(Decimal(call["estimated_cost_usd"])
                                                 for call in calls if call.get("estimated_cost_usd") is not None)),
                "provider_calls": calls,
            }

    plans = {case["id"]: case for case in cases}
    finals = [
        row | {key: plans[row["case"]][key] for key in ("required_evidence_units", "applicable_metrics")}
        for row in rows if row["final_turn"]
    ]
    write_blinded_bundle(out_dir, finals)
    run_meta.update(opening_ledger_usd=str(opening), closing_ledger_usd=str(closing),
                    additional_spend_usd=str(closing - opening), mechanical=mechanical)
    run_meta["artifacts"] = {name: sha256_file(out_dir / name) for name in RUN_ARTIFACTS if name != "RUN.private.json"}
    manifest = out_dir / "RUN.private.json"
    with manifest.open("x", encoding="utf-8") as output:
        json.dump(run_meta, output, indent=2)
    print(json.dumps({"run_dir": str(out_dir), "additional_spend_usd": str(closing - opening),
                      "blinded_items": len(finals), "run_sha256": sha256_file(manifest)}, indent=2))


def main():
    parser = ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preflight", action="store_true", help="Check the commit, corpus and vectors without model calls")
    action.add_argument("--run-live", action="store_true", help="Run the three arms after explicit spend approval")
    action.add_argument("--lock-scores", type=Path, help="Lock a completed scores CSV in the run directory")
    action.add_argument("--reveal", type=Path, help="Reveal a locked run with an independently recorded lock hash")
    parser.add_argument("--lock-sha256")
    parser.add_argument("--run-sha256")
    parser.add_argument("--checkpoint")
    parser.add_argument("--release", default=SELECTED_RELEASE)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--dataset-sha256")
    parser.add_argument("--db-env")
    parser.add_argument("--fence")
    parser.add_argument("--offline-dir")
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("0.03"))
    args = parser.parse_args()
    if args.lock_scores:
        if not args.run_sha256:
            parser.error("--lock-scores requires --run-sha256 from capture")
        lock = lock_scores_bundle(args.lock_scores, args.run_sha256)
        print(f"Scores locked. Record this SHA-256 independently before reveal: {sha256_file(lock)}")
        return
    if args.reveal:
        if not args.lock_sha256:
            parser.error("--reveal requires --lock-sha256")
        print(reveal_arms_and_score(args.reveal, args.lock_sha256))
        return
    if not all((args.checkpoint, args.db_env, args.fence, args.offline_dir)):
        parser.error("Execution requires --checkpoint, --db-env, --fence and --offline-dir")
    if (args.run_live or args.dataset or args.dataset_sha256) and not (args.dataset and args.dataset_sha256):
        parser.error("Supply both --dataset and --dataset-sha256 for dataset validation or live execution")
    head = require_checkpoint(args.checkpoint, clean=args.run_live)
    cases = load_cases(args.dataset, args.dataset_sha256, args.release) if args.dataset else None

    from app.db import database_engine

    offline = evaluation_settings(args)
    engine = database_engine(offline)
    try:
        with engine.connect() as conn:
            verify_inputs(conn, offline, args.release)
        opening, reserved = ledger(engine)
        enforce_budget_invariant(opening, args.max_usd, opening, reserved)
        run_meta = {
            "frozen_commit": head, "release": args.release, "dataset_sha256": args.dataset_sha256,
            "arms": ARMS, "provider_retries": 0, "max_additional_usd": str(args.max_usd),
            "harness_sha256": sha256_file(Path(__file__)),
            "comparison_sha256": sha256_file(ROOT / "comparison.py"),
            "generation": {"model": "gpt-6-luna", "max_tokens": 320, "reasoning_effort": "none"},
            "request_deadline_seconds": 15, "provider_timeout_seconds": 8, "retrieval_k": 8,
        }
        if args.preflight:
            print(json.dumps(run_meta | {"status": "PREFLIGHT_OK", "vectors": 175}, indent=2))
            return
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        out_dir = APP / "evaluation/private/p03-blind-reviewed" / f"run-{stamp}"
        # Keep one dedicated connection checked out so simultaneous harness runs cannot share a budget.
        with engine.connect() as lock_conn:
            if not lock_conn.execute(text("SELECT pg_try_advisory_lock(380032034)")).scalar_one():
                raise HarnessValidationError("Another evaluation holds this database")
            try:
                measure_run(args, cases, offline, engine, out_dir, run_meta)
            finally:
                lock_conn.execute(text("SELECT pg_advisory_unlock(380032034)"))
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except SQLAlchemyError:
        raise SystemExit("Evaluation database is unavailable or returned an invalid result.") from None
    except (ValueError, OSError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
