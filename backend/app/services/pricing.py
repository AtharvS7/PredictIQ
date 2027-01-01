"""Versioned planning prices in USD. Task rates are engineering costs."""
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.budget import BudgetRequest, Name, calculate_budget

Percent = Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]
Money = Annotated[Decimal, Field(ge=0, le=1000000000, decimal_places=2)]


class Terms(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    licences_usd: Money = Decimal(0)
    infrastructure_usd: Money = Decimal(0)
    support_usd: Money = Decimal(0)
    overhead_pct: Percent = Decimal(0)
    margin_pct: Percent = Field(Decimal(0), lt=100)
    discount_pct: Percent = Decimal(0)
    tax_pct: Percent = Decimal(0)


class Milestone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    percent: Percent = Field(gt=0)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: Name
    client: Name
    valid_until: date
    assumptions: list[Name] = Field(max_length=50)
    exclusions: list[Name] = Field(max_length=50)
    milestones: list[Milestone] = Field(min_length=1, max_length=30)
    terms: Terms
    budget_id: UUID | None = None
    estimate_id: UUID | None = None
    previous_version: int = Field(0, ge=0, lt=2147483647)

    @model_validator(mode="after")
    def valid_plan(self):
        if bool(self.estimate_id) == bool(self.budget_id):
            raise ValueError("Choose one saved budget or estimate")
        if sum(m.percent for m in self.milestones) != 100:
            raise ValueError("Milestone shares must sum to 100")
        if self.valid_until < datetime.now(timezone.utc).date():
            raise ValueError("Proposal already expired")
        return self


def cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def price(labour: Decimal, terms: Terms, milestones: list[Milestone]) -> dict:
    """Contingency is already in budget labour. Apply overhead only to labour."""
    overhead = cents(labour * terms.overhead_pct / 100)
    cost = labour + overhead + terms.licences_usd + terms.infrastructure_usd + terms.support_usd
    list_price = cents(cost * 100 / (100 - terms.margin_pct))
    discount = cents(list_price * terms.discount_pct / 100)
    net = list_price - discount
    tax = cents(net * terms.tax_pct / 100)
    total = net + tax
    billing = []
    share = previous = Decimal(0)
    for milestone in milestones:
        share += milestone.percent
        cumulative = cents(total * share / 100)
        billing.append({"name": milestone.name, "amount_usd": str(cumulative - previous)})
        previous = cumulative
    return {
        "labour_usd": str(labour), "overhead_usd": str(overhead),
        "engineering_cost_usd": str(cost), "list_usd": str(list_price),
        "discount_usd": str(discount), "net_usd": str(net),
        "profit_usd": str(net - cost), "tax_usd": str(tax), "total_usd": str(total),
        "realised_margin_pct": str(cents((net - cost) * 100 / net)) if net else None,
        "billing": billing,
    }


def budget_prices(budget: BudgetRequest, terms: Terms, milestones: list[Milestone]) -> dict:
    totals = calculate_budget(budget)
    return {key: price(getattr(totals, key + "_cost_usd"), terms, milestones)
            for key in ("low", "likely", "high")}
