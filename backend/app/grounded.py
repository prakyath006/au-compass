"""Constrained answer assembly for release-pinned and live approved retrieval."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api import Claim
from app.banking_language import normalize_banking_language
from app.g2_query import Answer, abstain
from app.knowledge import verify_excerpt
from app.search import Candidate
from app.security import contains_model_instructions, contains_sensitive_data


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
_FOLLOWUP = re.compile(
    r"\b(?:after (?:that|booking it|opening it)|once (?:booked|opened)|what about it|"
    r"that same (?:account|deposit)|the same (?:account|deposit|plan)|existing plan|"
    r"can i change|if i change|for the same|uske baad|iske baad|usmein|wahi)\b|उसके बाद|इसके बाद|उसी में",
    re.I,
)
_MULTI_PART = re.compile(
    r"\b(?:and|also|both|compare|comparison|difference|versus|vs|each|as well as|aur|dono|farq|fark)\b|और|दोनों|अंतर|तुलना",
    re.I,
)
_TOPICS = tuple(re.compile(pattern, re.I) for pattern in (
    r"\bneft\b|national electronic funds transfer|एनईएफटी",
    r"\boverdraft\b|\bod\b|ओवरड्राफ्ट",
    r"\batm\b|एटीएम", r"\boverseas\b|\binternational\b|विदेश",
    r"\b(?:cash )?withdrawal\b|निकासी", r"\bgst\b|जीएसटी",
    r"\bnon[- ]maintenance\b", r"\blocker\b|लॉकर",
))

# Ordinary banking category, tenure, eligibility, and colloquial descriptors (never brand names).
_GENERIC_MODIFIER_WORDS = frozenset({
    "regular", "retail", "domestic", "resident", "non", "nre", "nro", "senior", "citizen",
    "callable", "joint", "single", "existing", "new", "tax", "saving", "savings", "saver",
    "fixed", "term", "recurring", "sweep", "in", "payout", "pay", "out", "cumulative",
    "monthly", "quarterly", "annual", "yearly", "online", "digital", "basic", "standard",
    "primary", "add", "on", "general", "normal", "common", "simple", "bank", "banking",
    "account", "deposit", "card", "plan", "scheme", "facility", "product", "personal",
    "wala", "wali", "wale", "mera", "meri", "mere", "apna", "apni", "ko", "ke", "ki", "ka",
    "for", "the", "a", "an", "my", "our", "your", "this", "that",
})
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_NUMERIC_TOKEN_RE = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")

# Parity guards for localized free-form rendering: if the English source contains
# a material polarity/threshold/exception/temporal/modality qualifier, the rendered
# Hindi or Hinglish claim must preserve a corresponding marker.
_SEMANTIC_PARITY_RULES: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "negation",
        re.compile(r"\b(?:no|not|never|none|without|cannot|can't|won't|neither|nor|prohibited|unavailable|disallowed)\b", re.I),
        re.compile(r"(?:नहीं|न\b|बिना|मना|निषिद्ध|अनुपलब्ध|नही|\bnahi\b|\bnahin\b|\bna\b|\bbina\b|\bno\b|\bnot\b|\bnever\b|\bwithout\b|\bcannot\b)", re.I),
    ),
    (
        "exception",
        re.compile(r"\b(?:except|unless|irrespective|subject to|provided(?:\s+that)?|excluding|other than)\b", re.I),
        re.compile(r"(?:सिवाय|बशर्ते|छोड़कर|अधीन|बावजूद|अलावा|जब तक|\bexcept\b|\bunless\b|\bsiwaye\b|\bsiwa\b|\bbasharte\b|\bbawajood\b|\bprovided\b|\bsubject to\b|\bexcluding\b)", re.I),
    ),
    (
        "minimum",
        re.compile(r"\b(?:minimum|at least|min\.)\b", re.I),
        re.compile(r"(?:न्यूनतम|कम से कम|\bminimum\b|\bmin\b|\bkam se kam\b|\bat least\b)", re.I),
    ),
    (
        "maximum",
        re.compile(r"\b(?:maximum|at most|up to|upto|capped|cap of|max\.)\b", re.I),
        re.compile(r"(?:अधिकतम|ज़्यादा से ज़्यादा|ज्यादा से ज्यादा|तक\b|\bmaximum\b|\bmax\b|\bzyada se zyada\b|\bup to\b|\bupto\b|\bat most\b|\bcapped\b)", re.I),
    ),
    (
        "before",
        re.compile(r"\b(?:before|prior to|earlier than)\b", re.I),
        re.compile(r"(?:पहले|पूर्व|\bbefore\b|\bprior\b|\bpehle\b)", re.I),
    ),
    (
        "after",
        re.compile(r"\b(?:after|post|subsequent to|following)\b", re.I),
        re.compile(r"(?:बाद|पश्चात|\bafter\b|\bpost\b|\bbaad\b)", re.I),
    ),
    (
        "optional",
        re.compile(r"\b(?:optional|may choose|at your choice|voluntary)\b", re.I),
        re.compile(r"(?:वैकल्पिक|ऐच्छिक|चयन|इच्छा|\boptional\b|\bchoice\b|\bchunaav\b|\bmay choose\b)", re.I),
    ),
    (
        "mandatory",
        re.compile(r"\b(?:mandatory|must|compulsory)\b", re.I),
        re.compile(r"(?:अनिवार्य|आवश्यक|ज़रूरी|जरूरी|चाहिए|\bmandatory\b|\bmust\b|\bzaroori\b|\bzaruri\b|\bcompulsory\b)", re.I),
    ),
    (
        "conditional",
        re.compile(r"\b(?:only if|as long as|in case|when applicable)\b", re.I),
        re.compile(r"(?:केवल|तभी|यदि|अगर|बशर्ते|स्थिति में|\bif\b|\bonly\b|\bsirf\b|\bagar\b|\btabhi\b|\bin case\b)", re.I),
    ),
)

_REQ_SPLIT_RE = re.compile(r"[?;]|\b(?:and also|and|also|as well as|versus|vs\.?|compare|aur|tatha)\b|और|तथा", re.I)
_REQ_STOPWORDS = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "what", "which", "who", "when", "where", "how",
    "can", "could", "will", "would", "should", "do", "does", "did", "for", "of", "in", "on", "to",
    "from", "by", "with", "that", "this", "it", "my", "me", "i", "our", "your", "any", "both", "each",
    "tell", "explain", "describe", "show", "give", "please", "want", "need", "know", "about", "there",
    "kya", "hai", "hain", "ka", "ki", "ke", "ko", "se", "mein", "par", "pe", "batao", "batayein",
})

MAX_SHORTLIST_EXCERPTS = 5
MAX_EXCERPT_CHARS = 1400
MAX_TOTAL_EXCERPT_CHARS = 5600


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


def _catalog_tokens(products: list[str]) -> set[str]:
    tokens: set[str] = set()
    for product in products:
        for tok in re.findall(r"[a-z0-9]+", product.casefold()):
            if tok:
                tokens.add(tok)
    return tokens


def unindexed_branded_product(question: str, products: list[str]) -> bool:
    """Catalog-aware check: flag only non-descriptive brand tokens absent from the active catalog."""
    catalog = [product.casefold() for product in products]
    known_tokens = _catalog_tokens(catalog)
    for match in re.finditer(
        r"\bAU\s+([a-z][a-z0-9-]*(?:\s+[a-z][a-z0-9-]*)?)\s+"
        r"(?:credit card|savings account|current account|fixed deposit|term deposit|recurring deposit|account|deposit|card|fd|rd)\b",
        question,
        re.I,
    ):
        raw_words = [w for w in re.split(r"[\s-]+", match[1].casefold()) if w]
        if not raw_words:
            continue
        # Ignore ordinary category, tenure, eligibility, and colloquial descriptors.
        distinctive = [w for w in raw_words if w not in _GENERIC_MODIFIER_WORDS]
        if not distinctive:
            continue
        # If every distinctive token appears in an active catalog product name, it is known.
        if any(all(re.search(rf"\b{re.escape(w)}\b", product) for w in distinctive) for product in catalog):
            continue
        # Any distinctive brand token absent from the entire active catalog indicates an unindexed product.
        if any(w not in known_tokens for w in distinctive):
            return True
    return False


def personal_assessment(question: str) -> bool:
    return bool(re.search(
        r"\b(?:am i eligible|can i qualify|do i (?:qualify|meet)|check my eligibility|"
        r"does .{0,55} apply to me|meri .{0,45}(?:eligibility|patrata))\b"
        r"|(?:मेरी|मुझे|मैं).{0,110}(?:पात्र|मेरे लिए लागू)",
        question,
        re.I,
    ))


def uncertain_product_type(question: str) -> bool:
    return bool(_UNCERTAIN_PRODUCT.search(question) and sum(bool(pattern.search(question)) for pattern in _PRODUCT_TYPES) > 1)


def explicit_followup(question: str) -> bool:
    return bool(_FOLLOWUP.search(question))


def refusal_text(reason: str, language: str) -> str:
    return _REFUSALS[reason][_LANGUAGE[language]]


class NormalizedQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    normalized_query: str = Field(min_length=1, max_length=400)


def validate_normalized_query(raw_json: str, original_query: str) -> str | None:
    """Validate optional P5 retrieval-only query normalization; reject unsafe or invented content."""
    try:
        parsed = NormalizedQuery.model_validate_json(raw_json)
    except ValidationError:
        return None
    norm = " ".join(parsed.normalized_query.split())
    if not norm or len(norm) > max(240, len(original_query) * 2):
        return None
    if contains_model_instructions(norm) or contains_sensitive_data(norm):
        return None
    # Normalization may never introduce numeric values absent from the user query.
    if not _normalise_numbers(norm).issubset(_normalise_numbers(original_query)):
        return None
    return norm


class RenderedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=1400)
    citation_ids: list[str] = Field(min_length=1, max_length=5)


class GroundedSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "clarification", "abstained"]
    evidence_ids: list[str] = Field(max_length=MAX_SHORTLIST_EXCERPTS)
    missing: Literal["none", "product", "employment", "holder", "deposit_type", "lien", "deposit_type_and_lien"]
    rendered_claims: list[RenderedClaim] = Field(default_factory=list, max_length=MAX_SHORTLIST_EXCERPTS)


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


def _normalise_numbers(text: str) -> set[str]:
    return {tok.replace(",", "") for tok in _NUMERIC_TOKEN_RE.findall(text)}


def _validate_rendered_claims(
    rendered: list[RenderedClaim],
    offered_by_id: dict[str, Candidate],
    allowed_ids: set[str],
    language: str,
) -> list[Claim] | None:
    """Validate localized free-form claims conservatively; fail back to verbatim excerpt on any gap.

    NOTE: Numeric, single-source, length, and qualifier-parity checks reduce silent financial
    distortion risk but do NOT establish complete formal semantic equivalence.
    """
    if not rendered or language == "en":
        return None
    verified: list[Claim] = []
    for item in rendered:
        # Require single-source binding so numbers/conditions cannot migrate across products or pages.
        if len(item.citation_ids) != 1 or item.citation_ids[0] not in allowed_ids:
            return None
        source_excerpt = offered_by_id[item.citation_ids[0]].citation.excerpt
        clean_text = item.text.strip()
        if not clean_text or contains_model_instructions(clean_text) or contains_sensitive_data(clean_text):
            return None
        if language == "hi" and not _DEVANAGARI_RE.search(clean_text):
            return None
        # Reject bloated paraphrases likely carrying unsupported additional claims.
        if len(clean_text) > max(220, int(len(source_excerpt) * 1.45)):
            return None
        # Every numeric token in the rendered claim must exist verbatim in its single cited source.
        if not _normalise_numbers(clean_text).issubset(_normalise_numbers(source_excerpt)):
            return None
        # Material polarity, threshold, temporal, exception, and modality parity check.
        for _, src_pat, tgt_pat in _SEMANTIC_PARITY_RULES:
            if src_pat.search(source_excerpt) and not tgt_pat.search(clean_text):
                return None
        verified.append(Claim(text=clean_text, citation_ids=list(item.citation_ids)))
    return verified or None


def _extract_requirements(question: str) -> list[set[str]]:
    """Split a multi-part question into distinct lexical requirement clauses."""
    clauses = _REQ_SPLIT_RE.split(normalize_banking_language(question).casefold())
    reqs: list[set[str]] = []
    for clause in clauses:
        terms = {
            tok for tok in re.findall(r"[a-z0-9]+", clause)
            if len(tok) >= 3 and tok not in _REQ_STOPWORDS
        }
        if terms and terms not in reqs:
            reqs.append(terms)
    return reqs


def evidence_shortlist(conn, release: str, candidates: list[Candidate], question: str,
                       products: list[str]) -> list[Candidate]:
    """Coverage-aware, deduplicated shortlist bounded by excerpt count and total payload size."""
    available = frozenset(int(item.citation.id) for item in candidates)
    query = normalize_banking_language(question)
    exact_value = bool(_EXACT_VALUE.search(query) and _FINANCIAL_VALUE.search(query))
    topics = [topic for topic in _TOPICS if topic.search(query)] if exact_value else []
    requirements = _extract_requirements(question)
    is_multipart = bool(_MULTI_PART.search(query) or len(products) >= 2 or len(requirements) >= 2)
    target_cap = MAX_SHORTLIST_EXCERPTS if is_multipart else 3

    eligible: list[Candidate] = []
    seen_bodies: set[str] = set()
    for candidate in candidates:
        citation = candidate.citation
        if len(citation.excerpt) > MAX_EXCERPT_CHARS or contains_model_instructions(citation.excerpt):
            continue
        norm_body = " ".join(citation.excerpt.casefold().split())
        if norm_body in seen_bodies:
            continue
        if exact_value and not _SOURCE_VALUE.search(citation.excerpt):
            continue
        if topics and not all(topic.search(citation.locator + " " + citation.excerpt) for topic in topics):
            continue
        if verify_excerpt(conn, release, citation, available):
            seen_bodies.add(norm_body)
            eligible.append(candidate)

    if not eligible:
        return []

    selected: list[Candidate] = []
    selected_ids: set[str] = set()
    total_chars = 0

    def _try_add(cand: Candidate) -> bool:
        nonlocal total_chars
        if cand.citation.id in selected_ids or len(selected) >= target_cap:
            return False
        c_len = len(cand.citation.excerpt)
        if total_chars + c_len > MAX_TOTAL_EXCERPT_CHARS:
            return False
        selected.append(cand)
        selected_ids.add(cand.citation.id)
        total_chars += c_len
        return True

    # Stage 0 (P3): Preserve the highest-ranked eligible semantic candidate first so
    # lexical clause overlap cannot displace a top vector hit.
    semantic_eligible = [c for c in eligible if c.semantic_rank is not None]
    if semantic_eligible:
        best_semantic = min(semantic_eligible, key=lambda c: c.semantic_rank)  # type: ignore[arg-type]
        _try_add(best_semantic)

    # Stage 1: Greedily cover each distinct requirement clause with the best-matching eligible candidate.
    if len(requirements) >= 2:
        for req_terms in requirements:
            if len(selected) >= target_cap:
                break
            best_cand = None
            best_score = 0
            for cand in eligible:
                if cand.citation.id in selected_ids:
                    continue
                haystack = set(re.findall(r"[a-z0-9]+", (cand.citation.locator + " " + cand.citation.excerpt).casefold()))
                overlap = len(req_terms & haystack)
                if overlap > best_score:
                    best_score = overlap
                    best_cand = cand
            if best_cand is not None and best_score > 0:
                _try_add(best_cand)

    # Stage 2: Round-robin across (product, url) buckets so one product/page cannot starve another.
    buckets: dict[tuple[str, str], list[Candidate]] = {}
    for candidate in eligible:
        key = (candidate.product, candidate.citation.url)
        buckets.setdefault(key, []).append(candidate)

    ordered_keys = sorted(
        buckets.keys(),
        key=lambda k: (0 if k[0] in products else 1, -len(buckets[k])),
    )
    depth = 0
    while len(selected) < target_cap:
        added_this_round = False
        for key in ordered_keys:
            items = buckets[key]
            if depth < len(items):
                if _try_add(items[depth]):
                    added_this_round = True
                    if len(selected) >= target_cap:
                        break
        if not added_this_round:
            break
        depth += 1

    return selected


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

    # Prefer conservatively validated localized claims for Hindi/Hinglish;
    # otherwise fail safely to verbatim source excerpt and classify honestly as language_fallback.
    allowed_ids = set(choice.evidence_ids)
    localized = _validate_rendered_claims(choice.rendered_claims, offered_by_id, allowed_ids, language)
    if localized is not None:
        return Answer("answered", "\n\n".join(claim.text for claim in localized), citations, localized,
                      rendering_mode="verified_localized")

    claims = []
    for citation in citations:
        body = citation.excerpt
        if citation.locator.startswith("FAQ / Question ") and "\n" in body:
            body = re.sub(r"\s+See All\s*$", "", body, flags=re.I)
        claims.append(Claim(text=body, citation_ids=[citation.id]))
    prefix = ("", "प्रकाशित स्रोत का अंश:\n\n", "Published source ka excerpt:\n\n")[_LANGUAGE[language]]
    mode = "verbatim" if language == "en" else "language_fallback"
    return Answer("answered", prefix + "\n\n".join(claim.text for claim in claims), citations, claims,
                  rendering_mode=mode)
