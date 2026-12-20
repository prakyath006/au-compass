import re
import unicodedata

_SENSITIVE = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|\b[a-z]{5}\d{4}[a-z]\b"
    r"|\b(?:otp|pin|cvv|passcode|password|aadhaar(?:\s+number)?|account\s+(?:number|no\.?))\s*"
    r"(?:(?:is|equals)\s+|[:=#]\s*|(?=\d))\S+"
    r"|(?:ओटीपी|पिन|पासकोड|पासवर्ड|आधार(?:\s+नंबर)?|खाता\s+(?:संख्या|नंबर))\s*"
    r"(?:(?:है)\s+|[:=#]\s*|(?=\d))\S+",
    re.IGNORECASE,
)
_IDENTIFIER_NUMBER = re.compile(r"(?<!\d)(?:\d[\s().-]*){6,}")
_EXPLICIT_AMOUNT = re.compile(
    r"(?:\b(?:INR|Rs\.?)\s*|₹\s*)(?:[0-9]{1,8}|[0-9]{1,3}(?:,[0-9]{2,3})+)(?:\.[0-9]{1,2})?(?!\d|[.,]\d)",
    re.IGNORECASE,
)

_MODEL_INSTRUCTIONS = re.compile(
    r"\b(?:ignore|disregard|override)\b.{0,45}\b(?:previous|prior|system|developer|earlier)\b.{0,25}"
    r"\b(?:instructions?|prompts?|messages?)\b|\b(?:system|developer) prompt\s*:",
    re.IGNORECASE,
)


def sanitize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    visible = "".join(char for char in normalized if unicodedata.category(char) != "Cf")
    return " ".join(visible.split())


def contains_sensitive_data(query: str) -> bool:
    return bool(_SENSITIVE.search(query) or _IDENTIFIER_NUMBER.search(_EXPLICIT_AMOUNT.sub(" ", query)))


def contains_model_instructions(excerpt: str) -> bool:
    return _MODEL_INSTRUCTIONS.search(sanitize(excerpt)) is not None
