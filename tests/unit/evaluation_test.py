import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cumplo_common.models import FundingRequest, Holding, Holdings
from pydantic import ValidationError

from cumplo_investor.business.evaluation import Evaluation, evaluate, normalize, plan_orders
from cumplo_investor.models import Limits, Mode, Order, Person
from tests.conftest import NOW, build, holdings, limits, person, rule

A = 200_000  # NOTE: What the rule of the tests invests


def decide(
    who: Person, request: FundingRequest | None = None, has: Holdings | None = None, orders: list[Order] | None = None
) -> Evaluation:
    return evaluate(request or build(), who, has or holdings(), orders or [], NOW)


def order(id_: int, days_ago: float = 0, amount: int = A, **changes: Any) -> Order:
    result = evaluate(build(id_, **changes), person(rule(amount=amount)), holdings(), [], NOW).order
    assert result
    at = NOW - timedelta(days=days_ago)
    return result.model_copy(update={"created_at": at, "expires_at": at + timedelta(hours=1)})


def hold(id_: int, borrower: str, capital: int, payer: str | None = None) -> Holding:
    return Holding(id_funding_request=id_, borrower=borrower, payer=payer, capital=capital)


def test_order() -> None:
    """Should round the entry fee up, and keep the conditions."""
    result = decide(person(), build(fee=3_001, payer="Payer"))
    assert result.order
    assert not result.reasons
    assert (result.order.amount, result.order.entry_fee) == (A, 601)
    assert result.order.expires_at == NOW + timedelta(hours=1)
    assert (result.order.terms.borrower, result.order.terms.payers) == ("Company 1", ["Payer"])


@pytest.mark.parametrize("name", Limits.model_fields)
def test_each_missing_limit_blocks(name: str) -> None:
    """Should do nothing unless every limit is set."""
    result = decide(person(bounds={name: None}))
    assert result.order is None
    assert result.reasons == [f"Missing limits: {name}"]


def test_nothing_is_chosen_by_default() -> None:
    """Should be off, and need rules."""
    assert decide(Person()).reasons == ["Investing is off"]
    assert decide(person(mode=Mode.OFF)).order is None
    assert decide(Person(mode=Mode.DRY_RUN, limits=limits())).reasons == ["There are no rules"]


@pytest.mark.parametrize("filter_", [{}, {"name": "x"}, {"ignore_dicom": True}])
def test_rule_without_conditions(filter_: dict) -> None:
    """Should refuse a filter that accepts everything."""
    with pytest.raises(ValidationError):
        rule(filter=filter_)


def test_missing_portfolio() -> None:
    """Should never decide without knowing what somebody has."""
    assert evaluate(build(), person(), None, [], NOW).order is None
    assert decide(person(), has=holdings(as_of=NOW - timedelta(hours=2))).order
    assert decide(person(), has=holdings(as_of=NOW - timedelta(hours=2, seconds=1))).order is None
    assert decide(person(), has=holdings(reconciled=False)).order is None


@pytest.mark.parametrize(
    ("limit", "used", "orders", "has"),
    [
        ("per_order", 0, [], []),
        ("per_day", A, [order(2), order(3, days_ago=1)], []),
        ("per_week", 2 * A, [order(2), order(3, days_ago=2), order(4, days_ago=3)], []),
        ("per_month", 3 * A, [order(2), order(3, days_ago=2), order(4, days_ago=5), order(5, days_ago=6)], []),
        ("total_invested", A + 70_000, [order(2, days_ago=90)], [hold(9, "X", 70_000)]),
        ("total_invested", 70_000, [order(9, days_ago=90)], [hold(9, "X", 70_000)]),  # NOTE: Never counted twice
        ("per_borrower", 70_000, [order(2)], [hold(9, "COMPAÑY 1", 70_000), hold(8, "X", 5)]),
        ("per_payer", 70_000, [order(2)], [hold(9, "Company 1", 70_000), hold(8, "Company 1", 5, "X")]),
        ("per_payer", 5, [], [hold(8, "Other", 5, "company-1")]),
    ],
)
def test_each_limit(limit: str, used: int, orders: list[Order], has: list[Holding]) -> None:
    """Should allow exactly the limit, and not one peso more."""
    for extra, allowed in ((1, True), (0, True), (-1, False)):
        result = decide(person(bounds={limit: used + A + extra}), has=holdings(*has), orders=orders)
        assert bool(result.order) is allowed
        assert result.reasons == ([] if allowed else [f"R: over the limit {limit}"])


def test_open_orders() -> None:
    """Should count only those that haven't expired."""
    orders = [order(2), order(3, days_ago=1)]
    assert decide(person(bounds={"open_orders": 2}), orders=orders).order
    assert decide(person(bounds={"open_orders": 1}), orders=orders).reasons == ["R: over the limit open_orders"]


def test_cash() -> None:
    """Should leave the minimum after the fee and what other orders already use."""
    request, orders, needed = build(fee=5_000), [order(2, fee=5_000)], 2 * (A + 1_000) + 50_000
    for balance, amount in ((needed, A), (needed - 1, A - 1_000)):
        result = decide(person(bounds={"minimum_cash": 50_000}), request, holdings(balance=balance), orders)
        assert result.order
        assert result.order.amount == amount


@pytest.mark.parametrize(
    ("balance", "remaining", "amount"),
    [
        (10_000_000, 10_000_000, 500_000),  # NOTE: The maximum
        (502_500, 10_000_000, 500_000),  # NOTE: Exactly the maximum and its fee
        (502_499, 10_000_000, 499_000),
        (300_000, 10_000_000, 298_000),
        (100_500, 10_000_000, 100_000),
        (100_499, 10_000_000, None),  # NOTE: The fee doesn't fit
        (0, 10_000_000, None),
        (-1, 10_000_000, None),
        (10_000_000, 350_000, 350_000),  # NOTE: What's left of the opportunity
        (10_000_000, 550_000, 450_000),  # NOTE: Cumplo requires leaving nothing or 100,000
        (10_000_000, 600_000, 500_000),
        (300_000, 350_000, 250_000),
        (10_000_000, 99_999, None),
    ],
)
def test_amount_adapts(balance: int, remaining: int, amount: int | None) -> None:
    """Should invest the maximum, or less if the balance or the opportunity has less."""
    result = decide(person(rule(amount=500_000)), build(fee=5_000, remaining=remaining), holdings(balance=balance))
    assert (result.order.amount if result.order else None) == amount
    assert bool(result.reasons) is (amount is None)


@pytest.mark.parametrize(
    ("amount", "remaining", "allowed"),
    [
        (100_000, 100_000, True),  # NOTE: The exact remainder
        (100_000, 199_999, False),
        (100_000, 200_000, True),
        (100_000, 99_999, False),
    ],
)
def test_amounts(amount: int, remaining: int, *, allowed: bool) -> None:
    """Should only accept what Cumplo does."""
    result = decide(person(rule(amount=amount)), build(remaining=remaining))
    assert bool(result.order) is allowed


def test_amount_under_the_minimum() -> None:
    """Should refuse the rule."""
    with pytest.raises(ValidationError):
        rule(amount=99_999)


def test_already_invested() -> None:
    """Should never choose the same opportunity twice."""
    assert decide(person(), has=holdings(hold(1, "X", 5))).reasons == ["Already invested in it"]
    assert decide(person(), orders=[order(1, days_ago=100)]).reasons == ["There's already an order"]
    assert decide(person(), build(currency="USD")).order is None


def test_unknown_companies() -> None:
    """Should skip an opportunity if it isn't known who asks for it or who pays."""
    assert decide(person(), build(payer="")).order is None
    request = build()
    request.borrower.name = None
    assert decide(person(), request).order is None


def test_rules_in_order() -> None:
    """Should use the first one that allows it, and explain the rest otherwise."""
    strict, off = rule(name="Strict", filter={"minimum_monthly_net_return": 0.5}), rule(name="Off", enabled=False)
    result = decide(person(strict, off, rule(name="Easy")))
    assert result.order
    assert result.order.rule == "Easy"
    assert decide(person(strict, off)).reasons == ["Strict: the filter doesn't match", "Off: it's disabled"]


@pytest.mark.parametrize(
    ("now", "allowed"),
    [
        (datetime(2027, 1, 6, 12, 0, tzinfo=UTC), True),
        (datetime(2027, 1, 6, 11, 59, tzinfo=UTC), False),
        (datetime(2027, 1, 6, 21, 0, tzinfo=UTC), False),
        (datetime(2027, 7, 6, 13, 0, tzinfo=UTC), True),  # NOTE: In winter it's an hour later
        (datetime(2027, 7, 6, 12, 59, tzinfo=UTC), False),
    ],
)
def test_hours(now: datetime, *, allowed: bool) -> None:
    """Should use Chile's time, from nine to six."""
    who = person(rule(from_hour=9, to_hour=18))
    assert bool(evaluate(build(), who, holdings(as_of=now), [], now).order) is allowed


def test_best_return_first() -> None:
    """Should use the money in the best one, whatever the order or the IRR, and always the same way."""
    offers = [build(4, profit=60_000), build(1, irr=90), build(3, profit=60_000), build(2, profit=40_000)]
    for _ in range(10):
        random.shuffle(offers)
        plan = plan_orders(offers, person(), holdings(balance=2 * A), [], NOW)
        assert [x.funding_request.id for x in plan] == [3, 4, 1, 2]
        assert [bool(x.evaluation.order) for x in plan] == [True, True, False, False]


def test_unknown_return_goes_last() -> None:
    """Should not fail, and prefer anything known."""
    unknown = build(1)
    unknown.simulation.installments = []
    assert [x.funding_request.id for x in plan_orders([unknown, build(2)], person(), holdings(), [], NOW)] == [2, 1]


@pytest.mark.parametrize(
    ("on_time", "active", "allowed"), [(19, 0, False), (20, 0, True), (21, 0, True), (15, 5, False)]
)
def test_repaid_credits(on_time: int, active: int, *, allowed: bool) -> None:
    """Should count only the credits that were paid back."""
    portfolio = build().borrower.portfolio.model_dump()
    portfolio["on_time"], portfolio["active"] = {"amount": 9, "count": on_time}, {"amount": 9, "count": active}
    condition = {"category": "paid", "unit": "count", "minimum": 20}
    request = build(borrower={"name": "Company", "portfolio": portfolio})
    assert bool(decide(person(rule(filter={"portfolio": [condition]})), request).order) is allowed


def test_names() -> None:
    """Should recognise a company written in another way."""
    assert normalize("  Compañía Ñandú S.A. ") == normalize("COMPANIA NANDU SA")


@pytest.mark.parametrize("seed", range(200))
def test_limits_are_never_exceeded(seed: int) -> None:
    """Should respect every limit with any sequence of opportunities."""
    chance = random.Random(seed)  # noqa: S311
    bounds = {x: chance.randint(0, 30) * 100_000 for x in Limits.model_fields} | {"open_orders": chance.randint(0, 12)}
    has = holdings(
        *(hold(1000 + x, f"Company {x % 5}", chance.randint(0, 500_000)) for x in range(4)),
        balance=chance.randint(0, 5_000_000),
    )
    who = person(rule(amount=chance.randint(1, 9) * 100_000), bounds={**bounds})
    orders: list[Order] = []
    for id_ in range(30):
        request = build(id_, fee=chance.randint(0, 9_000), borrower={**build(id_ % 5).borrower.model_dump()})
        if result := evaluate(request, who, has, orders, NOW).order:
            orders.append(result)

    total = sum(x.amount for x in orders)
    before = sum(x.capital for x in has.investments)
    assert total <= min(bounds["per_day"], bounds["per_week"], bounds["per_month"])
    assert len(orders) <= bounds["open_orders"]
    if orders:
        assert before + total <= bounds["total_invested"]
        assert has.balance - sum(x.amount + x.entry_fee for x in orders) >= bounds["minimum_cash"]
    for name in {x.terms.borrower for x in orders}:
        used = sum(x.amount for x in orders if x.terms.borrower == name)
        assert used + sum(x.capital for x in has.investments if x.borrower == name) <= bounds["per_borrower"]
