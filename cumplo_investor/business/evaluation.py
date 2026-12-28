"""
Decides whether to invest in an opportunity.

Pure functions. Whenever something needed is missing or old, the answer is no.

"""

import unicodedata
from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import NamedTuple

from cumplo_common import filters
from cumplo_common.models import Currency, FundingRequest, Holdings

from cumplo_investor.models import MINIMUM_INVESTMENT, Limits, Mode, Order, Person, Rule, Terms
from cumplo_investor.utils.constants import TIMEZONE

MAXIMUM_AGE = timedelta(hours=2)  # NOTE: Accounts are read every hour


class Evaluation(NamedTuple):
    """Order to be created, or the reasons why there's none."""

    order: Order | None
    reasons: list[str]


def evaluate(
    funding_request: FundingRequest, person: Person, holdings: Holdings | None, orders: list[Order], now: datetime
) -> Evaluation:
    """
    Decide what to do with an opportunity.

    The first rule that allows it wins.

    """
    if obstacle := find_obstacle(funding_request, person, holdings, orders, now):
        return Evaluation(None, [obstacle])
    assert holdings

    reasons: list[str] = []
    for rule in person.rules:
        if problem := check_rule(funding_request, rule, now):
            reasons.append(f"{rule.name}: {problem}")
            continue
        order = build_order(funding_request, rule, now)
        problems = [*check_amount(order), *check_limits(order, person.limits, holdings, orders, now)]
        if not problems:
            return Evaluation(order, [])
        reasons += [f"{rule.name}: {x}" for x in problems]
    return Evaluation(None, reasons or ["There are no rules"])


def find_obstacle(
    funding_request: FundingRequest, person: Person, holdings: Holdings | None, orders: list[Order], now: datetime
) -> str | None:
    """Get what prevents investing in an opportunity, whatever the rules say."""
    if person.mode is Mode.OFF:
        return "Investing is off"
    if missing := person.limits.missing:
        return f"Missing limits: {', '.join(missing)}"
    if not holdings:
        return "The portfolio is unknown"

    id_ = funding_request.id
    obstacles = {
        "The portfolio isn't up to date": now - holdings.as_of > MAXIMUM_AGE,
        "The portfolio doesn't match Cumplo's totals": not holdings.reconciled,
        "It isn't in Chilean pesos": funding_request.currency != Currency.CLP,
        "There's already an order": any(x.id_funding_request == id_ for x in orders),
        "Already invested in it": any(x.id_funding_request == id_ for x in holdings.investments),
    }
    return next((reason for reason, applies in obstacles.items() if applies), None)


def check_rule(funding_request: FundingRequest, rule: Rule, now: datetime) -> str | None:
    """Get why a rule doesn't choose an opportunity, if so."""
    if not rule.enabled:
        return "it's disabled"
    if not rule.from_hour <= now.astimezone(TIMEZONE).hour < rule.to_hour:
        return "outside its hours"
    if not filters.matches(rule.filter, funding_request):
        return "the filter doesn't match"
    return None


def build_order(funding_request: FundingRequest, rule: Rule, now: datetime) -> Order:
    """Build the order of a rule."""
    simulation = funding_request.simulation
    fee = Decimal(rule.amount) * simulation.upfront_fee / simulation.capital
    return Order(
        id_funding_request=funding_request.id,
        rule=rule.name,
        amount=rule.amount,
        entry_fee=int(fee.to_integral_value(ROUND_CEILING)),
        terms=Terms.of(funding_request),
        created_at=now,
        expires_at=now + timedelta(minutes=rule.expires_in_minutes),
    )


def check_amount(order: Order) -> list[str]:
    """
    Check what Cumplo accepts.

    What's left must be nothing or enough for somebody else.

    """
    left = order.terms.remaining - order.amount
    if order.amount < MINIMUM_INVESTMENT or left < 0 or 0 < left < MINIMUM_INVESTMENT:
        return ["Cumplo wouldn't accept the amount"]
    return []


def check_limits(order: Order, limits: Limits, holdings: Holdings, orders: list[Order], now: datetime) -> list[str]:
    """Get every limit that an order would exceed."""
    known = {x.id_funding_request for x in holdings.investments}
    pending = [x for x in orders if x.id_funding_request not in known]  # NOTE: The rest are already in the portfolio
    today = now.astimezone(TIMEZONE).date()
    dated = [(x.created_at.astimezone(TIMEZONE).date(), x.amount) for x in orders]
    committed = sum(x.amount + x.entry_fee for x in pending)

    used = {
        "per_order": 0,
        "per_day": sum(amount for day, amount in dated if day == today),
        "per_week": sum(amount for day, amount in dated if day.isocalendar()[:2] == today.isocalendar()[:2]),
        "per_month": sum(amount for day, amount in dated if (day.year, day.month) == (today.year, today.month)),
        "total_invested": sum(x.capital for x in holdings.investments) + sum(x.amount for x in pending),
    }
    problems = [f"over the limit {k}" for k, v in used.items() if v + order.amount > getattr(limits, k)]
    if len([x for x in orders if x.expires_at > now]) + 1 > (limits.open_orders or 0):
        problems.append("over the limit open_orders")
    if holdings.balance - committed - order.amount - order.entry_fee < (limits.minimum_cash or 0):
        problems.append("under the limit minimum_cash")
    return problems + _check_exposure(order, limits, holdings, pending)


def _check_exposure(order: Order, limits: Limits, holdings: Holdings, pending: list[Order]) -> list[str]:
    """
    Check how much depends on the same company.

    Without payers, whoever asks for the credit is also who pays it.

    """
    borrower = normalize(order.terms.borrower)
    payers = {normalize(x) for x in order.terms.payers} or {borrower}
    if not borrower or "" in payers:
        return ["the company or its payer is unknown"]

    problems: list[str] = []
    exposed = [(normalize(x.borrower), {normalize(x.payer or x.borrower)}, x.capital) for x in holdings.investments]
    exposed += [
        (normalize(x.terms.borrower), {normalize(y) for y in x.terms.payers or [x.terms.borrower]}, x.amount)
        for x in pending
    ]
    if _add(amount for name, _, amount in exposed if name == borrower) + order.amount > (limits.per_borrower or 0):
        problems.append("over the limit per_borrower")
    for payer in payers:
        if _add(amount for _, names, amount in exposed if payer in names) + order.amount > (limits.per_payer or 0):
            problems.append("over the limit per_payer")
            break
    return problems


def normalize(name: str) -> str:
    """Leave only letters and digits, because Cumplo doesn't always write a name in the same way."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "".join(x for x in plain.casefold() if x.isalnum())


def _add(amounts: Iterable[int]) -> int:
    """Add up some amounts."""
    return sum(amounts)
