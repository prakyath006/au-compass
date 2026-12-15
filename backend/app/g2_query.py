import re
from dataclasses import dataclass, field
from decimal import Decimal
from time import perf_counter

from sqlalchemy import text

from app.api import Citation, Claim, ProductMatch
from app.banking import Assessment, Execution, Truth, execute
from app.compiler import citation_for, evidence_row
from app.knowledge import Graph, Item, MaterialClaim, expand, indexed_products, verify_claim, verify_excerpt
from app.model_adapters import ModelAdapter
from app.search import corpus_release, safe_evidence, search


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


_OUT_OF_SCOPE_PAT = (
    r"\b(?:overdraft|wire|international transfer|cash withdrawal|loan|credit card|opening (?:fee|charge|balance))\b"
)


def abstain(reason: str | None = None) -> Answer:
    return Answer("abstained", "The available evidence does not support this request.", gap_reason=reason)


def clarify(question: str, citations=None, traces=None, *, reason: str | None = None) -> Answer:
    return Answer(
        "clarification",
        "More information is needed to assess the published conditions.",
        citations=citations or [],
        clarification=question,
        traces=traces or [],
        gap_reason=reason,
    )


def values_from_text(question: str, provided: Assessment | None) -> Assessment:
    values = (provided or Assessment()).model_dump(exclude_none=True)
    amount = r"((?:\d{1,3}(?:,\d{3})+|\d{1,8})(?:\.\d{1,2})?)(?!\d|[.,]\d)"
    inferred = {
        "age": r"\b(?:age|aged|i am) (\d{1,3})(?: years old)?\b",
        "monthly_balance": r"\bmonthly (?:average )?balance (?:of |is )?(?:inr )?" + amount,
        "fixed_deposit": r"\bfixed deposit (?:of |is )?(?:inr )?" + amount,
        "max_minimum_balance": r"\bminimum balance (?:at most|up to) (?:inr )?" + amount,
        "required_benefit": r"\b(?:with|require|need) (digital statements|branch assistance)\b",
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
    connection, release, question, limit, constant, *, semantic=None, vector_only=False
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
    )
    retrieval_ms = round((perf_counter() - started) * 1000, 3)
    available = frozenset(int(item.citation.id) for item in candidates)
    excerpts = safe_evidence(candidates, search_question)
    return search_question, permission, candidates, excerpts, available, retrieval_ms


def finalize_textual(connection, release, permission, candidates, excerpts, available, retrieval_ms) -> Answer:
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
        else abstain("insufficient_evidence" if candidates else "missing_source")
    )
    response.ranked = [candidate.citation for candidate in candidates]
    response.retrieved_ms = retrieval_ms
    return response


def textual_answer(
    connection, release, question, limit, constant, provider=None, *, vector_only=False, embedding=None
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
        connection, release, question, limit, constant, semantic=semantic, vector_only=vector_only
    )
    if provider and excerpts:
        chosen = provider.select_evidence(question, [{"id": c.id, "excerpt": c.excerpt} for c in excerpts])
        excerpts = [c for c in excerpts if c.id in chosen]
    return finalize_textual(connection, release, permission, candidates, excerpts, available, retrieval_ms)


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


def reason(connection, release, products, intent, values, graph):
    if len(products) != 1:
        return clarify("Which indexed product should I assess?", reason="ambiguous_product")
    rules = [
        item
        for item in graph.items
        if item.candidate.definition.kind == intent and item.evidence_id in graph.evidence_ids
    ]
    if len(rules) > 1:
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
        fields = ", ".join(name.replace("_", " ") for name in trace.missing)
        return clarify(
            f"Please provide the following non-sensitive details: {fields}."
            if fields
            else "Which branch and application channel apply?",
            [citation],
            [trace],
            reason="missing_assessment_fields",
        )
    citation = verify_item(connection, release, item, values, graph, trace)
    if not citation:
        return abstain("insufficient_evidence")
    if intent == "fee":
        claim = f"Indicative fee under the published conditions is INR {trace.amount:.2f}."
    else:
        condition = "satisfied" if trace.outcome == Truth.TRUE else "unsatisfied"
        claim = f"The published conditions for {products[0].title()} are {condition} for these inputs."
    return Answer(
        "answered",
        claim + " This is an indicative assessment.",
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


def discovery(connection, release, products, intent, values, question):
    if intent == "comparison" and len(products) < 2:
        return clarify("Which two indexed products would you like to compare?", reason="clarification_needed")
    comparisons, claims, matches, traces = [], [], [], []
    citations = {}
    attributes = discovery_attributes(question, intent)
    if intent == "comparison" and attributes.intersection({"fee", "eligibility"}):
        return clarify(
            "Ask about the fee or eligibility for one indexed product with the applicable inputs.",
            reason="clarification_needed",
        )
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
        return abstain("missing_source" if not matches else "insufficient_evidence")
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
        provider = provider_override or (
            ModelAdapter(settings) if corpus == "approved" and settings.provider_mode == "live" else None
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
