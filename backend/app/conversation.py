import json
import re
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import text

from app.banking import Scope


@dataclass(frozen=True)
class SessionState:
    session_id: UUID
    product: str = ""
    products: list[str] = field(default_factory=list)
    scope: Scope = field(default_factory=Scope)
    release_id: str | None = None
    last_attribute: str | None = None
    last_intent: str | None = None


class LanguageInterpreter(Protocol):
    def interpret(self, question: str, language: str) -> str: ...


class Sessions:
    def __init__(self, ttl=900, capacity=512):
        self.ttl, self.capacity = ttl, capacity
        self.data: OrderedDict[
            UUID, tuple[float, str, list[str], Scope, str | None, str | None, str | None]
        ] = OrderedDict()
        self.lock = Lock()

    def get(self, key, connection=None):
        now = monotonic()
        with self.lock:
            while self.data and next(iter(self.data.values()))[0] <= now:
                self.data.popitem(last=False)
            record = self.data.get(key)
            return (key, record[1], record[3]) if record else (uuid4(), "", Scope())

    def get_state(self, key, *, current_release: str | None = None, connection=None) -> SessionState:
        now = monotonic()
        with self.lock:
            while self.data and next(iter(self.data.values()))[0] <= now:
                self.data.popitem(last=False)
            record = self.data.get(key)
            if not record:
                return SessionState(session_id=uuid4())
            _, product, products, scope, rel, attr, intent = record
            if current_release and rel and rel != current_release:
                return SessionState(session_id=key, release_id=current_release)
            return SessionState(
                session_id=key,
                product=product,
                products=list(products),
                scope=scope,
                release_id=rel,
                last_attribute=attr,
                last_intent=intent,
            )

    def remember(self, key, product, scope, connection=None):
        products = [product] if product else []
        self.remember_state(key, product, products, scope, connection=connection)

    def remember_state(
        self,
        key,
        product: str,
        products: list[str],
        scope: Scope,
        *,
        release_id: str | None = None,
        last_attribute: str | None = None,
        last_intent: str | None = None,
        connection=None,
    ) -> None:
        clean_products = list(dict.fromkeys(p for p in products if p))
        primary = product or (clean_products[0] if len(clean_products) == 1 else "")
        if not primary and not clean_products and not last_attribute:
            return
        with self.lock:
            existing = self.data.get(key)
            merged_scope = scope
            if existing and existing[1] == primary and existing[4] == release_id:
                merged_scope = Scope.model_validate(
                    existing[3].model_dump(exclude_none=True) | scope.model_dump(exclude_none=True)
                )
            self.data.pop(key, None)
            self.data[key] = (
                monotonic() + self.ttl,
                primary,
                clean_products,
                merged_scope,
                release_id,
                last_attribute,
                last_intent,
            )
            while len(self.data) > self.capacity:
                self.data.popitem(last=False)


class SharedSessions:
    def __init__(self, engine, corpus, *, capacity=4096, cleanup_interval=64):
        self.engine = engine
        self.corpus = corpus
        self.capacity = capacity
        self.cleanup_interval = cleanup_interval
        self._lock = Lock()
        self._writes = 0

    def get(self, key, connection=None):
        if key:
            with nullcontext(connection) if connection is not None else self.engine.connect() as conn:
                row = conn.execute(
                    text("""
                    SELECT product,scope FROM customer_sessions WHERE id=:id AND corpus=:corpus AND expires_at>now()
                """),
                    {"id": key, "corpus": self.corpus},
                ).one_or_none()
                if row:
                    return key, row.product, Scope.model_validate(row.scope)
        return uuid4(), "", Scope()

    def get_state(self, key, *, current_release: str | None = None, connection=None) -> SessionState:
        if key:
            with nullcontext(connection) if connection is not None else self.engine.connect() as conn:
                row = conn.execute(
                    text("""
                    SELECT product, scope, active_products, release_id, last_attribute, last_intent
                    FROM customer_sessions
                    WHERE id=:id AND corpus=:corpus AND expires_at>now()
                """),
                    {"id": key, "corpus": self.corpus},
                ).one_or_none()
                if row:
                    if current_release and row.release_id and row.release_id != current_release:
                        return SessionState(session_id=key, release_id=current_release)
                    raw_products = row.active_products if isinstance(row.active_products, list) else []
                    products = [str(p) for p in raw_products if p] or ([row.product] if row.product else [])
                    return SessionState(
                        session_id=key,
                        product=row.product or "",
                        products=products,
                        scope=Scope.model_validate(row.scope or {}),
                        release_id=row.release_id,
                        last_attribute=row.last_attribute,
                        last_intent=row.last_intent,
                    )
        return SessionState(session_id=uuid4(), release_id=current_release)

    def remember(self, key, product, scope, connection=None):
        products = [product] if product else []
        self.remember_state(key, product, products, scope, connection=connection)

    def remember_state(
        self,
        key,
        product: str,
        products: list[str],
        scope: Scope,
        *,
        release_id: str | None = None,
        last_attribute: str | None = None,
        last_intent: str | None = None,
        connection=None,
    ) -> None:
        clean_products = list(dict.fromkeys(p for p in products if p))
        primary = product or (clean_products[0] if len(clean_products) == 1 else "")
        if not primary and not clean_products and not last_attribute:
            return
        with nullcontext(connection) if connection is not None else self.engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO customer_sessions(
                    id, corpus, product, scope, active_products, release_id, last_attribute, last_intent, expires_at
                )
                VALUES(
                    :id, :corpus, :product, CAST(:scope AS jsonb),
                    CAST(:active_products AS jsonb), :release_id, :last_attribute, :last_intent,
                    now()+INTERVAL '15 minutes'
                )
                ON CONFLICT(id) DO UPDATE SET
                    product=excluded.product,
                    scope=CASE
                        WHEN customer_sessions.expires_at>now()
                             AND customer_sessions.product=excluded.product
                             AND (customer_sessions.release_id IS NOT DISTINCT FROM excluded.release_id)
                        THEN customer_sessions.scope || excluded.scope
                        ELSE excluded.scope
                    END,
                    active_products=excluded.active_products,
                    release_id=excluded.release_id,
                    last_attribute=COALESCE(excluded.last_attribute, customer_sessions.last_attribute),
                    last_intent=excluded.last_intent,
                    expires_at=excluded.expires_at
                WHERE customer_sessions.corpus=excluded.corpus
            """),
                {
                    "id": key,
                    "corpus": self.corpus,
                    "product": primary,
                    "scope": json.dumps(scope.model_dump(exclude_none=True)),
                    "active_products": json.dumps(clean_products),
                    "release_id": release_id,
                    "last_attribute": last_attribute,
                    "last_intent": last_intent,
                },
            )
            with self._lock:
                self._writes += 1
                should_cleanup = self.cleanup_interval > 0 and self._writes % self.cleanup_interval == 0
            if should_cleanup:
                cleanup_sessions(conn, capacity=self.capacity)


def cleanup_sessions(connection_or_engine, *, capacity: int = 4096) -> bool:
    """Best-effort non-blocking sweep of expired and overflow session rows."""
    if hasattr(connection_or_engine, "execute"):
        conn = connection_or_engine
        if not conn.execute(text("SELECT pg_try_advisory_xact_lock(7260334)")).scalar_one():
            return False
        conn.execute(text("DELETE FROM customer_sessions WHERE expires_at<=now()"))
        conn.execute(
            text("""
            DELETE FROM customer_sessions WHERE id IN (
                SELECT id FROM customer_sessions ORDER BY expires_at DESC,id OFFSET :capacity
            )
        """),
            {"capacity": capacity},
        )
        return True
    with connection_or_engine.begin() as conn:
        return cleanup_sessions(conn, capacity=capacity)


def context_question(connection, release, query, prior, language):
    names = (
        connection.execute(
            text("""
        SELECT DISTINCT c.product FROM serving_release_members rm JOIN chunks c ON c.source_version_id=rm.source_version_id
        WHERE rm.release_id=:r AND c.product<>'' ORDER BY c.product LIMIT 64
    """),
            {"r": release},
        )
        .scalars()
        .all()
    )
    matches = [name for name in names if re.search(rf"\b{re.escape(name)}\b", query, re.IGNORECASE)]
    if len(matches) > 1:
        return query, "", "en" if language == "auto" else language
    product = matches[0] if matches else prior if prior in names else ""
    selected = (
        language
        if language != "auto"
        else "hi"
        if re.search(r"[\u0900-\u097f]", query)
        else ("hinglish" if re.search(r"\b(?:kya|kitna|kaise|mein|hai)\b", query, re.IGNORECASE) else "en")
    )
    if not product and re.search(
        r"\b(?:its|their)\b|\bapply jointly\b|\bthat balance\b|\bthe age requirement\b", query, re.IGNORECASE
    ):
        return "", "", selected
    if product and (not matches or selected != "en"):
        if re.search(r"\bjoint(?:ly)?\b|संयुक्त", query, re.IGNORECASE):
            return f"Does {product} allow joint applications?", product, selected
        if re.search(r"\b(?:charges?|fees?|shulk)\b|शुल्क", query, re.IGNORECASE):
            return f"What is the monthly fee for {product}?", product, selected
        if re.search(r"\b(?:alternative|fixed deposit|vikalp)\b|विकल्प", query, re.IGNORECASE):
            return f"What are the fixed deposit requirements for {product}?", product, selected
        if re.search(r"\b(?:age|umr)\b|उम्र|आयु", query, re.IGNORECASE):
            return f"What age is required for {product}?", product, selected
        if selected != "en" and re.search(r"\b(?:balance|shesh)\b|शेष|बैलेंस", query, re.IGNORECASE):
            return f"What is the monthly minimum balance for {product}?", product, selected
    return query, product, selected
