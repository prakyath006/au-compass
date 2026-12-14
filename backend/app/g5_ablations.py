"""Offline one-component ablations over the same synthetic database release."""

import argparse
import json
from pathlib import Path

from sqlalchemy import text

from app.banking import Candidate, Truth, applicability
from app.compiler import evidence_row, in_effect
from app.config import Settings
from app.db import database_engine
from app.eval_dataset import Dataset
from app.g2_query import answer_g2, reason, textual_answer
from app.knowledge import Graph, Item, expand
from app.search import corpus_release, safe_evidence, search


def direct_items(connection, release, product, assessment, kind, limit):
    records = connection.execute(
        text("""
        SELECT i.id,i.payload,i.evidence_id FROM knowledge_items i JOIN evidence e ON e.id=i.evidence_id
        JOIN chunks c ON c.id=e.chunk_id JOIN serving_release_members m ON m.release_id=i.release_id AND m.source_version_id=c.source_version_id
        WHERE i.release_id=:r AND i.product=:product AND i.kind=:kind AND i.validation='valid' AND i.approval='approved'
        ORDER BY i.id LIMIT :limit
    """),
        {"r": release, "product": product, "kind": kind, "limit": limit},
    ).mappings()
    items = []
    for record in records:
        parsed = Candidate.model_validate(record["payload"])
        if (
            in_effect(parsed.definition.effective_date)
            and applicability(parsed.definition.scope, assessment, []) != Truth.FALSE
        ):
            items.append(Item(record["id"], parsed, record["evidence_id"]))
    return Graph(tuple(items), frozenset(item.evidence_id for item in items), len(items), 0)


def evaluate(connection, settings, dataset):
    release = dataset.release
    for case in dataset.cases:
        if case.split != "development":
            continue
        if case.assessment and case.expected.rule and case.product and not case.prior_questions:
            _, full = answer_g2(connection, case.question, "en", settings, provided=case.assessment)
            kind = "eligibility" if case.category != "calculation" else "fee"
            graph = expand(
                connection, release, [case.product], case.assessment, kinds={kind}, max_evidence=12
            )
            direct = direct_items(connection, release, case.product, case.assessment, kind, 12)
            alternative = reason(connection, release, [case.product], kind, case.assessment, direct)
            raw = textual_answer(
                connection, release, case.question.lower(), settings.retrieval_k, settings.rrf_constant
            )
            raw_graph = [
                evidence_row(connection, release, evidence_id=item.evidence_id)
                for item in graph.items
                if item.evidence_id in graph.evidence_ids
            ]
            yield {
                "case": case.id,
                "full_rule": [trace.outcome for trace in full.traces],
                "without_graph_rule": [trace.outcome for trace in alternative.traces],
                "without_compilation": {"status": raw.status, "rule_outcomes": len(raw.traces)},
                "without_execution": {
                    "graph_excerpts_available": sum(row is not None for row in raw_graph),
                    "rule_outcomes": 0,
                },
            }
        elif case.language == "en" and case.category == "balance":
            ranked = search(connection, release, case.question, limit=settings.retrieval_k)
            unverified = safe_evidence(ranked, case.question)
            checked = textual_answer(
                connection, release, case.question.lower(), settings.retrieval_k, settings.rrf_constant
            )
            yield {
                "case": case.id,
                "ablation": "candidate evidence before claim verification",
                "selected": len(unverified),
                "verified": len(checked.citations),
                "removed_ids": sorted(
                    {citation.id for citation in unverified} - {citation.id for citation in checked.citations}
                ),
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args()
    dataset = Dataset.model_validate_json(args.dataset.read_bytes())
    settings = Settings()
    if (
        dataset.corpus != "local"
        or settings.retrieval_profile != "g4-local"
        or settings.provider_mode != "fixture"
    ):
        parser.error("Offline ablations are restricted to the local synthetic G4 profile")
    engine = database_engine(settings)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock_shared(7260331)")
            if corpus_release(connection, "local") != dataset.release:
                parser.error("The synthetic active release differs from the dataset pin")
            for row in evaluate(connection, settings, dataset):
                print(json.dumps(row))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
