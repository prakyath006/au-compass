import argparse
import hashlib
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from pydantic import TypeAdapter
from sqlalchemy import text

from app.api import Citation
from app.banking import Candidate, Definition, Expr, Fee, Scope, Value
from app.config import Settings
from app.db import database_engine
from app.search import corpus_release
from app.security import contains_model_instructions
from app.structured import evidence_definitions, rule_category

# This finite document grammar validates the complete proposition, including qualifiers.
_AMOUNT = r"(\d{1,8}(?:\.\d{1,2})?)"
_SCOPE = re.compile(r"^Scope branch (urban|rural), channel (online|branch)\. ")
_ELIGIBILITY = re.compile(
    rf"Applicants must be at least (\d{{1,3}}) years old and be existing customers\. "
    rf"Applicants must maintain INR {_AMOUNT} in monthly average balance or hold INR {_AMOUNT} in a fixed deposit\. "
    r"Salary customers are exempt from the balance or fixed deposit requirement\."
)
_FEE = re.compile(
    rf"A fee of {_AMOUNT}% of the shortfall below INR {_AMOUNT} monthly average balance applies, "
    rf"capped at INR {_AMOUNT}\. Salary customers are exempt\."
)
_FACTS = {
    "balance": (rf"Monthly minimum balance is INR {_AMOUNT}\.", "INR", True),
    "interest": (r"Annual interest rate is ([0-9]+(?:\.[0-9]{1,4})?)%\.", "percent_per_year", True),
    "benefit": (r"Published benefit is (digital statements|paper statements|branch assistance)\.", "text", False),
    "channel": (r"Application channel is (online|branch)\.", "channel", False),
    "policy": (r"Published policy is ([a-z][a-z -]{1,100})\.", "text", False),
}
_RELATIONS = {
    "eligibility": "HAS_ELIGIBILITY_CONDITION",
    "fee": "HAS_CHARGE",
    "benefit": "HAS_BENEFIT",
    "channel": "AVAILABLE_VIA_CHANNEL",
    "balance": "HAS_BALANCE",
    "interest": "HAS_INTEREST",
    "joining_fee": "HAS_CHARGE",
    "annual_fee": "HAS_CHARGE",
    "policy": "HAS_POLICY",
}


class StructuredExtractor(Protocol):
    def extract(self, document: dict) -> list[Candidate]: ...


def parse_definition(excerpt: str, kind: str, effective_date: date | None) -> Definition | None:
    scope = Scope()
    prefix = _SCOPE.match(excerpt)
    if prefix:
        scope = Scope(branch=prefix[1], channel=prefix[2])
        excerpt = excerpt[prefix.end() :]
    if kind == "eligibility" and (match := _ELIGIBILITY.fullmatch(excerpt)) and prefix:
        expression = Expr(
            op="and",
            args=[
                Expr(op="gte", field="age", value=match[1]),
                Expr(op="eq", field="existing_customer", value=True),
                Expr(
                    op="or",
                    args=[
                        Expr(op="gte", field="monthly_balance", value=match[2]),
                        Expr(op="gte", field="fixed_deposit", value=match[3]),
                        Expr(op="eq", field="customer_category", value="salary"),
                    ],
                ),
            ],
        )
        return Definition(kind=kind, scope=scope, effective_date=effective_date, rule=expression)
    if kind == "fee" and (match := _FEE.fullmatch(excerpt)) and prefix:
        return Definition(
            kind=kind,
            scope=scope,
            effective_date=effective_date,
            fee=Fee(
                percent=match[1],
                threshold=match[2],
                cap=match[3],
                exception=Expr(op="eq", field="customer_category", value="salary"),
            ),
        )
    if kind in _FACTS:
        pattern, unit, numeric = _FACTS[kind]
        if match := re.fullmatch(pattern, excerpt):
            value = Value(unit=unit, amount=match[1]) if numeric else Value(unit=unit, text=match[1])
            return Definition(kind=kind, scope=scope, effective_date=effective_date, value=value)
    return None


_EVIDENCE = """
    SELECT e.id, c.product, c.body, c.locator, c.attribute, s.canonical_url,
           v.content_hash, v.fetched_at, v.effective_date, v.snapshot, r.corpus
    FROM releases r JOIN serving_release_members rm ON rm.release_id=r.id
    JOIN source_versions v ON v.id=rm.source_version_id
    JOIN sources s ON s.id=v.source_id AND s.approved_scope=r.corpus
    JOIN chunks c ON c.source_version_id=v.id JOIN evidence e ON e.chunk_id=c.id
    WHERE r.id=:release AND (r.active OR :staged)
"""


def evidence_row(connection, release, *, evidence_id=None, url=None, locator=None, staged=False):
    return (
        connection.execute(
            text(
                _EVIDENCE
                + """
        AND ((CAST(:id AS bigint) IS NOT NULL AND e.id=:id)
        OR (CAST(:id AS bigint) IS NULL AND s.canonical_url=:url AND c.locator=:locator))
    """
            ),
            {"release": release, "id": evidence_id, "url": url, "locator": locator, "staged": staged},
        )
        .mappings()
        .one_or_none()
    )


def exact_provenance(row) -> bool:
    return bool(
        row
        and row["snapshot"].get("product") == row["product"]
        and any(
            section.get("locator") == row["locator"] and section.get("excerpt") == row["body"]
            for section in row["snapshot"].get("sections", [])
        )
    )


def citation_for(row) -> Citation:
    return Citation(
        id=str(row["id"]),
        url=row["canonical_url"],
        locator=row["locator"],
        title=row["snapshot"]["title"],
        excerpt=row["body"],
        source_version=row["content_hash"],
        checked_at=row["fetched_at"],
    )


def validate_candidate(candidate: Candidate, row) -> str | None:
    if not exact_provenance(row) or candidate.product != row["product"]:
        return "missing evidence or product provenance mismatch"
    if candidate.definition.effective_date != row["effective_date"]:
        return "effective date differs from the explicit source date"
    if contains_model_instructions(row["body"]):
        return "evidence contains apparent model instructions"
    if candidate.extraction == "synthetic-candidate" and row["corpus"] != "local":
        return "synthetic candidate outside local corpus"
    if candidate.extraction == "structured-model":
        if (candidate.definition.kind in {"joining_fee", "annual_fee"} or candidate.definition.scope.branch == "core"
                or candidate.definition.rate_window is not None):
            return "these financial conditions require deterministic evidence mapping"
        # A human must check full meaning, exceptions, units and scope before this can execute.
        if candidate.quote != row["body"]:
            return "model proposal lacks the exact persisted excerpt"
        source_numbers = {
            Decimal(value.replace(",", "")) for value in re.findall(r"\d[\d,]*(?:\.\d+)?", row["body"])
        }
        definition = candidate.definition
        numbers = []
        if definition.value and definition.value.amount is not None:
            numbers.append(definition.value.amount)
        if definition.fee:
            numbers.extend([definition.fee.threshold, definition.fee.percent, definition.fee.cap])
        pending = [
            node for node in (definition.rule, definition.fee.exception if definition.fee else None) if node
        ]
        while pending:
            node = pending.pop()
            if node.field == "indian_citizen":
                return "citizenship predicates require deterministic evidence mapping"
            if isinstance(node.value, Decimal):
                numbers.append(node.value)
            pending.extend(node.args)
        return (
            None
            if source_numbers.issuperset(numbers)
            else "proposed numeric operand is absent from the evidence"
        )
    try:
        expected = parse_definition(row["body"], candidate.definition.kind, row["effective_date"])
        if expected == candidate.definition:
            return None
        if candidate.extraction == "deterministic" and candidate.definition in evidence_definitions(row):
            return None
    except ValueError:
        return "evidence yields an invalid typed definition"
    return "amount, unit, applicability, negation or full rule differs from supported evidence"


def in_effect(effective_date: date | None) -> bool:
    return effective_date is None or effective_date <= datetime.now(UTC).date()


def compile_candidates(connection, release: str, candidates: list[Candidate], *, staged=False) -> list[dict]:
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "g2:" + release})
    if not connection.execute(
        text(
            "SELECT 1 FROM releases WHERE id=:r AND (active OR :staged) AND corpus IN ('local','approved') FOR SHARE"
        ),
        {"r": release, "staged": staged},
    ).scalar_one_or_none():
        raise ValueError("Compilation requires a scoped release")
    results = []
    for candidate in candidates:
        evidence = evidence_row(
            connection, release, url=candidate.source_url, locator=candidate.locator, staged=staged
        )
        reason = validate_candidate(candidate, evidence)
        if not evidence or candidate.product != evidence["product"]:
            results.append({"id": None, "status": "invalid", "reason": reason})
            continue
        category = rule_category(evidence)
        if category != candidate.category and (
            category
            or evidence["corpus"] != "local"
            or not candidate.product.endswith(" " + candidate.category)
        ):
            results.append({"id": None, "status": "invalid", "reason": "unsupported local product category"})
            continue
        payload = candidate.model_dump_json()
        identifier = hashlib.sha256(
            json.dumps(
                [
                    candidate.product,
                    candidate.source_url,
                    candidate.locator,
                    evidence["content_hash"],
                    candidate.definition.model_dump(mode="json", exclude=None if candidate.definition.rate_window else {"rate_window"}),
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        connection.execute(
            text("""
            INSERT INTO knowledge_products (release_id, product, category) VALUES (:r,:product,:category)
            ON CONFLICT DO NOTHING
        """),
            {"r": release, "product": candidate.product, "category": candidate.category},
        )
        category = connection.execute(
            text("SELECT category FROM knowledge_products WHERE release_id=:r AND product=:p"),
            {"r": release, "p": candidate.product},
        ).scalar_one()
        if category != candidate.category:
            reason = "product category is inconsistent across the scoped evidence"
        status = "invalid" if reason else "valid"
        inserted = connection.execute(
            text("""
            INSERT INTO knowledge_items (release_id,id,product,kind,payload,evidence_id,validation,validation_reason)
            VALUES (:r,:id,:product,:kind,CAST(:payload AS jsonb),:e,:status,:reason)
            ON CONFLICT DO NOTHING RETURNING id
        """),
            {
                "r": release,
                "id": identifier,
                "product": candidate.product,
                "kind": candidate.definition.kind,
                "payload": payload,
                "e": evidence["id"],
                "status": status,
                "reason": reason,
            },
        ).scalar_one_or_none()
        if inserted and not reason:
            refresh_conflicts(connection, release, identifier, candidate)
            write_edges(connection, release, identifier, candidate, evidence["id"])
        actual = (
            connection.execute(
                text("SELECT validation,approval FROM knowledge_items WHERE release_id=:r AND id=:id"),
                {"r": release, "id": identifier},
            )
            .mappings()
            .one()
        )
        results.append(
            {
                "id": identifier,
                "locator": candidate.locator,
                "status": actual["validation"],
                "approval": actual["approval"],
                "reason": reason,
            }
        )
    write_dependencies(connection, release)
    for result in results:
        if result["id"]:
            actual = connection.execute(
                text("""
                SELECT validation,approval,validation_reason FROM knowledge_items WHERE release_id=:r AND id=:id
            """),
                {"r": release, "id": result["id"]},
            ).one()
            result.update(status=actual.validation, approval=actual.approval, reason=actual.validation_reason)
    return results


def overlapping(left: Scope, right: Scope) -> bool:
    return all(
        not (a and b and a != b)
        for a, b in zip(left.model_dump().values(), right.model_dump().values(), strict=True)
    )


def overlapping_rates(left, right) -> bool:
    if left is None or right is None:
        return True
    if (left.deposit_variant, left.payout, left.segment) != (right.deposit_variant, right.payout, right.segment):
        return False

    def intersect(a_min, a_max, a_open, b_min, b_max, b_open):
        start, end = max(a_min, b_min), min(a_max, b_max)
        return start < end or (start == end and not ((end == a_max and a_open) or (end == b_max and b_open)))

    return intersect(
        left.min_tenor.key(), left.max_tenor.key(), left.max_tenor_exclusive,
        right.min_tenor.key(), right.max_tenor.key(), right.max_tenor_exclusive,
    ) and intersect(
        left.min_principal, left.max_principal, left.max_principal_exclusive,
        right.min_principal, right.max_principal, right.max_principal_exclusive,
    )


def refresh_conflicts(connection, release, identifier, candidate):
    others = connection.execute(
        text("""
        SELECT id,payload FROM knowledge_items WHERE release_id=:r AND product=:p AND kind=:k
        AND validation IN ('valid','conflict') AND approval NOT IN ('rejected','revoked') AND id<>:id
    """),
        {"r": release, "p": candidate.product, "k": candidate.definition.kind, "id": identifier},
    ).mappings()
    disputed = []
    for row in others:
        other = Candidate.model_validate(row["payload"]).definition
        current = candidate.definition
        if (overlapping(other.scope, current.scope) and overlapping_rates(other.rate_window, current.rate_window)
                and (other.value, other.rule, other.fee) != (
            current.value,
            current.rule,
            current.fee,
        )):
            disputed.append(row["id"])
    if disputed:
        connection.execute(
            text("""
            UPDATE knowledge_items SET validation='conflict', validation_reason='overlapping divergent definitions'
            WHERE release_id=:r AND id=ANY(CAST(:ids AS text[]))
        """),
            {"r": release, "ids": [identifier, *disputed]},
        )


def structured_coverage(connection, release, parent):
    missing = (
        connection.execute(
            text("""
        SELECT DISTINCT i.product || ' / ' || i.kind AS item
        FROM knowledge_items i
        WHERE i.release_id=:parent AND i.validation='valid' AND i.approval='approved'
        AND EXISTS (
            SELECT 1 FROM release_members m JOIN chunks c ON c.source_version_id=m.source_version_id
            WHERE m.release_id=:r AND c.product=i.product
        ) AND NOT EXISTS (
            SELECT 1 FROM knowledge_items n WHERE n.release_id=:r AND n.product=i.product
            AND n.kind=i.kind AND n.validation='valid'
            AND (n.payload #> '{definition,scope}')=(i.payload #> '{definition,scope}')
        ) ORDER BY item
    """),
            {"r": release, "parent": parent},
        )
        .scalars()
        .all()
    )
    return {"name": "previous reviewed structured coverage", "passed": not missing, "details": list(missing)}


def write_edges(connection, release, identifier, candidate, evidence):
    node = "item:" + identifier
    edges = [
        ("product:" + candidate.product, node, _RELATIONS[candidate.definition.kind], identifier),
        (node, "evidence:" + str(evidence), "SUPPORTED_BY_EVIDENCE", identifier),
    ]
    if candidate.definition.kind in {"eligibility", "fee"}:
        edges.append((node, "evidence:" + str(evidence), "HAS_EXCEPTION", identifier))
    connection.execute(
        text("""
        INSERT INTO knowledge_edges (release_id,source_node,target_node,relation,owner_id)
        VALUES (:r,:source,:target,:relation,:owner) ON CONFLICT DO NOTHING
    """),
        [
            {"r": release, "source": a, "target": b, "relation": relation, "owner": owner}
            for a, b, relation, owner in edges
        ],
    )


def write_dependencies(connection, release):
    connection.execute(
        text("""
        INSERT INTO knowledge_edges (release_id,source_node,target_node,relation,owner_id)
        SELECT rule.release_id,'item:' || rule.id,'item:' || fact.id,'DEPENDS_ON_FACT',fact.id
        FROM knowledge_items rule JOIN knowledge_items fact ON fact.release_id=rule.release_id
            AND fact.product=rule.product AND fact.kind='balance' AND fact.validation='valid'
        WHERE rule.release_id=:r AND rule.kind='fee' AND rule.validation='valid'
            AND CAST(rule.payload #>> '{definition,fee,threshold}' AS numeric)
                = CAST(fact.payload #>> '{definition,value,amount}' AS numeric)
            AND fact.payload #>> '{definition,scope,branch}' IS NULL
            AND fact.payload #>> '{definition,scope,channel}' IS NULL
            AND fact.payload #>> '{definition,scope,customer_category}' IS NULL
        ON CONFLICT DO NOTHING
    """),
        {"r": release},
    )


def review(connection, release, identifier, decision, reviewer, rationale, *, staged=False):
    if decision not in {"approved", "rejected", "revoked"} or not reviewer.strip() or not rationale.strip():
        raise ValueError("Explicit reviewer, rationale and decision required")
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "g2:" + release})
    row = (
        connection.execute(
            text("""
        SELECT i.* FROM knowledge_items i JOIN releases r ON r.id=i.release_id
        WHERE r.id=:r AND (r.active OR :staged) AND r.corpus IN ('local','approved') AND i.id=:id FOR UPDATE OF i
    """),
            {"r": release, "id": identifier, "staged": staged},
        )
        .mappings()
        .one_or_none()
    )
    if (
        not row
        or (decision == "revoked" and row["approval"] != "approved")
        or (decision != "revoked" and row["approval"] != "pending")
    ):
        raise ValueError("Review transition is unavailable")
    if decision == "approved" and (
        row["validation"] != "valid"
        or validate_candidate(
            Candidate.model_validate(row["payload"]),
            evidence_row(connection, release, evidence_id=row["evidence_id"], staged=staged),
        )
    ):
        raise ValueError("Only revalidated, undisputed knowledge can be approved")
    connection.execute(
        text("UPDATE knowledge_items SET approval=:d WHERE release_id=:r AND id=:id"),
        {"r": release, "id": identifier, "d": decision},
    )
    connection.execute(
        text("""
        INSERT INTO knowledge_reviews (release_id,item_id,decision,reviewer,rationale)
        VALUES (:r,:id,:d,:reviewer,:rationale)
    """),
        {"r": release, "id": identifier, "d": decision, "reviewer": reviewer, "rationale": rationale},
    )


def main():
    parser = argparse.ArgumentParser(description="Compile or review local synthetic knowledge")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("compile").add_argument("candidates", type=Path)
    approval = commands.add_parser("review")
    approval.add_argument("identifier")
    approval.add_argument("decision", choices=["approved", "rejected", "revoked"])
    approval.add_argument("--reviewer", required=True)
    approval.add_argument("--rationale", required=True)
    args = parser.parse_args()
    engine = database_engine(Settings())
    try:
        with engine.begin() as connection:
            connection.execute(text("SELECT pg_advisory_xact_lock(7260331)"))
            release = corpus_release(connection, "local")
            if not release:
                parser.error("no active local release")
            if args.command == "compile":
                payload = args.candidates.read_bytes()
                if len(payload) > 1_000_000:
                    parser.error("candidate file exceeds size limit")
                items = TypeAdapter(list[Candidate]).validate_json(payload)
                if not 1 <= len(items) <= 100:
                    parser.error("candidate count must be between 1 and 100")
                print(json.dumps(compile_candidates(connection, release, items)))
            else:
                review(connection, release, args.identifier, args.decision, args.reviewer, args.rationale)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
