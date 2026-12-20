import argparse
import json
import os
from collections.abc import Callable
from pathlib import Path
from time import sleep
from uuid import uuid4

from sqlalchemy import text

from app.banking import Assessment, Candidate, Truth, execute
from app.compiler import (
    _EVIDENCE,
    compile_candidates,
    evidence_row,
    exact_provenance,
    parse_definition,
    review,
    structured_coverage,
    validate_candidate,
)
from app.config import Settings
from app.content import activate_release_members, ingest_content
from app.conversation import cleanup_sessions
from app.crawl import Crawler, FixtureTransport, Manifest, approved_transport
from app.snapshot_crawl import CsvSnapshotInventory, SnapshotInventory
from app.db import database_engine
from app.g2_seed import fixture_crawler
from app.intake import proposes
from app.observability import cleanup_observability
from app.recovery import (
    SAFETY_LOCK,
    RecoveryStore,
    RecoveryUnavailable,
    apply_invalidations,
    database_checkpoint,
    matches,
    next_revision,
    normalized,
    persist_database_checkpoint,
    quarantined_fingerprints,
)
from app.search import corpus_release

WORKER_LOCK = 7260332
SCENARIOS = frozenset(
    {
        "original",
        "baseline",
        "updated",
        "formatting",
        "invalid",
        "temporary",
        "timeout",
        "removed",
        "inventory",
    }
)


class TransitionError(ValueError):
    pass


def audit(conn, action, actor, target, corpus="local"):
    conn.execute(
        text("INSERT INTO operations_audit(action,actor,target,corpus) VALUES (:a,:actor,:target,:corpus)"),
        {"a": action, "actor": actor, "target": str(target), "corpus": corpus},
    )


def enqueue(engine, scenario, trigger="manual", *, actor="local-admin", corpus="local") -> str:
    if scenario not in SCENARIOS:
        raise TransitionError("Unknown synthetic source scenario")
    with engine.begin() as conn:
        job = conn.execute(
            text("""
            INSERT INTO refresh_jobs(id,scenario,trigger,state,corpus) VALUES (:id,:s,:t,'queued',:corpus)
            ON CONFLICT DO NOTHING RETURNING id
        """),
            {"id": uuid4(), "s": scenario, "t": trigger, "corpus": corpus},
        ).scalar_one_or_none()
        if not job:
            raise TransitionError("A refresh is already queued or running")
        audit(conn, "refresh_queued", "scheduler" if trigger == "scheduled" else actor, job, corpus)
    return str(job)


_SOURCES = "SELECT s.canonical_url AS url,v.id,v.content_hash,v.effective_date,v.snapshot FROM source_versions v JOIN sources s ON s.id=v.source_id"


def offline_content(snapshot):
    return snapshot | {"sections": [{key: value for key, value in section.items() if key != "links"}
                                    for section in snapshot["sections"]]}


def change_impact(conn, active, ingestion):
    previous = {
        row["url"]: row
        for row in conn.execute(
            text(
                _SOURCES
                + """
        JOIN release_members rm ON rm.source_version_id=v.id WHERE rm.release_id=:r
    """
            ),
            {"r": active},
        ).mappings()
    }
    current = {
        row["url"]: row
        for row in conn.execute(
            text(
                _SOURCES
                + """
        JOIN crawl_attempts a ON a.source_version_id=v.id WHERE a.run_id=:run AND a.status='indexed'
    """
            ),
            {"run": ingestion["run_id"]},
        ).mappings()
    }
    attempts = {
        row.canonical_url: row.reason
        for row in conn.execute(
            text("""
        SELECT canonical_url,reason FROM crawl_attempts WHERE run_id=:run AND kind='document'
    """),
            {"run": ingestion["run_id"]},
        )
    }
    changes, blocked = [], []
    for url in sorted(previous.keys() | current.keys()):
        old, new = previous.get(url), current.get(url)
        old_normal, new_normal = normalized(old) if old else None, normalized(new) if new else None
        if old and new and old["id"] == new["id"]:
            continue
        if not new and not (ingestion["release"] or attempts.get(url) == "HTTP 410 confirmed removal"):
            continue
        equivalent = old_normal == new_normal
        if old and new and ingestion.get("inventory_mode") == "offline_csv":
            equivalent = (old["effective_date"] == new["effective_date"]
                          and offline_content(old["snapshot"]) == offline_content(new["snapshot"]))
        classification = (
            "removed"
            if not new
            else "added"
            if not old
            else "formatting"
            if equivalent
            else "material"
        )
        fields = []
        if old and new:
            fields = [
                key
                for key in ("title", "product", "context", "category", "authority", "sections", "omitted_sections")
                if old["snapshot"].get(key) != new["snapshot"].get(key)
            ]
            if old["effective_date"] != new["effective_date"]:
                fields.append("effective_date")
        changes.append(
            {
                "url": url,
                "kind": classification,
                "fields": fields,
                "before": old["content_hash"] if old else None,
                "after": new["content_hash"] if new else None,
                "normalized_before": old_normal,
                "normalized_after": new_normal,
            }
        )
        if old and classification in {"material", "removed"}:
            blocked.append(old["id"])
    # UNION deduplicates visited item IDs, so cycles terminate. If the bounded result overflows,
    # suspend every structured item in this release rather than treating a partial walk as complete.
    affected = (
        conn.execute(
            text("""
        WITH RECURSIVE direct AS (
            SELECT DISTINCT i.id,i.product,i.kind FROM knowledge_items i JOIN evidence e ON e.id=i.evidence_id
            JOIN chunks c ON c.id=e.chunk_id WHERE i.release_id=:r AND c.source_version_id=ANY(CAST(:ids AS bigint[]))
        ), reached(id) AS (
            SELECT id FROM direct
            UNION SELECT substring(g.source_node FROM 6) FROM reached d JOIN knowledge_edges g ON g.release_id=:r
                AND g.target_node='item:'||d.id AND g.relation='DEPENDS_ON_FACT'
        ), bounded AS (SELECT id FROM reached LIMIT 2001)
        SELECT i.id,i.product,i.kind FROM bounded b JOIN knowledge_items i ON i.release_id=:r AND i.id=b.id
    """),
            {"r": active, "ids": blocked},
        )
        .mappings()
        .all()
    )
    overflow = len(affected) > 2000
    if overflow:
        affected = (
            conn.execute(
                text("SELECT id,product,kind FROM knowledge_items WHERE release_id=:r ORDER BY id"),
                {"r": active},
            )
            .mappings()
            .all()
        )
    if blocked:
        # Conservatively invalidate evidence versions for dependants as well, preserving unrelated products.
        related = conn.execute(
            text("""
            SELECT DISTINCT c.source_version_id FROM knowledge_items i JOIN evidence e ON i.evidence_id=e.id
            JOIN chunks c ON c.id=e.chunk_id WHERE i.release_id=:r AND i.id=ANY(CAST(:ids AS text[]))
        """),
            {"r": active, "ids": [row["id"] for row in affected]},
        ).scalars()
        blocked = sorted(set(blocked) | set(related))
        conn.execute(
            text("""
            INSERT INTO source_quarantine(version_id,reason) SELECT unnest(CAST(:ids AS bigint[])), 'confirmed source change'
            ON CONFLICT DO NOTHING
        """),
            {"ids": blocked},
        )
    return {
        "changes": changes,
        "affected": [dict(row) for row in affected],
        "quarantined_versions": blocked,
        "impact_fallback": overflow,
    }


def copy_unchanged(conn, base, candidate):
    conn.execute(
        text("""
        INSERT INTO knowledge_products SELECT :new,product,category FROM knowledge_products WHERE release_id=:base
        ON CONFLICT DO NOTHING
    """),
        {"base": base, "new": candidate},
    )
    conn.execute(
        text("""
        INSERT INTO knowledge_items(release_id,id,product,kind,payload,evidence_id,validation,approval,validation_reason)
        SELECT :new,i.id,i.product,i.kind,i.payload,i.evidence_id,i.validation,i.approval,i.validation_reason
        FROM knowledge_items i JOIN evidence e ON i.evidence_id=e.id JOIN chunks c ON c.id=e.chunk_id
        JOIN serving_release_members rm ON rm.source_version_id=c.source_version_id AND rm.release_id=:new
        WHERE i.release_id=:base ON CONFLICT DO NOTHING
    """),
        {"base": base, "new": candidate},
    )
    conn.execute(
        text("""
        INSERT INTO knowledge_reviews(release_id,item_id,decision,reviewer,rationale,reviewed_at)
        SELECT :new,r.item_id,r.decision,r.reviewer,r.rationale,r.reviewed_at FROM knowledge_reviews r
        JOIN knowledge_items i ON i.release_id=:new AND i.id=r.item_id WHERE r.release_id=:base
    """),
        {"base": base, "new": candidate},
    )
    conn.execute(
        text("""
        INSERT INTO knowledge_edges SELECT :new,g.source_node,g.target_node,g.relation,g.owner_id
        FROM knowledge_edges g JOIN knowledge_items n ON n.release_id=:new AND n.id=g.owner_id
        WHERE g.release_id=:base ON CONFLICT DO NOTHING
    """),
        {"base": base, "new": candidate},
    )


def derive_candidates(conn, base, candidate):
    rows = (
        conn.execute(
            text("""
        SELECT DISTINCT kp.product,kp.category,i.kind,i.payload->>'locator' AS locator,s.canonical_url AS url
        FROM knowledge_items i JOIN knowledge_products kp ON kp.release_id=i.release_id AND kp.product=i.product
        JOIN evidence e ON e.id=i.evidence_id JOIN chunks old ON old.id=e.chunk_id
        JOIN source_versions v ON v.id=old.source_version_id JOIN sources s ON s.id=v.source_id
        WHERE i.release_id=:base AND NOT EXISTS (SELECT 1 FROM knowledge_items n WHERE n.release_id=:new AND n.id=i.id)
    """),
            {"base": base, "new": candidate},
        )
        .mappings()
        .all()
    )
    candidates, missing = [], []
    for item in rows:
        found = evidence_row(conn, candidate, url=item["url"], locator=item["locator"], staged=True)
        if not found:
            present = conn.execute(
                text("""SELECT 1 FROM release_members rm JOIN source_versions v ON v.id=rm.source_version_id
                JOIN sources s ON s.id=v.source_id WHERE rm.release_id=:r AND s.canonical_url=:u"""),
                {"r": candidate, "u": item["url"]},
            ).scalar_one_or_none()
            if present:
                missing.append(item["locator"])
            continue
        try:
            definition = parse_definition(found["body"], item["kind"], found["effective_date"])
        except ValueError:
            definition = None
        if definition is None:
            missing.append(item["locator"])
            continue
        candidates.append(
            Candidate(
                product=item["product"],
                category=item["category"],
                source_url=item["url"],
                locator=item["locator"],
                definition=definition,
                extraction="deterministic",
            )
        )
    return candidates, missing


def check_regressions(conn, candidate, scenario, compiled, missing):
    checks = [
        {
            "name": "changed definitions retain exact evidence and valid scope/units",
            "passed": not missing and all(row["status"] == "valid" for row in compiled),
            "details": missing,
        }
    ]
    rows = (
        conn.execute(
            text("""
        SELECT id, payload,evidence_id FROM knowledge_items WHERE release_id=:r AND validation='valid'
    """),
            {"r": candidate},
        )
        .mappings()
        .all()
    )
    by_product = {}
    for row in rows:
        typed = Candidate.model_validate(row["payload"])
        evidence = evidence_row(conn, candidate, evidence_id=row["evidence_id"], staged=True)
        if validate_candidate(typed, evidence):
            checks.append({"name": "exact provenance: " + typed.locator, "passed": False})
        by_product[typed.product, typed.definition.kind] = (row, typed)
    checks.append(
        {
            "name": "unaffected Maple balance",
            "passed": (record := by_product.get(("maple savings", "balance"))) is not None
            and record[1].definition.value.amount == 1200,
        }
    )
    if scenario in {"baseline", "updated"}:
        threshold = {"baseline": 5000, "updated": 10000}[scenario]
        rule = by_product.get(("juniper savings", "eligibility"))
        balance = by_product.get(("juniper savings", "balance"))
        fee = by_product.get(("juniper savings", "fee"))
        checks.append(
            {
                "name": "independent synthetic threshold",
                "passed": bool(balance and balance[1].definition.value.amount == threshold),
            }
        )
        root = {
            "branch": "urban",
            "channel": "online",
            "age": 18,
            "existing_customer": True,
            "customer_category": "standard",
            "fixed_deposit": "0",
        }
        for name, overrides, desired in [
            ("inclusive boundary", {"monthly_balance": threshold}, Truth.TRUE),
            ("below threshold", {"monthly_balance": threshold - 1}, Truth.FALSE),
            ("alternative deposit", {"monthly_balance": 0, "fixed_deposit": "20000"}, Truth.TRUE),
            ("salary exception", {"monthly_balance": 0, "customer_category": "salary"}, Truth.TRUE),
            ("wrong branch withheld", {"monthly_balance": threshold, "branch": "rural"}, Truth.UNKNOWN),
        ]:
            observed = (
                execute(
                    rule[0]["id"],
                    rule[1].product,
                    rule[1].definition,
                    Assessment(**(root | overrides)),
                    candidate,
                    str(rule[0]["evidence_id"]),
                )
                if rule
                else None
            )
            checks.append({"name": name, "passed": bool(observed and observed.outcome == desired)})
        computed = (
            execute(
                fee[0]["id"],
                fee[1].product,
                fee[1].definition,
                Assessment(**(root | {"monthly_balance": 0})),
                candidate,
                str(fee[0]["evidence_id"]),
            )
            if fee
            else None
        )
        checks.append(
            {
                "name": "fee uses matching threshold and INR cap",
                "passed": bool(
                    computed and fee[1].definition.fee.threshold == threshold and computed.amount == 80
                ),
            }
        )
    return checks


def quarantine_overlap(conn, release):
    if conn.execute(
        text("""
        SELECT EXISTS (SELECT 1 FROM release_members m WHERE m.release_id=:r AND NOT EXISTS (
            SELECT 1 FROM serving_release_members s WHERE s.release_id=m.release_id
            AND s.source_version_id=m.source_version_id))
    """),
        {"r": release},
    ).scalar_one():
        return True
    rows = conn.execute(
        text("""
        SELECT qv.snapshot AS old_snapshot,qv.effective_date AS old_date,v.snapshot,v.effective_date
        FROM release_members rm JOIN source_versions v ON v.id=rm.source_version_id
        JOIN source_versions qv ON qv.source_id=v.source_id JOIN source_quarantine q ON q.version_id=qv.id
        WHERE rm.release_id=:r
    """),
        {"r": release},
    ).mappings()
    return any(
        normalized(row) == normalized({"snapshot": row["old_snapshot"], "effective_date": row["old_date"]})
        for row in rows
    )


def reuse_offline_evidence(conn, base, candidate, reusable_versions):
    """Reuse exact embedding inputs and review decisions whose supporting evidence is unchanged."""
    params = {"base": base, "new": candidate, "reusable": reusable_versions}
    pairs = list(conn.execute(text("""
        SELECT old.id AS old_id, new.id AS new_id,
          (SELECT jsonb_agg(s - 'links' ORDER BY n) FROM jsonb_array_elements(old.snapshot->'sections')
            WITH ORDINALITY AS sections(s,n)) =
          (SELECT jsonb_agg(s - 'links' ORDER BY n) FROM jsonb_array_elements(new.snapshot->'sections')
            WITH ORDINALITY AS sections(s,n)) AS same_content
        FROM release_members a JOIN source_versions old ON old.id=a.source_version_id
        JOIN source_versions new ON new.source_id=old.source_id AND new.id<>old.id
        JOIN serving_release_members b ON b.source_version_id=new.id AND b.release_id=:new
        WHERE a.release_id=:base AND old.id=ANY(CAST(:reusable AS bigint[]))
          AND old.parser_version=new.parser_version AND old.snapshot - 'sections'=new.snapshot - 'sections'
          AND old.effective_date IS NOT DISTINCT FROM new.effective_date
    """), params).mappings())
    inherited, vectors = [], 0
    for pair in pairs:
        values = params | dict(pair)
        vectors += conn.execute(text("""
            INSERT INTO chunk_embeddings(chunk_id,model,dimensions,test_only,embedding)
            SELECT new.id,v.model,v.dimensions,false,v.embedding
            FROM chunks old JOIN chunk_embeddings v ON v.chunk_id=old.id AND NOT v.test_only
            JOIN chunks new ON new.source_version_id=:new_id AND new.locator=old.locator AND new.body=old.body
                AND new.product=old.product AND new.language=old.language AND new.attribute=old.attribute
            WHERE old.source_version_id=:old_id ON CONFLICT DO NOTHING
        """), values).rowcount
        if not pair["same_content"]:
            continue
        inherited.extend(conn.execute(text("""
            SELECT i.id,i.payload,i.approval
            FROM knowledge_items i JOIN evidence e ON e.id=i.evidence_id JOIN chunks c ON c.id=e.chunk_id
            JOIN source_versions old ON old.id=c.source_version_id JOIN source_versions new ON new.id=:new_id
            WHERE i.release_id=:base AND c.source_version_id=:old_id AND i.approval<>'pending'
              AND NOT EXISTS (SELECT 1 FROM source_quarantine q WHERE q.version_id=old.id)
              AND EXISTS (SELECT 1 FROM jsonb_array_elements(old.snapshot->'sections') a,
                                        jsonb_array_elements(new.snapshot->'sections') b
                          WHERE a->>'locator'=c.locator AND a=b)
              AND EXISTS (SELECT 1 FROM knowledge_reviews r WHERE r.release_id=i.release_id
                          AND r.item_id=i.id AND r.decision=i.approval)
              AND (i.approval<>'approved' OR i.validation='valid')
        """), values).mappings())
    return inherited, vectors


def inherit_offline_reviews(conn, base, candidate, inherited, compiled):
    reused = 0
    for prior, result in zip(inherited, compiled[:len(inherited)], strict=True):
        if not result["id"] or (prior["approval"] == "approved" and result["status"] != "valid"):
            continue
        params = {"base": base, "new": candidate, "old_id": prior["id"], "new_id": result["id"],
                  "decision": prior["approval"]}
        changed = conn.execute(text("""
            UPDATE knowledge_items n SET approval=:decision FROM knowledge_items i
            WHERE n.release_id=:new AND n.id=:new_id AND n.approval='pending'
              AND i.release_id=:base AND i.id=:old_id AND i.approval=:decision AND i.payload=n.payload
        """), params).rowcount
        if changed:
            conn.execute(text("""
                INSERT INTO knowledge_reviews(release_id,item_id,decision,reviewer,rationale,reviewed_at)
                SELECT :new,:new_id,decision,reviewer,rationale,reviewed_at FROM knowledge_reviews
                WHERE release_id=:base AND item_id=:old_id
            """), params)
            result["approval"] = prior["approval"]
            reused += 1
    return reused


def stage(conn, base, candidate, scenario, *, offline=False, reusable_versions=()):
    if conn.execute(
        text("SELECT 1 FROM release_lifecycle WHERE release_id=:r"), {"r": candidate}
    ).scalar_one_or_none():
        return structured_changes(conn, base, candidate)
    conn.execute(
        text(
            "INSERT INTO release_lifecycle(release_id,parent_id,state,scenario) VALUES (:r,:base,'candidate',:s)"
        ),
        {"r": candidate, "base": base, "s": scenario},
    )
    conn.execute(
        text("UPDATE release_lifecycle SET state='validating' WHERE release_id=:r"), {"r": candidate}
    )
    copy_unchanged(conn, base, candidate)
    inherited, vectors = (reuse_offline_evidence(conn, base, candidate, reusable_versions)
                          if offline and base else ([], 0))
    if scenario == "inventory":
        rows = conn.execute(text(_EVIDENCE), {"release": candidate, "staged": True}).mappings()
        candidates, missing = [Candidate.model_validate(item["payload"]) for item in inherited], []
        for row in rows:
            if not exact_provenance(row):
                missing.append(row["locator"])
                continue
            try:
                candidates.extend(proposes(row))
            except ValueError:
                missing.append(row["locator"])
    else:
        candidates, missing = derive_candidates(conn, base, candidate)
    compiled = compile_candidates(conn, candidate, candidates, staged=True)
    checks = (
        check_regressions(conn, candidate, scenario, compiled, missing)
        if scenario != "inventory"
        else [
            {
                "name": "evidence and typed proposals are valid",
                "passed": not missing and all(item["status"] == "valid" for item in compiled),
                "details": missing,
            }
        ]
    )
    if offline:
        reused = inherit_offline_reviews(conn, base, candidate, inherited, compiled)
        checks.append({"name": "equivalent offline evidence reuse", "passed": True,
                       "details": {"reviewed_items": reused, "verified_vectors": vectors}})
    checks.append(
        {
            "name": "candidate cannot revive quarantined knowledge",
            "passed": not quarantine_overlap(conn, candidate),
        }
    )
    eligible_to_review = all(check["passed"] for check in checks)
    if scenario == "inventory":
        checks.append(structured_coverage(conn, candidate, base))
    inherited_ids = {row["id"] for row in compiled[:len(inherited)] if row["approval"] != "pending"}
    ids = sorted({row["id"] for row in compiled if row["status"] == "valid" and row["approval"] == "pending"}
                 - inherited_ids)
    conn.execute(
        text("""
        UPDATE release_lifecycle SET state=:state,checks=CAST(:checks AS jsonb),required_reviews=CAST(:ids AS text[])
        WHERE release_id=:r AND state='validating'
    """),
        {
            "r": candidate,
            "ids": ids,
            "checks": json.dumps(checks),
            "state": "pending_approval" if eligible_to_review else "quarantined",
        },
    )
    return structured_changes(conn, base, candidate)


def structured_changes(conn, base, candidate):
    definitions = {}
    for label, release in (("before", base), ("after", candidate)):
        definitions[label] = {
            (row.product, row.kind, row.locator, json.dumps(row.definition.get("scope"), sort_keys=True),
             json.dumps(row.definition.get("rate_window"), sort_keys=True)): row.definition
            for row in conn.execute(
                text("""
                SELECT product,kind,payload->>'locator' AS locator,payload->'definition' AS definition
                FROM knowledge_items WHERE release_id=:r AND validation='valid'
            """),
                {"r": release},
            )
        }
    previous, next_values = definitions["before"], definitions["after"]
    return [
        {
            "product": key[0],
            "kind": key[1],
            "locator": key[2],
            "before": previous.get(key),
            "after": next_values.get(key),
        }
        for key in sorted(previous.keys() | next_values.keys())
        if previous.get(key) != next_values.get(key)
    ]


def work_once(engine, supply: Callable[[str], Crawler | SnapshotInventory], corpus="local", *, store=None):
    lock = WORKER_LOCK if corpus == "local" else 7260335
    store = (store or RecoveryStore(None)) if corpus == "approved" else None
    with engine.connect() as worker:
        if not worker.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock}).scalar_one():
            return None
        worker.commit()
        identifier = None
        try:
            with worker.begin():
                worker.execute(
                    text("""
                    INSERT INTO worker_heartbeat(corpus,checked_at) VALUES(:corpus,now()) ON CONFLICT(corpus)
                    DO UPDATE SET checked_at=excluded.checked_at WHERE worker_heartbeat.checked_at<now()-INTERVAL '15 seconds'
                """),
                    {"corpus": corpus},
                )
                cleanup_sessions(worker)
                cleanup_observability(worker)
                worker.execute(
                    text(
                        "UPDATE refresh_jobs SET state='queued',started_at=NULL WHERE state='running' AND corpus=:corpus"
                    ),
                    {"corpus": corpus},
                )
                job = worker.execute(
                    text("""SELECT id,scenario FROM refresh_jobs WHERE state='queued' AND corpus=:corpus
                    ORDER BY created_at LIMIT 1 FOR UPDATE"""),
                    {"corpus": corpus},
                ).one_or_none()
                if not job:
                    return None
                identifier = job.id
                worker.execute(
                    text("UPDATE refresh_jobs SET state='running',started_at=now() WHERE id=:id"),
                    {"id": identifier},
                )
            crawler = supply(job.scenario)
            if crawler.manifest.corpus != corpus or (corpus == "approved" and job.scenario != "inventory"):
                raise TransitionError("Refresh job does not match the configured corpus")
            if store:
                with worker.begin():
                    worker.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SAFETY_LOCK})
                    with store.guard() as current:
                        if current.phase == "pending" or not matches(worker, current):
                            raise RecoveryUnavailable("Approved refresh requires recovery reconciliation")
                        if isinstance(crawler, CsvSnapshotInventory):
                            if current.inventory_mode != "offline" or current.phase != "ready":
                                raise TransitionError("CSV imports require a ready independent offline fence")
                        elif current.inventory_mode == "offline":
                            raise TransitionError("An offline corpus accepts only approved CSV snapshots")
                        elif isinstance(crawler, SnapshotInventory) and (
                            current.phase != "recovering" or corpus_release(worker, corpus)
                        ):
                            raise TransitionError("Snapshot review requires a separate unactivated approved corpus")
                    pending = next_revision(current)
                    store.replace(current, pending)
            ingestion = ingest_content(engine, crawler.manifest, crawler, stage_only=True)
            candidate = ingestion["release"]
            with worker.begin():
                worker.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SAFETY_LOCK})
                active = corpus_release(worker, corpus)
                offline = isinstance(crawler, CsvSnapshotInventory)
                reusable_versions = []
                if offline and active and candidate and candidate != active:
                    reusable_versions = worker.execute(text("""
                        SELECT m.source_version_id FROM release_members m WHERE m.release_id=:r
                        AND NOT EXISTS (SELECT 1 FROM source_quarantine q WHERE q.version_id=m.source_version_id)
                    """), {"r": active}).scalars().all()
                if store:
                    apply_invalidations(worker, pending.invalidations)
                if not active and job.scenario != "inventory":
                    raise TransitionError("An initial local release must be seeded")
                if active:
                    worker.execute(
                        text("""INSERT INTO release_lifecycle(release_id,state,scenario)
                        VALUES (:r,'active','original') ON CONFLICT DO NOTHING"""),
                        {"r": active},
                    )
                impact = change_impact(worker, active, ingestion)
                if store:
                    recorded = pending.model_copy(update={
                        "invalidations": pending.invalidations | quarantined_fingerprints(worker),
                    })
                    store.replace(pending, recorded)
                    persist_database_checkpoint(worker, recorded)
                impact["coverage"] = ingestion["document_coverage"]
                if isinstance(crawler, CsvSnapshotInventory):
                    impact.update({key: ingestion[key] for key in ("inventory_mode", "by_category", "local_sitemaps")})
                if candidate == active or not any(
                    c["kind"] != "formatting" or isinstance(crawler, CsvSnapshotInventory) for c in impact["changes"]
                ):
                    candidate = None
                worker.execute(
                    text("""
                    UPDATE refresh_jobs SET crawl_run=:run,candidate=:r,impact=CAST(:impact AS jsonb) WHERE id=:id
                """),
                    {
                        "id": identifier,
                        "run": ingestion["run_id"],
                        "r": candidate,
                        "impact": json.dumps(impact),
                    },
                )
            if store:
                store.replace(recorded, recorded.model_copy(update={"phase": current.phase}))
            # Confirmed quarantine commits before compilation, even if compilation subsequently fails.
            with worker.begin():
                worker.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SAFETY_LOCK})
                if candidate:
                    impact["structured_changes"] = stage(
                        worker, active, candidate, job.scenario, offline=offline, reusable_versions=reusable_versions
                    )
                    impact["affected_comparison_products"] = sorted(
                        {item["product"] for item in impact["affected"]}
                    )
                    impact["response_cache"] = (
                        "none; each response is pinned and checked against current quarantine"
                    )
                    worker.execute(
                        text("UPDATE refresh_jobs SET impact=CAST(:impact AS jsonb) WHERE id=:id"),
                        {"impact": json.dumps(impact), "id": identifier},
                    )
                worker.execute(
                    text("UPDATE refresh_jobs SET state=:state,finished_at=now() WHERE id=:id"),
                    {"id": identifier, "state": "complete" if ingestion["release"] else "failed"},
                )
                audit(worker, "refresh_finished", "worker", identifier, corpus)
            return str(identifier)
        except Exception as error:
            if identifier:
                with worker.begin():
                    worker.execute(
                        text("""UPDATE refresh_jobs SET state='failed',finished_at=now(),fatal_reason=:error
                        WHERE id=:id"""),
                        {"id": identifier, "error": type(error).__name__},
                    )
                return str(identifier)
            raise
        finally:
            worker.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock})
            worker.commit()


def review_item(engine, release, item, decision, rationale, *, corpus="local", actor="local-admin", store=None):
    store = (store or RecoveryStore(None)) if corpus == "approved" else None
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SAFETY_LOCK})
        state = conn.execute(
            text("""SELECT l.state,l.required_reviews FROM release_lifecycle l JOIN releases r ON r.id=l.release_id
                    WHERE l.release_id=:r AND r.corpus=:corpus FOR UPDATE OF l"""),
            {"r": release, "corpus": corpus},
        ).one_or_none()
        if not state or state.state != "pending_approval" or item not in state.required_reviews:
            raise TransitionError("Review is not available for the exact candidate item")
        if store:
            with store.guard() as record:
                if record.phase == "pending" or not matches(conn, record):
                    raise RecoveryUnavailable("Approved review is blocked by the recovery fence")
                if release in record.rejected_releases:
                    raise TransitionError("Release has an independently recorded rejection")
            if decision == "rejected":
                pending = next_revision(record).model_copy(update={
                    "rejected_releases": record.rejected_releases | {release},
                })
                store.replace(record, pending)
                persist_database_checkpoint(conn, pending)
        try:
            review(conn, release, item, decision, actor, rationale, staged=True)
        except ValueError as error:
            raise TransitionError(str(error)) from None
        audit(conn, "item_" + decision, actor, item, corpus)
        if decision == "rejected":
            conn.execute(
                text("UPDATE release_lifecycle SET state='quarantined' WHERE release_id=:r"), {"r": release}
            )
    if store and decision == "rejected":
        store.replace(pending, pending.model_copy(update={"phase": record.phase}))


def recovery_inventory_verified(conn, release, reconciled_at):
    return conn.execute(
        text("""
            SELECT EXISTS (
                SELECT 1 FROM refresh_jobs j JOIN crawl_runs r ON r.id=j.crawl_run
                WHERE j.corpus='approved' AND r.corpus='approved' AND j.state='complete'
                  AND j.scenario='inventory' AND j.started_at >= :since
                  AND r.release_id=:release
                  AND j.id = (
                    SELECT latest.id FROM refresh_jobs latest
                    WHERE latest.corpus='approved' AND latest.started_at >= :since
                    ORDER BY latest.started_at DESC, latest.id DESC LIMIT 1
                  )
                  AND EXISTS(SELECT 1 FROM release_members WHERE release_id=:release)
                  AND NOT EXISTS (
                    SELECT 1 FROM release_members m WHERE m.release_id=:release AND NOT EXISTS (
                        SELECT 1 FROM crawl_attempts a WHERE a.run_id=r.id
                          AND a.source_version_id=m.source_version_id AND a.kind='document'
                          AND a.status='indexed' AND a.fetched_at >= :since AND a.request_count > 0
                    )
                  )
            )
        """),
        {"release": release, "since": reconciled_at},
    ).scalar_one()


def offline_inventory_verified(conn, release):
    """Require the latest complete offline run and a fresh, indexed capture for every release member."""
    return conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM refresh_jobs j JOIN crawl_runs r ON r.id=j.crawl_run AND r.corpus='approved'
            WHERE j.id=(SELECT latest.id FROM refresh_jobs latest WHERE latest.corpus='approved' AND latest.scenario='inventory'
                        ORDER BY latest.created_at DESC, latest.id DESC LIMIT 1)
              AND j.state='complete' AND j.impact->>'inventory_mode'='offline_csv' AND r.release_id=:release
              AND EXISTS (SELECT 1 FROM release_members m WHERE m.release_id=:release)
              AND NOT EXISTS (
                SELECT 1 FROM release_members m WHERE m.release_id=:release AND NOT EXISTS (
                    SELECT 1 FROM crawl_attempts a JOIN serving_release_members f ON f.release_id=m.release_id
                      AND f.source_version_id=a.source_version_id
                    WHERE a.run_id=r.id AND a.source_version_id=m.source_version_id AND a.kind='document'
                      AND a.status='indexed' AND a.reason='approved offline CSV snapshot' AND a.request_count=0
                      AND a.fetched_at BETWEEN now()-INTERVAL '24 hours' AND now()
                )
              )
        )
    """), {"release": release}).scalar_one()


def activate(engine, release, *, rollback=False, corpus="local", actor="local-admin", store=None, recovery=False):
    store = (store or RecoveryStore(None)) if corpus == "approved" else None
    if recovery and (not store or rollback):
        raise TransitionError("Recovery cannot roll back a release")
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SAFETY_LOCK})
        current = corpus_release(conn, corpus)
        recovering_current = recovery and release == current
        if store:
            with store.guard() as record:
                phase = "recovering" if recovery else "ready"
                if record.phase != phase or not matches(conn, record):
                    raise RecoveryUnavailable("Approved activation is blocked by the recovery fence")
                if release in record.rejected_releases:
                    raise TransitionError("Release has an independently recorded rejection")
            if record.inventory_mode == "offline" and (
                recovery or rollback or not offline_inventory_verified(conn, release)
            ):
                raise TransitionError("Offline activation requires the latest complete, fresh, reviewed snapshot inventory")
            if recovery and not recovery_inventory_verified(conn, release, database_checkpoint(conn).reconciled_at):
                raise TransitionError("A complete fresh authorised inventory is required for this release")
        target = (
            conn.execute(
                text("""SELECT l.* FROM release_lifecycle l JOIN releases r ON r.id=l.release_id
                       WHERE l.release_id=:r AND r.corpus=:corpus FOR UPDATE OF l"""),
                {"r": release, "corpus": corpus},
            )
            .mappings()
            .one_or_none()
        )
        expected = "active" if recovering_current else "superseded" if rollback else "pending_approval"
        if not target or target["state"] != expected or (
            not rollback and not recovering_current and target["parent_id"] != current
        ):
            raise TransitionError("Invalid or stale release transition")
        if quarantine_overlap(conn, release):
            raise TransitionError("Release contains confirmed obsolete evidence")
        if not rollback and not recovering_current and (
            not target["checks"] or not all(check["passed"] for check in target["checks"])
        ):
            raise TransitionError("Mandatory validation did not pass")
        unapproved = conn.execute(
            text("""SELECT id FROM unnest(CAST(:ids AS text[])) id WHERE NOT EXISTS
            (SELECT 1 FROM knowledge_items i WHERE i.release_id=:r AND i.id=id.id
             AND i.validation='valid' AND i.approval='approved') LIMIT 1"""),
            {"r": release, "ids": target["required_reviews"]},
        ).scalar_one_or_none()
        if unapproved:
            raise TransitionError("Required approvals are missing")
        if store:
            pending = next_revision(record).model_copy(update={"release": release})
            store.replace(record, pending)
            persist_database_checkpoint(conn, pending)
        activate_release_members(conn, corpus, release)
        conn.execute(
            text("UPDATE release_lifecycle SET state='superseded' WHERE release_id=:id"), {"id": current}
        )
        conn.execute(
            text("UPDATE release_lifecycle SET state='active' WHERE release_id=:id"), {"id": release}
        )
        audit(conn, "recovery_activated" if recovery else "rolled_back" if rollback else "activated", actor, release, corpus)
    if store:
        store.replace(pending, pending.model_copy(update={"phase": "ready"}))


def schedule(engine, interval=86400, scenario=None, corpus="local"):
    with engine.connect() as conn:
        last = conn.execute(
            text("""SELECT scenario, created_at > now()-:seconds * INTERVAL '1 second' AS fresh
            FROM refresh_jobs WHERE corpus=:corpus ORDER BY created_at DESC LIMIT 1"""),
            {"seconds": interval, "corpus": corpus},
        ).one_or_none()
    if last is None or not last.fresh:
        try:
            return enqueue(
                engine, scenario or (last.scenario if last else "original"), "scheduled", corpus=corpus
            )
        except TransitionError:
            return None
    return None


def main():
    parser = argparse.ArgumentParser(
        description="Run refresh for a configured inventory or the G3 fixture catalog"
    )
    parser.add_argument("fixtures", type=Path, nargs="?")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--once", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--chromium", action="store_true", help="Use Chromium for one approved inventory job")
    mode.add_argument("--snapshots", type=Path, help="Compile a supplied snapshot bundle in an isolated approved corpus")
    parser.add_argument("--interval", type=int, default=86400, choices=range(1, 86401), metavar="1..86400")
    args = parser.parse_args()
    if (args.chromium or args.snapshots) and (not args.manifest or not args.once):
        parser.error("Chromium and snapshot intake require an approved manifest and --once")
    settings = Settings()
    if settings.offline_inference_release:
        parser.error("The snapshot inference preview cannot run the ingestion worker")
    if settings.offline_data_dir is not None and (not args.manifest or args.chromium or args.snapshots or args.fixtures):
        parser.error("Offline operation requires the approved --manifest and uses COMPASS_OFFLINE_DATA_DIR")
    if args.manifest:
        manifest = Manifest.model_validate_json(args.manifest.read_text(encoding="utf-8"))
        snapshots = None
        if manifest.corpus == "approved":
            if settings.retrieval_profile != "g4-approved" or args.fixtures:
                parser.error("Approved refresh requires g4-approved and no fixture directory")
            if settings.offline_data_dir is not None:
                pass  # CSV inventory is loaded after an administrator queues each import.
            elif args.snapshots:
                if (os.getenv("COMPASS_ALLOW_LIVE_CRAWL") == "1" or settings.provider_mode != "deterministic-only"
                        or settings.allow_provider_calls or settings.allow_speech_calls):
                    parser.error("Snapshot review requires deterministic-only mode and all external calls disabled")
                snapshots = SnapshotInventory(manifest, args.snapshots)
            else:
                transport = approved_transport(manifest, enabled=os.getenv("COMPASS_ALLOW_LIVE_CRAWL") == "1",
                                               chromium=args.chromium)
        elif args.fixtures and not (args.chromium or args.snapshots):
            transport = FixtureTransport(args.fixtures, manifest.max_bytes)
        else:
            parser.error("Local inventory requires a fixture directory")

        def supply(_):
            if settings.offline_data_dir is not None:
                return CsvSnapshotInventory(manifest, settings.offline_data_dir)
            return snapshots if snapshots is not None else Crawler(manifest, transport)

        corpus, scenario = manifest.corpus, "inventory"
    else:
        if not args.fixtures:
            parser.error("Supply a fixture directory or approved manifest")

        def supply(scenario):
            return fixture_crawler(args.fixtures, scenario)

        corpus, scenario = "local", None
    engine = database_engine(settings, pool_size=2, max_overflow=1)
    store = RecoveryStore(settings.recovery_store) if corpus == "approved" else None
    try:
        while True:
            if settings.offline_data_dir is None:
                schedule(engine, args.interval, scenario, corpus)
            work_once(engine, supply, corpus, store=store)
            if args.once:
                break
            sleep(min(2, args.interval))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
