import argparse
import hashlib
import json
import re
from pathlib import Path
from statistics import mean, median

from fastapi.testclient import TestClient

from app.banking import Assessment
from app.compiler import evidence_row
from app.config import Settings
from app.db import database_engine
from app.g2_query import discovery_attributes, permission_subject, route, values_from_text
from app.knowledge import expand, indexed_products
from app.main import create_app
from app.search import search


def candidate_locators(connection, release, request, profile):
    question = request["query"].lower()
    intent = route(question, request.get("intent")) if profile == "g2-local" else "information"
    if intent == "information":
        if profile == "g2-local" and (permission := permission_subject(question)) and permission[1]:
            question = permission[0] + " " + " ".join(sorted(permission[1]))
        return {candidate.citation.locator for candidate in search(connection, release, question)}
    values = values_from_text(
        question, Assessment.model_validate(request["assessment"]) if "assessment" in request else None
    )
    products = [
        product
        for product in indexed_products(connection, release)
        if re.search(rf"\b{re.escape(product)}\b", question)
    ]
    if intent == "discovery" and not products:
        products = indexed_products(connection, release)[:4]
    graph_ids = set()
    if intent in {"eligibility", "fee"}:
        graph_ids.update(expand(connection, release, products, values, kinds={intent}).evidence_ids)
    else:
        for product in products[:4]:
            graph_ids.update(
                expand(
                    connection,
                    release,
                    [product],
                    values,
                    max_nodes=13,
                    max_evidence=5,
                    kinds=discovery_attributes(question, intent),
                ).evidence_ids
            )
    return {
        row["locator"]
        for identifier in graph_ids
        if (row := evidence_row(connection, release, evidence_id=identifier))
    }


def summarize(rows):
    answered = [r for r in rows if r["expected"] == "answered"]
    refused = [r for r in rows if r["expected"] == "abstained"]
    traces = [r["trace_correct"] for r in rows if r["trace_correct"] is not None]
    expected_traces = sum(r["expects_trace"] for r in rows)
    recalls = [r["recall"] for r in rows if r["recall"] is not None]
    return {
        "correct": [sum(r["correct"] for r in rows), len(rows)],
        "supported_answered": [sum(r["status"] == "answered" for r in answered), len(answered)],
        "false_abstentions": [sum(r["status"] == "abstained" for r in answered), len(answered)],
        "unsupported_refused": [sum(r["status"] == "abstained" for r in refused), len(refused)],
        "rule_traces_correct": [sum(traces), len(traces)],
        "expected_rule_traces_delivered": [len(traces), expected_traces],
        "citations_correct": [
            sum(r["citations_correct"] for r in rows),
            sum(r["citations_total"] for r in rows),
        ],
        "candidate_recall": mean(recalls) if recalls else None,
        "candidate_recall_cases": len(recalls),
        "median_api_ms": median(row["latency_ms"] for row in rows),
    }


def run(path):
    cases = json.loads(path.read_text(encoding="utf-8"))
    result = {"dataset": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    compared_releases = set()
    for profile in ("g1-local", "g2-local"):
        settings = Settings(provider_mode="fixture", retrieval_profile=profile)
        engine = database_engine(settings)
        rows = []
        try:
            with TestClient(create_app(settings)) as client, engine.connect() as connection:
                for case in cases:
                    response = client.post("/api/v1/query", json=case["request"])
                    response.raise_for_status()
                    body = response.json()
                    release = body["knowledge_release"]
                    compared_releases.add(release)
                    expected = case["expected"]
                    wanted = set(expected["locators"])
                    found = [citation["locator"] for citation in body["citations"]]
                    candidates = candidate_locators(connection, release, case["request"], profile)
                    trace = next(iter(body["execution_traces"]), None)
                    trace_correct = None
                    if "outcome" in expected and trace:
                        trace_correct = trace["outcome"] == expected["outcome"] and (
                            "amount" not in expected or trace["amount"] == expected["amount"]
                        )
                    correct = (
                        body["status"] == expected["status"]
                        and wanted == set(found)
                        and ("outcome" not in expected or trace_correct is True)
                        and ("contains" not in expected or expected["contains"] in body["answer"])
                    )
                    rows.append(
                        {
                            "id": case["id"],
                            "status": body["status"],
                            "expected": expected["status"],
                            "correct": correct,
                            "trace_correct": trace_correct,
                            "expects_trace": "outcome" in expected,
                            "citations_correct": sum(locator in wanted for locator in found),
                            "citations_total": len(found),
                            "recall": len(candidates & wanted) / len(wanted) if wanted else None,
                            "latency_ms": body["latency_ms"],
                            "cited": found,
                        }
                    )
        finally:
            engine.dispose()
        result[profile] = {"metrics": summarize(rows), "rows": rows}
    if len(compared_releases) != 1 or None in compared_releases:
        raise RuntimeError("G1 and G2 were not measured on one immutable source release")
    result["release"] = compared_releases.pop()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare G1 and G2 on identical local synthetic inputs")
    parser.add_argument("dataset", type=Path)
    print(json.dumps(run(parser.parse_args().dataset), indent=2))
