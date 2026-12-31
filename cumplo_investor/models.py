"""
Rules, limits and orders of each person.

Amounts are Chilean pesos.

"""

from datetime import datetime
from enum import StrEnum
from typing import Any, Self

import ulid
from cumplo_common.models import BaseModel, FilterConfiguration, FundingRequest
from pydantic import Field, field_validator, model_validator

MINIMUM_INVESTMENT = 100_000  # NOTE: Set by Cumplo


class Mode(StrEnum):
    """
    What is done with an opportunity that qualifies.

    The orders are sent by another service, which has its own permissions.

    """

    OFF = "OFF"
    DRY_RUN = "DRY_RUN"  # It's only recorded
    AUTOMATIC = "AUTOMATIC"  # It's ordered


class Rule(BaseModel):
    """Which opportunities to choose, and how much to invest in each one."""

    name: str = Field(min_length=1, max_length=50)
    enabled: bool = True
    filter: FilterConfiguration  # NOTE: A copy, so that changing the filters of the alerts never affects this
    amount: int = Field(
        ge=MINIMUM_INVESTMENT
    )  # NOTE: A maximum. It's less when the balance or the opportunity has less
    expires_in_minutes: int = Field(ge=5, le=24 * 60)
    from_hour: int = Field(ge=0, le=23)  # In Chile's time
    to_hour: int = Field(ge=1, le=24)

    @field_validator("filter", mode="before")
    @classmethod
    def _identify(cls, value: Any) -> Any:
        """Give the filter an ID, which nobody uses here but its model requires."""
        return {"id": str(ulid.new()), **value} if isinstance(value, dict) else value

    @model_validator(mode="after")
    def _validate(self) -> Self:
        """Require some condition, because an empty filter accepts everything."""
        if not self.filter.model_dump(exclude={"id", "name", "ignore_dicom"}, exclude_defaults=True):
            raise ValueError("The filter needs at least one condition")
        if self.from_hour >= self.to_hour:
            raise ValueError("from_hour must be before to_hour")
        return self


class Rules(BaseModel):
    """Every rule, in the order in which they're tried."""

    rules: list[Rule]  # NOTE: Inside an object because the API gateway doesn't accept a list as a body


class Limits(BaseModel):
    """
    Maximums that no order may exceed.

    One that is missing blocks everything.

    """

    per_order: int | None = Field(None, ge=0)
    per_day: int | None = Field(None, ge=0)
    per_week: int | None = Field(None, ge=0)
    per_month: int | None = Field(None, ge=0)
    per_borrower: int | None = Field(None, ge=0)
    per_payer: int | None = Field(None, ge=0)
    total_invested: int | None = Field(None, ge=0)
    open_orders: int | None = Field(None, ge=0)
    minimum_cash: int | None = Field(None, ge=0)  # What must be left available

    @property
    def missing(self) -> list[str]:
        """Names of the limits that aren't set."""
        return [name for name in type(self).model_fields if getattr(self, name) is None]


class Person(BaseModel):
    """How somebody wants to invest."""

    mode: Mode = Mode.OFF
    rules: list[Rule] = Field(default_factory=list)
    limits: Limits = Field(default_factory=Limits)  # pyright: ignore[reportArgumentType]
    run: str | None = None  # NOTE: Changes each time it's turned on, so that what an earlier run did no longer counts
    orders: int = 0  # NOTE: It changes with each order, so that two of them can never use the same budget


class Terms(BaseModel):
    """Conditions of an opportunity when the order was created."""

    borrower: str
    payers: list[str]
    credit_type: str
    irr: float
    net_annual_return: float | None
    duration: str
    due_date: str
    installments: int
    remaining: int

    @classmethod
    def of(cls, funding_request: FundingRequest) -> "Terms":
        """Take the conditions of a funding request."""
        net = funding_request.net_annual_return
        return cls(
            borrower=funding_request.borrower.name or "",
            payers=[x.name or "" for x in funding_request.debtors],
            credit_type=funding_request.credit_type,
            irr=float(funding_request.irr),
            net_annual_return=None if net is None else float(net),
            duration=str(funding_request.duration),
            due_date=funding_request.due_date,
            installments=funding_request.installments,
            remaining=funding_request.maximum_investment,
        )


class Order(BaseModel):
    """
    Investment decided by a rule.

    By itself, it's only a record of what would have been done.

    """

    id_funding_request: int
    run: str | None = None
    rule: str
    amount: int
    entry_fee: int
    terms: Terms
    created_at: datetime
    expires_at: datetime


class OrderStatus(StrEnum):
    """What happened to an order that somebody else must send."""

    REQUESTED = "requested"
    BLOCKED = "blocked"  # It was never sent, so it can be tried again
    ACCEPTED = "accepted"
    UNKNOWN = "unknown"  # It may have been invested
    CONFIRMED = "confirmed"
    REJECTED = "rejected"

    def can_become(self, status: "OrderStatus") -> bool:
        """Whether a change is possible, because the events may arrive repeated and in any order."""
        return _PROGRESS[self] < _PROGRESS[status]


_PROGRESS = {
    OrderStatus.REQUESTED: 0,
    OrderStatus.BLOCKED: 1,
    OrderStatus.ACCEPTED: 2,
    OrderStatus.UNKNOWN: 2,
    OrderStatus.REJECTED: 3,
    OrderStatus.CONFIRMED: 4,  # NOTE: What is in the account always wins
}


class RealOrder(Order):
    """
    Investment that is really requested.

    There's only one for each opportunity, whatever the run.

    """

    status: OrderStatus = OrderStatus.REQUESTED
    reason: str | None = None
    attempts: int = 1
    retryable: bool = True
    updated_at: datetime

    @property
    def is_active(self) -> bool:
        """Whether its money was used, or may be."""
        return self.status not in {OrderStatus.BLOCKED, OrderStatus.REJECTED}

    def settle(self, status: OrderStatus, reason: str | None, at: datetime, *, retryable: bool = True) -> "RealOrder":
        """Note what happened, unless it's older than what is known."""
        is_old = status is OrderStatus.BLOCKED and at < self.created_at  # NOTE: It's about an earlier attempt
        if is_old or not self.status.can_become(status):
            return self
        return self.model_copy(update={"status": status, "reason": reason, "updated_at": at, "retryable": retryable})


class Decision(BaseModel):
    """Why an opportunity was chosen or not, since a given moment."""

    id_funding_request: int
    at: datetime
    reasons: list[str]  # Empty if it was chosen
