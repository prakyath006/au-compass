import re
from collections import OrderedDict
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

    def get(self, key):
        now = monotonic()
        with self.lock:
            while self.data and next(iter(self.data.values()))[0] <= now:
                self.data.popitem(last=False)
            record = self.data.get(key)
            return (key, record[1], record[2]) if record else (uuid4(), "", Scope())

    def remember(self, key, product, scope):
        if not product:
            return
        with self.lock:
            self.data.pop(key, None)
            self.data[key] = (monotonic() + self.ttl, product, scope)
            while len(self.data) > self.capacity:
                self.data.popitem(last=False)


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
