"""Applies the rules of each person to the available opportunities."""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from logging import getLogger

import ulid
from cumplo_common.models import FundingRequest, InvestmentResult

from cumplo_investor.business.evaluation import evaluate, get_held, plan_orders
from cumplo_investor.models import Decision, Limits, Mode, Order, OrderStatus, Person, RealOrder, Rule
from cumplo_investor.ports import Dispatcher, Store

logger = getLogger(__name__)

MAXIMUM_DELAY = timedelta(minutes=5)
UNFINISHED = {OrderStatus.REQUESTED, OrderStatus.ACCEPTED, OrderStatus.UNKNOWN}


class NotReadyError(Exception):
    """Raised when something is missing to start."""


class InvestingService:
    """Keeps how each person wants to invest, and decides for them."""

    def __init__(
        self, store: Store, dispatcher: Dispatcher, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._store = store
        self._dispatcher = dispatcher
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

    def get_held(self, id_user: str, funding_requests: list[FundingRequest]) -> list[int]:
        """Get the opportunities that somebody doesn't need to hear about, because they're ordered automatically."""
        person, holdings = self._store.get_person(id_user), self._store.get_holdings(id_user)
        orders, considered_at = self._get_orders(id_user, person), self._store.get_considered_at(id_user)
        return get_held(funding_requests, person, holdings, orders, self._clock(), considered_at)

    def settle(self, id_user: str, result: InvestmentResult) -> None:
        """Note what happened to a real order."""
        status = OrderStatus(result.status.value)
        self._store.update_real_order(
            id_user, result.id, lambda x: x.settle(status, result.reason, result.at, retryable=result.retryable)
        )
        logger.info(f"Order {result.id} of {id_user} is {status}: {result.reason or 'without problems'}")

    def set_mode(self, id_user: str, mode: Mode) -> Person:
        """
        Choose what is done with the opportunities.

        A practice begins from zero, unless it was already on.

        """
        if mode is Mode.OFF:
            return self.pause(id_user)

        def change(person: Person) -> Person:
            if person.limits.missing:
                raise NotReadyError(f"Missing limits: {', '.join(person.limits.missing)}")
            if not any(x.enabled for x in person.rules):
                raise NotReadyError("There are no enabled rules")
            if person.mode is mode:
                return person
            return person.model_copy(update={"mode": mode, "run": str(ulid.new())})

        return self._store.update_person(id_user, change)

    def pause(self, id_user: str) -> Person:
        """
        Stop ordering.

        Those that were already requested may still be sent, until they expire.

        """
        return self._store.update_person(id_user, lambda x: x.model_copy(update={"mode": Mode.OFF}))

    def get_requested(self, id_user: str) -> list[int]:
        """Get the orders that may still be sent, even after pausing."""
        orders, now = self._store.get_real_orders(id_user), self._clock()
        return [x.id_funding_request for x in orders if x.status is OrderStatus.REQUESTED and x.expires_at > now]

    def _consider_for(self, id_user: str, funding_requests: list[FundingRequest]) -> None:
        """Create the orders that somebody's rules allow, and record why the rest were left out."""
        now, decisions = self._clock(), []
        person, holdings = self._store.get_person(id_user), self._store.get_holdings(id_user)
        orders = self._get_orders(id_user, person)
        self._dispatch_again(id_user, orders)
        for funding_request, plan in plan_orders(funding_requests, person, holdings, orders, now):
            result = plan
            if plan.order:
                # NOTE: Decided again with the budget locked, because another worker may be using it
                result = self._store.place(id_user, lambda p, h, o, x=funding_request: evaluate(x, p, h, o, now))
            if isinstance(result.order, RealOrder):
                logger.info(f"Requested an investment in {funding_request.id} for {id_user}")
                self._dispatch(id_user, result.order)
            elif result.order:
                logger.info(f"Would invest in {funding_request.id} for {id_user}")
            decisions.append(Decision(id_funding_request=funding_request.id, at=now, reasons=result.reasons))
        self._store.save_decisions(id_user, decisions)
        self._store.save_considered_at(id_user, now)

    def _get_orders(self, id_user: str, person: Person) -> Sequence[Order]:
        """Get the orders that matter in somebody's mode."""
        is_real = person.mode is Mode.AUTOMATIC
        return self._store.get_real_orders(id_user) if is_real else self._store.get_orders(id_user)

    def _dispatch_again(self, id_user: str, orders: Sequence[Order]) -> None:
        """
        Request again the orders whose end isn't known, even the expired ones.

        Whoever sends them never does it twice, and answers what happened.

        """
        for order in orders:
            if isinstance(order, RealOrder) and order.status in UNFINISHED:
                self._dispatch(id_user, order)

    def _dispatch(self, id_user: str, order: RealOrder) -> None:
        """Request an order, which is already saved."""
        try:
            self._dispatcher.dispatch(id_user, order)
        except Exception:
            logger.exception(f"Couldn't request order {order.id_funding_request}. The next reading tries again")
