import argparse
import json
import statistics
from pathlib import Path
from time import perf_counter

from app.config import Settings
from app.db import database_engine
from app.search import corpus_release, safe_evidence, search


def evaluate(path: Path, limit: int) -> dict:
    cases = json.loads(path.read_text(encoding="utf-8"))
    engine = database_engine(Settings())
    results = []
    try:
        with engine.connect() as connection:
            release = corpus_release(connection, "local")
            if not release:
                raise ValueError("Synthetic G1 release is missing")
            for case in cases:
                started = perf_counter()
                candidates = search(connection, release, case["question"], limit=limit)
                elapsed = (perf_counter() - started) * 1000
                expected = set(case["locators"])
                hits = [
                    i for i, candidate in enumerate(candidates, 1) if candidate.citation.locator in expected
                ]
                returned = {candidate.citation.locator for candidate in candidates}
                cited = {citation.locator for citation in safe_evidence(candidates, case["question"])}
                errors = []
                if expected - returned:
                    errors.append("missing_retrieval_evidence")
                if bool(cited) != case["answers"]:
                    errors.append("unexpected_answer" if cited else "unexpected_abstention")
                if cited - expected:
                    errors.append("unexpected_citation_scope")
                results.append(
                    {
                        "id": case["id"],
                        "category": case["category"],
                        "errors": errors,
                        "recall": len(returned & expected) / len(expected) if expected else None,
                        "rr": (1 / hits[0] if hits else 0) if expected else None,
                        "cited": sorted(cited),
                        "latency_ms": round(elapsed, 2),
                    }
                )
    finally:
        engine.dispose()
    positive = [row for row in results if row["recall"] is not None]
    negatives = [row for row, case in zip(results, cases, strict=True) if not case["answers"]]
    return {
        "dataset": path.name,
        "release": release,
        "k": limit,
        "cases": len(results),
        "recall_at_k": statistics.mean(row["recall"] for row in positive) if positive else None,
        "mrr_at_k": statistics.mean(row["rr"] for row in positive) if positive else None,
        "evidence_coverage": sum(row["recall"] == 1 for row in positive) / len(positive)
        if positive
        else None,
        "retrieval_median_ms": statistics.median(row["latency_ms"] for row in results),
        "unsupported_abstentions": sum(not row["cited"] for row in negatives),
        "unsupported_cases": len(negatives),
        "rows": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Evaluate synthetic keyword retrieval and deterministic evidence separately."
    )
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.dataset, args.limit), indent=2))
