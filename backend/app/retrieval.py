import re

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api import Citation

_TOPICS = {
    "overview": (r"\b(?:tell me about|overview|product information|what is)\b", "fictional savings account"),
    "eligibility": (r"\b(?:eligibility|eligible|qualify|who can open|opening requirements)\b", "eligibility"),
    "balance": (
        r"\b(?:minimum|monthly average|average monthly|monthly|required)\s+(?:(?:monthly|average)\s+)*balance\b|\bbalance\b",
        "minimum balance",
    ),
    "charges": (r"\b(?:(?:monthly )?service )?(?:charges?|fees?)\b", "service charge"),
    "exceptions": (r"\b(?:exceptions?|waivers?|waived)\b", "exception"),
}
_QUESTION_WORDS = frozenset(
    "a an the is are was what which who for of on with in to me please tell show about do does i need "  # noqa: SIM905
    "you require requires how much must maintain has have would be can account product information".split()
)


def active_release(connection: Connection) -> str | None:
    return connection.execute(
        text("""
        SELECT r.id FROM releases r WHERE r.active AND r.id LIKE 'fixture-%' AND EXISTS (
            SELECT 1 FROM release_members rm JOIN chunks c ON c.source_version_id = rm.source_version_id
            JOIN evidence e ON e.chunk_id = c.id WHERE rm.release_id = r.id
        )
    """)
    ).scalar_one_or_none()


def retrieve(connection: Connection, release: str, query: str) -> Citation | None:
    normalized = query.lower()
    if not re.fullmatch(r"[a-z ,.?!]+", normalized) or normalized.count("?") > 1:
        return None
    products = (
        connection.execute(
            text("""
        SELECT DISTINCT c.product FROM release_members rm
        JOIN chunks c ON c.source_version_id = rm.source_version_id
        WHERE rm.release_id = :release ORDER BY c.product LIMIT 32
    """),
            {"release": release},
        )
        .scalars()
        .all()
    )
    matches = [product for product in products if re.search(rf"\b{re.escape(product)}\b", normalized)]
    if len(matches) != 1:
        return None
    product = matches[0]
    question = re.sub(rf"\b{re.escape(product)}\b", " ", normalized)
    topics = [
        (attribute, pattern, terms)
        for attribute, (pattern, terms) in _TOPICS.items()
        if attribute != "overview" and re.search(pattern, question)
    ]
    if not topics and re.search(_TOPICS["overview"][0], question):
        topics = [("overview", *_TOPICS["overview"])]
    if len(topics) != 1:
        return None
    attribute, pattern, terms = topics[0]
    remaining = re.findall(r"[a-z]+", re.sub(pattern, " ", question))
    if not _QUESTION_WORDS.issuperset(remaining):
        return None

    # Scope must match both product and attribute; FTS must independently find the topic in the excerpt.
    rows = (
        connection.execute(
            text("""
        SELECT CAST(e.id AS text) AS id, s.canonical_url AS url, s.title, c.body AS excerpt,
               v.content_hash AS source_version, c.locator, v.fetched_at AS checked_at
        FROM release_members rm
        JOIN source_versions v ON v.id = rm.source_version_id
        JOIN sources s ON s.id = v.source_id
        JOIN chunks c ON c.source_version_id = v.id
        JOIN evidence e ON e.chunk_id = c.id
        CROSS JOIN plainto_tsquery('pg_catalog.english', :terms) AS query
        WHERE rm.release_id = :release AND s.approved_scope = 'synthetic'
          AND c.product = :product AND c.attribute = :attribute AND c.search_vector @@ query
        ORDER BY ts_rank(c.search_vector, query) DESC, e.id
        LIMIT 2
    """),
            {"terms": terms, "release": release, "product": product, "attribute": attribute},
        )
        .mappings()
        .all()
    )
    if len(rows) != 1:
        return None
    return Citation.model_validate(dict(rows[0]))
