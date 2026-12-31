"""Port where rules, orders and decisions are kept."""

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Protocol

from cumplo_common.models import Holdings

from cumplo_investor.business.evaluation import Evaluation
from cumplo_investor.models import Decision, Order, Person, RealOrder

type Evaluate = Callable[[Person, Holdings | None, Sequence[Order]], Evaluation]


class Store(Protocol):
    """Everything that is known about each person."""

    def list_active(self) -> list[str]:
        """Get who has it turned on."""
        ...

    def get_person(self, id_user: str) -> Person:
        """
        Get how somebody wants to invest.

        Without settings, it's off.

        """
        ...

    def update_person(self, id_user: str, change: Callable[[Person], Person]) -> Person:
        """Change the settings atomically."""
        ...

    def get_holdings(self, id_user: str) -> Holdings | None:
        """Get the latest known portfolio."""
        ...

    def save_holdings(self, id_user: str, holdings: Holdings) -> None:
        """Keep a portfolio, unless there's a newer one."""
        ...

    def get_orders(self, id_user: str) -> list[Order]:
        """Get every practice order."""
        ...

    def get_real_orders(self, id_user: str) -> list[RealOrder]:
        """Get every real order."""
        ...

    def update_real_order(self, id_user: str, id_order: int, change: Callable[[RealOrder], RealOrder]) -> None:
        """Change a real order atomically, if it exists."""
        ...

    def place(self, id_user: str, evaluate: Evaluate) -> Evaluation:
        """
        Decide with everything locked, and create the order if there's one.

        It uses the real orders or the practice ones, depending on the mode at that moment.

        """
        ...

    def get_considered_at(self, id_user: str) -> datetime | None:
        """Get when the opportunities were last considered for somebody, without errors."""
        ...

    def save_considered_at(self, id_user: str, at: datetime) -> None:
        """Note that the opportunities were considered for somebody."""
        ...

    def get_decisions(self, id_user: str) -> list[Decision]:
        """Get the latest decision about each opportunity."""
        ...

    def save_decisions(self, id_user: str, decisions: list[Decision]) -> None:
        """Keep the decisions that changed."""
        ...


class Dispatcher(Protocol):
    """Whoever takes the orders to the service that can send them."""

    def dispatch(self, id_user: str, order: RealOrder) -> None:
        """
        Request an order.

        It may be repeated, because each one is only sent once.

        """
        ...
