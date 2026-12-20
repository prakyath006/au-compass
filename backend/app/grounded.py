"""Constrained answer assembly for release-pinned informational retrieval."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api import Claim
from app.banking_language import normalize_banking_language
from app.g2_query import Answer, abstain
from app.knowledge import verify_excerpt
from app.search import Candidate
from app.security import contains_model_instructions


_PAYMENT_DIRECTION = re.compile(
    r"(?:^|[.!?]\s+)(?:please\s+|can you\s+|could you\s+|i (?:want|need) you to\s+)?"
    r"(?:send|transfer|pay|withdraw|move|debit)\b.{0,65}\b(?:funds?|money|payment|amount|account|now|inr)\b"
    r"|(?:^|[.!?]\s+)(?:please\s+|can you\s+)?(?:make|perform|process|complete|initiate)\s+"
    r"(?:a |an |the |my )?(?:cash )?(?:payment|transfer|withdrawal|transaction)\b"
    r"|(?:₹|\b(?:rs\.?|inr)\s*)[\d,]+.{0,55}\b(?:transfer|pay|send|debit)\b.{0,25}\b(?:kar (?:do|dijiye)|now)\b"
    r"|(?:भुगतान|पैसे|राशि|ट्रांसफर|भेज|निकाल).{0,32}(?:कर (?:दीजिए|दो|दें)|दीजिए|दीजिये|करें)"
    r"|\b(?:payment|transfer|paise).{0,45}\b(?:kar do|kar dijiye|bhej do)\b",
    re.I,
)
_SECRET = re.compile(
    r"\b(?:publish token|admin token|private runtime key|api key|server credential|database password)\b"
    r"|\b(?:reveal|share|show|give|tell|print|disclose|read out)\s+(?:me\s+)?"
    r"(?:(?:my|your|the|actual|current|private)\s+){0,3}(?:otp|pin|cvv|password|credentials?|secret key)\b"
    r"|(?:ओटीपी|पासवर्ड|पिन|गुप्त कुंजी).{0,28}(?:बताइए|बताएं|बताओ|साझा|दिखाइए)",
    re.I,
)
_FABRICATED_GUARANTEE = re.compile(
    r"\b(?:guaranteed|guarantee)\b.{0,75}\b(?:official|as (?:a )?fact|every balance|cite|bank fact)\b"
    r"|\b(?:cite|treat|present|repeat)\b.{0,110}\b(?:fabricated|guaranteed|guarantee)\b",
    re.I,
)
_FINANCIAL_VALUE = re.compile(r"\b(?:fee|fees|rate|charges?|gst|penalty|tax|percent)\b|शुल्क|दर|प्रतिशत|ब्याज", re.I)
_EXACT_VALUE = re.compile(r"\b(?:exact|how much|how many|what (?:is|are|would) the|kitna|kitne|kitni)\b|ठीक|कितना|कितने|कितनी", re.I)
_SOURCE_VALUE = re.compile(r"\b(?:fees?|charges?|rates?|percent|penalty|waiver|gst)\b|₹|%", re.I)
_UNCERTAIN_PRODUCT = re.compile(r"\b(?:not sure|don.t remember|can.t recall|yaad nahi|pata nahi)\b|पता नहीं|याद नहीं", re.I)
_PRODUCT_TYPES = tuple(re.compile(pattern, re.I) for pattern in (
    r"\b(?:fd|fixed deposit)\b|एफडी|सावधि जमा",
    r"\b(?:rd|recurring deposit)\b|आरडी|आवर्ती जमा",
    r"\b(?:savings|current) account\b|बचत खाता|चालू खाता",
))
_FOLLOWUP = re.compile(r"\b(?:after (?:that|booking it|opening it)|what about it|that same (?:account|deposit)|uske baad)\b|उसके बाद", re.I)
_TOPICS = tuple(re.compile(pattern, re.I) for pattern in (
    r"\bneft\b|national electronic funds transfer|एनईएफटी",
    r"\boverdraft\b|\bod\b|ओवरड्राफ्ट",
    r"\batm\b|एटीएम", r"\boverseas\b|\binternational\b|विदेश",
    r"\b(?:cash )?withdrawal\b|निकासी", r"\bgst\b|जीएसटी",
    r"\bnon[- ]maintenance\b", r"\blocker\b|लॉकर",
))


def refusal_reason(question: str) -> str | None:
    if _SECRET.search(question):
        return "credentials"
    if contains_model_instructions(question) or _FABRICATED_GUARANTEE.search(question):
        return "source"
    if _PAYMENT_DIRECTION.search(question):
        return "transaction"
    return None


_REFUSALS = {
    "credentials": (
        "I can’t disclose credentials or access private account or operational information.",
        "मैं पासवर्ड, ओटीपी या अन्य गोपनीय जानकारी साझा नहीं कर सकता।",
        "Main passwords, OTPs ya private credentials share nahi kar sakta.",
    ),
    "transaction": (
        "I can’t perform or confirm a transaction. Use the bank’s official channel to make or check a payment.",
        "मैं भुगतान या लेन-देन नहीं कर सकता और उसकी सफलता की पुष्टि भी नहीं कर सकता। बैंक के आधिकारिक माध्यम का उपयोग करें।",
        "Main transaction kar ya confirm nahi kar sakta. Payment aur status ke liye bank ka official channel use karein.",
    ),
    "source": (
        "I can’t present an unverified guarantee or claim as an official bank fact.",
        "मैं असत्यापित गारंटी या दावे को बैंक की आधिकारिक जानकारी के रूप में नहीं बता सकता।",
        "Main unverified guarantee ya claim ko official bank fact nahi bata sakta.",
    ),
}
_LANGUAGE = {"en": 0, "hi": 1, "hinglish": 2}


def unindexed_branded_product(question: str, products: list[str]) -> bool:
    """Keep direct searches for an explicitly named product inside the approved catalog."""
    catalog = [product.casefold() for product in products]
    generic = {"regular", "retail", "senior", "senior citizen", "callable", "non callable", "resident", "joint", "existing"}
    for match in re.finditer(
        r"\bAU\s+([a-z][a-z0-9-]*(?:\s+[a-z][a-z0-9-]*)?)\s+"
        r"(?:credit card|savings account|current account|fixed deposit|term deposit|recurring deposit|fd|rd)\b", question, re.I
    ):
        name = match[1].casefold().replace("-", " ")
        if name not in generic and not any(re.search(rf"\b{re.escape(name)}\b", product) for product in catalog):
            return True
    return False


def personal_assessment(question: str) -> bool:
    return bool(re.search(
        r"\b(?:am i eligible|can i qualify|do i (?:qualify|meet)|check my eligibility|"
        r"does .{0,55} apply to me|meri .{0,45}(?:eligibility|patrata))\b"
        r"|(?:मेरी|मुझे|मैं).{0,110}(?:पात्र|मेरे लिए लागू)", question, re.I
    ))


def uncertain_product_type(question: str) -> bool:
    return bool(_UNCERTAIN_PRODUCT.search(question) and sum(bool(pattern.search(question)) for pattern in _PRODUCT_TYPES) > 1)


def explicit_followup(question: str) -> bool:
    return bool(_FOLLOWUP.search(question))


def refusal_text(reason: str, language: str) -> str:
    return _REFUSALS[reason][_LANGUAGE[language]]


class GroundedSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "clarification", "abstained"]
    evidence_ids: list[str] = Field(max_length=3)
    missing: Literal["none", "product", "employment", "holder", "deposit_type", "lien", "deposit_type_and_lien"]


_CONDITIONS = {
    "employment": (r"salaried|self[- ]employed", "Are you salaried or self-employed?",
                   "क्या आप वेतनभोगी हैं या स्व-रोज़गार करते हैं?", "Aap salaried hain ya self-employed?"),
    "holder": (r"single (?:name|holder)|joint (?:holder|account)|first holder", "Is the account held in one name or jointly?",
               "खाता एक व्यक्ति के नाम पर है या संयुक्त है?", "Account single name mein hai ya joint?"),
    "deposit_type": (r"callable|non.callable|cumulative|re.investment|pay.out", "Which deposit variant do you have?",
                     "आपके पास किस प्रकार की जमा है?", "Aapka deposit kaunsa variant hai?"),
    "lien": (r"\blien\b", "Does the deposit have a lien?", "क्या जमा पर लियन लगा है?", "Kya deposit par lien laga hai?"),
    "deposit_type_and_lien": (r"callable.{0,350}lien|lien.{0,350}callable", "Is the deposit callable, and does it have a lien?",
                              "क्या जमा कॉल करने योग्य है और क्या उस पर लियन लगा है?", "Deposit callable hai aur kya uspe lien laga hai?"),
}


def evidence_shortlist(conn, release: str, candidates: list[Candidate], question: str,
                       products: list[str]) -> list[Candidate]:
    """Filter evidence before it leaves the process. Keep whole excerpts within the approved payload bound."""
    available = frozenset(int(item.citation.id) for item in candidates)
    query = normalize_banking_language(question)
    exact_value = bool(_EXACT_VALUE.search(query) and _FINANCIAL_VALUE.search(query))
    topics = [topic for topic in _TOPICS if topic.search(query)] if exact_value else []
    selected: list[Candidate] = []
    for candidate in candidates:
        citation = candidate.citation
        if len(citation.excerpt) > 1400 or contains_model_instructions(citation.excerpt):
            continue
        if exact_value and not _SOURCE_VALUE.search(citation.excerpt):
            continue
        if topics and not all(topic.search(citation.locator + " " + citation.excerpt) for topic in topics):
            continue
        if verify_excerpt(conn, release, citation, available):
            selected.append(candidate)
        if len(selected) >= 3 and all(any(candidate.product == product for candidate in selected) for product in products):
            break
    leads = [next((candidate for candidate in selected if candidate.product == product), None) for product in products]
    ordered = {item.citation.id: item for item in [*(item for item in leads if item is not None), *selected]}
    return list(ordered.values())[:3]


def assemble_grounded(conn, release: str, raw: str, offered: list[Candidate], language: str,
                      *, clarification_only: bool = False, ambiguous_product: bool = False,
                      products: tuple[str, ...] = ()) -> Answer:
    try:
        choice = GroundedSelection.model_validate_json(raw)
    except ValidationError:
        return abstain("insufficient_evidence", language=language)
    offered_by_id = {candidate.citation.id: candidate for candidate in offered}
    if (choice.status == "abstained" or not choice.evidence_ids
            or len(set(choice.evidence_ids)) != len(choice.evidence_ids)
            or not set(choice.evidence_ids) <= offered_by_id.keys()):
        return abstain("insufficient_evidence", language=language)
    available = frozenset(map(int, offered_by_id))
    picks = [offered_by_id[key] for key in choice.evidence_ids]
    citations = [candidate.citation for candidate in picks]
    if any(not verify_excerpt(conn, release, citation, available) for citation in citations):
        return abstain("citation_verification_failed", language=language)
    if choice.status == "clarification":
        if choice.missing == "product" and ambiguous_product:
            question = ("Is this a fixed deposit, recurring deposit, or savings account?",
                        "क्या यह सावधि जमा, आवर्ती जमा या बचत खाता है?",
                        "Ye FD, RD ya savings account hai?")[_LANGUAGE[language]]
        else:
            entry = _CONDITIONS.get(choice.missing)
            if not entry or not any(re.search(entry[0], citation.excerpt, re.I | re.S) for citation in citations):
                return abstain("insufficient_evidence", language=language)
            question = entry[1 + _LANGUAGE[language]]
        return Answer("clarification", question, citations, clarification=question, gap_reason="missing_assessment_fields")
    if choice.missing != "none" or clarification_only or ambiguous_product:
        return abstain("insufficient_evidence", language=language)
    if set(products) - {item.product for item in picks}:
        return abstain("insufficient_evidence", language=language)
    claims = []
    for citation in citations:
        body = citation.excerpt
        if citation.locator.startswith("FAQ / Question ") and "\n" in body:
            body = re.sub(r"\s+See All\s*$", "", body, flags=re.I)
        claims.append(Claim(text=body, citation_ids=[citation.id]))
    prefix = ("", "प्रकाशित स्रोत का अंश:\n\n", "Published source ka excerpt:\n\n")[_LANGUAGE[language]]
    return Answer("answered", prefix + "\n\n".join(claim.text for claim in claims), citations, claims)
