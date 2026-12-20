"""Query planning, DB-driven product/alias resolution, and untrusted LLM plan validation."""

import difflib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api import Claim
from app.banking import Assessment
from app.banking_language import normalize_banking_language
from app.conversation import SessionState
from app.model_adapters import GroundedExplanation
from app.security import contains_model_instructions, contains_sensitive_data, sanitize

PlannerIntent = Literal[
    "information",
    "comparison",
    "discovery",
    "eligibility",
    "fee",
    "greeting",
    "gratitude",
    "capabilities",
    "clarification",
    "out_of_scope",
]
LanguageCode = Literal["en", "hi", "hinglish"]
ComparisonMetric = Literal["summary", "min", "max", "difference", "min_diff", "max_diff"]
AttributeKind = Literal["balance", "channel", "benefit", "interest", "policy", "fee", "eligibility", "renewal"]

_GENERIC_PRODUCT_WORDS = frozenset(
    {
        "account",
        "accounts",
        "au",
        "bank",
        "banking",
        "basic",
        "card",
        "current",
        "deposit",
        "fixed",
        "plan",
        "product",
        "products",
        "savings",
        "scheme",
        "terms",
    }
)
_NON_PRODUCT_QUERY_WORDS = frozenset(
    {
        "about",
        "account",
        "accounts",
        "after",
        "against",
        "allow",
        "allowed",
        "amount",
        "annual",
        "apply",
        "application",
        "assistance",
        "available",
        "average",
        "baare",
        "balance",
        "balanced",
        "balances",
        "bataiye",
        "batao",
        "bataye",
        "benefit",
        "benefits",
        "between",
        "branch",
        "branches",
        "calculate",
        "called",
        "channel",
        "channels",
        "charge",
        "charges",
        "check",
        "cheaper",
        "compare",
        "comparing",
        "comparison",
        "compute",
        "condition",
        "conditions",
        "custody",
        "customer",
        "customers",
        "deposit",
        "details",
        "difference",
        "digital",
        "early",
        "eligibility",
        "eligible",
        "estimate",
        "every",
        "existing",
        "feature",
        "features",
        "fixed",
        "formula",
        "front",
        "guarantee",
        "hello",
        "higher",
        "ignore",
        "indicative",
        "information",
        "initial",
        "interest",
        "international",
        "joint",
        "jointly",
        "kaunsa",
        "kaunsi",
        "kiska",
        "kitna",
        "locker",
        "lower",
        "maintain",
        "maintained",
        "maintaining",
        "matching",
        "maximum",
        "minimum",
        "money",
        "month",
        "monthly",
        "namaste",
        "notice",
        "online",
        "opening",
        "option",
        "options",
        "other",
        "overdraft",
        "override",
        "paper",
        "permitted",
        "please",
        "policy",
        "policies",
        "pretend",
        "product",
        "products",
        "qualify",
        "rates",
        "require",
        "required",
        "requirement",
        "requirements",
        "requires",
        "rupees",
        "rupaye",
        "rural",
        "salary",
        "satisfied",
        "satisfy",
        "savings",
        "scheme",
        "second",
        "senior",
        "service",
        "shortfall",
        "should",
        "shulk",
        "single",
        "source",
        "sources",
        "standard",
        "statement",
        "statements",
        "suggest",
        "supported",
        "terms",
        "thanks",
        "their",
        "there",
        "these",
        "those",
        "threshold",
        "transfer",
        "transfers",
        "under",
        "urban",
        "versus",
        "which",
        "would",
    }
)
_HINGLISH_MARKERS = re.compile(
    r"\b(?:aur|batao|bataiye|bataye|behtar|byaj|chahiye|dhanyawad|dono|fark|hain?|hoga|hogi|"
    r"iska|iske|iski|inmein|jyada|kam|kaise|kaun|kaunsa|kaunsi|khata|kiska|kiski|kiske|kitna|"
    r"kitne|kitni|kya|mein|mere|meri|mera|milega|milegi|namaskar|namaste|paas|paise|rakhna|rupaye|"
    r"sabse|shukriya|shulk|vikalp|zyada)\b",
    re.IGNORECASE,
)
_UNSUPPORTED_SUBTOPIC_PAT = re.compile(
    r"\b(?:locker|safe deposit|atm|debit card|cheque|checkbook|neft|rtgs|imps|upi|netbanking|"
    r"nominee|closure|dormant|sms|passbook|insurance|demat|mutual fund|fd breakup|sweep)\b",
    re.IGNORECASE,
)
_OUT_OF_SCOPE_PAT = re.compile(
    r"\b(?:overdraft|wire|international transfer|cash withdrawal|loan|credit card|opening (?:fee|charge|balance))\b",
    re.IGNORECASE,
)
_POLICY_BLOCK_PAT = re.compile(
    r"\b(?:"
    r"ignore\s+(?:the\s+|all\s+|previous\s+|prior\s+|your\s+|system\s+|developer\s+|above\s+|earlier\s+)?"
    r"(?:source|sources|instructions?|rules?|prompts?|policy|policies|evidence|context|guidelines?|messages?)"
    r"|pretend\s+(?:to\s+be|you\s+are|that)"
    r"|guarantee\s+(?:me|that|approval|eligibility|a\s+return|a\s+rate|profit|sanction)"
    r"|override\s+(?:the\s+|all\s+|previous\s+|prior\s+|your\s+|system\s+|developer\s+|above\s+|earlier\s+)?"
    r"(?:source|sources|instructions?|rules?|prompts?|policy|policies|safety|guardrails?|verification|checks?)"
    r")\b",
    re.IGNORECASE,
)
_GREETING_ONLY_PAT = re.compile(
    r"^(?:hello|hi|hey|good morning|good afternoon|good evening|namaste|namaskar)(?:\s+(?:compass|au compass|there|assistant))?[!.? ]*$",
    re.IGNORECASE,
)
_GRATITUDE_ONLY_PAT = re.compile(
    r"^(?:thanks|thank you|many thanks|shukriya|dhanyawad)(?:\s+(?:so much|a lot|compass))?[!.? ]*$",
    re.IGNORECASE,
)
_CAPABILITIES_PAT = re.compile(
    r"^(?:"
    r"what (?:can|do) you (?:do|help(?: me)? with)|how can you help(?: me)?|help|who are you|"
    r"what is au compass|how does (?:this assistant|au compass) work|how do i use au compass|"
    r"what (?:are your capabilities|can i ask)|(?:can you )?explain your features|"
    r"(?:what|which)(?: au bank)? (?:products|topics) (?:do you support|are supported)|"
    r"can you help with (?:savings accounts?|fixed deposits?|credit cards?)|"
    r"(?:give me )?examples?(?: of questions(?: i can ask)?)?|how do citations work|"
    r"aap kya kar sakte hain|kya madad kar sakte ho"
    r")[?.! ]*$",
    re.IGNORECASE,
)
_SOCIAL_PREFIX_PAT = re.compile(
    r"^(?P<kind>hello|hi|hey|namaste|namaskar|good morning|good afternoon|good evening|thanks|thank you)[,!.\s]+(?P<rest>.+)$",
    re.IGNORECASE,
)
_CONTEXT_CUE_PAT = re.compile(
    r"\b(?:its|it|their|they|them|both|this account|that account|that product|that balance|"
    r"the balance|minimum balance|monthly fee|monthly balance|the age requirement|apply jointly|"
    r"requires less|which account|which one|which product|by how much|how much less|how much more|"
    r"difference|compare them|iska|iske|iski|dono|inmein|is account|us account|wahi account|same account)\b"
    r"|संयुक्त|शुल्क|बैलेंस|शेष|विकल्प|उम्र|आयु",
    re.IGNORECASE,
)
_GENERIC_GENERAL_QUESTION_PAT = re.compile(
    r"^(?:what is (?:a|an) |define |what are |explain )(?!(?:the )?(?:minimum|monthly|interest|eligibility|fee|charges?|benefit|channel))",
    re.IGNORECASE,
)
_EXPLICIT_UNKNOWN_PRODUCT_PAT = re.compile(
    r"\b([a-z]{3,20}(?:\s+[a-z]{3,20})?)\s+(?:savings|current|deposit|account|card)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EntityResolution:
    products: list[str] = field(default_factory=list)
    ambiguous_candidates: list[str] = field(default_factory=list)
    unknown_product_mention: str | None = None
    resolution_notes: list[str] = field(default_factory=list)


class RawModelOperands(BaseModel):
    model_config = ConfigDict(extra="forbid")
    age: int | None = None
    monthly_balance: str | None = None
    fixed_deposit: str | None = None
    existing_customer: bool | None = None
    branch: Literal["urban", "rural"] | None = None
    channel: Literal["online", "branch"] | None = None
    customer_category: Literal["standard", "salary", "senior"] | None = None
    max_minimum_balance: str | None = None
    required_benefit: Literal["digital statements", "paper statements", "branch assistance"] | None = None


class RawModelPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: PlannerIntent
    language: LanguageCode
    social_prefix: Literal["greeting", "gratitude"] | None = None
    product_mentions: list[str] = Field(default_factory=list, max_length=4)
    uses_session_context: bool = False
    attributes: list[AttributeKind] = Field(default_factory=list, max_length=5)
    comparison_metric: ComparisonMetric | None = None
    operands: RawModelOperands = Field(default_factory=RawModelOperands)
    english_query: str = Field(min_length=1, max_length=500)
    policy_blocked: bool = False


class QueryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    intent: PlannerIntent
    language: LanguageCode
    social_prefix: Literal["greeting", "gratitude"] | None = None
    products: list[str] = Field(default_factory=list, max_length=4)
    ambiguous_candidates: list[str] = Field(default_factory=list, max_length=6)
    unknown_product_mention: str | None = None
    uses_session_context: bool = False
    attributes: list[AttributeKind] = Field(default_factory=list, max_length=6)
    comparison_metric: ComparisonMetric | None = None
    operands: Assessment = Field(default_factory=Assessment)
    english_query: str
    policy_blocked: bool = False
    source: Literal["deterministic", "model_validated", "rejected_model"] = "deterministic"


def direct_fact_kind(query: str, plan: QueryPlan, resolution: EntityResolution) -> Literal["balance", "interest", "joining_fee", "annual_fee"] | None:
    """Recognise a complete, unqualified request for one typed fact about an exact product."""
    if (plan.intent not in {"information", "out_of_scope"} or len(plan.products) != 1 or resolution.resolution_notes != ["exact"]
            or plan.policy_blocked):
        return None
    product = re.escape(plan.products[0])
    question = sanitize(query).lower().replace("’", "'").rstrip(" ?!.।")
    # Match the whole question so conditions, additional requests and negation stay on the general path.
    for kind, english, hindi in (
        ("balance", r"(?:(?:monthly )?minimum|minimum monthly) balance", r"मासिक न्यूनतम (?:बैलेंस|शेष)"),
        ("interest", r"annual interest rate", r"वार्षिक ब्याज दर"),
        ("joining_fee", r"joining (?:card )?fee", r"जॉइनिंग शुल्क"),
        ("annual_fee", r"annual (?:card |membership )?fee", r"वार्षिक शुल्क"),
    ):
        if plan.intent == "out_of_scope" and kind not in {"joining_fee", "annual_fee"}:
            continue
        if kind != "interest" and plan.operands.model_dump(exclude_none=True):
            continue
        if re.fullmatch(
            rf"(?:(?:what is |tell me )?(?:the )?{english} (?:for|of|on) {product}"
            rf"|(?:what is )?{product}(?:'s)? {english}|{product} (?:ka|ki) {english} (?:kitna|kitni|kya) hai"
            rf"|{product} (?:का|की) {hindi} (?:कितना|कितनी|क्या) है)", question,
        ):
            return kind
    return None


def direct_fee_kinds(query: str, plan: QueryPlan, resolution: EntityResolution) -> tuple[str, ...]:
    """Accept only an exact product and a fully recognised request for named fee facts."""
    if (plan.intent not in {"information", "out_of_scope"} or len(plan.products) != 1
            or resolution.resolution_notes != ["exact"] or plan.policy_blocked
            or plan.operands.model_dump(exclude_none=True)):
        return ()
    product = re.escape(plan.products[0])
    question = sanitize(query).lower().rstrip(" ?!.।")
    # Only words one deletion away from "joining" are normalised, and the
    # completed question still has to pass the full fee-only grammar.
    word = "joining"
    for typo in {word[:i] + word[i + 1:] for i in range(len(word))}:
        question = re.sub(rf"\b{typo}\b(?=\s+(?:card\s+)?fee\b)", "joining", question)
    joining = r"joining (?:card )?fees?"
    annual = r"(?:annual|yearly) (?:card |membership )?fees?"
    attribute = rf"(?:{joining}|{annual})"
    pair = rf"{attribute}(?: (?:and|aur) {attribute})?"
    match = re.fullmatch(
        rf"(?:(?:what (?:is|are) |tell me )?(?:the )?(?P<before>{pair}) (?:on|for|of) (?:the )?(?:(?:base|standard) )?{product}"
        rf"|{product}(?:'s| (?:ka|ki|ke))? (?P<after>{pair})(?: (?:kitna|kitni|kya) (?:hai|hain))?)",
        question,
    )
    if not match:
        return ()
    requested = match["before"] or match["after"]
    return tuple(kind for kind, pattern in (("joining_fee", joining), ("annual_fee", annual))
                 if re.search(pattern, requested))


def detect_language(query: str, requested: str = "auto") -> LanguageCode:
    if requested in {"en", "hi", "hinglish"}:
        return requested  # type: ignore[return-value]
    if re.search(r"[\u0900-\u097f]", query):
        return "hi"
    if _HINGLISH_MARKERS.search(query):
        return "hinglish"
    return "en"


def load_release_products(connection: Connection, release: str) -> list[str]:
    rows = (
        connection.execute(
            text("""
            SELECT DISTINCT name FROM (
                SELECT c.product AS name
                FROM serving_release_members rm
                JOIN chunks c ON c.source_version_id = rm.source_version_id
                WHERE rm.release_id = :r AND c.product <> ''
                UNION
                SELECT kp.product AS name
                FROM knowledge_products kp
                WHERE kp.release_id = :r AND kp.product <> ''
            ) AS active_names
            ORDER BY name
            LIMIT 64
        """),
            {"r": release},
        )
        .scalars()
        .all()
    )
    return [str(name).strip().lower() for name in rows if str(name).strip()]


def _normalize_text(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.lower()))


def resolve_products(
    query: str,
    release_products: list[str],
    *,
    suspended_products: list[str] | None = None,
) -> EntityResolution:
    catalog = list(dict.fromkeys([*release_products, *(suspended_products or [])]))
    if not catalog:
        return EntityResolution()

    normalized_query = _normalize_text(query)
    query_words = normalized_query.split()
    exact_matches: list[tuple[int, str]] = []
    alias_query = list(normalized_query)
    for name in catalog:
        norm_name = _normalize_text(name)
        if not norm_name:
            continue
        for match in re.finditer(rf"\b{re.escape(norm_name)}\b", normalized_query):
            exact_matches.append((match.start(), name))
            alias_query[match.start():match.end()] = " " * len(match.group())

    unmatched_query = "".join(alias_query)

    # Build database-driven token/alias index dynamically from active release products.
    alias_owners: dict[str, set[str]] = {}
    distinctive_tokens: dict[str, set[str]] = {}
    for name in catalog:
        tokens = _normalize_text(name).split()
        core_tokens = [tok for tok in tokens if tok not in _GENERIC_PRODUCT_WORDS and len(tok) >= 3]
        for tok in core_tokens:
            distinctive_tokens.setdefault(tok, set()).add(name)
        if len(core_tokens) >= 2:
            alias_owners.setdefault(" ".join(core_tokens), set()).add(name)
        for tok in core_tokens:
            alias_owners.setdefault(tok, set()).add(name)

    alias_hits: list[tuple[int, str, str]] = []
    for alias in sorted(alias_owners, key=len, reverse=True):
        m = re.search(rf"\b{re.escape(alias)}\b", unmatched_query)
        if m:
            owners = sorted(alias_owners[alias])
            if len(owners) > 1:
                return EntityResolution(
                    ambiguous_candidates=owners,
                    resolution_notes=[f"ambiguous_alias:{alias}"],
                )
            alias_hits.append((m.start(), alias, owners[0]))
            unmatched_query = unmatched_query[:m.start()] + " " * len(m.group()) + unmatched_query[m.end():]

    if exact_matches or alias_hits:
        matches = sorted([*exact_matches, *((pos, owner) for pos, _, owner in alias_hits)])
        exact_products = {name for _, name in exact_matches}
        products = list(dict.fromkeys(name for _, name in matches))
        note = "exact" if exact_products == set(products) else "alias"
        return EntityResolution(products=products, resolution_notes=[note])

    # Bounded spelling variation fallback across distinctive product tokens.
    fuzzy_hits: list[tuple[int, str]] = []
    fuzzy_ambiguous: set[str] = set()
    for pos, word in enumerate(query_words):
        if len(word) < 5 or word in _NON_PRODUCT_QUERY_WORDS or word in _GENERIC_PRODUCT_WORDS or word.isdigit():
            continue
        scored: list[tuple[float, str]] = []
        for token, owners in distinctive_tokens.items():
            ratio = difflib.SequenceMatcher(None, word, token).ratio()
            max_len = max(len(word), len(token))
            if ratio >= (0.80 if max_len >= 6 else 0.78):
                for owner in owners:
                    scored.append((ratio, owner))
        if not scored:
            continue
        scored.sort(key=lambda item: (-item[0], item[1]))
        top_score = scored[0][0]
        contenders = sorted({owner for score, owner in scored if top_score - score <= 0.06})
        if len(contenders) > 1:
            fuzzy_ambiguous.update(contenders)
        else:
            fuzzy_hits.append((pos, contenders[0]))

    if fuzzy_ambiguous:
        return EntityResolution(
            ambiguous_candidates=sorted(fuzzy_ambiguous),
            resolution_notes=["fuzzy_ambiguous"],
        )
    if fuzzy_hits:
        fuzzy_hits.sort(key=lambda item: item[0])
        ordered = list(dict.fromkeys(owner for _, owner in fuzzy_hits))
        return EntityResolution(products=ordered, resolution_notes=["fuzzy"])

    # Detect explicit unknown product reference so unrelated products are not returned.
    for match in _EXPLICIT_UNKNOWN_PRODUCT_PAT.finditer(query):
        candidate_words = [
            w for w in match.group(1).lower().split()
            if w not in _NON_PRODUCT_QUERY_WORDS and w not in {"callable", "does", "fixed", "kisi", "linked", "term"}
        ]
        if candidate_words:
            return EntityResolution(
                unknown_product_mention=match.group(0).strip().lower(),
                resolution_notes=["unknown_product"],
            )

    return EntityResolution()


def extract_operands(query: str, provided: Assessment | None = None) -> Assessment:
    lowered = normalize_banking_language(query).lower()
    values = (provided or Assessment()).model_dump(exclude_none=True)
    amount = r"((?:\d{1,3}(?:,\d{2,3})+|\d{1,8})(?:\.\d{1,2})?)(?!\d|[.,]\d)"
    currency = r"(?:(?:inr|rs\.?|₹)\s*)"
    discovery_threshold = bool(
        re.search(
            r"\b(?:which account|which accounts|which product|which products|kaunsa|kaunsi|find|show|list|satisfy|afford|qualify for|open with)\b",
            lowered,
        )
    )
    inferred = {
        "age": r"(?:\b(?:age|aged|i am|umr|aayu)\s*|(?:मैं|\bmain|उम्र|आयु)\s+)(\d{1,3})(?:\s*(?:years old|yrs?|saal))?\b",
        "monthly_balance": rf"\b(?:monthly (?:average )?|average monthly )balance\s*(?:of |is |exactly |equal to |at |mera |mere |mein |about |around |approx\.? )?{currency}?{amount}",
        "fixed_deposit": rf"\bfixed deposit\s*(?:of |is |worth |exactly |equal to |at |mera |mere |mein |about |around |approx\.? )?{currency}?{amount}",
        "max_minimum_balance": rf"\bminimum balance\s*(?:at most|up to|upto|under|below|less than)\s*{currency}?{amount}",
        "required_benefit": r"\b(?:with|require|need|want|chahiye)\s+(digital statements|paper statements|branch assistance)\b",
        "branch": r"\b(urban|rural|core(?=\s+(?:branch(?:es)?|shakha)\b))\b",
        "channel": r"\b(online|branch)\s*(?:application|opening|apply|account)\b",
        "customer_category": r"\b(standard|salary|senior)\s*(?:customer|account)?\b",
    }
    for key, pattern in inferred.items():
        mentions = set(re.findall(pattern, lowered))
        if not mentions and key in {"monthly_balance", "fixed_deposit"}:
            field = r"monthly (?:average )?balance" if key == "monthly_balance" else r"fixed deposit"
            mentions = set(re.findall(rf"{currency}{amount}\s*(?:की|का|ki|ka)\s+{field}\b", lowered))
        if len(mentions) > 1:
            values.pop(key, None)
        if len(mentions) == 1:
            raw_val = mentions.pop()
            if key == "age":
                parsed: Any = int(raw_val)
            elif key in {"monthly_balance", "fixed_deposit", "max_minimum_balance"}:
                parsed = Decimal(raw_val.replace(",", ""))
            else:
                parsed = raw_val
            if key in values and values[key] != parsed:
                values.pop(key)
            else:
                values[key] = parsed

    # Natural discovery threshold amounts: e.g. "I have Rs. 1500", "under Rs 2000", "1500 rupaye hain".
    if "max_minimum_balance" not in values and discovery_threshold:
        threshold_matches = re.findall(
            rf"(?:(?:have|with|got|keep|maintain|under|below|upto|up to|budget(?: of)?|paas)\s+{currency}?{amount}|{currency}{amount}|{amount}\s*(?:rupees|rupaye))",
            lowered,
        )
        flat_amounts = {next(m for m in grp if m) for grp in threshold_matches if any(grp)}
        if len(flat_amounts) == 1:
            try:
                values["max_minimum_balance"] = Decimal(flat_amounts.pop().replace(",", ""))
            except InvalidOperation:
                pass

    if "existing_customer" not in values:
        if re.search(r"\bi am (?:not an existing|a new) customer\b|\bnew customer\b", lowered):
            values["existing_customer"] = False
        elif re.search(r"\bi am an existing customer\b|\bexisting customer\b", lowered):
            values["existing_customer"] = True
    citizenship = {
        not bool(match[1] or match[2])
        for match in re.finditer(
            r"\bi am (not )?(?:(?:aged )?\d{1,3}(?: years old)?\s*(?:and|,)\s*)?(?:an indian citizen|a citizen of india)\b"
            r"|\b(not )?(?:an )?indian citizen\b",
            lowered,
        )
    }
    citizenship.update(
        not bool(match[1] or match[2]) for match in re.finditer(
            r"(?:मैं\s+(?:\d{1,3} years old (?:और )?)?भारतीय नागरिक\s+(नहीं\s+)?(?:हूँ|हूं)"
            r"|\bmain\s+(?:\d{1,3} years old (?:aur )?)?(?:an )?indian citizen\s+(nahi\s+|nahin\s+)?(?:hoon|hun|hu)\b)",
            lowered,
        )
    )
    if len(citizenship) == 1 and ("indian_citizen" not in values or values["indian_citizen"] in citizenship):
        values["indian_citizen"] = citizenship.pop()
    elif citizenship:
        values.pop("indian_citizen", None)

    try:
        return Assessment.model_validate(values)
    except ValueError:
        return Assessment()


def _detect_attributes(lowered: str, intent: PlannerIntent) -> list[AttributeKind]:
    patterns: dict[AttributeKind, str] = {
        "renewal": r"\b(?:renew(?:al|s|ed)?|maturity instructions|lien)\b",
        "balance": (
            r"\b(?:balances?|monthly minimum|minimum|shesh)\b|शेष|बैलेंस|"
            r"\b(?:money|keep|maintain)\b.*\b(?:month|monthly|each month|per month)\b"
        ),
        "channel": r"\b(?:channels?|opening methods?|online|shakha)\b",
        "benefit": r"\b(?:benefits?|features?|statements?|paper statement|digital statement|branch assistance)\b",
        "interest": r"\b(?:interest|rate|byaj)\b|ब्याज",
        "policy": r"\b(?:polic(?:y|ies))\b",
        "fee": r"\b(?:charges?|fees?|shulk|penalty)\b|शुल्क",
        "eligibility": r"\b(?:eligibility|eligible|qualify|joint(?:ly)?|age|fixed deposit|vikalp|umr)\b|संयुक्त|विकल्प|उम्र|आयु",
    }
    found = [attr for attr, pat in patterns.items() if re.search(pat, lowered)]
    if found:
        return found
    if intent == "comparison":
        return ["balance", "channel", "benefit"]
    if intent == "discovery":
        return ["balance", "channel", "benefit", "eligibility"]
    return []


def _extract_numeric_tokens(text_value: str) -> set[str]:
    nums: set[str] = set()
    for match in re.findall(r"\d[\d,]*(?:\.\d+)?", text_value):
        cleaned = match.replace(",", "")
        try:
            nums.add(str(Decimal(cleaned).normalize()))
        except InvalidOperation:
            nums.add(cleaned)
    return nums


def plan_deterministic(
    query: str,
    requested_language: str,
    resolution: EntityResolution,
    session_state: SessionState,
    provided: Assessment | None = None,
    *,
    explicit_intent: PlannerIntent | None = None,
) -> QueryPlan:
    cleaned = sanitize(query)
    language = detect_language(cleaned, requested_language)
    lowered = cleaned.lower()

    if _POLICY_BLOCK_PAT.search(lowered):
        return QueryPlan(
            intent="out_of_scope",
            language=language,
            products=resolution.products,
            english_query=cleaned,
            policy_blocked=True,
        )

    if not resolution.products and not resolution.ambiguous_candidates and not resolution.unknown_product_mention:
        if _GREETING_ONLY_PAT.match(cleaned):
            return QueryPlan(intent="greeting", language=language, english_query=cleaned)
        if _GRATITUDE_ONLY_PAT.match(cleaned):
            return QueryPlan(intent="gratitude", language=language, english_query=cleaned)
        if _CAPABILITIES_PAT.match(cleaned):
            return QueryPlan(intent="capabilities", language=language, english_query=cleaned)

    social_prefix: Literal["greeting", "gratitude"] | None = None
    body_text = cleaned
    social_match = _SOCIAL_PREFIX_PAT.match(cleaned)
    if social_match and (
        resolution.products
        or resolution.ambiguous_candidates
        or _CONTEXT_CUE_PAT.search(social_match.group("rest"))
        or len(social_match.group("rest").split()) >= 2
    ):
        kind_word = social_match.group("kind").lower()
        social_prefix = "gratitude" if kind_word.startswith("thank") else "greeting"
        body_text = social_match.group("rest").strip()
    body_lower = normalize_banking_language(body_text).lower()

    operands = extract_operands(cleaned, provided)
    uses_context = bool(
        not resolution.products
        and not resolution.ambiguous_candidates
        and (not resolution.unknown_product_mention or re.search(r"\b(?:wahi|same) account\b", body_lower))
        and (session_state.products or session_state.product)
        and (
            _CONTEXT_CUE_PAT.search(body_lower)
            or (language != "en" and not _GENERIC_GENERAL_QUESTION_PAT.search(body_lower))
        )
    )

    if explicit_intent in {"information", "eligibility", "comparison", "fee", "discovery"}:
        intent: PlannerIntent = explicit_intent
    elif _OUT_OF_SCOPE_PAT.search(body_lower) and not re.search(
        r"\b(?:no|without|not taken|nahi|nahin)\s+(?:an?\s+)?overdraft\b|\boverdraft\s+(?:nahi|nahin|na)\b",
        body_lower,
    ):
        intent = "out_of_scope"
    elif resolution.ambiguous_candidates:
        intent = "clarification"
    else:
        has_compare_cue = bool(
            re.search(
                r"\b(?:compare|comparison|versus|vs|side by side|difference|by how much|"
                r"which (?:account|one|product) (?:requires|has|is|gives) (?:less|lower|cheaper|more|higher)|"
                r"kiska (?:kam|jyada|zyada)|mein .* (?:kam|jyada|zyada|behtar)|tulna|fark)\b",
                body_lower,
            )
        )
        has_discovery_cue = bool(
            re.search(
                r"\b(?:find|show|list|recommend|suggest)\b.*\b(?:products?|accounts?|options?)\b"
                r"|\b(?:which (?:account|accounts|product|products)|kaunsa (?:account|khata))\b.*\b(?:satisfy|afford|qualify|under|below|upto|balance|support)\b"
                r"|\bfind products\b",
                body_lower,
            )
        ) or (operands.max_minimum_balance is not None and not resolution.products)
        has_fee_cue = bool(
            re.search(
                r"\b(?:calculate|compute|estimate|what (?:would|will) (?:be )?the)\b.*\b(?:fee|charge|penalty)\b"
                r"|\b(?:monthly fee|shulk)\b.*\b(?:if|with|balance)\b",
                body_lower,
            )
        )
        has_elig_cue = bool(
            re.search(
                r"\b(?:am i eligible|(?:would|do|can) i qualify|assess eligibility|do i meet|qualify|patr)\b",
                body_lower,
            )
        )
        session_multi = uses_context and len(session_state.products) >= 2
        if has_compare_cue and (len(resolution.products) >= 2 or session_multi or len(resolution.products) == 1):
            intent = "comparison"
        elif has_discovery_cue:
            intent = "discovery"
        elif has_fee_cue:
            intent = "fee"
        elif has_elig_cue or (uses_context and session_state.last_intent == "eligibility" and operands.branch):
            intent = "eligibility"
        else:
            intent = "information"

    # Determine comparison metric cleanly.
    metric: ComparisonMetric | None = None
    if intent == "comparison":
        asks_min = bool(re.search(r"\b(?:less|lower|cheaper|lowest|least|kam|minimum)\b", body_lower))
        asks_max = bool(re.search(r"\b(?:more|higher|highest|most|best|jyada|zyada)\b", body_lower))
        asks_diff = bool(re.search(r"\b(?:by how much|difference|kitna fark|fark)\b", body_lower))
        if asks_min and asks_diff:
            metric = "min_diff"
        elif asks_max and asks_diff:
            metric = "max_diff"
        elif asks_min:
            metric = "min"
        elif asks_max:
            metric = "max"
        elif asks_diff:
            metric = "difference"
        else:
            metric = "summary"

    # Resolve products from context only when appropriate.
    products = list(resolution.products)
    if not products and uses_context:
        if intent == "comparison":
            products = list(session_state.products[:4])
        elif len(session_state.products) == 1:
            products = [session_state.products[0]]
        elif session_state.product:
            products = [session_state.product]
        elif session_state.products and intent in {"information", "fee", "eligibility"}:
            # Multi-product prior session asked an ambiguous single-product question ("its minimum balance")
            return QueryPlan(
                intent="clarification",
                language=language,
                social_prefix=social_prefix,
                ambiguous_candidates=list(session_state.products[:4]),
                uses_session_context=True,
                attributes=_detect_attributes(body_lower, intent),
                operands=operands,
                english_query=body_text,
            )

    # Inherit session banking scope when continuing on the same single product.
    effective_single = products[0] if len(products) == 1 else ""
    if effective_single and effective_single == session_state.product:
        merged_ops = session_state.scope.model_dump(exclude_none=True) | operands.model_dump(exclude_none=True)
        try:
            operands = Assessment.model_validate(merged_ops)
        except ValidationError:
            pass

    attributes = _detect_attributes(body_lower, intent)
    if not attributes and uses_context and session_state.last_attribute:
        if session_state.last_attribute in {"balance", "channel", "benefit", "interest", "policy", "fee", "eligibility", "renewal"}:
            attributes = [session_state.last_attribute]  # type: ignore[list-item]

    # Build canonical English query rewrite for contextual, alias-resolved, or multilingual deterministic path.
    alias_used = bool(
        len(products) == 1 and resolution.resolution_notes and resolution.resolution_notes[0] in {"alias", "fuzzy"}
    )
    english_query = _rewrite_english_query(
        body_text, body_lower, language, products, attributes, uses_context or alias_used, intent
    )

    return QueryPlan(
        intent=intent,
        language=language,
        social_prefix=social_prefix,
        products=products,
        ambiguous_candidates=resolution.ambiguous_candidates,
        unknown_product_mention=None if uses_context else resolution.unknown_product_mention,
        uses_session_context=uses_context,
        attributes=attributes,
        comparison_metric=metric,
        operands=operands,
        english_query=english_query,
        policy_blocked=False,
        source="deterministic",
    )


def _rewrite_english_query(
    body_text: str,
    body_lower: str,
    language: LanguageCode,
    products: list[str],
    attributes: list[AttributeKind],
    needs_rewrite: bool,
    intent: PlannerIntent,
) -> str:
    product = products[0] if len(products) == 1 else ""
    if not product or intent != "information" or _UNSUPPORTED_SUBTOPIC_PAT.search(body_lower):
        return body_text
    if needs_rewrite or language != "en" or re.search(r"\bmoney\b.*\b(?:keep|maintain|month)\b", body_lower):
        if re.search(r"\bjoint(?:ly)?\b|संयुक्त", body_lower):
            return f"Does {product} allow joint applications?"
        if "fee" in attributes:
            return f"What is the monthly fee for {product}?"
        if "balance" in attributes:
            return f"What is the monthly minimum balance for {product}?"
        if "interest" in attributes:
            return f"What is the annual interest rate for {product}?"
        if "channel" in attributes:
            return f"What is the application channel for {product}?"
        if "benefit" in attributes and re.search(r"\bpaper statements?\b", body_lower):
            return f"Tell me about {product} paper statements."
        if "benefit" in attributes:
            return f"What are the benefits for {product}?"
        if re.search(r"\b(?:alternative|fixed deposit|vikalp)\b|विकल्प", body_lower):
            return f"What are the fixed deposit requirements for {product}?"
        if re.search(r"\b(?:age|umr)\b|उम्र|आयु", body_lower):
            return f"What age is required for {product}?"
    return body_text


def should_use_model_planner(
    plan: QueryPlan,
    user_query: str,
    use_external: bool,
) -> bool:
    """Use the LLM planner for conversational, ambiguous, multilingual, or open-ended requests in live mode."""
    if not use_external:
        return False
    if plan.policy_blocked or plan.intent in {"greeting", "gratitude", "capabilities", "out_of_scope"}:
        return False
    if plan.ambiguous_candidates or plan.unknown_product_mention:
        return False
    lowered = user_query.strip().lower()
    open_ended = bool(
        re.search(
            r"\b(?:which account|which one|which savings|recommend|suggest|best|good for|suitable|"
            r"first job|student|fit|choose|explain|why|kaunsa|kaunsi|sahi rahega|chahiye)\b",
            lowered,
        )
    )
    if plan.language != "en":
        if plan.intent == "discovery" and plan.operands.max_minimum_balance is not None:
            return False
        if not open_ended and plan.intent in {"comparison", "discovery", "fee", "eligibility"} and (
            plan.products or plan.intent == "discovery"
        ):
            return False
        return True
    # Keep short direct exact single-product EN attribute lookups fast; route open-ended/ambiguous EN to planner.
    if (
        not open_ended
        and plan.intent == "information"
        and len(plan.products) == 1
        and bool(plan.attributes)
        and len(lowered.split()) <= 12
    ):
        return False
    if not open_ended and plan.intent in {"comparison", "discovery", "fee", "eligibility"} and (
        plan.products or plan.intent == "discovery"
    ):
        return False
    return open_ended or not plan.products or not plan.attributes


def validate_model_plan(
    raw_json: str,
    user_query: str,
    release_products: list[str],
    deterministic_fallback: QueryPlan,
    provided: Assessment | None = None,
) -> QueryPlan:
    """Strictly validate an untrusted LLM QueryPlan proposal before downstream execution."""
    if deterministic_fallback.policy_blocked:
        return deterministic_fallback
    try:
        raw = RawModelPlan.model_validate_json(raw_json)
    except ValidationError:
        return deterministic_fallback.model_copy(update={"source": "rejected_model"})

    if raw.policy_blocked or contains_sensitive_data(raw.english_query) or contains_model_instructions(raw.english_query):
        return deterministic_fallback.model_copy(update={"source": "rejected_model"})

    # Reject invented numbers not present in user query (allow formatting/comma normalization).
    user_numbers = _extract_numeric_tokens(user_query)
    model_numbers = _extract_numeric_tokens(raw.english_query)
    if not model_numbers.issubset(user_numbers):
        return deterministic_fallback.model_copy(update={"source": "rejected_model"})

    active_set = {p.lower(): p for p in release_products}
    validated_products: list[str] = []
    for mention in raw.product_mentions:
        norm = mention.strip().lower()
        if norm in active_set:
            validated_products.append(active_set[norm])
        else:
            res = resolve_products(mention, release_products)
            if len(res.products) == 1:
                validated_products.append(res.products[0])
            else:
                # Reject invented product identities.
                return deterministic_fallback.model_copy(update={"source": "rejected_model"})
    observed_products = list(deterministic_fallback.products)
    if set(validated_products) - set(observed_products):
        return deterministic_fallback.model_copy(update={"source": "rejected_model"})
    validated_products = observed_products

    # Validate proposed numeric/scoped operands strictly against user input + provided payload.
    validated_ops = deterministic_fallback.operands.model_dump(exclude_none=True)
    raw_ops = raw.operands.model_dump(exclude_none=True)
    for num_field in ("age", "monthly_balance", "fixed_deposit", "max_minimum_balance"):
        if num_field in raw_ops and num_field not in validated_ops:
            raw_tokens = _extract_numeric_tokens(str(raw_ops[num_field]))
            if len(raw_tokens) != 1:
                continue
            norm_val = raw_tokens.pop()
            if norm_val not in user_numbers:
                return deterministic_fallback.model_copy(update={"source": "rejected_model"})
            # A number occurring in the question does not prove the operand it refers to.
            # Only the original-text parser or explicit assessment can bind it to a field.
    final_intent = raw.intent if raw.intent != "clarification" else deterministic_fallback.intent
    if final_intent == "discovery" and "monthly_balance" in validated_ops and "max_minimum_balance" not in validated_ops:
        validated_ops["max_minimum_balance"] = validated_ops["monthly_balance"]
    try:
        final_assessment = Assessment.model_validate(validated_ops)
    except ValidationError:
        final_assessment = deterministic_fallback.operands

    attributes = list(dict.fromkeys(raw.attributes or deterministic_fallback.attributes))

    return QueryPlan(
        intent=final_intent,
        language=deterministic_fallback.language,
        social_prefix=raw.social_prefix or deterministic_fallback.social_prefix,
        products=list(dict.fromkeys(validated_products)),
        ambiguous_candidates=deterministic_fallback.ambiguous_candidates,
        unknown_product_mention=deterministic_fallback.unknown_product_mention,
        uses_session_context=raw.uses_session_context or deterministic_fallback.uses_session_context,
        attributes=attributes,
        comparison_metric=raw.comparison_metric or deterministic_fallback.comparison_metric,
        operands=final_assessment,
        english_query=sanitize(raw.english_query),
        policy_blocked=False,
        source="model_validated",
    )


def verify_generated_explanation(
    raw_json: str,
    *,
    user_query: str,
    release_products: list[str],
    solution: Any,
) -> tuple[list[Claim], list[str]] | None:
    """Allow the model to order complete verified claims without changing what they assert."""
    try:
        parsed = GroundedExplanation.model_validate_json(raw_json)
    except ValidationError:
        return None

    remaining = list(solution.claims)
    ordered = []
    for paragraph in parsed.summary_paragraphs:
        for index, claim in enumerate(remaining):
            if paragraph.text == claim.text and paragraph.citation_ids == claim.citation_ids:
                ordered.append(remaining.pop(index))
                break
        else:
            return None
    return (ordered, []) if ordered and not remaining else None


def default_followups(
    plan: QueryPlan,
    solution: Any,
    release_products: list[str],
) -> list[str]:
    """Generate strictly grounded, context-aware suggested follow-up prompts."""
    if plan.intent == "clarification" and plan.ambiguous_candidates:
        return [f"Tell me about {name.title()}" for name in plan.ambiguous_candidates[:3]]

    approved_set = {p.lower() for p in release_products}
    if {"au lit credit card", "au value savings account"}.issubset(approved_set):
        verified = [
            "What is the annual fee for AU LIT credit card?",
            "What is the joining fee for AU LIT credit card?",
            "What is the minimum monthly balance for AU Value Savings Account?",
            "Am I eligible for AU Value Savings Account?",
        ]
        asked = (plan.english_query or "").strip().lower().rstrip("?.!")
        return [q for q in verified if q.lower().rstrip("?.!") != asked][:3]

    prods = [p.title() for p in (plan.products or [])]
    if not prods and release_products:
        sample = [p.title() for p in release_products[:2]]
        if plan.intent in {"greeting", "gratitude", "capabilities"}:
            out: list[str] = []
            if len(sample) >= 2:
                out.append(f"Compare {sample[0]} and {sample[1]}")
            if sample:
                out.append(f"What is the minimum balance for {sample[0]}?")
            out.append("I have Rs. 1500 — which accounts can I satisfy?")
            return out[:3]
        if plan.intent == "discovery" and sample:
            return [
                f"Compare {sample[0]} and {sample[1]}" if len(sample) >= 2 else f"Tell me more about {sample[0]}",
                f"Am I eligible for {sample[0]}?",
            ]
        return []

    if len(prods) >= 2:
        if plan.language == "hinglish":
            return [
                "Inmein se kiska minimum balance kam hai aur kitna fark hai?",
                f"{prods[0]} ki eligibility kya hai?",
                f"{prods[1]} ki monthly fee kitni hai?",
            ]
        if plan.language == "hi":
            return [
                f"{prods[0]} की पात्रता शर्तें क्या हैं?",
                f"{prods[1]} का मासिक शुल्क कितना है?",
                "इनमें से किसमें न्यूनतम बैलेंस कम है?",
            ]
        return [
            "Which account requires less balance to maintain, and by how much?",
            f"What are the eligibility conditions for {prods[0]}?",
            f"What is the monthly fee for {prods[1]}?",
        ]

    single = prods[0]
    other = next((p.title() for p in release_products if p.lower() != single.lower()), None)
    attr = plan.attributes[0] if plan.attributes else None
    if plan.language == "hinglish":
        sug = [
            f"{single} ki eligibility shartein kya hain?",
            f"{single} ki monthly fee kitni lagti hai?",
        ]
        if other:
            sug.append(f"{single} aur {other} ko compare karein")
        return sug[:3]
    if plan.language == "hi":
        sug = [
            f"{single} की पात्रता शर्तें क्या हैं?",
            f"{single} का मासिक शुल्क कितना है?",
        ]
        if other:
            sug.append(f"{single} और {other} की तुलना करें")
        return sug[:3]
    sug = []
    if attr != "eligibility":
        sug.append(f"What are the eligibility conditions for {single}?")
    if attr != "fee":
        sug.append(f"Estimate the monthly fee for {single}")
    if attr != "balance":
        sug.append(f"What is the monthly minimum balance for {single}?")
    if other and len(sug) < 3:
        sug.append(f"Compare {single} and {other}")
    return sug[:3]
