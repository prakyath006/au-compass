import re
import unicodedata

_SENSITIVE = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|(?<!\d)(?:\d[\s().-]*){6,}"
    r"|\b[a-z]{5}\d{4}[a-z]\b"
    r"|\b(?:otp|pin|cvv|passcode|password|account\s+(?:number|no\.?))\s*"
    r"(?:(?:is|equals)\s+|[:=#]\s*|(?=\d))\S+",
    re.IGNORECASE,
)


def sanitize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    visible = "".join(char for char in normalized if unicodedata.category(char) != "Cf")
    return " ".join(visible.split())


def contains_sensitive_data(query: str) -> bool:
    return _SENSITIVE.search(query) is not None
