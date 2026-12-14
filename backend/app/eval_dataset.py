import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.banking import Assessment

Category = Literal[
    "product",
    "eligibility",
    "balance",
    "fee",
    "interest",
    "calculation",
    "alternative",
    "exception",
    "comparison",
    "channel",
    "multi-document",
    "follow-up",
    "ambiguous",
    "unsupported",
    "conflict",
    "stale",
    "multilingual",
    "injection",
    "sensitive",
    "navigation",
]
Outcome = Literal["answered", "clarification", "abstained", "escalated", "rejected"]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Source(Schema):
    url: str = Field(pattern=r"^https://[^\s]+$")
    locator: str = Field(min_length=1, max_length=350)
    version: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Value(Schema):
    claim: str
    amount: Decimal
    unit: Literal["INR", "percent", "percent_per_year", "years", "months", "days"]


class Review(Schema):
    status: Literal["draft", "synthetic", "independent"]
    reviewer: str | None = None

    @model_validator(mode="after")
    def identified(self):
        if self.status == "independent" and not (self.reviewer or "").strip():
            raise ValueError("Independent review requires a reviewer identifier")
        return self


class Expected(Schema):
    outcome: Outcome
    answer: str | None = None
    claims: list[str] = Field(default_factory=list)
    values: list[Value] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    rule: Literal["TRUE", "FALSE", "UNKNOWN"] | None = None
    clarification: str | None = None
    escalation_url: str | None = None


class Case(Schema):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,79}$")
    group: str = Field(min_length=1, max_length=120)
    variant_of: str | None = None
    question: str = Field(min_length=1, max_length=500)
    prior_questions: list[str] = Field(default_factory=list, max_length=4)
    language: Literal["en", "hi", "hinglish"] = "en"
    product: str | None = None
    policy: str
    category: Category
    difficulty: Literal["basic", "intermediate", "advanced"]
    adversarial: str | None = None
    split: Literal["development", "regression", "held-out"]
    assessment: Assessment | None = None
    expected: Expected
    review: Review


class Dataset(Schema):
    schema_version: Literal[1] = 1
    corpus: Literal["local", "approved"]
    release: str = Field(pattern=r"^(local|approved)-[a-f0-9]{64}$")
    cases: list[Case] = Field(min_length=1, max_length=600)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalized(question: str) -> str:
    value = unicodedata.normalize("NFKC", question).casefold()
    return " ".join(re.findall(r"[^\W_]+", value))


def audit(dataset: Dataset, inspected: list[tuple[str, str]]):
    errors, near = [], []
    groups, questions = {}, {}
    by_id = {case.id: case for case in dataset.cases}
    if len(by_id) != len(dataset.cases):
        errors.append("duplicate case identifiers")
    if not dataset.release.startswith(dataset.corpus + "-"):
        errors.append("release namespace differs from dataset corpus")
    history = {normalized(question): identifier for identifier, question in inspected}
    for case in dataset.cases:
        groups.setdefault(case.group, set()).add(case.split)
        key = normalized(case.question)
        # The same follow-up can be legitimate under different prior questions.
        assessment = case.assessment.model_dump_json(exclude_none=True) if case.assessment else ""
        identity = (tuple(map(normalized, case.prior_questions)), key, assessment)
        if identity in questions:
            errors.append(f"exact duplicates: {questions[identity]} and {case.id}")
        questions.setdefault(identity, case.id)
        if case.variant_of:
            base = by_id.get(case.variant_of)
            if (
                not base
                or base.variant_of
                or base.id == case.id
                or base.group != case.group
                or base.split != case.split
            ):
                errors.append(f"invalid base/variant grouping: {case.id}")
        if case.split == "held-out":
            if key in history:
                errors.append(f"held-out overlaps inspected case: {case.id} and {history[key]}")
            if dataset.corpus != "approved" or case.review.status != "independent":
                errors.append(f"held-out case lacks independently reviewed approved evidence: {case.id}")
        if (
            dataset.corpus == "approved"
            and case.expected.outcome in {"answered", "escalated"}
            and (
                not case.expected.sources
                or not all(source.version for source in case.expected.sources)
                or not (case.expected.claims or case.expected.answer or case.expected.escalation_url)
            )
        ):
            errors.append(f"approved answer lacks expected claims or exact versioned sources: {case.id}")
    errors.extend(f"policy group crosses splits: {key}" for key, splits in groups.items() if len(splits) > 1)
    candidate_questions = [(case.id, normalized(case.question), case.split) for case in dataset.cases]
    for index, (identifier, term, split) in enumerate(candidate_questions):
        comparisons = candidate_questions[:index] + (
            [(key, normalized(question), "inspected") for key, question in inspected]
            if split == "held-out"
            else []
        )
        for other, prior, prior_split in comparisons:
            if (
                term != prior
                and min(len(term), len(prior)) >= 20
                and SequenceMatcher(None, term, prior, autojunk=False).ratio() >= 0.88
            ):
                near.append({"case": identifier, "other": other, "cross_split": split != prior_split})
    return {
        "cases": len(dataset.cases),
        "distinct_question_texts": len({key for _, key, _ in questions}),
        "base_cases": sum(case.variant_of is None for case in dataset.cases),
        "variants": sum(case.variant_of is not None for case in dataset.cases),
        "independent_reviews": sum(case.review.status == "independent" for case in dataset.cases),
        "splits": dict(Counter(case.split for case in dataset.cases)),
        "categories": dict(Counter(case.category for case in dataset.cases)),
        "languages": dict(Counter(case.language for case in dataset.cases)),
        "errors": errors,
        "near_duplicates_for_review": near,
    }


def inspected_cases(root: Path):
    result = []
    for path in sorted(root.glob("g[1-5]/*.json")):
        document = json.loads(path.read_bytes())
        records = document if isinstance(document, list) else document.get("cases", [])
        for index, row in enumerate(records, 1):
            request = row.get("request") or {}
            question = row.get("question", row.get("query", request.get("query")))
            if question:
                result.append((f"{path.parent.name}/{path.stem}/{index}", question))
    return result


def main():
    parser = argparse.ArgumentParser(description="Validate, audit or freeze private benchmark data")
    parser.add_argument("operation", choices=["schema", "audit", "freeze"])
    parser.add_argument("dataset", type=Path, nargs="?")
    parser.add_argument("--inspected-root", type=Path, default=Path("../evaluation/datasets"))
    args = parser.parse_args()
    if args.operation == "schema":
        print(json.dumps(Dataset.model_json_schema(), indent=2))
        return
    if args.dataset is None:
        parser.error("Provide a dataset file")
    raw = args.dataset.read_bytes()
    try:
        dataset = Dataset.model_validate_json(raw)
    except ValidationError as error:
        print(
            json.dumps(
                {
                    "errors": [
                        {"location": list(item["loc"]), "type": item["type"]}
                        for item in error.errors(include_input=False)
                    ]
                }
            )
        )
        raise SystemExit(1) from None
    inspected = inspected_cases(args.inspected_root)
    result = audit(dataset, inspected)
    if args.operation == "freeze":
        if any(case.split != "held-out" for case in dataset.cases) or not inspected:
            result["errors"].append("freeze requires a held-out-only dataset and an inspected-case inventory")
        if any(item["cross_split"] for item in result["near_duplicates_for_review"]):
            result["errors"].append(
                "cross-split near duplicates must be adjudicated and removed from the freeze"
            )
    result.update(dataset_sha256=digest(raw), release=dataset.release, inspected_questions=len(inspected))
    print(json.dumps(result, indent=2))
    if result["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
