from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from operator import eq, ge, gt, le, lt, ne
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

Money = Annotated[Decimal, Field(ge=0, le=10_000_000, max_digits=10, decimal_places=2)]
Rate = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)]
DepositAmount = Annotated[Decimal, Field(ge=0, le=1_000_000_000, max_digits=12, decimal_places=2)]
DepositVariant = Literal["callable", "non-callable"]
Payout = Literal["standard", "monthly"]
Branch = Literal["urban", "rural", "core"]
Channel = Literal["online", "branch"]
Category = Literal["standard", "salary", "senior"]
FieldName = Literal[
    "age", "monthly_balance", "fixed_deposit", "existing_customer", "branch", "channel", "customer_category",
    "indian_citizen"
]
Kind = Literal["eligibility", "fee", "balance", "interest", "benefit", "channel", "policy", "joining_fee", "annual_fee"]
_DECIMAL_FIELDS = {"age", "monthly_balance", "fixed_deposit"}
_CHOICES = {
    "branch": {"urban", "rural", "core"},
    "channel": {"online", "branch"},
    "customer_category": {"standard", "salary", "senior"},
}
_OPS = {"eq": eq, "ne": ne, "gte": ge, "gt": gt, "lte": le, "lt": lt}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)


class Tenor(Model):
    months: Annotated[int, Field(strict=True, ge=0, le=120)]
    days: Annotated[int, Field(strict=True, ge=0, le=27)] = 0

    def key(self) -> tuple[int, int]:
        return self.months, self.days


class Assessment(Model):
    age: Annotated[int, Field(strict=True, ge=0, le=120)] | None = None
    monthly_balance: Money | None = None
    fixed_deposit: Money | None = None
    existing_customer: StrictBool | None = None
    indian_citizen: StrictBool | None = None
    resident_indian_individual: StrictBool | None = None
    deposit_principal: DepositAmount | None = None
    tenor: Tenor | None = None
    deposit_variant: DepositVariant | None = None
    payout: Payout | None = None
    branch: Branch | None = None
    channel: Channel | None = None
    customer_category: Category | None = None
    max_minimum_balance: Money | None = None
    required_benefit: Literal["digital statements", "paper statements", "branch assistance"] | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_money(cls, values):
        if isinstance(values, dict) and any(
            isinstance(values.get(key), bool)
            for key in ("monthly_balance", "fixed_deposit", "max_minimum_balance", "deposit_principal")
        ):
            raise ValueError("Money must be numeric")
        return values


class Scope(Model):
    branch: Branch | None = None
    channel: Channel | None = None
    customer_category: Category | None = None


class Expr(Model):
    op: Literal["and", "or", "not", "eq", "ne", "gte", "gt", "lte", "lt", "in", "unknown"]
    field: FieldName | None = None
    value: StrictBool | str | Decimal | list[str] | None = None
    args: list["Expr"] = Field(default_factory=list, max_length=8)

    @model_validator(mode="before")
    @classmethod
    def bound_tree(cls, value):
        pending = [(value, 1)]
        seen = 0
        while pending:
            node, depth = pending.pop()
            seen += 1
            if depth > 5 or seen > 24:
                raise ValueError("Rule exceeds structural limits")
            if isinstance(node, dict) and isinstance(node.get("args"), list):
                pending.extend((child, depth + 1) for child in node["args"])
        return value

    @model_validator(mode="after")
    def validate_operands(self):
        if self.op in {"and", "or", "not", "unknown"}:
            permitted = {"and": range(2, 9), "or": range(2, 9), "not": range(1, 2), "unknown": range(1)}
            if self.field is None and self.value is None and len(self.args) in permitted[self.op]:
                return self
            raise ValueError("Invalid boolean expression")
        if not self.field or self.args or self.value is None:
            raise ValueError("Comparison requires a field and value")
        if self.field in _DECIMAL_FIELDS:
            if self.op == "in" or isinstance(self.value, (bool, list)):
                raise ValueError("Invalid numeric comparison")
            from pydantic import TypeAdapter

            number = TypeAdapter(Money).validate_python(self.value)
            if self.field == "age" and (number > 120 or number != number.to_integral_value()):
                raise ValueError("Invalid age threshold")
            object.__setattr__(self, "value", number)
        elif self.field in {"existing_customer", "indian_citizen"}:
            if self.op not in {"eq", "ne"} or not isinstance(self.value, bool):
                raise ValueError("Invalid boolean comparison")
        else:
            choices = _CHOICES[self.field]
            if (
                self.op == "in"
                and isinstance(self.value, list)
                and self.value
                and choices.issuperset(self.value)
            ):
                return self
            if self.op not in {"eq", "ne"} or not isinstance(self.value, str) or self.value not in choices:
                raise ValueError("Invalid enumerated comparison")
        return self


class Fee(Model):
    threshold: Money
    percent: Rate
    cap: Money
    exception: Expr | None = None


class Value(Model):
    state: Literal["known", "unknown", "not_applicable"] = "known"
    unit: Literal["INR", "percent_per_year", "text", "channel"]
    amount: Money | Rate | None = None
    text: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def validate_value(self):
        if self.state != "known":
            if self.amount is None and self.text is None:
                return self
        elif self.unit in {"INR", "percent_per_year"}:
            if (
                self.amount is not None
                and self.text is None
                and (
                    self.amount == self.amount.quantize(Decimal("0.01"))
                    if self.unit == "INR"
                    else self.amount <= 100
                )
            ):
                return self
        elif (
            self.amount is None and self.text and (self.unit != "channel" or self.text in _CHOICES["channel"])
        ):
            return self
        raise ValueError("Invalid typed fact value")


class RateWindow(Model):
    min_tenor: Tenor
    max_tenor: Tenor
    max_tenor_exclusive: bool = False
    min_principal: DepositAmount
    max_principal: DepositAmount
    max_principal_exclusive: bool = False
    deposit_variant: DepositVariant
    payout: Payout
    segment: Literal["resident standard", "resident senior with existing relationship"]
    senior_min_age: Annotated[int, Field(strict=True, ge=0, le=120)] | None = None

    @model_validator(mode="after")
    def ordered_bounds(self):
        first, last = self.min_tenor.key(), self.max_tenor.key()
        if (first > last or (first == last and self.max_tenor_exclusive)
                or self.min_principal > self.max_principal
                or (self.min_principal == self.max_principal and self.max_principal_exclusive)):
            raise ValueError("Invalid rate window bounds")
        if (self.segment == "resident senior with existing relationship") != (self.senior_min_age is not None):
            raise ValueError("The senior rate requires an explicit age threshold")
        return self


class Definition(Model):
    kind: Kind
    scope: Scope = Scope()
    effective_date: date | None = None
    value: Value | None = None
    rule: Expr | None = None
    fee: Fee | None = None
    rate_window: RateWindow | None = None

    @model_validator(mode="after")
    def validate_kind(self):
        if self.rate_window and (self.kind != "interest" or self.effective_date is None):
            raise ValueError("A conditional rate requires a dated interest definition")
        unit = {
            "balance": "INR",
            "interest": "percent_per_year",
            "benefit": "text",
            "channel": "channel",
            "policy": "text",
            "joining_fee": "INR",
            "annual_fee": "INR",
        }
        if self.kind == "eligibility" and self.rule and self.value is None and self.fee is None:
            return self
        if self.kind == "fee" and self.fee and self.value is None and self.rule is None:
            return self
        if (
            self.kind in unit
            and self.value
            and self.value.unit == unit[self.kind]
            and self.rule is None
            and self.fee is None
        ):
            return self
        raise ValueError("Definition type does not match its value")


class Candidate(Model):
    product: str = Field(pattern=r"^[a-z][a-z0-9 &'-]{2,79}$")
    category: Literal["savings", "current", "deposit", "card"]
    source_url: str = Field(max_length=2048)
    locator: str = Field(min_length=1, max_length=350)
    definition: Definition
    extraction: Literal["synthetic-candidate", "deterministic", "structured-model"]
    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    quote: str | None = Field(default=None, max_length=7500)


class Truth(StrEnum):
    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"


class Condition(Model):
    field: FieldName
    operator: str
    expected: str
    outcome: Truth


class Execution(Model):
    rule_id: str
    product: str
    kind: Literal["eligibility", "fee"]
    knowledge_release: str
    evidence_ids: list[str]
    applicable: Truth
    conditions: list[Condition]
    provided: dict[str, str | int | bool]
    missing: list[str]
    outcome: Truth
    amount: Decimal | None = None
    currency: Literal["INR"] | None = None


def conjunction(values: list[Truth]) -> Truth:
    return Truth.FALSE if Truth.FALSE in values else Truth.UNKNOWN if Truth.UNKNOWN in values else Truth.TRUE


def disjunction(values: list[Truth]) -> Truth:
    return Truth.TRUE if Truth.TRUE in values else Truth.UNKNOWN if Truth.UNKNOWN in values else Truth.FALSE


def evaluate(
    expr: Expr, values: Assessment, trace: list[Condition], missing: set[str] | None = None
) -> Truth:
    if expr.op in {"and", "or", "not", "unknown"}:
        child_missing: set[str] = set()
        outcomes = [evaluate(child, values, trace, child_missing) for child in expr.args]
        if expr.op == "and":
            result = conjunction(outcomes)
        elif expr.op == "or":
            result = disjunction(outcomes)
        elif expr.op == "unknown" or outcomes[0] == Truth.UNKNOWN:
            result = Truth.UNKNOWN
        else:
            result = Truth.FALSE if outcomes[0] == Truth.TRUE else Truth.TRUE
        if result == Truth.UNKNOWN and missing is not None:
            missing.update(child_missing)
        return result
    received = getattr(values, expr.field)
    if received is None:
        outcome = Truth.UNKNOWN
        if missing is not None:
            missing.add(expr.field)
    else:
        matched = received in expr.value if expr.op == "in" else _OPS[expr.op](received, expr.value)
        outcome = Truth.TRUE if matched else Truth.FALSE
    trace.append(Condition(field=expr.field, operator=expr.op, expected=str(expr.value), outcome=outcome))
    return outcome


def applicability(scope: Scope, values: Assessment, trace: list[Condition]) -> Truth:
    return conjunction(
        [
            evaluate(Expr(op="eq", field=field, value=expected), values, trace)
            for field, expected in scope.model_dump(exclude_none=True).items()
        ]
    )


def definition_applicability(definition: Definition, values: Assessment) -> Truth:
    scoped = applicability(definition.scope, values, [])
    window = definition.rate_window
    if window is None or scoped == Truth.FALSE:
        return scoped

    def compare(actual, expected):
        return Truth.UNKNOWN if actual is None else Truth.TRUE if actual == expected else Truth.FALSE

    def in_range(actual, lower, upper, exclusive):
        if actual is None:
            return Truth.UNKNOWN
        return Truth.TRUE if lower <= actual and (actual < upper if exclusive else actual <= upper) else Truth.FALSE

    senior = window.segment == "resident senior with existing relationship"
    return conjunction([
        scoped,
        compare(values.deposit_variant, window.deposit_variant),
        compare(values.payout, window.payout),
        compare(values.resident_indian_individual, True),
        compare(values.customer_category, "senior" if senior else "standard"),
        in_range(values.tenor.key() if values.tenor else None, window.min_tenor.key(), window.max_tenor.key(),
                 window.max_tenor_exclusive),
        in_range(values.deposit_principal, window.min_principal, window.max_principal, window.max_principal_exclusive),
        *([compare(values.existing_customer, True), in_range(values.age, window.senior_min_age, 120, False)]
          if senior else []),
    ])


def execute(
    rule_id: str, product: str, definition: Definition, values: Assessment, release: str, evidence: str
) -> Execution:
    trace: list[Condition] = []
    applicable = applicability(definition.scope, values, trace)
    needed = {step.field for step in trace if step.outcome == Truth.UNKNOWN}
    amount = None
    outcome = Truth.UNKNOWN
    if applicable == Truth.TRUE and definition.rule:
        outcome = evaluate(definition.rule, values, trace, needed)
    if applicable == Truth.TRUE and definition.fee:
        fee = definition.fee
        below = evaluate(Expr(op="lt", field="monthly_balance", value=fee.threshold), values, trace, needed)
        if below == Truth.FALSE:
            outcome, amount = Truth.TRUE, Decimal("0.00")
        else:
            exempt = evaluate(fee.exception, values, trace, needed) if fee.exception else Truth.FALSE
            if exempt == Truth.TRUE:
                outcome, amount = Truth.TRUE, Decimal("0.00")
            elif below == Truth.TRUE and exempt == Truth.FALSE:
                outcome = Truth.TRUE
                amount = min(fee.cap, (fee.threshold - values.monthly_balance) * fee.percent / 100).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
    unknown = sorted(needed) if outcome == Truth.UNKNOWN else []
    observed = values.model_dump(mode="json", include={step.field for step in trace}, exclude_none=True)
    return Execution(
        rule_id=rule_id,
        product=product,
        kind=definition.kind,
        knowledge_release=release,
        evidence_ids=[evidence],
        applicable=applicable,
        conditions=trace,
        provided=observed,
        missing=unknown,
        outcome=outcome,
        amount=amount,
        currency="INR" if amount is not None else None,
    )
