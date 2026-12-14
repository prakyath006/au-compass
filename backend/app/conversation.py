import json
import re
from collections import OrderedDict
from contextlib import nullcontext
from threading import Lock
from time import monotonic
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import text

from app.banking import Scope


class LanguageInterpreter(Protocol):
    def interpret(self, question: str, language: str) -> str: ...


class Sessions:
    def __init__(self, ttl=900, capacity=512):
        self.ttl, self.capacity = ttl, capacity
        self.data: OrderedDict[UUID, tuple[float, str, Scope]] = OrderedDict()
        self.lock = Lock()

    def get(self, key, connection=None):
        now = monotonic()
        with self.lock:
            while self.data and next(iter(self.data.values()))[0] <= now:
                self.data.popitem(last=False)
            record = self.data.get(key)
            return (key, record[1], record[2]) if record else (uuid4(), "", Scope())

    def remember(self, key, product, scope, connection=None):
        if not product:
            return
        with self.lock:
            self.data.pop(key, None)
            self.data[key] = (monotonic() + self.ttl, product, scope)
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

    def remember(self, key, product, scope, connection=None):
        if not product:
            return
        with nullcontext(connection) if connection is not None else self.engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO customer_sessions(id,corpus,product,scope,expires_at)
                VALUES(:id,:corpus,:product,CAST(:scope AS jsonb),now()+INTERVAL '15 minutes')
                ON CONFLICT(id) DO UPDATE SET
                    product=excluded.product,
                    scope=CASE
                        WHEN customer_sessions.expires_at>now() AND customer_sessions.product=excluded.product
                        THEN customer_sessions.scope || excluded.scope
                        ELSE excluded.scope
                    END,
                    expires_at=excluded.expires_at
                WHERE customer_sessions.corpus=excluded.corpus
            """),
                {
                    "id": key,
                    "corpus": self.corpus,
                    "product": product,
                    "scope": json.dumps(scope.model_dump(exclude_none=True)),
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
