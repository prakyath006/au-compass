import re
from datetime import date

from app.banking import Definition, Expr, Scope, Value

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
_MONEY = re.compile(r"(?:INR\s*|₹\s*)(\d{1,3}(?:,\d\d\d)+|\d+)(\.\d{1,2})?", re.IGNORECASE)
_AGE = re.compile(r"(\d{1,3})\s+years?", re.IGNORECASE)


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
