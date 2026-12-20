"""Read published deposit rows and complete FAQ pairs without issuing an eligibility decision."""

import re
from decimal import Decimal

from app.api import Claim
from app.banking_language import normalize_banking_language
from app.g2_query import Answer, clarify
from app.knowledge import verify_excerpt
from app.search import scoped_snapshot_citations
from app.security import contains_model_instructions


_FAMILY = re.compile(r"\b(?:fixed deposits?|term deposits?|fds?)\b")
_UNSUPPORTED = re.compile(
    r"\b(?:tds|tax|certificate|quarter\-by\-quarter|exemption|huf|non\-maintenance|penalty|calculate|"
    r"withdraw|transaction|account number|sweep|quarterly payout offered|payout availability)\b|टीडीएस|प्रमाणपत्र"
)
_TERM = r"(\d{1,3})\s*months?(?:\s*(?:and|और)?\s*(\d{1,2})\s*days?)?"
_SPAN = re.compile(rf"\b{_TERM}\s*(?:to|से|se)\s*{_TERM}\b", re.IGNORECASE)
_DATED = re.compile(r"^Applicable Interest Rates on Fixed Deposits w\.e\.f\. (\d{1,2})\s*(?:st|nd|rd|th)?\s+([a-z]+),?\s+(\d{4})$", re.I)
_SENIOR = re.compile(r"Only resident Indian individual Senior Citizen customers, having a banking relationship", re.I)
_SENIOR_AGE = re.compile(r"Only resident Indian individual Senior Citizen \(of (\d{1,3}) years of age and above\)", re.I)


def _verified(connection, release, claims):
    citations = {citation.id: citation for _, cited in claims for citation in cited}
    available = frozenset(map(int, citations))
    if not citations or any(contains_model_instructions(citation.excerpt)
                            or not verify_excerpt(connection, release, citation, available)
                            for citation in citations.values()):
        return None
    return Answer("answered", "\n".join(sentence for sentence, _ in claims), list(citations.values()), [
        Claim(text=sentence, citation_ids=[citation.id for citation in cited]) for sentence, cited in claims
    ])


def _rate_rows(citations):
    for citation in citations:
        lines = citation.excerpt.splitlines()
        if len(lines) != 3 or not lines[2].startswith("Tenures:") or not (dated := _DATED.fullmatch(lines[1])):
            continue
        heading = lines[0].casefold()
        groups = lines[2].split(" | ")
        span = _SPAN.fullmatch(groups[0].removeprefix("Tenures: "))
        rates = [Decimal(match[1]) for label in groups[1:]
                 if "interest rates" in label.casefold()
                 if (match := re.search(r":\s*(\d{1,3}(?:\.\d{1,4})?)%$", label))]
        if span and rates:
            segment = ("monthly" if "monthly payout" in heading else "non-callable" if "non-callable" in heading
                       else "senior" if "senior citizen" in heading else "retail" if "domestic" in heading else "")
            if segment:
                yield citation, segment, span.groups(), " ".join(dated.groups()), rates


def _faq_answer(connection, release, citations, query, language, *, follows_renewal=False):
    if re.search(r"\b(?:renew(?:al|ed|s)?|lien|maturity instructions)\b", query) or follows_renewal:
        for cite in citations:
            heading, _, body = cite.excerpt.partition("\n")
            if ("automatically renewed" in heading.casefold() and "same period" in body
                    and "prevailing rates" in body and "irrespective of any maturity instructions" in body):
                if language == "en":
                    return _verified(connection, release, [(body.removesuffix(" See All"), [cite])])
                return _verified(connection, release, [({
                    "hi": "लागू प्रकाशित शर्तों के अनुसार, परिपक्वता निर्देश कुछ भी हों, ऐसे डिपॉजिट उसी अवधि के लिए प्रचलित ब्याज दरों पर स्वतः नवीनीकृत होते हैं।",
                    "hinglish": "Published terms ke mutabik, kisi bhi maturity instructions ke bawajood, aise deposits usi period ke liye prevailing rates par automatically renew hote hain.",
                }[language], [cite])])
        return None
    if re.search(r"\bpayout\b", query) and re.search(r"\b(?:intervals?|how often|frequency|what is)\b", query):
        for cite in citations:
            heading, _, body = cite.excerpt.partition("\n")
            if "pay-out fd" in heading.casefold() and "monthly or quarterly intervals, based on your choice" in body:
                return _verified(connection, release, [({
                    "en": "A payout deposit pays interest monthly or quarterly, according to your choice.",
                    "hi": "पे-आउट एफडी का ब्याज आपके चयन के अनुसार हर महीने या हर तिमाही में मिलता है।",
                    "hinglish": "Payout FD ka interest aapke choice ke hisaab se monthly ya quarterly milta hai.",
                }[language], [cite])])
    if re.search(r"\btransfer\b", query) and re.search(r"\binterest\b", query) and re.search(r"\blinked\b", query):
        for cite in citations:
            heading, _, body = cite.excerpt.partition("\n")
            if ("interest earned" in heading.casefold() and "linked Current or Savings account" in body
                    and "provided no OD facility is taken" in body and "pay-out or re-investment" in body):
                return _verified(connection, release, [({
                    "en": body.removesuffix(" See All"),
                    "hi": "एफडी पर ओवरड्राफ्ट सुविधा न ली हो तो अर्जित ब्याज, पे-आउट हो या पुनर्निवेश, लिंक किए गए चालू या बचत खाते में भेज सकते हैं।",
                    "hinglish": "Agar FD par OD facility nahi li hai, to earned interest, payout ya reinvestment, linked current ya savings account mein transfer kar sakte hain.",
                }[language], [cite])])
    return None


def answer_published_deposit(connection, release, original, plan, *, follows_renewal=False):
    query = normalize_banking_language(original).casefold()
    payout_table = "monthly payout" in query and bool(re.search(r"\b(?:nro|senior)\b", query))
    if (plan.policy_blocked or plan.intent not in {"information", "comparison"} or len(plan.products) > 1
            or _UNSUPPORTED.search(query) or (not _FAMILY.search(query) and not follows_renewal and not payout_table)):
        return None
    if plan.unknown_product_mention and plan.unknown_product_mention not in {"a term deposit", "term deposit", "fixed deposit"}:
        return None
    language = plan.language

    def documents(category):
        rows = scoped_snapshot_citations(connection, release, category)
        return [row.citation for row in rows if not plan.products or row.product in plan.products]

    faq = _faq_answer(connection, release, documents("faqs"), query, language, follows_renewal=follows_renewal)
    if faq or (not payout_table and not re.search(r"\b(?:interest|rate|rates)\b", query)):
        return faq
    citations = documents("fixed_deposits")
    rows = list(_rate_rows(citations))
    if not rows:
        return None
    if re.search(r"\b(?:effective date|kis date|applicable date|from what date)\b", query):
        dates = {row[3] for row in rows}
        if len(dates) == 1:
            label = {"en": "Published effective date", "hi": "प्रकाशित लागू तिथि",
                     "hinglish": "Published effective date"}[language]
            return _verified(connection, release, [(f"{label}: {dates.pop()}.", [rows[0][0]])])
        return None
    term = _SPAN.search(query)
    if not term:
        if re.search(r"\b(?:how much interest|my fd|my fixed deposit)\b", query):
            return clarify({
                "en": "What amount, tenure, customer category and payout or withdrawal option apply?",
                "hi": "जमा राशि, अवधि, ग्राहक वर्ग और ब्याज भुगतान या निकासी का विकल्प बताइए।",
                "hinglish": "Deposit amount, tenure, customer category aur payout ya withdrawal option batayein.",
            }[language], reason="missing_assessment_fields", language=language)
        return None
    if not re.search(r"\b(?:published|table)\b|प्रकाशित|तालिका", query):
        return None
    senior = bool(re.search(r"\bsenior\b", query))
    retail = bool(re.search(r"\b(?:domestic|standard|retail)\b", query))
    monthly = "monthly" in query and "payout" in query
    non_callable = bool(re.search(r"\bnon[ -]callable\b", query))
    if monthly and non_callable or (non_callable and senior):
        return None
    segments = ["monthly"] if monthly else ["non-callable"] if non_callable else [
        *(["retail"] if retail else []), *(["senior"] if senior else []),
    ]
    if not segments or re.search(r"\b(?:nre|nro)\b", query) and not monthly:
        return None
    selected = [row for row in rows if row[1] in segments and row[2] == term.groups()]
    if len(selected) != len(segments) or len({row[3] for row in selected}) != 1:
        return None
    quotes = []
    records = []
    for cite, segment, span, date, rates in selected:
        scope = cite.excerpt.splitlines()[0]
        label = {"retail": "Domestic retail", "senior": "Resident senior", "monthly": "Monthly payout",
                 "non-callable": "Non-callable retail"}[segment]
        if segment == "non-callable":
            # This is a quotation of the advertised band, not a personalised rate.
            quotes.append((f"Published table row: {cite.excerpt}", [cite]))
            continue
        maximum = re.search(r"less than INR (\d+) Crores?", scope, re.I)
        if not maximum or (segment == "monthly" and len(rates) != 2) or (segment != "monthly" and len(rates) != 1):
            return None
        tenure = re.split(r"\s*\|\s*", cite.excerpt.splitlines()[2])[0].removeprefix("Tenures: ")
        age_source = next((c for c in citations if c.source_version == cite.source_version and _SENIOR_AGE.search(c.excerpt)), None)
        relationship = next((c for c in citations if c.source_version == cite.source_version and _SENIOR.search(c.excerpt)), None)
        supporting = [cite]
        scope_note = ""
        if segment in {"senior", "monthly"}:
            if not age_source or (segment == "senior" and not relationship):
                return None
            age = _SENIOR_AGE.search(age_source.excerpt)[1]
            supporting.append(age_source)
            scope_note = {
                "en": f" The senior rate requires a resident Indian individual aged {age} or older.",
                "hi": f" वरिष्ठ दर भारत में निवासी भारतीय व्यक्ति (आयु {age} वर्ष या अधिक) पर लागू है।",
                "hinglish": f" Senior rate ke liye resident Indian individual ki age {age} ya usse zyada honi chahiye.",
            }[language]
            if segment == "senior":
                supporting.append(relationship)
                scope_note += {"en": " An existing banking relationship is required.",
                               "hi": " बैंक से मौजूदा संबंध भी आवश्यक है।",
                               "hinglish": " Existing banking relationship bhi zaroori hai."}[language]
        if segment == "monthly":
            amount = f"Resident/NRO {rates[0]}% p.a.; eligible senior {rates[1]}% p.a."
        else:
            amount = f"{rates[0]}% p.a."
        text = {
            "en": f"{label}: {amount} For {tenure}, below INR {maximum[1]} crore, effective {date}.{scope_note}",
            "hi": f"{label}: {amount} अवधि {tenure}, ₹{maximum[1]} करोड़ से कम, {date} से लागू।{scope_note}",
            "hinglish": f"{label} ka published rate: {amount} Tenure {tenure}, INR {maximum[1]} crore se kam, {date} se effective.{scope_note}",
        }[language]
        quotes.append((text, supporting))
        records.append((segment, rates[0], maximum[1], supporting))
    if len(records) == 2 and {rec[0] for rec in records} == {"retail", "senior"}:
        if records[0][2] != records[1][2]:
            return None
        diff = abs(records[0][1] - records[1][1])
        diff_label = {
            "en": f"Published rate difference: {diff:.2f} percentage points.",
            "hi": f"प्रकाशित दर अंतर: {diff:.2f} प्रतिशत अंक।",
            "hinglish": f"Published rate difference: {diff:.2f} percentage points.",
        }[language]
        quotes.append((diff_label, records[0][3] + records[1][3]))
    return _verified(connection, release, quotes)
