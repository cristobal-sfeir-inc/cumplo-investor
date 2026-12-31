import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

# NOTE: Must be set before the application is imported
os.environ.setdefault("IS_TESTING", "1")
os.environ.setdefault("CUMPLO_BASE_URL", "https://example.com/simulador")

import pytest
from cumplo_common.models import FundingRequest, Holding, Holdings

from cumplo_investor.business.evaluation import Evaluation
from cumplo_investor.business.service import InvestingService
from cumplo_investor.models import Decision, Limits, Mode, Order, Person, RealOrder, Rule
from cumplo_investor.ports import Evaluate

NOW = datetime(2027, 1, 6, 15, tzinfo=UTC)  # NOTE: Wednesday at noon in Chile
USER = "01HZZZZZZZZZZZZZZZZZZZZZZZ"
PLENTY = 1_000_000_000


def build(
    id_: int = 1,
    remaining: int = 10_000_000,
    fee: int = 0,
    payer: str | None = None,
    profit: int = 50_000,
    **changes: Any,
) -> FundingRequest:
    """Build an opportunity."""
    empty = {"amount": 0, "count": 0}
    portfolio = dict.fromkeys(("cured", "active", "overdue", "on_time", "delinquent"), empty)
    payment = {
        "amount": 1_000_000 + profit,
        "capital": 1_000_000,
        "exit_fee": 0,
        "interest": profit,
        "date": "2027-06-01",
    }
    return FundingRequest.model_validate({
        "id": id_, "amount": 20_000_000, "irr": 12.5, "due_date": "2027-06-01", "raised_amount": 20_000_000 - remaining,
        "maximum_investment": remaining, "investors": 3, "raised_percentage": 0.5, "credit_type": "FACTORING",
        "simulation": {
            "exit_fee": 0, "upfront_fee": fee, "net_returns": 50_000, "capital": 1_000_000, "installments": [payment],
        },
        "duration": {"unit": "DAY", "value": 148}, "currency": "CLP",
        "borrower": {"name": f"Company {id_}", "portfolio": portfolio},
        "debtors": [{"share": 100, "name": payer, "portfolio": portfolio}] if payer is not None else [],
        **changes,
    })  # fmt: skip


def rule(**changes: Any) -> Rule:
    """Build a rule that accepts everything with some return."""
    values = {"name": "R", "filter": {"minimum_monthly_net_return": 0.001}, "amount": 200_000, "expires_in_minutes": 60}
    return Rule.model_validate(values | {"from_hour": 0, "to_hour": 24} | changes)


def limits(**changes: int | None) -> Limits:
    """Build limits that allow everything, except for the changes."""
    return Limits.model_validate(dict.fromkeys(Limits.model_fields, PLENTY) | {"minimum_cash": 0} | changes)


def person(*rules: Rule, mode: Mode = Mode.DRY_RUN, bounds: dict[str, int | None] | None = None) -> Person:
    """Build somebody who turned it on."""
    return Person(mode=mode, rules=list(rules) or [rule()], limits=limits(**bounds or {}))


def holdings(*investments: Holding, balance: int = PLENTY, **changes: Any) -> Holdings:
    """Build an up to date portfolio."""
    values = {"as_of": NOW, "reconciled": True, "balance": balance, "investments": list(investments)}
    return Holdings.model_validate(values | changes)


class MemoryStore:
    """Store kept in memory, for one person."""

    def __init__(self) -> None:
        self.person, self.holdings = Person(), holdings()
        self.orders: list[Order] = []
        self.decisions: dict[int, Decision] = {}
        self.real_orders: dict[int, RealOrder] = {}
        self.considered_at: datetime | None = NOW

    def list_active(self) -> list[str]:
        return [] if self.person.mode is Mode.OFF else [USER]

    def get_person(self, id_user: str) -> Person:
        return self.person

    def update_person(self, id_user: str, change: Callable[[Person], Person]) -> Person:
        self.person = change(self.person)
        return self.person

    def get_holdings(self, id_user: str) -> Holdings | None:
        return self.holdings

    def save_holdings(self, id_user: str, holdings: Holdings) -> None:
        self.holdings = holdings

    def get_orders(self, id_user: str) -> list[Order]:
        return list(self.orders)

    def place(self, id_user: str, evaluate: Evaluate) -> Evaluation:
        if self.person.mode is Mode.AUTOMATIC:
            result = evaluate(self.person, self.holdings, list(self.real_orders.values()))
            if result.order:
                assert isinstance(result.order, RealOrder)
                self.real_orders[result.order.id_funding_request] = result.order
            return result
        result = evaluate(self.person, self.holdings, self.orders)
        self.orders += [result.order] if result.order else []
        return result

    def get_real_orders(self, id_user: str) -> list[RealOrder]:
        return list(self.real_orders.values())

    def update_real_order(self, id_user: str, id_order: int, change: Callable[[RealOrder], RealOrder]) -> None:
        if id_order in self.real_orders:
            self.real_orders[id_order] = change(self.real_orders[id_order])

    def get_considered_at(self, id_user: str) -> datetime | None:
        return self.considered_at

    def save_considered_at(self, id_user: str, at: datetime) -> None:
        self.considered_at = at

    def get_decisions(self, id_user: str) -> list[Decision]:
        return list(self.decisions.values())

    def save_decisions(self, id_user: str, decisions: list[Decision]) -> None:
        self.decisions |= {x.id_funding_request: x for x in decisions}


class Clock:
    """Time that only advances when it's told to."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: int) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def dispatcher() -> MagicMock:
    return MagicMock()


@pytest.fixture
def service(store: MemoryStore, dispatcher: MagicMock, clock: Clock) -> InvestingService:
    return InvestingService(store, dispatcher, clock)
