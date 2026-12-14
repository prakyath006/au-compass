"""Privacy-preserving knowledge gap analytics and scoped customer feedback."""

from datetime import UTC, datetime
from threading import Lock
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.config import Settings
from app.observability import corpus_operations_health

GENUINE_GAP_CATEGORIES = frozenset(
    {"missing_source", "insufficient_evidence", "conflicting_knowledge", "stale_or_quarantined"}
)
CLARIFICATION_CATEGORIES = frozenset({"ambiguous_intent", "missing_parameters"})
BOUNDARY_CATEGORIES = frozenset({"out_of_scope", "sensitive_input"})
INFRASTRUCTURE_CATEGORIES = frozenset({"infrastructure_error"})

_REASON_TO_CATEGORY = {
    "missing_source": "missing_source",
    "insufficient_evidence": "insufficient_evidence",
    "conflicting_knowledge": "conflicting_knowledge",
    "stale_or_quarantined": "stale_or_quarantined",
    "suspended_product": "stale_or_quarantined",
    "release_changed": "stale_or_quarantined",
    "citation_verification_failed": "stale_or_quarantined",
    "ambiguous_product": "ambiguous_intent",
    "clarification_needed": "ambiguous_intent",
    "interpretation_rejected": "ambiguous_intent",
    "missing_assessment_fields": "missing_parameters",
    "unsupported_banking_domain": "out_of_scope",
    "policy_refusal": "out_of_scope",
    "sensitive_pattern": "sensitive_input",
    "provider_failure": "infrastructure_error",
    "release_unavailable": "infrastructure_error",
    "admission_limit": "infrastructure_error",
    "admission_timeout": "infrastructure_error",
    "internal_error": "infrastructure_error",
}

_VALID_INTENTS = frozenset({"information", "eligibility", "comparison", "fee", "discovery"})
_WORKFLOW_STAGES = [
    "Observe",
    "Categorise",
    "Review",
    "Investigate approved sources",
    "Compile",
    "Validate",
    "Approve",
    "Publish",
]

_TOKEN_CLEANUP_LOCK = Lock()
_token_writes = 0


def classify_gap(
    reason_code: str,
    *,
    product: str | None = None,
    intent: str | None = None,
) -> tuple[str, str, str, str]:
    category = _REASON_TO_CATEGORY.get(reason_code, "insufficient_evidence")
    safe_product = product.lower().strip() if product and len(product) <= 80 else "unknown"
    if not safe_product:
        safe_product = "unknown"
    safe_intent = intent if intent in _VALID_INTENTS else "unknown"
    safe_reason = reason_code if reason_code in _REASON_TO_CATEGORY else "insufficient_evidence"
    return category, safe_product, safe_intent, safe_reason


def _maybe_trim_feedback(conn: Connection, *, max_rows: int = 10_000) -> None:
    global _token_writes
    with _TOKEN_CLEANUP_LOCK:
        _token_writes += 1
        should_sweep = _token_writes % 16 == 0
    if not should_sweep:
        return
    if not conn.execute(text("SELECT pg_try_advisory_xact_lock(7260337)")).scalar_one():
        return
    conn.execute(text("DELETE FROM answer_feedback_tokens WHERE expires_at <= now()"))
    conn.execute(
        text("""
        DELETE FROM answer_feedback_tokens WHERE token_id IN (
            SELECT token_id FROM answer_feedback_tokens ORDER BY created_at DESC, token_id DESC OFFSET :limit
        )
    """),
        {"limit": max_rows},
    )
    conn.execute(
        text("""
        DELETE FROM answer_feedback_events WHERE id IN (
            SELECT id FROM answer_feedback_events ORDER BY recorded_at DESC, id DESC OFFSET :limit
        )
    """),
        {"limit": max_rows},
    )


def issue_feedback_token(
    conn: Connection,
    *,
    session_id: UUID,
    corpus: str,
    release_id: str | None,
    product: str | None,
    intent: str | None,
    status: str,
    ttl_seconds: int = 3600,
) -> UUID | None:
    if status not in {"answered", "partial"}:
        return None
    token_id = uuid4()
    safe_product = product.lower().strip() if product and len(product) <= 80 else "unknown"
    safe_intent = intent if intent in _VALID_INTENTS else "unknown"
    conn.execute(
        text("""
        INSERT INTO answer_feedback_tokens (
            token_id, session_id, corpus, release_id, product, intent, response_status, expires_at
        ) VALUES (
            :token_id, :session_id, :corpus, :release_id, :product, :intent, :status,
            now() + (:ttl * INTERVAL '1 second')
        )
    """),
        {
            "token_id": token_id,
            "session_id": session_id,
            "corpus": corpus,
            "release_id": release_id or "none",
            "product": safe_product or "unknown",
            "intent": safe_intent,
            "status": status,
            "ttl": ttl_seconds,
        },
    )
    _maybe_trim_feedback(conn)
    return token_id


def record_feedback(
    engine: Engine,
    *,
    corpus: str,
    session_id: UUID,
    answer_ref: UUID,
    rating: str,
    reason: str,
) -> tuple[int, str, str]:
    if rating == "helpful" and reason != "none":
        return 422, "invalid_feedback", "Helpful feedback cannot specify a negative issue reason."
    bucket_minute = int(datetime.now(UTC).timestamp() // 60)
    with engine.begin() as conn:
        claimed = (
            conn.execute(
                text("""
                UPDATE answer_feedback_tokens
                SET used_at = now()
                WHERE token_id = :token_id
                  AND session_id = :session_id
                  AND corpus = :corpus
                  AND used_at IS NULL
                  AND expires_at > now()
                RETURNING release_id, product, intent
            """),
                {"token_id": answer_ref, "session_id": session_id, "corpus": corpus},
            )
            .mappings()
            .one_or_none()
        )
        if claimed is None:
            existing = (
                conn.execute(
                    text("""
                    SELECT session_id, corpus, used_at, (expires_at <= now()) AS expired
                    FROM answer_feedback_tokens
                    WHERE token_id = :token_id
                """),
                    {"token_id": answer_ref},
                )
                .mappings()
                .one_or_none()
            )
            if existing is None:
                return 404, "feedback_not_found", "Answer reference not found."
            if existing["session_id"] != session_id or existing["corpus"] != corpus:
                return 403, "feedback_forbidden", "Answer reference does not belong to this session."
            if existing["used_at"] is not None:
                return 409, "feedback_duplicate", "Feedback has already been recorded for this response."
            return 410, "feedback_expired", "Feedback window for this response has expired."

        conn.execute(
            text("""
            INSERT INTO answer_feedback_events (
                token_id, corpus, release_id, product, intent, rating, reason, bucket_minute
            ) VALUES (
                :token_id, :corpus, :release_id, :product, :intent, :rating, :reason, :bucket_minute
            )
        """),
            {
                "token_id": answer_ref,
                "corpus": corpus,
                "release_id": claimed["release_id"],
                "product": claimed["product"],
                "intent": claimed["intent"],
                "rating": rating,
                "reason": reason,
                "bucket_minute": bucket_minute,
            },
        )
        _maybe_trim_feedback(conn)
    return 201, "recorded", "Feedback recorded."


def gap_analytics_summary(
    conn: Connection,
    *,
    corpus: str,
    active_release: str | None,
    minutes: int,
    min_count: int,
    settings: Settings,
) -> dict:
    cutoff_minute = int(datetime.now(UTC).timestamp() // 60) - minutes
    tel = (
        conn.execute(
            text("""
            SELECT
                COALESCE(SUM(requests_total), 0) AS requests_total,
                COALESCE(SUM(answered_count), 0) AS answered,
                COALESCE(SUM(clarification_count), 0) AS clarification,
                COALESCE(SUM(abstained_count), 0) AS abstained,
                COALESCE(SUM(unavailable_count), 0) AS unavailable,
                COALESCE(SUM(sensitive_rejected_count), 0) AS sensitive_rejected,
                COALESCE(SUM(admission_rejected_count), 0) AS admission_rejected,
                COALESCE(SUM(admission_timeout_count), 0) AS admission_timeout
            FROM telemetry_buckets
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .one()
    )
    answered = int(tel["answered"])
    clarification = int(tel["clarification"])
    abstained = int(tel["abstained"])
    eligible = answered + clarification + abstained

    cat_rows = (
        conn.execute(
            text("""
            SELECT category, COALESCE(SUM(event_count), 0) AS total
            FROM knowledge_gap_buckets
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
            GROUP BY category
            ORDER BY total DESC, category
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .all()
    )
    category_counts = {row["category"]: int(row["total"]) for row in cat_rows}
    genuine_gaps = sum(count for cat, count in category_counts.items() if cat in GENUINE_GAP_CATEGORIES)
    clarification_gaps = sum(count for cat, count in category_counts.items() if cat in CLARIFICATION_CATEGORIES)
    boundary_refusals = sum(count for cat, count in category_counts.items() if cat in BOUNDARY_CATEGORIES)
    infra_errors = sum(count for cat, count in category_counts.items() if cat in INFRASTRUCTURE_CATEGORIES)

    # Product-level genuine knowledge gaps with small-cell aggregation
    prod_rows = (
        conn.execute(
            text("""
            SELECT product, category, COALESCE(SUM(event_count), 0) AS total
            FROM knowledge_gap_buckets
            WHERE corpus = :corpus AND bucket_minute >= :cutoff AND product <> 'unknown'
              AND category IN ('missing_source', 'insufficient_evidence', 'conflicting_knowledge', 'stale_or_quarantined')
            GROUP BY product, category
            ORDER BY product, total DESC
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .all()
    )
    by_prod: dict[str, dict] = {}
    for row in prod_rows:
        entry = by_prod.setdefault(row["product"], {"product": row["product"], "total_gaps": 0, "categories": {}})
        cnt = int(row["total"])
        entry["total_gaps"] += cnt
        entry["categories"][row["category"]] = cnt

    visible_products = []
    suppressed_product_gaps = 0
    suppressed_product_count = 0
    for entry in sorted(by_prod.values(), key=lambda item: (-item["total_gaps"], item["product"])):
        if entry["total_gaps"] < min_count:
            suppressed_product_gaps += entry["total_gaps"]
            suppressed_product_count += 1
        else:
            visible_products.append(entry)
    if suppressed_product_gaps > 0:
        visible_products.append(
            {
                "product": "aggregated_small_groups",
                "total_gaps": suppressed_product_gaps,
                "suppressed_products": suppressed_product_count,
                "categories": {},
            }
        )

    # Release trends
    rel_rows = (
        conn.execute(
            text("""
            SELECT release_id,
                COALESCE(SUM(event_count) FILTER (
                    WHERE category IN ('missing_source', 'insufficient_evidence', 'conflicting_knowledge', 'stale_or_quarantined')
                ), 0) AS genuine_gaps,
                COALESCE(SUM(event_count) FILTER (WHERE category IN ('ambiguous_intent', 'missing_parameters')), 0) AS clarifications,
                COALESCE(SUM(event_count) FILTER (WHERE category IN ('out_of_scope', 'sensitive_input')), 0) AS boundary_refusals,
                COALESCE(SUM(event_count) FILTER (WHERE category = 'infrastructure_error'), 0) AS infrastructure_errors,
                MIN(bucket_minute) AS first_bucket,
                MAX(bucket_minute) AS last_bucket
            FROM knowledge_gap_buckets
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
            GROUP BY release_id
            ORDER BY last_bucket DESC, release_id
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .all()
    )
    release_trends = []
    for row in rel_rows:
        total_rel = int(row["genuine_gaps"]) + int(row["clarifications"]) + int(row["boundary_refusals"])
        if total_rel < min_count and row["release_id"] != active_release:
            continue
        release_trends.append(
            {
                "release_id": row["release_id"],
                "genuine_gaps": int(row["genuine_gaps"]),
                "clarifications": int(row["clarifications"]),
                "boundary_refusals": int(row["boundary_refusals"]),
                "infrastructure_errors": int(row["infrastructure_errors"]),
            }
        )

    ops_health = corpus_operations_health(conn, corpus, active_release, settings)
    ch = ops_health["corpus_health"]

    # Advisory-only improvement priorities (strictly read-only, never auto-mutates knowledge)
    advisory_items = []
    for prod in visible_products:
        if prod["product"] == "aggregated_small_groups":
            continue
        top_cat = max(prod["categories"].items(), key=lambda kv: kv[1])[0]
        advisory_items.append(
            {
                "priority": "high" if prod["total_gaps"] >= max(5, min_count * 2) else "medium",
                "product": prod["product"],
                "primary_gap_category": top_cat,
                "observed_count": prod["total_gaps"],
                "recommended_next_step": (
                    "Inspect approved source documents, trigger authorized refresh/compilation, and complete review before publish."
                ),
            }
        )

    return {
        "corpus": corpus,
        "measurement_scope": "fixture" if corpus == "local" else "approved_corpus",
        "window_minutes": minutes,
        "privacy_min_group_count": min_count,
        "interactions": {
            "requests_total": int(tel["requests_total"]),
            "total_eligible_interactions": eligible,
            "answered": answered,
            "clarification": clarification,
            "abstained": abstained,
            "genuine_knowledge_gaps": genuine_gaps,
            "genuine_gap_rate": round(genuine_gaps / eligible, 4) if eligible else 0.0,
            "non_gap_breakdown": {
                "clarifications": clarification_gaps,
                "boundary_refusals": boundary_refusals,
                "infrastructure_errors": infra_errors,
                "sensitive_rejections": int(tel["sensitive_rejected"]),
                "unavailable": int(tel["unavailable"]),
            },
        },
        "metric_definitions": {
            "total_eligible_interactions": "answered + clarification + abstained (excludes 422/429/503)",
            "genuine_gap_rate": "genuine_knowledge_gaps / total_eligible_interactions",
        },
        "categories": [
            {
                "category": cat,
                "count": cnt,
                "is_genuine_gap": cat in GENUINE_GAP_CATEGORIES,
            }
            for cat, cnt in category_counts.items()
        ],
        "product_gaps": visible_products,
        "release_trends": release_trends,
        "coverage_limitations": {
            "active_release": ch["active_release"],
            "corpus_health": ch["status"],
            "indexed_sources": ch["indexed_sources"],
            "stale_sources": ch["stale_sources"],
            "quarantined_sources": ch["quarantined_sources"],
            "excluded_sources": ch["excluded_count"],
            "pending_reviews": ch["pending_reviews"],
            "supported_intents": sorted(_VALID_INTENTS),
        },
        "advisory_workflow": {
            "auto_apply_permitted": False,
            "stages": _WORKFLOW_STAGES,
            "items": advisory_items,
        },
    }


def feedback_analytics_summary(
    conn: Connection,
    *,
    corpus: str,
    minutes: int,
    min_count: int,
) -> dict:
    cutoff_minute = int(datetime.now(UTC).timestamp() // 60) - minutes
    completed_answers = int(
        conn.execute(
            text("""
            SELECT COALESCE(SUM(answered_count), 0)
            FROM telemetry_buckets
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        ).scalar_one()
    )
    row = (
        conn.execute(
            text("""
            SELECT
                COUNT(*) AS submitted,
                COUNT(*) FILTER (WHERE rating = 'helpful') AS helpful,
                COUNT(*) FILTER (WHERE rating = 'not_helpful') AS not_helpful
            FROM answer_feedback_events
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .one()
    )
    submitted = int(row["submitted"])
    helpful = int(row["helpful"])
    not_helpful = int(row["not_helpful"])

    reason_rows = (
        conn.execute(
            text("""
            SELECT reason, COUNT(*) AS count
            FROM answer_feedback_events
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
            GROUP BY reason
            ORDER BY count DESC, reason
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .all()
    )
    rel_rows = (
        conn.execute(
            text("""
            SELECT release_id,
                COUNT(*) AS submitted,
                COUNT(*) FILTER (WHERE rating = 'helpful') AS helpful,
                COUNT(*) FILTER (WHERE rating = 'not_helpful') AS not_helpful
            FROM answer_feedback_events
            WHERE corpus = :corpus AND bucket_minute >= :cutoff
            GROUP BY release_id
            ORDER BY submitted DESC, release_id
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .all()
    )
    prod_rows = (
        conn.execute(
            text("""
            SELECT product,
                COUNT(*) AS submitted,
                COUNT(*) FILTER (WHERE rating = 'helpful') AS helpful,
                COUNT(*) FILTER (WHERE rating = 'not_helpful') AS not_helpful
            FROM answer_feedback_events
            WHERE corpus = :corpus AND bucket_minute >= :cutoff AND product <> 'unknown'
            GROUP BY product
            ORDER BY submitted DESC, product
        """),
            {"corpus": corpus, "cutoff": cutoff_minute},
        )
        .mappings()
        .all()
    )
    by_product = []
    suppressed_prod_total = 0
    for pr in prod_rows:
        cnt = int(pr["submitted"])
        if cnt < min_count:
            suppressed_prod_total += cnt
        else:
            h = int(pr["helpful"])
            by_product.append(
                {
                    "product": pr["product"],
                    "submitted": cnt,
                    "helpful": h,
                    "not_helpful": int(pr["not_helpful"]),
                    "helpful_rate": round(h / cnt, 4),
                }
            )
    if suppressed_prod_total > 0:
        by_product.append({"product": "aggregated_small_groups", "submitted": suppressed_prod_total})

    return {
        "corpus": corpus,
        "measurement_scope": "fixture" if corpus == "local" else "approved_corpus",
        "window_minutes": minutes,
        "authoritative": False,
        "completed_answers": completed_answers,
        "feedback_submitted": submitted,
        "feedback_response_rate": round(submitted / completed_answers, 4) if completed_answers else None,
        "helpful_count": helpful,
        "not_helpful_count": not_helpful,
        "helpful_rate": round(helpful / submitted, 4) if submitted else None,
        "denominators": {
            "helpful_rate": "submitted_feedback_only",
            "feedback_response_rate": "completed_answers (answered + partial)",
        },
        "reasons": [{"reason": r["reason"], "count": int(r["count"])} for r in reason_rows],
        "by_release": [
            {
                "release_id": r["release_id"],
                "submitted": int(r["submitted"]),
                "helpful": int(r["helpful"]),
                "not_helpful": int(r["not_helpful"]),
                "helpful_rate": round(int(r["helpful"]) / int(r["submitted"]), 4) if int(r["submitted"]) else None,
            }
            for r in rel_rows
        ],
        "by_product": by_product,
    }
