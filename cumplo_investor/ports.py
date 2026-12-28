"""Port where rules, orders and decisions are kept."""

from collections.abc import Callable
from typing import Protocol

from cumplo_common.models import Holdings

from cumplo_investor.business.evaluation import Evaluation
from cumplo_investor.models import Decision, Order, Person

type Evaluate = Callable[[Person, Holdings | None, list[Order]], Evaluation]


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
        """Get every order."""
        ...

    def place(self, id_user: str, evaluate: Evaluate) -> Evaluation:
        """Decide with everything locked, and create the order if there's one."""
        ...

    def get_decisions(self, id_user: str) -> list[Decision]:
        """Get the latest decision about each opportunity."""
        ...

    def save_decisions(self, id_user: str, decisions: list[Decision]) -> None:
        """Keep the decisions that changed."""
        ...
