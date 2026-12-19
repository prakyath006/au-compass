from dataclasses import dataclass

from sqlalchemy import text

from app.api import Citation
from app.banking import Assessment, Candidate, Definition, Execution, Truth, definition_applicability, execute
from app.compiler import citation_for, evidence_row, exact_provenance, in_effect, validate_candidate


@dataclass(frozen=True)
class Item:
    identifier: str
    candidate: Candidate
    evidence_id: int


@dataclass(frozen=True)
class Graph:
    items: tuple[Item, ...]
    evidence_ids: frozenset[int]
    nodes: int
    depth: int


def indexed_products(connection, release):
    return (
        connection.execute(
            text("""
        SELECT kp.product FROM knowledge_products kp JOIN releases r ON r.id=kp.release_id
        WHERE kp.release_id=:r AND r.active AND EXISTS (
            SELECT 1 FROM knowledge_items i WHERE i.release_id=kp.release_id AND i.product=kp.product
              AND i.validation='valid' AND i.approval='approved'
        ) ORDER BY kp.product LIMIT 50
    """),
            {"r": release},
        )
        .scalars()
        .all()
    )


def expand(
    connection,
    release: str,
    products: list[str],
    values: Assessment,
    *,
    max_depth=2,
    max_nodes=24,
    max_evidence=12,
    kinds: set[str] | None = None,
) -> Graph:
    if not 1 <= max_depth <= 3 or not 1 <= max_nodes <= 40 or not 1 <= max_evidence <= 20:
        raise ValueError("invalid graph budget")
    current = sorted({"product:" + product for product in products})[:max_nodes]
    visited = set(current)
    items: dict[str, Item] = {}
    evidence = set()
    depth = 0
    while current and depth < max_depth and len(visited) < max_nodes:
        rows = connection.execute(
            text("""
            SELECT edge.target_node,i.id,i.payload,i.evidence_id
            FROM knowledge_edges edge JOIN knowledge_items i ON i.id=edge.owner_id AND i.release_id=edge.release_id
            JOIN releases r ON r.id=edge.release_id
            JOIN evidence ev ON ev.id=i.evidence_id JOIN chunks ck ON ck.id=ev.chunk_id
            JOIN serving_release_members safe ON safe.release_id=r.id AND safe.source_version_id=ck.source_version_id
            WHERE r.id=:r AND r.active AND edge.source_node=ANY(CAST(:frontier AS text[]))
            AND i.product=ANY(CAST(:products AS text[])) AND i.validation='valid' AND i.approval='approved'
            AND (CAST(:kinds AS text[]) IS NULL OR i.kind=ANY(CAST(:kinds AS text[])))
            ORDER BY edge.target_node,i.id LIMIT :limit
        """),
            {
                "r": release,
                "frontier": current,
                "products": products,
                "limit": max_nodes * 4,
                "kinds": sorted(kinds) if kinds is not None else None,
            },
        ).mappings()
        current = []
        for row in rows:
            target = row["target_node"]
            if target in visited:
                continue
            candidate = Candidate.model_validate(row["payload"])
            if (
                not in_effect(candidate.definition.effective_date)
                or definition_applicability(candidate.definition, values) == Truth.FALSE
            ):
                continue
            if target.startswith("evidence:"):
                if len(evidence) >= max_evidence or int(target.split(":", 1)[1]) != row["evidence_id"]:
                    continue
                evidence.add(row["evidence_id"])
            elif target == "item:" + row["id"]:
                items[row["id"]] = Item(row["id"], candidate, row["evidence_id"])
            else:
                continue
            current.append(target)
            visited.add(target)
            if len(visited) >= max_nodes:
                break
        depth += 1
    return Graph(tuple(items.values()), frozenset(evidence), len(visited), depth)


@dataclass(frozen=True)
class MaterialClaim:
    item_id: str
    product: str
    attribute: str
    evidence_id: int
    definition: Definition
    trace: Execution | None = None


def blocked_evidence(connection, release: str, evidence_id: int) -> bool:
    return connection.execute(
        text("""
        SELECT EXISTS (SELECT 1 FROM knowledge_items WHERE release_id=:r AND evidence_id=:e
           AND (validation='conflict' OR approval IN ('revoked','rejected')))
    """),
        {"r": release, "e": evidence_id},
    ).scalar_one()


def verify_claim(
    connection, release: str, claim: MaterialClaim, values: Assessment, available: frozenset[int]
) -> Citation | None:
    if claim.evidence_id not in available or blocked_evidence(connection, release, claim.evidence_id):
        return None
    row = (
        connection.execute(
            text("""
        SELECT payload,product,kind,evidence_id FROM knowledge_items
        WHERE release_id=:r AND id=:id AND validation='valid' AND approval='approved'
    """),
            {"r": release, "id": claim.item_id},
        )
        .mappings()
        .one_or_none()
    )
    if not row or (row["product"], row["kind"], row["evidence_id"]) != (
        claim.product,
        claim.attribute,
        claim.evidence_id,
    ):
        return None
    candidate = Candidate.model_validate(row["payload"])
    evidence = evidence_row(connection, release, evidence_id=claim.evidence_id)
    if (
        candidate.definition != claim.definition
        or not in_effect(candidate.definition.effective_date)
        or validate_candidate(candidate, evidence)
    ):
        return None
    if definition_applicability(candidate.definition, values) != Truth.TRUE:
        return None
    if candidate.definition.rule or candidate.definition.fee:
        if claim.trace != execute(
            claim.item_id, claim.product, candidate.definition, values, release, str(claim.evidence_id)
        ):
            return None
    elif claim.trace is not None or candidate.definition.value.state != "known":
        return None
    return citation_for(evidence)


def verify_excerpt(
    connection, release: str, citation: Citation, available: frozenset[int]
) -> Citation | None:
    if not citation.id.isdecimal() or int(citation.id) not in available:
        return None
    evidence_id = int(citation.id)
    if blocked_evidence(connection, release, evidence_id):
        return None
    stored = evidence_row(connection, release, evidence_id=evidence_id)
    if not exact_provenance(stored) or citation_for(stored) != citation:
        return None
    if not in_effect(stored["effective_date"]):
        return None
    return citation
