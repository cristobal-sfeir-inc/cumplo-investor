"""
Run against the Firestore emulator.

See `make integration`.

"""

import os
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
import ulid
from google.cloud.firestore import Client

from cumplo_investor.business.service import InvestingService
from cumplo_investor.integrations.firestore import FirestoreStore
from cumplo_investor.models import Mode, OrderStatus, Person
from tests.conftest import NOW, USER, build, holdings, person

pytestmark = pytest.mark.skipif(not os.getenv("FIRESTORE_EMULATOR_HOST"), reason="Needs the Firestore emulator")

COPIES = 8


@pytest.fixture
def store() -> Generator[FirestoreStore]:
    client = Client(project=f"test-{ulid.new()}".lower(), database="investing")
    yield FirestoreStore(client)
    client.close()


def test_settings(store: FirestoreStore) -> None:
    """Should be off for somebody new, and keep everything."""
    assert store.get_person(USER) == Person()
    assert store.list_active() == []
    settings = person()
    store.update_person(USER, lambda _: settings)
    assert store.get_person(USER).json() == settings.json()
    assert store.list_active() == [USER]
    store.update_person(USER, lambda x: x.model_copy(update={"mode": Mode.OFF}))
    assert store.list_active() == []


def test_older_portfolio(store: FirestoreStore) -> None:
    """Should keep the newest."""
    store.save_holdings(USER, holdings(balance=1))
    store.save_holdings(USER, holdings(balance=2, as_of=NOW - timedelta(hours=1)))
    known = store.get_holdings(USER)
    assert known
    assert known.balance == 1


def test_many_workers_for_the_same_budget(store: FirestoreStore) -> None:
    """Should never create the same order twice, or exceed the budget of the day."""
    store.update_person(USER, lambda _: person(bounds={"per_day": 600_000}))
    store.save_holdings(USER, holdings())
    service = InvestingService(store, MagicMock(), lambda: NOW)
    requests = [build(x) for x in range(1, 7)]
    with ThreadPoolExecutor(COPIES) as executor:
        for _ in executor.map(lambda x: service.consider(requests[x % 3 :], NOW), range(COPIES)):
            pass
    service.consider(requests, NOW)
    orders = store.get_orders(USER)
    assert len(orders) == len({x.id_funding_request for x in orders}) == 3
    assert store.get_person(USER).orders == 3
    assert len(store.get_decisions(USER)) == 6


def test_same_opportunity_in_two_runs(store: FirestoreStore) -> None:
    """Should keep both orders."""
    store.update_person(USER, lambda _: person())
    store.save_holdings(USER, holdings())
    service = InvestingService(store, MagicMock(), lambda: NOW)
    for _ in range(2):
        service.consider([build(1)], NOW)
        service.pause(USER)
        service.set_mode(USER, Mode.DRY_RUN)
    assert len({x.run for x in store.get_orders(USER)}) == 2


def test_real_order_from_many_workers(store: FirestoreStore) -> None:
    """Should create one apart from the practice ones, follow it and replace a blocked attempt."""
    store.update_person(USER, lambda _: person(mode=Mode.AUTOMATIC))
    store.save_holdings(USER, holdings())
    service = InvestingService(store, MagicMock(), lambda: NOW)
    with ThreadPoolExecutor(COPIES) as executor:
        for _ in executor.map(lambda _: service.consider([build(1)], NOW), range(COPIES)):
            pass
    assert store.get_person(USER).orders == 1
    assert not store.get_orders(USER)

    store.update_real_order(USER, 1, lambda x: x.settle(OrderStatus.BLOCKED, "Full", NOW))
    store.update_real_order(USER, 2, lambda x: x)
    service.consider([build(1)], NOW)
    [order] = store.get_real_orders(USER)
    assert (order.status, order.attempts, order.reason) == (OrderStatus.REQUESTED, 2, None)


def test_consideration(store: FirestoreStore) -> None:
    """Should keep when it was."""
    assert store.get_considered_at(USER) is None
    store.save_considered_at(USER, NOW)
    assert store.get_considered_at(USER) == NOW
