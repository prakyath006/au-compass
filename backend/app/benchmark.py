import argparse
import json
from pathlib import Path
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.banking import Assessment
from app.config import Settings
from app.db import database_engine
from app.g2_query import answer_g2
from app.model_adapters import ModelAdapter
from app.search import corpus_release, safe_evidence, search
from app.security import contains_sensitive_data


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: str
    question: str = Field(min_length=1, max_length=500)
    support: bool
    excerpt_contains: str = ""
    answer_contains: str = ""
    assessment: Assessment | None = None
    expected_rule: str | None = None


def evaluate(connection, settings, cases, model=None):
    corpus = settings.retrieval_profile.split("-", 1)[-1]
    active = corpus_release(connection, corpus)
    if not active:
        raise ValueError("No active release for the evaluation corpus")
    for case in cases:
        if contains_sensitive_data(case.question):
            raise ValueError("Evaluation question contains sensitive input")
        started = perf_counter()
        semantic = (model, model.embed([case.question])[0]) if model else None
        for approach in ("vector", "hybrid", "compass"):
            if approach != "compass" and not semantic:
                yield {
                    "case": case.id,
                    "approach": approach,
                    "status": "blocked",
                    "reason": "no approved embeddings",
                }
                continue
            call_started = perf_counter()
            if approach == "compass":
                pinned, response = answer_g2(
                    connection,
                    case.question,
                    "en",
                    settings,
                    provided=case.assessment,
                    corpus=corpus,
                    usage_operation="canary",
                )
                if pinned != active:
                    raise RuntimeError("Active release changed during comparison")
                status, excerpts, answer = response.status, response.citations, response.answer
                rank = None
                rule_ok = (
                    any(trace.outcome == case.expected_rule for trace in response.traces)
                    if case.expected_rule
                    else None
                )
            else:
                ranked = search(
                    connection,
                    active,
                    case.question,
                    semantic=semantic,
                    vector_only=approach == "vector",
                    limit=settings.retrieval_k,
                    constant=settings.rrf_constant,
                )
                excerpts = safe_evidence(ranked, case.question)
                status = "answered" if excerpts else "abstained"
                answer = "\n".join(item.excerpt for item in excerpts)
                rank = next(
                    (
                        index
                        for index, item in enumerate(ranked, 1)
                        if case.excerpt_contains
                        and case.excerpt_contains.casefold() in item.citation.excerpt.casefold()
                    ),
                    None,
                )
                rule_ok = None
            answered = status == "answered"
            yield {
                "case": case.id,
                "approach": approach,
                "release": active,
                "status": status,
                "supported_coverage": answered if case.support else None,
                "unsupported_answer": answered if not case.support else None,
                "citation_expected_present": (
                    any(
                        case.excerpt_contains.casefold() in citation.excerpt.casefold()
                        for citation in excerpts
                    )
                    if case.excerpt_contains
                    else None
                ),
                "answer_expected_present": case.answer_contains.casefold() in answer.casefold()
                if case.answer_contains
                else None,
                "first_relevant_rank": rank,
                "rule_expected": rule_ok,
                "latency_ms": round((perf_counter() - call_started) * 1000, 2),
                "shared_embedding_ms": round((call_started - started) * 1000, 2)
                if approach == "vector"
                else None,
            }


def main():
    parser = argparse.ArgumentParser(description="Run comparable development evaluation against one release")
    parser.add_argument("dataset", type=Path)
    parser.add_argument(
        "--live", action="store_true", help="Use configured approved providers after explicit spend approval"
    )
    args = parser.parse_args()
    settings = Settings()
    if settings.provider_mode == "live" and not args.live:
        parser.error("Live development evaluation requires explicit --live")
    if settings.retrieval_profile not in {"g4-local", "g4-approved"}:
        parser.error("Use a G4 retrieval profile")
    cases = TypeAdapter(list[Case]).validate_json(args.dataset.read_bytes())
    if not 1 <= len(cases) <= 20 or len({case.id for case in cases}) != len(cases):
        parser.error("Provide 1–20 unique development cases")
    model = ModelAdapter(settings) if args.live else None
    engine = database_engine(settings)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock_shared(7260331)")
            for row in evaluate(connection, settings, cases, model):
                print(json.dumps(row))
        if model:
            print(
                json.dumps(
                    {
                        "provider": settings.provider,
                        "embedding_model": settings.embedding_model,
                        "shared_embedding_usage": vars(model.usage),
                    }
                )
            )
    finally:
        if model:
            model.log_usage(
                engine=engine, corpus=settings.retrieval_profile.split("-", 1)[1], operation_type="canary",
            )
        engine.dispose()


if __name__ == "__main__":
    main()
