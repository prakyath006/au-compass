import re
from datetime import date

from app.banking import Definition, Expr, RateWindow, Scope, Tenor, Value

_COLUMNS = {
    "minimum age": "age",
    "age floor": "age",
    "minimum monthly balance": "monthly_balance",
    "monthly average balance floor": "monthly_balance",
    "alternative fixed deposit": "fixed_deposit",
    "deposit alternative": "fixed_deposit",
    "exception": "exception",
    "waiver": "exception",
    "branch type": "branch",
    "channel": "channel",
    "application channel": "channel",
    "customer type": "customer_category",
}
_MONEY = re.compile(r"(?:INR\s*|₹\s*)(\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d+)(\.\d{1,2})?", re.IGNORECASE)
_AGE = re.compile(r"(\d{1,3})\s+years?", re.IGNORECASE)
_BALANCE_OPTIONS = re.compile(
    r"(Urban|Rural|Core) Branches\s*:\s*Average Monthly Balance of (.+?) or Fixed Deposit of (.+)",
    re.IGNORECASE,
)
_CARD_FEES = re.compile(
    r"Lifetime free Credit Card with No Joining or Annual Fee\."
    r"(?: Click here to view Key Fact Statement)?(?:\nTry saying something)?",
    re.IGNORECASE,
)
_RATE_COLUMNS = {
    "tenure range", "deposit amount range", "withdrawal variant", "payout frequency",
    "customer segment", "interest rate (per annum)",
}


def tenor(text):
    match = re.fullmatch(r"(\d{1,3}) months?(?: (\d{1,2}) days?)?", text, re.IGNORECASE)
    return Tenor(months=int(match[1]), days=int(match[2] or 0)) if match else None


def bounds(text, parse):
    match = re.fullmatch(r"(.+?) to (less than )?(.+)", text, re.IGNORECASE)
    if match and (lower := parse(match[1])) is not None and (upper := parse(match[3])) is not None:
        return lower, upper, bool(match[2])
    return None


def rate_definition(section, effective):
    headers = [header.casefold() for header in section.get("headers", [])]
    cells = section.get("cells", [])
    if section.get("kind") != "table-row" or not effective or len(headers) != len(cells):
        return None
    if len(headers) != len(_RATE_COLUMNS) or set(headers) != _RATE_COLUMNS:
        return None
    labels = dict(zip(headers, cells, strict=True))
    variant, payout, segment_label = (labels[key].casefold() for key in ("withdrawal variant", "payout frequency", "customer segment"))
    if variant not in {"callable", "non-callable"} or payout not in {"standard", "monthly"}:
        return None
    senior_age = None
    if segment_label == "resident indian individual, standard":
        segment = "resident standard"
    elif match := re.fullmatch(
        r"resident indian individual, senior age (\d{1,3}) or above, with existing relationship", segment_label
    ):
        segment, senior_age = "resident senior with existing relationship", int(match[1])
    else:
        return None
    terms = bounds(labels["tenure range"], tenor)
    principal = bounds(labels["deposit amount range"], money)
    percentage = re.fullmatch(r"(\d{1,3}(?:\.\d{1,4})?)%", labels["interest rate (per annum)"])
    if not terms or not principal or not percentage:
        return None
    return Definition(
        kind="interest", effective_date=effective,
        value=Value(unit="percent_per_year", amount=percentage[1]),
        rate_window=RateWindow(
            min_tenor=terms[0], max_tenor=terms[1], max_tenor_exclusive=terms[2],
            min_principal=principal[0], max_principal=principal[1], max_principal_exclusive=principal[2],
            deposit_variant=variant, payout=payout, segment=segment, senior_min_age=senior_age,
        ),
    )


def money(value):
    matched = _MONEY.fullmatch(value)
    return matched[1].replace(",", "") + (matched[2] or "") if matched else None


def table_definitions(section: dict, effective: date | None) -> list[Definition]:
    if section.get("kind") != "table-row":
        return []
    headers = section.get("headers", [])
    cells = section.get("cells", [])
    fields = [_COLUMNS.get(header.casefold()) for header in headers]
    if not fields or None in fields or len(set(fields)) != len(fields) or len(fields) != len(cells):
        return []
    terms = dict(zip(fields, cells, strict=True))
    scope = Scope.model_validate({key: terms.pop(key).lower() for key in Scope.model_fields if key in terms})
    if set(terms) == {"monthly_balance"} and (balance := money(terms["monthly_balance"])):
        return [
            Definition(
                kind="balance", scope=scope, effective_date=effective, value=Value(unit="INR", amount=balance)
            )
        ]
    # All four labelled columns must be understood. An extra or unknown qualifier requires review.
    if set(terms) != {"age", "monthly_balance", "fixed_deposit", "exception"}:
        return []
    age = _AGE.fullmatch(terms["age"])
    balance = money(terms["monthly_balance"])
    deposit = money(terms["fixed_deposit"])
    waived = re.fullmatch(
        r"(salary|senior) customers exempt from balance or deposit", terms["exception"], re.IGNORECASE
    )
    if not (age and balance and deposit and waived):
        return []
    rule = Expr(
        op="and",
        args=[
            Expr(op="gte", field="age", value=age[1]),
            Expr(
                op="or",
                args=[
                    Expr(op="gte", field="monthly_balance", value=balance),
                    Expr(op="gte", field="fixed_deposit", value=deposit),
                    Expr(op="eq", field="customer_category", value=waived[1].lower()),
                ],
            ),
        ],
    )
    return [Definition(kind="eligibility", scope=scope, effective_date=effective, rule=rule)]


def source_section(row):
    return next(
        (section for section in row["snapshot"]["sections"] if section["locator"] == row["locator"]), {}
    )


def rule_category(row):
    snapshot = row["snapshot"]
    return snapshot.get("category") or (
        "card" if row.get("corpus") == "approved" and snapshot.get("capture_method") == "supplied_snapshot"
        and snapshot.get("inventory_category") == "credit_cards" else None
    )


def evidence_definitions(row) -> list[Definition]:
    section = source_section(row)
    if rule_category(row) == "deposit" and (rate := rate_definition(section, row["effective_date"])):
        return [rate]
    if definitions := table_definitions(section, row["effective_date"]):
        return definitions
    headings = section.get("headings") or [""]
    body = row["body"]
    if rule_category(row) == "card" and headings[-1].casefold() == "fees & charges" and _CARD_FEES.fullmatch(body):
        return [
            Definition(kind=kind, effective_date=row["effective_date"], value=Value(unit="INR", amount=0))
            for kind in ("joining_fee", "annual_fee")
        ]
    if rule_category(row) != "savings" or headings[-1].casefold() != "eligibility":
        return []
    lines = body.splitlines()
    if (len(lines) < 5 or lines[0] != "To be eligible for this program, you must maintain an Average Monthly Balance (AMB) as below:"
            or lines[-2] != "Be a citizen of India"
            or not (minimum_age := re.fullmatch(r"Be (\d{1,3}) years of age or above", lines[-1]))):
        return []
    definitions = []
    branches = set()
    for line in lines[1:-2]:
        matched = _BALANCE_OPTIONS.fullmatch(line)
        if not matched:
            return []
        branch, balance_text, deposit_text = matched.groups()
        branch = branch.casefold()
        balance, deposit = money(balance_text), money(deposit_text)
        if branch in branches or balance is None or deposit is None:
            return []
        branches.add(branch)
        definitions.append(Definition(
            kind="eligibility", scope=Scope(branch=branch), effective_date=row["effective_date"],
            rule=Expr(op="and", args=[
                Expr(op="eq", field="indian_citizen", value=True),
                Expr(op="gte", field="age", value=minimum_age[1]),
                Expr(op="or", args=[
                    Expr(op="gte", field="monthly_balance", value=balance),
                    Expr(op="gte", field="fixed_deposit", value=deposit),
                ]),
            ]),
        ))
    return definitions
