"""Applies the rules of each person to the available opportunities."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from logging import getLogger

import ulid
from cumplo_common.models import FundingRequest

from cumplo_investor.business.evaluation import evaluate, plan_orders
from cumplo_investor.models import Decision, Limits, Mode, Person, Rule
from cumplo_investor.ports import Store

logger = getLogger(__name__)

MAXIMUM_DELAY = timedelta(minutes=5)


class NotReadyError(Exception):
    """Raised when something is missing to start."""


class InvestingService:
    """Keeps how each person wants to invest, and what would be done for them."""

    def __init__(self, store: Store, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._store = store
        self._clock = clock

    def consider(self, funding_requests: list[FundingRequest], read_at: datetime) -> None:
        """Consider the available opportunities for everybody who turned it on."""
        if self._clock() - read_at > MAXIMUM_DELAY:
            logger.warning("Ignored a reading that arrived too late")
            return
        for id_user in self._store.list_active():
            try:
                self._consider_for(id_user, funding_requests)
            except Exception:
                # NOTE: Nobody else is affected, and the next reading tries again
                logger.exception(f"Couldn't consider the opportunities for {id_user}")

    def set_rules(self, id_user: str, rules: list[Rule]) -> Person:
        """Replace every rule."""
        return self._store.update_person(id_user, lambda x: x.model_copy(update={"rules": rules}))

    def set_limits(self, id_user: str, limits: Limits) -> Person:
        """Replace every limit, so one that isn't given is removed and blocks everything."""
        return self._store.update_person(id_user, lambda x: x.model_copy(update={"limits": limits}))

    def start(self, id_user: str) -> Person:
        """
        Start recording what would be done.

        It begins from zero, unless it was already on.

        """

        def change(person: Person) -> Person:
            if person.limits.missing:
                raise NotReadyError(f"Missing limits: {', '.join(person.limits.missing)}")
            if not any(x.enabled for x in person.rules):
                raise NotReadyError("There are no enabled rules")
            if person.mode is Mode.DRY_RUN:
                return person
            return person.model_copy(update={"mode": Mode.DRY_RUN, "run": str(ulid.new())})

        return self._store.update_person(id_user, change)

    def pause(self, id_user: str) -> Person:
        """Stop everything."""
        return self._store.update_person(id_user, lambda x: x.model_copy(update={"mode": Mode.OFF}))

    def _consider_for(self, id_user: str, funding_requests: list[FundingRequest]) -> None:
        """Create the orders that somebody's rules allow, and record why the rest were left out."""
        now, decisions = self._clock(), []
        person, holdings = self._store.get_person(id_user), self._store.get_holdings(id_user)
        for funding_request, plan in plan_orders(
            funding_requests, person, holdings, self._store.get_orders(id_user), now
        ):
            result = plan
            if plan.order:
                # NOTE: Decided again with the budget locked, because another worker may be using it
                result = self._store.place(id_user, lambda p, h, o, x=funding_request: evaluate(x, p, h, o, now))
            if result.order:
                logger.info(f"Would invest in {funding_request.id} for {id_user}")
            decisions.append(Decision(id_funding_request=funding_request.id, at=now, reasons=result.reasons))
        self._store.save_decisions(id_user, decisions)
