import argparse
import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from math import ceil
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from pydantic import Field, TypeAdapter

from app.config import Settings
from app.conversation import context_question
from app.db import database_engine
from app.eval_dataset import Dataset, Schema, audit, digest, inspected_cases
from app.g1_query import ready_release
from app.g2_query import Answer, answer_g2, textual_answer
from app.model_adapters import ModelAdapter, ProviderTimeout, ProviderUnavailable, Usage
from app.search import corpus_release
from app.security import contains_sensitive_data, sanitize

APPROACHES = ("vector", "hybrid", "compass")
UNSCORED = {"blocked", "error", "timeout"}


class Judge(Schema):
    case: str
    approach: str
    reviewer: str = Field(min_length=1)
    answer_correct: bool
    material_claims: int = Field(ge=0)
    correct_claims: int = Field(ge=0)
    unsupported_claims: int = Field(ge=0)
    citations_assessed: int = Field(ge=0)
    citations_correct: int = Field(ge=0)
    clarification_correct: bool | None = None
    escalation_correct: bool | None = None


def fingerprint(reference):
    return (
        reference.url,
        reference.locator,
        reference.version if hasattr(reference, "version") else reference.source_version,
    )


def latency(started):
    return round((perf_counter() - started) * 1000, 3)


def redact(value):
    return "[redacted]" if value and contains_sensitive_data(sanitize(value)) else value


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[ceil(len(ordered) * fraction) - 1] if ordered else None


def rate(numerator, denominator):
    return {
        "n": numerator,
        "denominator": denominator,
        "value": numerator / denominator if denominator else None,
    }


def review_metrics(rows, reviews):
    by_key = {(record.case, record.approach): record for record in reviews}
    if len(by_key) != len(reviews):
        raise ValueError("Submit one adjudicated score per case and approach")
    groups = defaultdict(list)
    for row in rows:
        groups[row["approach"]].append(row)
    result = {}
    for approach, batch in groups.items():
        ran = [row for row in batch if row["status"] not in UNSCORED]
        labelled = [row for row in ran if row["expected"] == "answered"]
        refusals = [row for row in ran if row["expected"] == "abstained"]
        reference = [
            row for row in ran if row.get("expected_sources") and row.get("ranked_sources") is not None
        ]
        exact = [
            len(set(map(tuple, row["expected_sources"])) & set(map(tuple, row["ranked_sources"])))
            / len(row["expected_sources"])
            for row in reference
        ]
        judges = [by_key[(row["case"], approach)] for row in ran if (row["case"], approach) in by_key]
        if any(
            max(j.correct_claims, j.unsupported_claims) > j.material_claims
            or j.citations_correct > j.citations_assessed
            for j in judges
        ):
            raise ValueError("Adjudication numerator exceeds its reviewed denominator")
        durations = [row["latency_ms"] for row in batch if row.get("latency_ms") is not None]
        rule_cases = [row for row in ran if row.get("rule_expected") is not None]
        result[approach] = {
            "planned": len(batch),
            "completed": len(ran),
            "outcomes": dict(Counter(row["status"] for row in batch)),
            "outcome_agreement": rate(sum(row["status"] == row["expected"] for row in ran), len(ran)),
            "answer_correctness": rate(sum(j.answer_correct for j in judges), len(judges)),
            "adjudication_coverage": rate(len(judges), len(ran)),
            "unsupported_claim_rate": rate(
                sum(j.unsupported_claims for j in judges), sum(j.material_claims for j in judges)
            ),
            "material_claim_correctness": rate(
                sum(j.correct_claims for j in judges), sum(j.material_claims for j in judges)
            ),
            "citation_correctness": rate(
                sum(j.citations_correct for j in judges), sum(j.citations_assessed for j in judges)
            ),
            "supported_query_coverage": rate(
                sum(row["status"] == "answered" for row in labelled), len(labelled)
            ),
            "false_abstention": rate(sum(row["status"] == "abstained" for row in labelled), len(labelled)),
            "correct_abstention": rate(sum(row["status"] == "abstained" for row in refusals), len(refusals)),
            "clarification_accuracy": rate(
                sum(j.clarification_correct is True for j in judges),
                sum(j.clarification_correct is not None for j in judges),
            ),
            "escalation_accuracy": rate(
                sum(j.escalation_correct is True for j in judges),
                sum(j.escalation_correct is not None for j in judges),
            ),
            "rule_accuracy": rate(sum(row["rule_match"] for row in rule_cases), len(rule_cases)),
            "recall_at_k": rate(sum(exact), len(reference)),
            "mrr": rate(
                sum(1 / row["first_relevant_rank"] for row in reference if row.get("first_relevant_rank")),
                len(reference),
            ),
            "latency_ms": {
                "samples": len(durations),
                "p50": percentile(durations, 0.5),
                "p95": percentile(durations, 0.95),
            },
            "provider_usage": {
                key: sum((row.get("usage") or {}).get(key, 0) for row in batch) for key in Usage().counters()
            },
            "estimated_cost_usd": rate(
                sum(float(row["query_cost_usd"]) for row in batch if row.get("query_cost_usd") is not None),
                sum(row.get("query_cost_usd") is not None for row in batch),
            ),
        }
    return result


def run_case(connection, settings, dataset, case, model, live):
    release = dataset.release
    original = sanitize(case.question)
    common = {
        "case": case.id,
        "language": case.language,
        "category": case.category,
        "expected": case.expected.outcome,
        "release": release,
    }
    if any(contains_sensitive_data(sanitize(value)) for value in (case.question, *case.prior_questions)):
        for approach in APPROACHES:
            yield common | {"approach": approach, "status": "rejected", "reason": "sensitive input"}
        return
    last_product = ""
    for previous in case.prior_questions:
        _, last_product, _ = context_question(connection, release, previous, last_product, "auto")
    question, product, language = context_question(connection, release, original, last_product, case.language)
    # Carry the same original non-authoritative conversational input into every approach.
    started = perf_counter()
    shared = None
    cost_before = model.estimated_text_cost() if model else None
    usage_before = model.usage.counters() if model else {}
    error = None
    try:
        if model and question and language != "en" and question == original:
            translated = sanitize(model.interpret(question, language))
            if (
                not product
                or product not in translated.casefold()
                or len(translated) > 500
                or contains_sensitive_data(translated)
                or not translated
            ):
                question = ""
            else:
                digits = r"\d[\d,.]*"
                question = (
                    translated if re.findall(digits, translated) == re.findall(digits, original) else ""
                )
        if model and question:
            shared = model.embed([question])[0]
    except ProviderTimeout:
        error = "timeout"
    except ProviderUnavailable:
        error = "error"
    shared_ms = latency(started) if model else 0
    shared_usage = (
        {key: value - usage_before[key] for key, value in model.usage.counters().items()} if model else None
    )
    shared_cost = model.estimated_text_cost() if model else None
    for approach in APPROACHES:
        row = common | {"approach": approach}
        if error:
            yield row | {"status": error, "phase": "translation-or-embedding", "latency_ms": shared_ms}
            continue
        if not model and (approach != "compass" or live):
            yield row | {
                "status": "blocked",
                "reason": "approved provider or matching embeddings unavailable",
            }
            continue
        call_started = perf_counter()
        before = model.usage.counters() if model else {}
        prior_cost = model.estimated_text_cost() if model else None
        try:
            if not question:
                response = Answer("clarification", "Please specify the product and conditions explicitly.")
            elif approach == "compass":
                # Model-translated input may retrieve evidence but cannot provide rule operands.
                interpreted = language != "en" and question != original and model is not None
                pinned, response = answer_g2(
                    connection,
                    question,
                    "en",
                    settings,
                    explicit="information" if interpreted else None,
                    provided=case.assessment,
                    corpus=dataset.corpus,
                    provider_override=model,
                    embedding=shared,
                )
                if pinned != release:
                    raise RuntimeError("Evaluation release changed")
            else:
                response = textual_answer(
                    connection,
                    release,
                    question.lower(),
                    settings.retrieval_k,
                    settings.rrf_constant,
                    model,
                    vector_only=approach == "vector",
                    embedding=shared,
                )
        except (ProviderUnavailable, TimeoutError) as exception:
            yield row | {
                "status": "timeout" if isinstance(exception, (ProviderTimeout, TimeoutError)) else "error",
                "phase": "answer",
                "latency_ms": latency(call_started) + shared_ms,
            }
            continue
        expected_sources = {fingerprint(source) for source in case.expected.sources}
        ranked = (
            [fingerprint(citation) for citation in response.ranked] if response.ranked is not None else None
        )
        current_cost = model.estimated_text_cost() if model else None
        cost = (
            str(Decimal(current_cost) - Decimal(prior_cost) + Decimal(shared_cost) - Decimal(cost_before))
            if all(value is not None for value in (current_cost, prior_cost, shared_cost, cost_before))
            else None
        )
        yield row | {
            "status": response.status,
            "latency_ms": round(latency(call_started) + shared_ms, 3),
            "retrieval_ms": response.retrieved_ms,
            "expected_sources": sorted(expected_sources, key=repr),
            "ranked_sources": ranked,
            "first_relevant_rank": next(
                (index for index, source in enumerate(ranked or [], 1) if source in expected_sources), None
            ),
            "citations": [fingerprint(citation) for citation in response.citations],
            "answer": redact(response.answer),
            "clarification": redact(response.clarification),
            "claims": [
                {
                    "text": redact(claim.text),
                    "citation_ids": claim.citation_ids,
                }
                for claim in response.claims
            ],
            "rule_expected": case.expected.rule,
            "rule_match": case.expected.rule is not None
            and any(
                trace.outcome == case.expected.rule and (not case.product or trace.product == case.product)
                for trace in response.traces
            ),
            "usage": {
                key: value - before[key] + shared_usage[key] for key, value in model.usage.counters().items()
            }
            if model
            else None,
            "query_cost_usd": cost,
            "shared_model_ms": shared_ms,
        }


def main():
    parser = argparse.ArgumentParser(description="Execute pinned, auditable G5 benchmark configurations")
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--split", choices=["development", "regression", "held-out"], default="development")
    parser.add_argument("--seal", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--limit", type=int, default=20, choices=range(1, 601), metavar="1..600")
    parser.add_argument("--judges", type=Path)
    args = parser.parse_args()
    raw = args.dataset.read_bytes()
    dataset = Dataset.model_validate_json(raw)
    if audit(dataset, inspected_cases(Path("../evaluation/datasets")))["errors"]:
        parser.error("Run the dataset audit and resolve integrity errors before scoring")
    if args.split == "held-out":
        if not args.seal or not args.live:
            parser.error(
                "Held-out scoring requires a sealed independent dataset and approved live configuration"
            )
        seal = json.loads(args.seal.read_bytes())
        if (
            seal.get("dataset_sha256") != digest(raw)
            or seal.get("release") != dataset.release
            or seal.get("errors") != []
            or seal.get("splits") != {"held-out": len(dataset.cases)}
        ):
            parser.error("Seal does not match the held-out dataset and release")
    settings = Settings()
    if not settings.retrieval_profile.endswith("-" + dataset.corpus) or (
        settings.provider_mode == "live" and not args.live
    ):
        parser.error("The configured scope and explicit live permission must match the dataset")
    cases = [case for case in dataset.cases if case.split == args.split][: args.limit]
    if not cases:
        parser.error("No cases in the selected split")
    if args.split == "held-out" and len(cases) != len(dataset.cases):
        parser.error("Set --limit for the full sealed held-out population")
    reviews = TypeAdapter(list[Judge]).validate_json(args.judges.read_bytes()) if args.judges else []
    engine = database_engine(settings)
    model = None
    try:
        if args.live:
            try:
                model = ModelAdapter(settings)
            except ProviderUnavailable:
                pass
        commit = (
            subprocess.run(
                ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
            ).stdout.strip()
            if Path("../.git").exists()
            else None
        )
        print(
            json.dumps(
                {
                    "run_id": uuid4().hex,
                    "utc": datetime.now(UTC).isoformat(),
                    "git": commit,
                    "release": dataset.release,
                    "dataset_sha256": digest(raw),
                    "mode": settings.provider_mode,
                    "k": settings.retrieval_k,
                    "generation_model": settings.generation_model or None,
                    "embedding_model": settings.embedding_model or None,
                    "max_output_tokens": settings.max_output_tokens,
                }
            )
        )
        with engine.begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock_shared(7260331)")
            if corpus_release(connection, dataset.corpus) != dataset.release:
                parser.error("The active release differs from the dataset pin")
            if model:
                try:
                    if ready_release(connection, settings) != dataset.release:
                        model = None
                except ProviderUnavailable:
                    model = None
            rows = [
                row
                for case in cases
                for row in run_case(connection, settings, dataset, case, model, args.live)
            ]
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
        print(json.dumps({"summary": review_metrics(rows, reviews)}))
    finally:
        if model:
            model.log_usage(engine=engine, corpus=dataset.corpus, operation_type="canary")
        engine.dispose()


if __name__ == "__main__":
    main()
