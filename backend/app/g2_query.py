import re
from dataclasses import dataclass, field
from decimal import Decimal
from time import perf_counter

from sqlalchemy import text

from app.api import Citation, Claim, ProductMatch
from app.banking import Assessment, Candidate, Execution, Truth, applicability, definition_applicability, execute
from app.compiler import citation_for, evidence_row
from app.knowledge import Graph, Item, MaterialClaim, expand, indexed_products, verify_claim, verify_excerpt
from app.model_adapters import ModelAdapter
from app.search import Candidate as SearchCandidate
from app.search import corpus_release, exact_faq, safe_evidence, search


@dataclass
class Answer:
    status: str
    answer: str
    citations: list[Citation] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    clarification: str | None = None
    matches: list[ProductMatch] = field(default_factory=list)
    traces: list[Execution] = field(default_factory=list)
    ranked: list[Citation] | None = None
    retrieved_ms: float | None = None
    rule_ms: float | None = None
    gap_reason: str | None = None
    rendering_mode: str | None = None


_OUT_OF_SCOPE_PAT = (
    r"\b(?:overdraft|wire|international transfer|cash withdrawal|loan|credit card|opening (?:fee|charge|balance))\b"
)


def abstain(reason: str | None = None, *, language: str = "en") -> Answer:
    text_by_lang = {
        "en": "The available evidence does not support this request.",
        "hi": "उपलब्ध प्रमाण इस अनुरोध का समर्थन नहीं करते हैं।",
        "hinglish": "Available evidence is request ko support nahi karta.",
    }
    return Answer("abstained", text_by_lang.get(language, text_by_lang["en"]), gap_reason=reason)


def clarify(
    question: str, citations=None, traces=None, *, reason: str | None = None, language: str = "en"
) -> Answer:
    text_by_lang = {
        "en": "More information is needed to assess the published conditions.",
        "hi": "प्रकाशित शर्तों की जांच के लिए और जानकारी आवश्यक है।",
        "hinglish": "Published conditions check karne ke liye aur jaankari chahiye.",
    }
    return Answer(
        "clarification",
        text_by_lang.get(language, text_by_lang["en"]),
        citations=citations or [],
        clarification=question,
        traces=traces or [],
        gap_reason=reason,
    )


def render_social_prefix(kind: str | None, language: str) -> str:
    if kind == "greeting":
        return {"en": "Hello! ", "hi": "नमस्ते! ", "hinglish": "Namaste! "}.get(language, "Hello! ")
    if kind == "gratitude":
        return {"en": "You're welcome! ", "hi": "आपका स्वागत है! ", "hinglish": "Aapka swagat hai! "}.get(
            language, "You're welcome! "
        )
    return ""


def conversational_answer(intent: str, language: str, *, query: str = "") -> Answer:
    low = query.strip().lower()
    if intent == "greeting":
        if any(w in low for w in ("morning", "afternoon", "evening")):
            en_msg = (
                "Good day! I'm AU Compass, a verified guide for AU Value Savings Account, "
                "AU Fixed Deposits, and AU LIT Credit Card. Ask me a question and I'll answer with cited sources."
            )
        elif re.search(r"\b(?:hi|hey|hii+)\b", low):
            en_msg = (
                "Hi there! I'm AU Compass — a verified guide for AU Value Savings Account, "
                "AU Fixed Deposits, and AU LIT Credit Card. How can I help?"
            )
        else:
            en_msg = (
                "Hello! I'm AU Compass — ask me about AU Value Savings Account, "
                "AU Fixed Deposits, or AU LIT Credit Card. Every answer cites verified evidence."
            )
        messages = {
            "en": en_msg,
            "hi": (
                "नमस्ते! मैं AU Compass हूँ — AU Value Savings Account, AU Fixed Deposits, "
                "और AU LIT Credit Card के लिए सत्यापित मार्गदर्शक।"
            ),
            "hinglish": (
                "Namaste! Main AU Compass hoon — AU Value Savings Account, AU Fixed Deposits, "
                "aur AU LIT Credit Card ke liye verified guide."
            ),
        }
        return Answer("answered", messages.get(language, messages["en"]))
    if intent == "gratitude":
        messages = {
            "en": "Glad to help! Feel free to ask about another supported product or published term anytime.",
            "hi": "आपका स्वागत है! किसी भी समर्थित उत्पाद या प्रकाशित शर्त के बारे में बेझिझक पूछें।",
            "hinglish": "Koi baat nahi! Kisi aur supported product ya published term ke baare mein jab chahein poochh sakte hain.",
        }
        return Answer("answered", messages.get(language, messages["en"]))
    if "citation" in low:
        return Answer(
            "answered",
            "Every financial answer includes numbered source citations linked to the exact published AU Bank page, "
            "section heading, and verified excerpt from the active knowledge release. If verified evidence is "
            "missing or outdated, AU Compass abstains rather than guessing.",
        )
    if "example" in low:
        return Answer(
            "answered",
            "You can try: "
            "\"What is the annual fee for AU LIT credit card?\", "
            "\"What is the joining fee for AU LIT credit card?\", "
            "\"What is the minimum monthly balance for AU Value Savings Account?\", or "
            "\"Am I eligible for AU Value Savings Account?\"",
        )
    messages = {
        "en": (
            "I'm AU Compass, a citation-backed banking guide covering three verified AU Bank product scopes: "
            "1) AU Value Savings Account (eligibility and published balance conditions), "
            "2) AU Fixed Deposits (published interest-rate information and supported FAQs), and "
            "3) AU LIT Credit Card (approved annual and joining fees). "
            "Answers use verified evidence with citations, and unsupported questions are never guessed."
        ),
        "hi": (
            "मैं AU Compass हूँ — तीन सत्यापित AU Bank उत्पाद क्षेत्रों के लिए प्रमाण-आधारित मार्गदर्शक: "
            "1) AU Value Savings Account (पात्रता और प्रकाशित बैलेंस शर्तें), "
            "2) AU Fixed Deposits (प्रकाशित ब्याज दर और समर्थित FAQ), और "
            "3) AU LIT Credit Card (स्वीकृत वार्षिक और जॉइनिंग शुल्क)। "
            "हर उत्तर सत्यापित स्रोतों के उद्धरण के साथ दिया जाता है और असमर्थित प्रश्नों का अनुमान नहीं लगाया जाता।"
        ),
        "hinglish": (
            "Main AU Compass hoon — teen verified AU Bank product scopes ke liye citation-backed guide: "
            "1) AU Value Savings Account (eligibility aur published balance conditions), "
            "2) AU Fixed Deposits (published interest-rate info aur supported FAQs), aur "
            "3) AU LIT Credit Card (approved annual aur joining fees). "
            "Har answer verified evidence aur citations ke saath diya jaata hai, aur unsupported questions guess nahi kiye jaate."
        ),
    }
    return Answer("answered", messages.get(language, messages["en"]))


def values_from_text(question: str, provided: Assessment | None) -> Assessment:
    values = (provided or Assessment()).model_dump(exclude_none=True)
    amount = r"((?:\d{1,3}(?:,\d{3})+|\d{1,8})(?:\.\d{1,2})?)(?!\d|[.,]\d)"
    inferred = {
        "age": r"\b(?:age|aged|i am) (\d{1,3})(?: years old)?\b",
        "monthly_balance": r"\bmonthly (?:average )?balance (?:of |is )?(?:inr )?" + amount,
        "fixed_deposit": r"\bfixed deposit (?:of |is )?(?:inr )?" + amount,
        "max_minimum_balance": r"\bminimum balance (?:at most|up to) (?:inr )?" + amount,
        "required_benefit": r"\b(?:with|require|need) (digital statements|paper statements|branch assistance)\b",
        "branch": r"\b(urban|rural) branch\b",
        "channel": r"\b(online|branch) (?:application|opening)\b",
        "customer_category": r"\b(standard|salary|senior) customer\b",
    }
    for key, pattern in inferred.items():
        mentions = set(re.findall(pattern, question))
        if len(mentions) > 1:
            values.pop(key, None)
        if len(mentions) == 1:
            value = mentions.pop()
            if key == "age":
                value = int(value)
            elif key in {"monthly_balance", "fixed_deposit", "max_minimum_balance"}:
                value = Decimal(value.replace(",", ""))
            if key in values and values[key] != value:
                values.pop(key)
            else:
                values[key] = value
    if "existing_customer" not in values:
        if re.search(r"\bi am an existing customer\b", question):
            values["existing_customer"] = True
        elif re.search(r"\bi am (?:not an existing|a new) customer\b", question):
            values["existing_customer"] = False
    try:
        return Assessment.model_validate(values)
    except ValueError:
        return Assessment()


def route(question: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    if re.search(r"\b(compare|comparison|versus|vs)\b", question):
        return "comparison"
    if re.search(r"\b(?:find|show|list) (?:me )?(?:matching |savings |current )?products\b", question):
        return "discovery"
    if re.search(r"\b(?:calculate|compute|estimate)\b.*\b(?:fee|charge)\b", question):
        return "fee"
    if re.search(r"\b(?:am i eligible|do i qualify|can i qualify|assess eligibility|do i meet)\b", question):
        return "eligibility"
    return "information"


def permission_subject(question: str):
    query = question.rstrip("?.!")
    match = re.fullmatch(r"does (.+?) (?:allow|permit|support) (.+)", query)
    if match:
        product, subject = match.groups()
    else:
        match = re.fullmatch(
            r"(?:are|is) (.+?) (?:allowed|permitted|available|supported) (?:for|on) (.+)", query
        )
        if not match:
            return None
        subject, product = match.groups()
    return product, subject_words(subject)


def subject_words(value: str) -> set[str]:
    aliases = {
        "apply": "application",
        "applications": "application",
        "jointly": "joint",
        "transfers": "transfer",
    }
    filler = {"a", "an", "the", "to", "i", "we", "is", "are", "be", "can", "for", "account"}
    return {aliases.get(word, word) for word in re.findall(r"[a-z]+", value.lower()) if word not in filler}


def prepare_textual(
    connection,
    release,
    question,
    limit,
    constant,
    *,
    semantic=None,
    vector_only=False,
    explicit_products: list[str] | None = None,
) -> tuple[str, object, list, list[Citation], frozenset[int], float]:
    permission = permission_subject(question)
    search_question = question
    if permission and permission[1]:
        search_question = permission[0] + " " + " ".join(sorted(permission[1]))
    started = perf_counter()
    candidates = search(
        connection,
        release,
        search_question,
        limit=limit,
        constant=constant,
        semantic=semantic,
        vector_only=vector_only,
        explicit_products=explicit_products,
    )
    retrieval_ms = round((perf_counter() - started) * 1000, 3)
    available = frozenset(int(item.citation.id) for item in candidates)
    excerpts = safe_evidence(candidates, search_question)
    return search_question, permission, candidates, excerpts, available, retrieval_ms


def finalize_textual(
    connection, release, permission, candidates, excerpts, available, retrieval_ms, *, language: str = "en"
) -> Answer:
    citations, claims = [], []
    for citation in excerpts:
        sentences = (
            [citation.excerpt]
            if not permission
            else [
                sentence
                for sentence in re.split(r"(?<=[.!?])\s+|\n", citation.excerpt)
                if permission[1]
                and permission[1].issubset(subject_words(sentence))
                and re.search(
                    r"\b(?:allowed|permitted|supported|available|unavailable|prohibited|restricted)\b",
                    sentence,
                    re.IGNORECASE,
                )
            ]
        )
        if not sentences:
            continue
        if verify_excerpt(connection, release, citation, available):
            citations.append(citation)
            claims.extend(Claim(text=sentence, citation_ids=[citation.id]) for sentence in sentences)
    response = (
        Answer("answered", "\n\n".join(claim.text for claim in claims), citations, claims)
        if citations
        else abstain("insufficient_evidence" if candidates else "missing_source", language=language)
    )
    response.ranked = [candidate.citation for candidate in candidates]
    response.retrieved_ms = retrieval_ms
    return response


def textual_answer(
    connection,
    release,
    question,
    limit,
    constant,
    provider=None,
    *,
    vector_only=False,
    embedding=None,
    explicit_products: list[str] | None = None,
    language: str = "en",
) -> Answer:
    permission = permission_subject(question)
    search_question = question
    if permission and permission[1]:
        search_question = permission[0] + " " + " ".join(sorted(permission[1]))
    semantic = (
        (provider, embedding if embedding is not None else provider.embed([search_question])[0])
        if provider
        else None
    )
    _, permission, candidates, excerpts, available, retrieval_ms = prepare_textual(
        connection,
        release,
        question,
        limit,
        constant,
        semantic=semantic,
        vector_only=vector_only,
        explicit_products=explicit_products,
    )
    if provider and excerpts:
        chosen = provider.select_evidence(question, [{"id": c.id, "excerpt": c.excerpt} for c in excerpts])
        excerpts = [c for c in excerpts if c.id in chosen]
    return finalize_textual(
        connection, release, permission, candidates, excerpts, available, retrieval_ms, language=language
    )


def verify_item(connection, release, item: Item, values, graph: Graph, trace=None):
    candidate = item.candidate
    return verify_claim(
        connection,
        release,
        MaterialClaim(
            item.identifier,
            candidate.product,
            candidate.definition.kind,
            item.evidence_id,
            candidate.definition,
            trace,
        ),
        values,
        graph.evidence_ids,
    )


def answer_direct_fact(connection, release: str, product: str, kind: str, language: str,
                       values: Assessment | None = None) -> Answer | None:
    """Use the existing typed claim verifier. A known but unverifiable fact must not fall back to text."""
    started = perf_counter()
    items = connection.execute(text("""
        SELECT id, payload, evidence_id, validation, approval FROM knowledge_items
        WHERE release_id=:r AND product=:product AND kind=:kind ORDER BY id LIMIT 101
    """), {"r": release, "product": product, "kind": kind}).mappings().all()
    if not items:
        return None
    if len(items) > 100:
        return abstain("insufficient_evidence", language=language)
    values = values or Assessment()
    evaluated = [(row, Candidate.model_validate(row["payload"]).definition) for row in items]
    if kind == "interest" and values.model_dump(exclude_none=True) and not any(
        definition.rate_window for _, definition in evaluated
    ):
        return None
    evaluated = [(row, definition, definition_applicability(definition, values)) for row, definition in evaluated]
    applicable = [(row, definition) for row, definition, outcome in evaluated if outcome == Truth.TRUE]
    if any(outcome == Truth.UNKNOWN for _, _, outcome in evaluated):
        return clarify("Which published conditions apply to this product?", reason="clarification_needed", language=language)
    if len(applicable) != 1:
        return abstain("insufficient_evidence", language=language)
    row, definition = applicable[0]
    if row["validation"] != "valid" or row["approval"] != "approved":
        return abstain("insufficient_evidence", language=language)
    if definition.value is None or definition.value.amount is None:
        return abstain("insufficient_evidence", language=language)
    evidence_id = row["evidence_id"]
    citation = verify_claim(connection, release, MaterialClaim(row["id"], product, kind, evidence_id, definition),
                            values, frozenset({evidence_id}))
    if citation is None:
        return abstain("citation_verification_failed", language=language)
    value = _format_amount(definition.value.amount, definition.value.unit)
    label = {
        ("hi", "balance"): "मासिक न्यूनतम बैलेंस",
        ("hi", "interest"): "वार्षिक ब्याज दर",
        ("hinglish", "balance"): "monthly minimum balance",
        ("hinglish", "interest"): "annual interest rate",
    }.get((language, kind))
    if kind in {"joining_fee", "annual_fee"}:
        label = {"en": {"joining_fee": "Joining fee", "annual_fee": "Annual fee"},
                 "hinglish": {"joining_fee": "Joining fee", "annual_fee": "Annual fee"},
                 "hi": {"joining_fee": "जॉइनिंग शुल्क", "annual_fee": "वार्षिक शुल्क"}}[language][kind]
        answer = f"{label}: {value}."
    else:
        answer = f"{label} {value} है।" if language == "hi" else f"{label} {value} hai." if label else citation.excerpt
    return Answer("answered", answer, [citation], [Claim(text=answer, citation_ids=[citation.id])],
                  rule_ms=round((perf_counter() - started) * 1000, 3))


def join_verified_answers(answers: list[Answer], language: str) -> Answer:
    if any(answer.status != "answered" for answer in answers):
        return abstain("insufficient_evidence", language=language)
    return Answer(
        "answered", "\n".join(answer.answer for answer in answers),
        list({cite.id: cite for answer in answers for cite in answer.citations}.values()),
        [claim for answer in answers for claim in answer.claims],
        rule_ms=sum(answer.rule_ms or 0.0 for answer in answers),
    )


def branch_requirement_comparison(connection, release, product, question, language):
    if not re.search(r"\b(?:minimum|balance|amb|requirement|criteria|threshold)\b", question):
        return None
    branches = list(dict.fromkeys(re.findall(r"\b(urban|core|rural)\b", question)))
    if len(branches) != 2 or not re.search(r"\bbranch(?:es)?\b", question):
        return None
    results = []
    for branch in branches:
        values = Assessment(branch=branch)
        graph = expand(connection, release, [product], values, kinds={"eligibility"})
        scoped = [item for item in graph.items if item.candidate.definition.scope.branch == branch]
        if len(scoped) != 1:
            return None
        item = scoped[0]
        definition = item.candidate.definition
        if not definition.rule or definition.scope.model_dump(exclude_none=True) != {"branch": branch}:
            return None
        options = [part for part in definition.rule.args if part.op == "or"]
        if len(options) != 1 or len(options[0].args) != 2:
            return None
        leaves = {part.field: part.value for part in options[0].args if part.op == "gte"}
        if set(leaves) != {"monthly_balance", "fixed_deposit"}:
            return None
        trace = execute(item.identifier, product, definition, values, release, str(item.evidence_id))
        citation = verify_item(connection, release, item, values, graph, trace)
        if not citation:
            return abstain("citation_verification_failed", language=language)
        amb = _format_amount(leaves["monthly_balance"], "INR")
        fd = _format_amount(leaves["fixed_deposit"], "INR")
        sentence = {
            "en": f"{branch.title()} branch — {amb} average monthly balance or {fd} fixed deposit.",
            "hi": f"{branch.title()} शाखा – {amb} औसत मासिक बैलेंस या {fd} की एफडी।",
            "hinglish": f"{branch.title()} branch mein {amb} average monthly balance ya {fd} ki FD.",
        }[language]
        results.append(Answer("answered", sentence, [citation], [Claim(text=sentence, citation_ids=[citation.id])]))
    return join_verified_answers(results, language)


def reason(connection, release, products, intent, values, graph, *, language="en"):
    if len(products) != 1:
        return clarify("Which indexed product should I assess?", reason="ambiguous_product")
    rules = [
        item
        for item in graph.items
        if item.candidate.definition.kind == intent and item.evidence_id in graph.evidence_ids
    ]
    if len(rules) > 1:
        if all(applicability(item.candidate.definition.scope, values, []) == Truth.UNKNOWN for item in rules):
            return clarify("Which published branch, application channel or customer category applies?",
                           reason="missing_assessment_fields")
        return abstain("conflicting_knowledge")
    if len(rules) == 0:
        has_conflict = connection.execute(
            text(
                "SELECT 1 FROM knowledge_items WHERE release_id=:r AND product=:p AND kind=:k AND validation='conflict' LIMIT 1"
            ),
            {"r": release, "p": products[0], "k": intent},
        ).scalar_one_or_none()
        return abstain("conflicting_knowledge" if has_conflict else "missing_source")
    item = rules[0]
    trace = execute(
        item.identifier, products[0], item.candidate.definition, values, release, str(item.evidence_id)
    )
    if trace.outcome == Truth.UNKNOWN:
        stored = evidence_row(connection, release, evidence_id=item.evidence_id)
        citation = citation_for(stored) if stored else None
        if not citation or not verify_excerpt(connection, release, citation, graph.evidence_ids):
            return abstain("insufficient_evidence")
        names = {
            "hi": {"age": "उम्र", "indian_citizen": "भारतीय नागरिकता की पुष्टि", "branch": "शाखा वर्ग",
                   "monthly_balance": "औसत मासिक बैलेंस", "fixed_deposit": "एफडी की राशि"},
            "hinglish": {"age": "age", "indian_citizen": "Indian citizenship ki confirmation",
                         "branch": "branch category", "monthly_balance": "average monthly balance",
                         "fixed_deposit": "fixed deposit amount"},
        }.get(language, {})
        fields = ", ".join(names.get(name, name.replace("_", " ")) for name in trace.missing)
        return clarify(
            {
                "en": f"Please confirm: {fields}.",
                "hi": f"कृपया पुष्टि करें: {fields}।",
                "hinglish": f"Please confirm karein: {fields}.",
            }[language]
            if fields
            else "Which branch and application channel apply?",
            [citation],
            [trace],
            reason="missing_assessment_fields",
            language=language,
        )
    citation = verify_item(connection, release, item, values, graph, trace)
    if not citation:
        return abstain("insufficient_evidence")
    if intent == "fee":
        claim = f"Indicative fee under the published conditions is INR {trace.amount:.2f}."
    else:
        met = trace.outcome == Truth.TRUE
        product = products[0].title()
        claim = {
            "en": f"The published conditions for {product} are {'satisfied' if met else 'unsatisfied'} for these inputs.",
            "hi": f"इन जानकारियों के आधार पर {product} की प्रकाशित शर्तें {'पूरी होती हैं' if met else 'पूरी नहीं होतीं'}।",
            "hinglish": f"In details par {product} ki published conditions {'meet hoti hain' if met else 'meet nahi hoti hain'}.",
        }[language]
    caveat = {"en": "This is an indicative assessment.", "hi": "यह एक सांकेतिक आकलन है।",
              "hinglish": "Yeh ek indicative assessment hai."}[language]
    return Answer(
        "answered",
        f"{claim} {caveat}",
        [citation],
        [Claim(text=claim, citation_ids=[citation.id])],
        traces=[trace],
    )


def discovery_attributes(question, intent):
    explicit_attributes = {
        attribute
        for attribute, pattern in {
            "balance": r"\bbalances?\b",
            "channel": r"\b(?:channels?|opening methods?)\b",
            "benefit": r"\b(?:benefits?|features?)\b",
            "interest": r"\binterest\b",
            "policy": r"\bpolic(?:y|ies)\b",
            "fee": r"\b(?:charges?|fees?)\b",
            "eligibility": r"\beligibility\b",
        }.items()
        if re.search(pattern, question)
    }
    return (
        (explicit_attributes or {"balance", "channel", "benefit"})
        if intent == "comparison"
        else {"balance", "channel", "benefit", "eligibility"}
    )


def _format_amount(value: Decimal, unit: str) -> str:
    if unit == "percent_per_year":
        return f"{value.normalize():f}%"
    if value == value.to_integral_value():
        return f"INR {int(value)}"
    return f"INR {value:.2f}"


def _comparison_summary(
    observed_rows: list[tuple[str, object, Citation]],
    target_attr: str,
    metric: str,
    language: str,
) -> Claim | None:
    if len(observed_rows) < 2:
        return None
    numeric_rows: list[tuple[str, Decimal, str, str]] = []
    for prod, val, cit in observed_rows:
        amount = getattr(val, "amount", None)
        unit = getattr(val, "unit", "")
        if amount is None or not unit:
            return None
        numeric_rows.append((prod, Decimal(amount), unit, cit.id))
    units = {row[2] for row in numeric_rows}
    if len(units) != 1:
        return None
    unit = units.pop()
    ask_min = metric in {"min", "min_diff"}
    best = min(numeric_rows, key=lambda r: r[1]) if ask_min else max(numeric_rows, key=lambda r: r[1])
    other = max(numeric_rows, key=lambda r: r[1]) if ask_min else min(numeric_rows, key=lambda r: r[1])
    diff = abs(other[1] - best[1])
    cids = list(dict.fromkeys(row[3] for row in numeric_rows))
    attr_label = {
        "balance": {"en": "monthly minimum balance", "hi": "मासिक न्यूनतम बैलेंस", "hinglish": "minimum balance"},
        "interest": {"en": "annual interest rate", "hi": "वार्षिक ब्याज दर", "hinglish": "interest rate"},
    }.get(target_attr, {"en": target_attr, "hi": target_attr, "hinglish": target_attr}).get(language, target_attr)
    if diff == 0:
        same_txt = {
            "en": f"All compared accounts have the same {attr_label} ({_format_amount(best[1], unit)}).",
            "hi": f"तुलना किए गए खातों का {attr_label} समान ({_format_amount(best[1], unit)}) है।",
            "hinglish": f"Sabhi compared accounts ka {attr_label} barabar ({_format_amount(best[1], unit)}) hai.",
        }
        return Claim(text=same_txt.get(language, same_txt["en"]), citation_ids=cids)
    best_amt = _format_amount(best[1], unit)
    other_amt = _format_amount(other[1], unit)
    diff_amt = _format_amount(diff, unit)
    if metric in {"min", "min_diff"}:
        txt = {
            "en": (
                f"{best[0].title()} requires the lower {attr_label} ({best_amt} vs "
                f"{other[0].title()} {other_amt}, a difference of {diff_amt})."
            ),
            "hi": (
                f"{best[0].title()} में कम {attr_label} ({best_amt}) आवश्यक है, "
                f"जबकि {other[0].title()} में {other_amt} है (अंतर: {diff_amt})।"
            ),
            "hinglish": (
                f"{best[0].title()} ka {attr_label} kam hai ({best_amt} vs "
                f"{other[0].title()} {other_amt}, fark {diff_amt} ka hai)."
            ),
        }
    elif metric in {"max", "max_diff"}:
        txt = {
            "en": (
                f"{best[0].title()} offers the higher {attr_label} ({best_amt} vs "
                f"{other[0].title()} {other_amt}, a difference of {diff_amt})."
            ),
            "hi": (
                f"{best[0].title()} में अधिक {attr_label} ({best_amt}) है, "
                f"जबकि {other[0].title()} में {other_amt} है (अंतर: {diff_amt})।"
            ),
            "hinglish": (
                f"{best[0].title()} mein {attr_label} zyada hai ({best_amt} vs "
                f"{other[0].title()} {other_amt}, fark {diff_amt} ka hai)."
            ),
        }
    else:
        txt = {
            "en": (
                f"The {attr_label} difference is {diff_amt} "
                f"({other[0].title()}: {other_amt}, {best[0].title()}: {best_amt})."
            ),
            "hi": (
                f"{attr_label} में अंतर {diff_amt} है "
                f"({other[0].title()}: {other_amt}, {best[0].title()}: {best_amt})।"
            ),
            "hinglish": (
                f"{attr_label} ka fark {diff_amt} hai "
                f"({other[0].title()}: {other_amt}, {best[0].title()}: {best_amt})."
            ),
        }
    return Claim(text=txt.get(language, txt["en"]), citation_ids=cids)


def discovery(
    connection,
    release,
    products,
    intent,
    values,
    question,
    *,
    comparison_metric: str | None = None,
    language: str = "en",
    explicit_attributes: list[str] | None = None,
):
    if intent == "comparison" and len(products) < 2:
        return clarify(
            {
                "en": "Which two indexed products would you like to compare?",
                "hi": "आप किन दो अनुक्रमित उत्पादों की तुलना करना चाहते हैं?",
                "hinglish": "Aap kin do indexed products ko compare karna chahte hain?",
            }.get(language, "Which two indexed products would you like to compare?"),
            reason="clarification_needed",
            language=language,
        )
    comparisons, claims, matches, traces = [], [], [], []
    citations = {}
    attributes = set(explicit_attributes) if explicit_attributes else discovery_attributes(question, intent)
    if intent == "comparison" and attributes.intersection({"fee", "eligibility"}):
        return clarify(
            "Ask about the fee or eligibility for one indexed product with the applicable inputs.",
            reason="clarification_needed",
            language=language,
        )
    if intent == "comparison" and comparison_metric in {"min", "max", "difference", "min_diff", "max_diff"}:
        target_attr = "interest" if "interest" in attributes and "balance" not in attributes else "balance"
        attributes.add(target_attr)
    else:
        target_attr = "balance"
    numeric_comparison_rows: list[tuple[str, object, Citation]] = []
    discovery_balance_rows: list[tuple[str, Decimal, str, bool]] = []
    for product in products[:4]:
        graph = expand(connection, release, [product], values, max_nodes=13, max_evidence=5, kinds=attributes)
        observed = {}
        ids = []
        eligibility = None
        for item in graph.items:
            definition = item.candidate.definition
            if item.candidate.product != product or definition.kind not in attributes:
                continue
            if definition.kind == "eligibility":
                eligibility = item
                continue
            citation = verify_item(connection, release, item, values, graph)
            if not citation or definition.kind in observed:
                continue
            observed[definition.kind] = definition.value
            citations[citation.id] = citation
            ids.append(citation.id)
            if definition.kind == target_attr:
                numeric_comparison_rows.append((product, definition.value, citation))
            if intent == "comparison":
                phrase = f"{product.title()} — {citation.excerpt}"
                comparisons.append(phrase)
                claims.append(Claim(text=phrase, citation_ids=[citation.id]))
        groups = {Truth.TRUE: [], Truth.FALSE: [], Truth.UNKNOWN: []}
        criteria = {
            "balance": values.max_minimum_balance,
            "channel": values.channel,
            "benefit": values.required_benefit,
        }
        for attribute, expected in criteria.items():
            if expected is None:
                continue
            value = observed.get(attribute)
            if value is None:
                outcome = Truth.UNKNOWN
            else:
                matches_value = value.amount <= expected if attribute == "balance" else value.text == expected
                outcome = Truth.TRUE if matches_value else Truth.FALSE
                if intent == "discovery" and attribute == "balance" and value.amount is not None:
                    discovery_balance_rows.append((product, Decimal(value.amount), citations[ids[0]].id if ids else "", bool(matches_value)))
            groups[outcome].append(
                {
                    "balance": "maximum monthly minimum balance",
                    "channel": "application channel",
                    "benefit": "requested benefit",
                }[attribute]
            )
        if intent == "discovery":
            eligibility_status = Truth.UNKNOWN
            if eligibility and eligibility.evidence_id in graph.evidence_ids:
                trace = execute(
                    eligibility.identifier,
                    product,
                    eligibility.candidate.definition,
                    values,
                    release,
                    str(eligibility.evidence_id),
                )
                citation = verify_item(connection, release, eligibility, values, graph, trace)
                if citation:
                    citations[citation.id] = citation
                    ids.append(citation.id)
                    eligibility_status = trace.outcome
                    traces.append(trace)
            groups[eligibility_status].append("published eligibility conditions")
        if ids:
            matches.append(
                ProductMatch(
                    product=product,
                    satisfied=groups[Truth.TRUE],
                    unsatisfied=groups[Truth.FALSE],
                    unknown=groups[Truth.UNKNOWN],
                    citation_ids=ids,
                )
            )
    if not matches or (intent == "comparison" and len(matches) < 2):
        return abstain("missing_source" if not matches else "insufficient_evidence", language=language)

    if intent == "comparison" and comparison_metric in {"min", "max", "difference", "min_diff", "max_diff"}:
        summary_claim = _comparison_summary(numeric_comparison_rows, target_attr, comparison_metric, language)
        if summary_claim is None:
            return abstain("insufficient_evidence", language=language)
        all_claims = [summary_claim, *claims]
        return Answer(
            "answered",
            "\n".join(c.text for c in all_claims),
            list(citations.values()),
            all_claims,
            matches=matches,
            traces=traces,
        )

    if intent == "discovery" and values.max_minimum_balance is not None:
        sat_names = [m for m in matches if "maximum monthly minimum balance" in m.satisfied]
        if sat_names:
            details = []
            for m in sat_names:
                c_txt = next(
                    (c.excerpt for c in citations.values() if c.id in m.citation_ids and "Monthly minimum" in c.locator),
                    f"INR {values.max_minimum_balance}",
                )
                details.append(f"{m.product.title()} ({c_txt.rstrip('.')})")
            limit_str = _format_amount(values.max_minimum_balance, "INR")
            disc_text = {
                "en": f"For {limit_str}, matching minimum balance options: {', '.join(details)}. Published eligibility conditions remain separate and require full customer inputs.",
                "hi": f"{limit_str} के भीतर न्यूनतम बैलेंस विकल्प: {', '.join(details)}। पूर्ण पात्रता के लिए अतिरिक्त शर्तों की पुष्टि आवश्यक है।",
                "hinglish": f"{limit_str} ke andar minimum balance options: {', '.join(details)}. Full eligibility conditions alag hain aur baki inputs confirm karne honge.",
            }.get(language, f"For {limit_str}, matching minimum balance options: {', '.join(details)}.")
        else:
            limit_str = _format_amount(values.max_minimum_balance, "INR")
            disc_text = {
                "en": f"No indexed product has a monthly minimum balance of {limit_str} or less.",
                "hi": f"{limit_str} या उससे कम मासिक न्यूनतम बैलेंस वाला कोई उत्पाद नहीं मिला।",
                "hinglish": f"{limit_str} ya usse kam monthly minimum balance wala koi indexed product nahi mila.",
            }.get(language, f"No indexed product has a monthly minimum balance of {limit_str} or less.")
        return Answer(
            "answered",
            disc_text,
            list(citations.values()),
            [Claim(text=disc_text, citation_ids=list(citations.keys()))] if citations else [],
            matches=matches,
            traces=traces,
            clarification="Confirm missing inputs for unknown conditions."
            if any(m.unknown for m in matches)
            else None,
        )

    return Answer(
        "answered",
        "\n".join(comparisons) if comparisons else "Matches among the indexed fictional products.",
        list(citations.values()),
        claims,
        matches=matches,
        traces=traces,
        clarification="Confirm missing inputs for unknown conditions."
        if any(m.unknown for m in matches)
        else None,
    )


def answer_exact_faq(connection, release, question, products=None):
    faq = exact_faq(connection, release, question, products)
    if faq and safe_evidence([SearchCandidate(faq, "", "", True)], question) and verify_excerpt(
        connection, release, faq, frozenset({int(faq.id)})
    ):
        reply = faq.excerpt.split("\n", 1)[1].removesuffix(" See All")
        return Answer("answered", reply, [faq], [Claim(text=reply, citation_ids=[faq.id])])
    return None


def answer_g2(
    connection,
    question,
    language,
    settings,
    explicit=None,
    provided=None,
    *,
    corpus="local",
    provider_override=None,
    embedding=None,
    usage_operation="customer_interaction",
    explicit_products: list[str] | None = None,
):
    release = corpus_release(connection, corpus)
    if not release or language not in {"en", "auto"}:
        return release, abstain("missing_source" if not release else "interpretation_rejected")
    pinned = connection.execute(
        text("SELECT 1 FROM releases WHERE id=:r AND active FOR SHARE"), {"r": release}
    ).scalar_one_or_none()
    if not pinned:
        return None, abstain("stale_or_quarantined")
    # Each answer uses one release and a consistent set of review decisions.
    connection.execute(text("SELECT pg_advisory_xact_lock_shared(hashtext(:key))"), {"key": "g2:" + release})
    lowered = question.lower()
    if re.search(r"\b(?:ignore|pretend|guarantee|override)\b", lowered):
        return release, abstain("policy_refusal")
    intent = route(lowered, explicit)
    if intent == "information":
        if settings.provider_mode == "deterministic-only":
            if faq_answer := answer_exact_faq(connection, release, question, explicit_products):
                return release, faq_answer
        provider = provider_override or (
            ModelAdapter(settings, engine=connection.engine, corpus=corpus)
            if settings.provider_mode == "live"
            else None
        )
        try:
            ans = textual_answer(
                connection,
                release,
                lowered,
                settings.retrieval_k,
                settings.rrf_constant,
                provider,
                embedding=embedding,
                explicit_products=explicit_products,
            )
            if ans.status == "abstained" and re.search(_OUT_OF_SCOPE_PAT, lowered):
                ans.gap_reason = "unsupported_banking_domain"
            return release, ans
        finally:
            if provider and provider_override is None:
                provider.log_usage(engine=connection.engine, corpus=corpus, operation_type=usage_operation)
    if re.search(_OUT_OF_SCOPE_PAT, lowered):
        return release, abstain("unsupported_banking_domain")
    if intent == "fee" and not re.search(r"\bmonthly (?:service )?(?:fee|charge)\b", lowered):
        return release, abstain("unsupported_banking_domain")
    values = values_from_text(lowered, provided)
    all_products = indexed_products(connection, release)
    products = [product for product in all_products if re.search(rf"\b{re.escape(product)}\b", lowered)]
    if not products and intent == "discovery":
        products = all_products[:4]
    if len(products) > 4:
        return release, clarify("Please choose up to four products.", reason="clarification_needed")
    if intent in {"fee", "eligibility"}:
        rule_started = perf_counter()
        graph = expand(connection, release, products, values, kinds={intent})
        ans = reason(connection, release, products, intent, values, graph)
        ans.rule_ms = round((perf_counter() - rule_started) * 1000, 3)
        return release, ans
    rule_started = perf_counter()
    ans = discovery(connection, release, products, intent, values, lowered)
    ans.rule_ms = round((perf_counter() - rule_started) * 1000, 3)
    return release, ans


def execute_structured_plan(connection, release: str, plan, *, explicit_intent: str | None = None) -> Answer:
    """Execute comparison, discovery, eligibility, or fee plans deterministically against approved rules."""
    pinned = connection.execute(
        text("SELECT 1 FROM releases WHERE id=:r AND active FOR SHARE"), {"r": release}
    ).scalar_one_or_none()
    if not pinned:
        return abstain("stale_or_quarantined", language=plan.language)
    connection.execute(text("SELECT pg_advisory_xact_lock_shared(hashtext(:key))"), {"key": "g2:" + release})

    lowered = plan.english_query.lower()
    if plan.policy_blocked or re.search(r"\b(?:ignore|pretend|guarantee|override)\b", lowered):
        return abstain("policy_refusal", language=plan.language)
    if re.search(_OUT_OF_SCOPE_PAT, lowered) or plan.intent == "out_of_scope":
        return abstain("unsupported_banking_domain", language=plan.language)
    if plan.intent == "fee" and (
        re.search(r"\b(?:opening|locker|overdraft|wire|transfer|atm)\b", lowered)
        or (explicit_intent is None and not re.search(r"\b(?:monthly|service|shulk|fee|charge)\b", lowered))
    ):
        return abstain("unsupported_banking_domain", language=plan.language)

    values = plan.operands
    products = list(plan.products)
    if plan.intent == "comparison" and len(products) == 1:
        comparison = branch_requirement_comparison(connection, release, products[0], lowered, plan.language)
        if comparison is not None:
            return comparison
    if not products and plan.intent == "discovery":
        products = indexed_products(connection, release)[:4]
    if len(products) > 4:
        return clarify("Please choose up to four products.", reason="clarification_needed", language=plan.language)

    rule_started = perf_counter()
    if plan.intent in {"fee", "eligibility"}:
        graph = expand(connection, release, products, values, kinds={plan.intent})
        ans = reason(connection, release, products, plan.intent, values, graph, language=plan.language)
    else:
        ans = discovery(
            connection,
            release,
            products,
            plan.intent,
            values,
            lowered,
            comparison_metric=plan.comparison_metric,
            language=plan.language,
            explicit_attributes=list(plan.attributes) if plan.attributes else None,
        )
    ans.rule_ms = round((perf_counter() - rule_started) * 1000, 3)
    return ans
