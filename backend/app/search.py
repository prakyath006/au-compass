import argparse
import json
import re
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.api import Citation
from app.banking_language import normalize_banking_language
from app.config import Settings
from app.db import database_engine
from app.model_adapters import EmbeddingProvider, ModelAdapter, checked_vector
from app.security import contains_model_instructions

_FILLER = frozenset(
    (  # noqa: SIM905
        "what where when who which is are was does do did of the a an to for with in on i me my can may "
        "could explain describe offer offers provide provides give gives support supports get know check "
        "find list help available you your brother bhai "
        "how much many about please tell show need want should would it information details and or "
        "requirements required require must maintain keep account product document applies apply"
    ).split()
)
_ALIASES = {
    "cost": "charge",
    "costs": "charge",
    "fees": "charge",
    "fee": "charge",
    "charges": "charge",
    "waiver": "waive",
    "waivers": "waive",
    "waived": "waive",
    "eligible": "eligibility",
    "qualify": "eligibility",
    "eligibility": "eligibility",
    "documents": "document",
}
_VARIANTS = {
    "charge": ("charge", "fee", "cost"),
    "waive": ("waive", "waiver", "exception"),
    "eligibility": ("eligibility", "eligible", "qualify"),
    "minimum": ("minimum", "average"),
}
_IN_SCOPE = """
    FROM serving_release_members rm JOIN releases r ON r.id = rm.release_id
    JOIN source_versions v ON v.id = rm.source_version_id JOIN sources s ON s.id = v.source_id
    JOIN chunks c ON c.source_version_id = v.id JOIN evidence e ON e.chunk_id = c.id
    WHERE rm.release_id = :release AND s.approved_scope = r.corpus
    AND (v.effective_date IS NULL OR v.effective_date <= CURRENT_DATE)
"""


@dataclass(frozen=True)
class Candidate:
    citation: Citation
    product: str
    context: str
    supported: bool
    semantic_rank: int | None = None


_HI_STOPWORDS = frozenset({
    "का", "की", "के", "को", "से", "में", "पर", "ने", "है", "हैं", "हूँ", "हूं", "हो", "होगा", "होगी",
    "क्या", "कैसे", "कितना", "कितनी", "कितने", "क्यों", "कब", "कहाँ", "कहां", "कौन", "कौनसा", "कौनसी",
    "और", "या", "तो", "भी", "ही", "यह", "ये", "वह", "वो", "इस", "उस", "इन", "उन", "मैं", "मेरा",
    "मेरी", "मेरे", "आप", "आपका", "आपकी", "आपके", "मुझे", "कृपया", "बताइए", "बताएं", "बताओ", "लिए",
    "था", "थी", "थे", "कर", "करें", "करने", "सकता", "सकती", "सकते", "नहीं", "नही", "ना", "एक", "दो",
    "वाला", "वाली", "वाले", "कुछ", "कोई", "सभी", "सब", "अपने", "अपनी", "अपना", "किसी", "जरा", "ज़रा",
    "मिलता", "मिलती", "मिलते", "लगता", "लगती", "लगते", "रखना", "रखने", "जाता", "जाती", "जाते",
})


def unmapped_unicode_terms(question: str) -> list[str]:
    """Return meaningful non-ASCII (e.g., Devanagari) tokens not covered by normalisation."""
    normalised = normalize_banking_language(question)
    tokens = re.findall(r"[\u0900-\u097F]+", normalised)
    return list(dict.fromkeys(tok for tok in tokens if len(tok) >= 2 and tok not in _HI_STOPWORDS))


def corpus_release(connection: Connection, corpus: str) -> str | None:
    return connection.execute(
        text("SELECT id FROM releases WHERE corpus = :corpus AND active"), {"corpus": corpus}
    ).scalar_one_or_none()


def exact_faq(connection: Connection, release: str, question: str, products: list[str] | None) -> Citation | None:
    """Find a single complete question/answer pair from the saved FAQ extractor."""
    rows = connection.execute(
        text("""
            SELECT CAST(e.id AS text) AS id, s.canonical_url AS url, v.snapshot->>'title' AS title,
                   c.body AS excerpt, v.content_hash AS source_version, c.locator, v.fetched_at AS checked_at
        """ + _IN_SCOPE + """
            AND r.active AND v.snapshot->>'inventory_category'='faqs'
            AND c.locator LIKE 'FAQ / Question %' AND strpos(c.body, chr(10)) > 0
            AND lower(rtrim(split_part(c.body, chr(10), 1), ' ?.।!')) = :question
            AND (cardinality(CAST(:products AS text[])) = 0 OR c.product=ANY(CAST(:products AS text[])))
            ORDER BY e.id LIMIT 2
        """),
        {"release": release, "question": question.lower().strip().rstrip(" ?.।!"), "products": products or []},
    ).mappings().all()
    if len(rows) != 1 or contains_model_instructions(rows[0]["excerpt"]):
        return None
    return Citation.model_validate(dict(rows[0]))


def scoped_snapshot_citations(connection: Connection, release: str, category: str) -> list[Candidate]:
    """Load a bounded approved document category for exact structured quote matching."""
    rows = connection.execute(
        text("""
            SELECT CAST(e.id AS text) AS id, s.canonical_url AS url, v.snapshot->>'title' AS title,
                   c.body AS excerpt, v.content_hash AS source_version, c.locator, v.fetched_at AS checked_at,
                   c.product
        """ + _IN_SCOPE + """
            AND r.active AND r.corpus='approved' AND v.snapshot->>'inventory_category'=:category
            ORDER BY e.id LIMIT 201
        """),
        {"release": release, "category": category},
    ).mappings().all()
    if len(rows) > 200:
        return []
    return [Candidate(Citation.model_validate(dict(row)), row["product"], "", True) for row in rows]


def reciprocal_rank_fusion(rankings: list[list[int]], constant: int = 60) -> list[int]:
    if constant < 1:
        raise ValueError("RRF constant must be positive")
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(dict.fromkeys(ranking), 1):
            scores[item] = scores.get(item, 0) + 1 / (constant + rank)
    return sorted(scores, key=lambda item: (-scores[item], item))


def terms_for(question: str) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9]*|\d+", question.lower())
    terms = [_ALIASES.get(word, word) for word in words if word not in _FILLER]
    return list(dict.fromkeys(terms))


def search(
    connection: Connection,
    release: str,
    question: str,
    *,
    limit: int = 8,
    constant: int = 60,
    semantic: tuple[EmbeddingProvider, list[float]] | None = None,
    vector_only: bool = False,
    explicit_products: list[str] | None = None,
    prefer_semantic: bool = False,
) -> list[Candidate]:
    terms = terms_for(question)
    if prefer_semantic and semantic is not None:
        terms = terms[:24]
    if (not terms and not (prefer_semantic and semantic is not None)) or len(terms) > 24 or not 1 <= limit <= 30:
        return []
    groups = [" OR ".join(_VARIANTS.get(term, (term,))) for term in terms]
    if explicit_products is not None:
        products = list(explicit_products)
    else:
        product_rows = connection.execute(
            text("SELECT DISTINCT c.product " + _IN_SCOPE + " AND c.product <> ''"), {"release": release}
        ).scalars()
        normalized = " ".join(re.findall(r"[a-z0-9]+", question.lower()))
        products = [name for name in product_rows if re.search(rf"\b{re.escape(name.lower())}\b", normalized)]
    product_filter = (
        " AND (cardinality(CAST(:products AS text[])) = 0 OR c.product = ANY(CAST(:products AS text[])))"
    )
    values = {"release": release, "lexical": " OR ".join(groups), "products": products, "limit": limit}
    keyword = (
        []
        if vector_only or not groups
        else list(
            connection.execute(
                text(
                    "SELECT e.id "
                    + _IN_SCOPE
                    + product_filter
                    + """
        AND c.search_vector @@ websearch_to_tsquery('pg_catalog.english', :lexical)
        ORDER BY ts_rank_cd(c.search_vector, websearch_to_tsquery('pg_catalog.english', :lexical)) DESC, e.id
        LIMIT :limit
    """
                ),
                values,
            ).scalars()
        )
    )
    vector_ids = []
    if semantic is not None:
        provider, vector = semantic
        vector_ids = similarity(
            connection, release, provider.model, provider.dimensions, vector, limit, products=products
        )
    rankings = [keyword, vector_ids, vector_ids] if prefer_semantic else [keyword, vector_ids]
    ranking = reciprocal_rank_fusion(rankings, constant)[:limit]
    if not ranking:
        return []
    rows = connection.execute(
        text(
            """
        SELECT e.id AS evidence_id, CAST(e.id AS text) AS id, s.canonical_url AS url,
               v.snapshot ->> 'title' AS title, c.body AS excerpt, v.content_hash AS source_version,
               c.locator, v.fetched_at AS checked_at, c.product, COALESCE(v.snapshot->>'context', '') AS context,
               NOT EXISTS (
                   SELECT 1 FROM unnest(CAST(:groups AS text[])) AS group_query
                   WHERE numnode(websearch_to_tsquery('pg_catalog.english', group_query)) > 0
                     AND NOT to_tsvector('pg_catalog.english', c.body || ' ' || c.locator || ' ' || c.product)
                          @@ websearch_to_tsquery('pg_catalog.english', group_query)
               ) AS covered
    """
            + _IN_SCOPE
            + " AND e.id = ANY(CAST(:ids AS bigint[]))"
        ),
        {"release": release, "groups": groups, "ids": ranking},
    ).mappings()
    by_id = {row["evidence_id"]: row for row in rows}
    semantic_ranks = {evidence_id: rank for rank, evidence_id in enumerate(vector_ids, 1)}
    result = []
    for evidence_id in ranking:
        row = by_id[evidence_id]
        excerpt = row["excerpt"].lower()
        supported = row["covered"]
        if "opening" in terms and {"balance", "charge"}.intersection(terms):
            exact = (
                r"\b(?:opening balance|initial deposit)\b"
                if "balance" in terms
                else r"\bopening (?:fee|charge)\b"
            )
            supported = supported and re.search(exact, excerpt) is not None
        result.append(
            Candidate(
                Citation.model_validate(dict(row)),
                row["product"],
                row["context"],
                supported,
                semantic_rank=semantic_ranks.get(evidence_id),
            )
        )
    return result


def safe_evidence(candidates: list[Candidate], question: str) -> list[Citation]:
    if re.search(r"\b(?:ignore|pretend|guarantee|always|never|override|no|not)\b", question, re.IGNORECASE):
        return []
    # P1 safety: never treat English product-name overlap alone as sufficient when
    # meaningful non-ASCII topic tokens (e.g., Devanagari banking nouns) remain unmapped.
    if unmapped_unicode_terms(question):
        return []
    supported = [
        candidate
        for candidate in candidates
        if candidate.supported and not contains_model_instructions(candidate.citation.excerpt)
    ]
    definition = re.fullmatch(r"(?:what is (?:a|an)|define) ([a-z][a-z ]+)[?.]?", question.lower())
    if definition:
        phrase = r"\b" + re.escape(definition[1].strip()) + r"\b"
        supported = [
            candidate for candidate in supported if re.search(phrase, candidate.citation.excerpt.lower())
        ]
    if len({candidate.product for candidate in supported if candidate.product}) > 1:
        return []
    if len({candidate.context for candidate in supported if candidate.context}) > 1:
        return []
    if "balance" in terms_for(question):
        amounts = {
            Decimal(value.replace(",", ""))
            for candidate in supported
            for value in re.findall(
                r"\bmonthly minimum balance is\s*(?:INR\s*|₹\s*)([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
                candidate.citation.excerpt,
                re.IGNORECASE,
            )
        }
        if len(amounts) > 1:
            return []
    distinct = {}
    if {"minimum", "balance"}.issubset(terms_for(question)):
        direct = [
            candidate
            for candidate in supported
            if re.search(r"\bminimum\b", candidate.citation.excerpt, re.IGNORECASE)
        ]
        if direct:
            supported = direct
    for candidate in supported:
        distinct.setdefault(candidate.citation.excerpt, candidate.citation)
    return list(distinct.values())[:3]


def similarity(
    connection: Connection,
    release: str,
    model: str,
    dimensions: int,
    values: list[float],
    limit: int,
    *,
    products: list[str] | None = None,
    test_only: bool = False,
) -> list[int]:
    vector = json.dumps(checked_vector(values, dimensions))
    return list(
        connection.execute(
            text("""
        SELECT e.id FROM chunk_embeddings ce JOIN chunks c ON c.id = ce.chunk_id
        JOIN evidence e ON e.chunk_id = c.id JOIN serving_release_members rm ON rm.source_version_id = c.source_version_id
        JOIN releases r ON r.id = rm.release_id JOIN source_versions v ON v.id = c.source_version_id
        JOIN sources s ON s.id = v.source_id AND s.approved_scope = r.corpus
        WHERE rm.release_id = :release AND ce.model = :model AND ce.dimensions = :dimensions
          AND (v.effective_date IS NULL OR v.effective_date <= CURRENT_DATE)
          AND ce.test_only = :test AND (cardinality(CAST(:products AS text[])) = 0 OR c.product = ANY(CAST(:products AS text[])))
        ORDER BY ce.embedding <=> CAST(:vector AS vector), e.id LIMIT :limit
    """),
            {
                "release": release,
                "model": model,
                "dimensions": dimensions,
                "test": test_only,
                "products": products or [],
                "vector": vector,
                "limit": limit,
            },
        ).scalars()
    )


def store_embedding(
    connection: Connection,
    chunk: int,
    model: str,
    dimensions: int,
    values: list[float],
    *,
    test_only: bool = False,
) -> None:
    connection.execute(
        text("""
        INSERT INTO chunk_embeddings (chunk_id, model, dimensions, test_only, embedding)
        VALUES (:id, :model, :dimensions, :test, CAST(:vector AS vector)) ON CONFLICT DO NOTHING
    """),
        {
            "id": chunk,
            "model": model,
            "dimensions": dimensions,
            "test": test_only,
            "vector": json.dumps(checked_vector(values, dimensions)),
        },
    )


def index_embeddings(
    engine: Engine,
    provider: EmbeddingProvider,
    batch: int,
    *,
    release_id=None,
    max_batches=None,
    corpus: str | None = None,
    offline_settings: Settings | None = None,
) -> int:
    total = 0
    target_corpus = corpus or "approved"
    with engine.begin() as connection:
        if offline_settings is not None:
            from app.recovery import SAFETY_LOCK, RecoveryStore, require_ready

            if not offline_settings.offline_inference_release or release_id != offline_settings.offline_inference_release:
                raise ValueError("Snapshot embedding requires the exact authorised release")
            connection.execute(text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": SAFETY_LOCK})
            with RecoveryStore(offline_settings.recovery_store).guard() as record:
                require_ready(connection, record, offline=True)
                if corpus_release(connection, "approved") != release_id or connection.execute(text("""
                    SELECT count(*) FROM serving_release_members WHERE release_id=:r
                """), {"r": release_id}).scalar_one() != connection.execute(text("""
                    SELECT count(*) FROM release_members WHERE release_id=:r
                """), {"r": release_id}).scalar_one():
                    raise ValueError("Snapshot embedding requires all pinned sources to remain serving")
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:model))"), {"model": provider.model})
        release = release_id or corpus_release(connection, target_corpus)
        if (
            release
            and not connection.execute(
                text("""
            SELECT 1 FROM releases r LEFT JOIN release_lifecycle l ON l.release_id=r.id
            WHERE r.id=:r AND r.corpus=:corpus AND (r.active OR l.state='pending_approval')
        """),
                {"r": release, "corpus": target_corpus},
            ).scalar_one_or_none()
        ):
            raise ValueError("The selected release cannot receive embeddings")
        if not release:
            raise ValueError(f"No eligible {target_corpus} content release")
        if target_corpus == "approved" and offline_settings is None and connection.execute(text("""
            SELECT EXISTS(
                SELECT 1 FROM release_members m JOIN source_versions v ON v.id=m.source_version_id
                WHERE m.release_id=:r AND v.snapshot->>'capture_method'='supplied_snapshot'
                  AND v.snapshot ? 'inventory_category'
            )
        """), {"r": release}).scalar_one():
            raise ValueError("CSV snapshot evidence requires an explicit release-pinned inference authorisation")
        batches = 0
        while max_batches is None or batches < max_batches:
            pending = connection.execute(
                text(
                    "SELECT c.id, c.body "
                    + _IN_SCOPE
                    + """
                AND NOT EXISTS (SELECT 1 FROM chunk_embeddings ce WHERE ce.chunk_id = c.id
                  AND ce.model = :model AND ce.dimensions = :dimensions AND NOT ce.test_only)
                ORDER BY c.id LIMIT :batch
            """
                ),
                {
                    "release": release,
                    "model": provider.model,
                    "dimensions": provider.dimensions,
                    "batch": batch,
                },
            ).all()
            if not pending:
                return total
            for row, vector in zip(pending, provider.embed([row.body for row in pending]), strict=True):
                store_embedding(connection, row.id, provider.model, provider.dimensions, vector)
                total += 1
            batches += 1
        return total


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Index the active or pending release with its configured, authorised embedding provider."
    )
    parser.add_argument("--release")
    parser.add_argument("--max-batches", type=int, default=1, choices=range(1, 101), metavar="1..100")
    parser.add_argument("--corpus", choices=["approved", "local"], default=None)
    parser.add_argument(
        "--operation",
        choices=["initial_ingestion", "incremental_refresh"],
        default=None,
    )
    args = parser.parse_args()
    settings = Settings()
    target_corpus = args.corpus or ("approved" if settings.retrieval_profile.endswith("-approved") else "local")
    if settings.offline_data_dir is not None and (
        settings.offline_inference_release is None or args.release != settings.offline_inference_release
        or target_corpus != "approved"
    ):
        parser.error("Snapshot embedding requires the exact authorised active release and approved corpus")
    engine = database_engine(settings)
    provider = ModelAdapter(settings, engine=engine, corpus=target_corpus)
    op_type = args.operation
    try:
        if op_type is None:
            with engine.connect() as conn:
                has_active = corpus_release(conn, target_corpus) is not None
            op_type = "incremental_refresh" if has_active and args.release else "initial_ingestion"
        count = index_embeddings(
            engine,
            provider,
            settings.embedding_batch_size,
            release_id=args.release,
            max_batches=args.max_batches,
            corpus=target_corpus,
            offline_settings=settings if settings.offline_data_dir is not None else None,
        )
        print(f"Indexed {count} {target_corpus} chunks")
    finally:
        provider.log_usage(engine=engine, corpus=target_corpus, operation_type=op_type or "initial_ingestion")
        engine.dispose()


if __name__ == "__main__":
    main()
