from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from cumplo_investor.business.service import InvestingService, NotReadyError
from cumplo_investor.models import Limits, Mode
from tests.conftest import NOW, USER, Clock, MemoryStore, build, holdings, limits, person, rule


def test_same_opportunities_many_times(service: InvestingService, store: MemoryStore) -> None:
    """Should create one order for each, and keep why it was chosen."""
    store.person = person()
    for _ in range(5):
        service.consider([build(1), build(2, profit=100)], NOW)
    assert [x.id_funding_request for x in store.orders] == [1]
    assert {k: v.reasons for k, v in store.decisions.items()} == {1: [], 2: ["R: the filter doesn't match"]}


def test_two_opportunities_for_the_last_budget(service: InvestingService, store: MemoryStore) -> None:
    """Should choose only one."""
    store.person = person(bounds={"per_day": 300_000})
    service.consider([build(1), build(2)], NOW)
    assert len(store.orders) == 1
    assert store.decisions[2].reasons == ["R: over the limit per_day"]


def test_late_reading(service: InvestingService, store: MemoryStore, clock: Clock) -> None:
    """Should ignore opportunities that may no longer exist."""
    store.person = person()
    clock.advance(minutes=6)
    service.consider([build(1)], NOW)
    assert not store.orders


def test_one_person_fails(clock: Clock) -> None:
    """Should continue with the others."""
    store = MagicMock()
    store.list_active.return_value = ["a", "b"]
    store.get_person.side_effect = [RuntimeError("Down"), person()]
    store.get_orders.return_value = []
    InvestingService(store, MagicMock(), clock).consider([], NOW)
    store.save_decisions.assert_called_once_with("b", [])


def test_start_and_pause(service: InvestingService, store: MemoryStore) -> None:
    """Should need rules and every limit, and stop at once."""
    with pytest.raises(NotReadyError, match="per_order"):
        service.set_mode(USER, Mode.DRY_RUN)
    service.set_limits(USER, limits())
    with pytest.raises(NotReadyError, match="rules"):
        service.set_mode(USER, Mode.DRY_RUN)
    service.set_rules(USER, [rule()])
    assert service.set_mode(USER, Mode.DRY_RUN).mode is Mode.DRY_RUN
    service.pause(USER)
    service.consider([build(1)], NOW)
    assert not store.orders


def test_each_run_starts_from_zero(service: InvestingService, store: MemoryStore) -> None:
    """Should ignore the orders of earlier runs, but not when it's started while it's on."""
    store.person, store.holdings = person(), holdings(balance=200_000)
    service.consider([build(1)], NOW)
    service.set_mode(USER, Mode.DRY_RUN)
    service.consider([build(1), build(2)], NOW)
    assert [x.id_funding_request for x in store.orders] == [1]

    service.pause(USER)
    service.set_mode(USER, Mode.DRY_RUN)
    service.consider([build(1), build(2)], NOW)
    assert [x.id_funding_request for x in store.orders] == [1, 1]
    assert store.orders[0].run != store.orders[1].run
    assert store.decisions[2].reasons == ["R: the balance isn't enough"]


def test_removing_a_limit_while_it_is_on(service: InvestingService, store: MemoryStore) -> None:
    """Should block everything."""
    store.person = person()
    service.set_limits(USER, Limits.model_validate({"per_order": 1}))
    service.consider([build(1)], NOW + timedelta(minutes=1))
    assert not store.orders
