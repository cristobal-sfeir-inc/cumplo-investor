from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import permutations
from unittest.mock import MagicMock, patch

import pytest
from cumplo_common.models import FundingRequest, Holding, InvestmentRequest, InvestmentResult, InvestmentStatus

from cumplo_investor.business.service import InvestingService
from cumplo_investor.integrations.pubsub import PubSubDispatcher
from cumplo_investor.models import Mode, OrderStatus, RealOrder
from tests.conftest import NOW, USER, Clock, MemoryStore, build, holdings, person

S = InvestmentStatus
type Answer = Callable[..., None]


@pytest.fixture(autouse=True)
def _automatic(store: MemoryStore) -> None:
    store.person = person(mode=Mode.AUTOMATIC)


@pytest.fixture
def consider(service: InvestingService, clock: Clock) -> Callable[..., None]:
    return lambda *requests: service.consider(list(requests), clock())


@pytest.fixture
def answer(service: InvestingService, clock: Clock) -> Answer:
    def answer_(id_: int, status: InvestmentStatus, at: datetime | None = None) -> None:
        service.settle(USER, InvestmentResult(id=id_, status=status, at=at or clock()))

    return answer_


def requested(dispatcher: MagicMock) -> list[int]:
    return [x.args[1].id_funding_request for x in dispatcher.dispatch.call_args_list]


def test_request(consider: Callable, store: MemoryStore, dispatcher: MagicMock) -> None:
    """Should keep it apart from the practice ones, with a short life."""
    consider(build(1))
    order = store.real_orders[1]
    dispatcher.dispatch.assert_called_once_with(USER, order)
    assert order.status is OrderStatus.REQUESTED
    assert order.expires_at == NOW + timedelta(minutes=10)
    assert not store.orders


def test_message(consider: Callable, store: MemoryStore) -> None:
    """Should carry the terms on which it was decided."""
    consider(build(1, fee=1000))
    with patch("cumplo_investor.integrations.pubsub.CloudPubSub") as pubsub:
        PubSubDispatcher().dispatch(USER, store.real_orders[1])
    options = pubsub.publish.call_args.kwargs
    request = InvestmentRequest.model_validate(options["content"])
    assert (options["topic"], options["id_user"]) == ("investment.requested", USER)
    assert (request.id, request.amount, request.entry_fee, float(request.irr)) == (1, 200_000, 200, 12.5)
    assert (request.due_date, request.installments) == ("2027-06-01", 1)


@pytest.mark.parametrize("mode", [Mode.OFF, Mode.DRY_RUN])
def test_other_modes(
    consider: Callable, service: InvestingService, store: MemoryStore, dispatcher: MagicMock, mode: Mode
) -> None:
    """Should request and hold nothing, even with real orders from before."""
    consider(build(1))
    dispatcher.reset_mock()
    store.person = person(mode=mode)
    consider(build(1), build(2))
    dispatcher.dispatch.assert_not_called()
    assert service.get_held(USER, [build(1), build(2)]) == []


def test_failed_publication(consider: Callable, store: MemoryStore, dispatcher: MagicMock, answer: Answer) -> None:
    """Should request it again until there's an answer, and only then stop."""
    dispatcher.dispatch.side_effect = RuntimeError("Down")
    consider(build(1), build(2))
    assert set(store.real_orders) == {1, 2}
    dispatcher.reset_mock(side_effect=True)
    consider()
    assert requested(dispatcher) == [1, 2]
    answer(1, S.ACCEPTED)
    answer(2, S.CONFIRMED)
    dispatcher.reset_mock()
    consider(build(1), build(2))
    assert requested(dispatcher) == [1]
    answer(1, S.REJECTED)
    dispatcher.reset_mock()
    consider(build(1), build(2))
    assert requested(dispatcher) == []


def test_blocked_three_times(
    consider: Callable, service: InvestingService, store: MemoryStore, clock: Clock, answer: Answer
) -> None:
    """Should hold the alert while it tries, and then let it go."""
    for attempt in (1, 2, 3):
        consider(build(1))
        assert store.real_orders[1].attempts == attempt
        assert service.get_held(USER, [build(1)]) == [1]
        clock.advance(minutes=1)
        answer(1, S.BLOCKED)
    assert service.get_held(USER, [build(1)]) == []
    consider(build(1))
    assert store.real_orders[1].status is OrderStatus.BLOCKED
    assert store.decisions[1].reasons == ["It was blocked 3 times"]


def test_rejected(consider: Callable, service: InvestingService, store: MemoryStore, answer: Answer) -> None:
    """Should release the money, alert, and never order it again."""
    store.holdings = holdings(balance=200_000)
    consider(build(1), build(2))
    assert set(store.real_orders) == {1}
    answer(1, S.REJECTED)
    assert service.get_held(USER, [build(1), build(2)]) == [2]
    consider(build(1), build(2))
    assert store.real_orders[1].status is OrderStatus.REJECTED
    assert store.real_orders[2].status is OrderStatus.REQUESTED


def test_unknown(consider: Callable, service: InvestingService, store: MemoryStore, answer: Answer) -> None:
    """Should stop everything until it's closed, and alert about the rest."""
    consider(build(1))
    answer(1, S.UNKNOWN)
    consider(build(1), build(2))
    assert set(store.real_orders) == {1}
    assert store.decisions[2].reasons == ["Another order needs attention"]
    assert service.get_held(USER, [build(1), build(2)]) == [1]
    answer(1, S.CONFIRMED)
    consider(build(2))
    assert set(store.real_orders) == {1, 2}


def test_what_is_held_is_what_is_ordered(consider: Callable, service: InvestingService, store: MemoryStore) -> None:
    """Should agree before and after ordering, when the balance isn't enough for everything."""
    store.holdings = holdings(balance=450_000)
    requests: list[FundingRequest] = [build(x, profit=10_000 * x) for x in range(1, 6)]
    before = service.get_held(USER, requests)
    consider(*requests)
    assert before == service.get_held(USER, requests) == sorted(store.real_orders) == [4, 5]


def test_unusable_portfolio(consider: Callable, service: InvestingService, store: MemoryStore) -> None:
    """Should order and hold nothing."""
    for wrong in (holdings(reconciled=False), holdings(as_of=NOW - timedelta(hours=3))):
        store.holdings = wrong
        consider(build(1))
        assert not store.real_orders
        assert service.get_held(USER, [build(1)]) == []


def test_money_of_each_order(consider: Callable, store: MemoryStore, clock: Clock, answer: Answer) -> None:
    """Should hold the money until the portfolio shows the investment, and not after it's repaid."""
    store.holdings = holdings(balance=299_000)
    consider(build(1))
    for status in (S.ACCEPTED, S.CONFIRMED):
        answer(1, status)
        consider(build(2))
        assert store.decisions[2].reasons == ["R: the balance isn't enough"]

    clock.advance(minutes=1)
    owed = Holding(id_funding_request=1, borrower="Company 1", capital=200_000)
    store.holdings = holdings(owed, balance=100_000, as_of=clock())
    consider(build(2))
    assert store.real_orders[2].amount == 100_000
    answer(2, S.REJECTED)

    clock.advance(minutes=1)
    store.holdings = holdings(balance=300_000, as_of=clock())
    consider(build(1), build(3))
    assert set(store.real_orders) == {1, 2, 3}
    assert store.real_orders[3].amount == 200_000
    assert store.real_orders[1].status is OrderStatus.CONFIRMED


@pytest.mark.parametrize("statuses", permutations([S.BLOCKED, S.ACCEPTED, S.REJECTED, S.CONFIRMED]))
def test_answers_in_any_order(
    consider: Callable, store: MemoryStore, answer: Answer, statuses: tuple[InvestmentStatus, ...]
) -> None:
    """Should end in the same way."""
    consider(build(1))
    for status in [*statuses, *statuses]:
        answer(1, status)
    assert store.real_orders[1].status is OrderStatus.CONFIRMED


def test_late_answer_about_an_earlier_attempt(
    consider: Callable, store: MemoryStore, clock: Clock, answer: Answer
) -> None:
    """Should not block the current one."""
    consider(build(1))
    answer(1, S.BLOCKED)
    clock.advance(minutes=1)
    consider(build(1))
    answer(1, S.BLOCKED, at=NOW)
    assert store.real_orders[1].status is OrderStatus.REQUESTED


def test_answer_about_nothing(store: MemoryStore, answer: Answer) -> None:
    """Should ignore it."""
    answer(9, S.ACCEPTED)
    assert not store.real_orders


def test_practice_does_not_count(consider: Callable, service: InvestingService, store: MemoryStore) -> None:
    """Should not use the money of the practice orders, nor the opposite."""
    store.person, store.holdings = person(), holdings(balance=200_000)
    consider(build(1))
    service.set_mode(USER, Mode.AUTOMATIC)
    consider(build(1))
    assert len(store.orders) == 1
    assert isinstance(store.real_orders[1], RealOrder)
    service.set_mode(USER, Mode.DRY_RUN)
    consider(build(2))
    assert [x.id_funding_request for x in store.orders] == [1, 2]


def test_order_without_an_answer(consider: Callable, service: InvestingService, clock: Clock) -> None:
    """Should alert once the answer is late, and keep asking."""
    consider(build(1))
    clock.advance(minutes=14)
    assert service.get_held(USER, [build(1)]) == [1]
    clock.advance(minutes=2)
    assert service.get_held(USER, [build(1)]) == []


def test_nobody_is_ordering(service: InvestingService, store: MemoryStore, clock: Clock) -> None:
    """Should alert when the opportunities stopped being considered, or never were."""
    assert service.get_held(USER, [build(1)]) == [1]
    clock.advance(minutes=16)
    assert service.get_held(USER, [build(1)]) == []
    store.considered_at = None
    assert service.get_held(USER, [build(1)]) == []


def test_failure_while_considering(consider: Callable, store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """Should not count as considered."""
    store.considered_at = None
    monkeypatch.setattr(store, "place", MagicMock(side_effect=RuntimeError))
    consider(build(1))
    assert store.considered_at is None


def test_blocked_for_good(consider: Callable, service: InvestingService, store: MemoryStore) -> None:
    """Should alert at once and not try again."""
    consider(build(1))
    reason = "There are no orders left"
    service.settle(USER, InvestmentResult(id=1, status=S.BLOCKED, reason=reason, retryable=False, at=NOW))
    assert service.get_held(USER, [build(1)]) == []
    consider(build(1))
    assert store.real_orders[1].attempts == 1
    assert store.decisions[1].reasons == [f"It was blocked: {reason}"]


def test_pause_says_what_may_still_be_sent(consider: Callable, service: InvestingService, clock: Clock) -> None:
    """Should name the requested orders until they expire."""
    consider(build(1))
    service.pause(USER)
    assert service.get_requested(USER) == [1]
    clock.advance(minutes=10)
    assert service.get_requested(USER) == []
