import argparse
import json
from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import text

from app.banking import Candidate
from app.compiler import compile_candidates, review
from app.config import Settings
from app.content import ingest_content
from app.crawl import Crawler, FixtureTransport, Manifest
from app.db import database_engine
from app.search import corpus_release


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fixture_crawler(root: Path, scenario: str = "original") -> Crawler:
    manifest_data = load(root / "g1" / "manifest.json")
    catalog = load(root / "g2" / "catalog.json")
    responses = load(root / "g1" / "responses.json")
    for entry in responses.values():
        if "file" in entry:
            entry["file"] = "g1/" + entry["file"]
    manifest_data["document_rules"].extend(catalog["document_rules"])
    seeds = manifest_data.setdefault("document_seeds", [])
    for document in catalog["documents"]:
        seeds.append(document["url"])
        responses[document["url"]] = {
            "file": "g2/" + document["file"],
            "headers": {"content-type": "text/html"},
        }
    manifest = Manifest.model_validate(manifest_data)
    juniper = "https://banking.example.invalid/products/juniper/terms"
    if scenario in {"baseline", "updated", "invalid", "formatting"}:
        responses[juniper]["file"] = f"g3/{scenario}.html"
    if scenario in {"removed", "temporary"}:
        responses[juniper] = {"status": 410 if scenario == "removed" else 503}
    if scenario == "timeout":
        responses[juniper] = {"timeout": True}
    return Crawler(manifest, FixtureTransport(root, manifest.max_bytes, responses))


def seed(engine, root: Path, *, review_file: Path | None = None) -> dict:
    crawler = fixture_crawler(root)
    result = ingest_content(engine, crawler.manifest, crawler)
    release = result["release"]
    if not release or not release.startswith("local-"):
        raise ValueError("Synthetic release did not publish")
    candidates = TypeAdapter(list[Candidate]).validate_python(load(root / "g2" / "candidates.json"))
    with engine.begin() as connection:
        compiled = compile_candidates(connection, release, candidates)
        if review_file:
            manifest_review = load(review_file)
            if manifest_review["release"] != release:
                raise ValueError("Explicit fixture review must match the byte-pinned release")
            for identifier in manifest_review["approved"]:
                state = connection.execute(
                    text("""
                    SELECT approval,validation FROM knowledge_items WHERE release_id=:r AND id=:id
                """),
                    {"r": release, "id": identifier},
                ).one()
                if state.approval == "approved" and state.validation == "valid":
                    continue
                review(
                    connection,
                    release,
                    identifier,
                    "approved",
                    "synthetic-fixture-review",
                    "Explicitly designated fixed synthetic test evidence and boundary outcomes",
                )
        counts = connection.execute(
            text("""
            SELECT validation,approval,count(*) FROM knowledge_items WHERE release_id=:r
            GROUP BY validation,approval ORDER BY validation,approval
        """),
            {"r": release},
        ).all()
    return {"ingestion": result, "compiled": compiled, "states": [list(row) for row in counts]}


def main():
    parser = argparse.ArgumentParser(description="Ingest and compile the G2 synthetic baseline")
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--review-file", type=Path)
    parser.add_argument("--bootstrap-only", action="store_true")
    args = parser.parse_args()
    engine = database_engine(Settings())
    try:
        if args.bootstrap_only:
            with engine.connect() as connection:
                if corpus_release(connection, "local"):
                    return
        print(json.dumps(seed(engine, args.fixtures, review_file=args.review_file)))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
