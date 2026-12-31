import json
from base64 import b64encode
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from cumplo_common.database import firestore
from cumplo_common.models import User
from fastapi.testclient import TestClient

from cumplo_investor.dependencies import get_dispatcher, get_store
from cumplo_investor.main import app
from cumplo_investor.models import Limits
from tests.conftest import USER, MemoryStore, build, holdings, limits, person

HEADERS = {"X-API-KEY": "key"}
RULE = {
    "name": "Short", "filter": {"maximum_duration": 200, "minimum_monthly_net_return": 0.01}, "amount": 100_000,
    "expires_in_minutes": 30, "from_hour": 0, "to_hour": 24,
}  # fmt: skip


@pytest.fixture
def user() -> User:
    values = {"id": USER, "name": "Someone", "api_key": "key", "email": "a@example.com", "is_admin": True}
    return User.model_validate(values)


@pytest.fixture
def api(
    user: User, store: MemoryStore, dispatcher: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient]:
    users = MagicMock()
    users.get.return_value = user
    monkeypatch.setitem(firestore.client.__dict__, "users", users)
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_dispatcher] = lambda: dispatcher
    yield TestClient(app)
    app.dependency_overrides.clear()


def push(content: object, at: datetime | None = None) -> dict:
    data = b64encode(json.dumps(content).encode()).decode()
    message = {"data": data, "messageId": "1", "attributes": {"id_user": USER}}
    return {"message": message | ({"publish_time": at.isoformat()} if at else {}), "subscription": "x"}


def test_from_settings_to_order(api: TestClient, store: MemoryStore) -> None:
    """Should configure, start, receive a portfolio and opportunities, and show the result."""
    now = datetime.now(UTC)
    assert api.get("/investing", headers=HEADERS).json()["missing_limits"] == list(Limits.model_fields)
    practice = {"mode": "DRY_RUN"}
    assert api.put("/investing/mode", json=practice, headers=HEADERS).status_code == 409
    assert api.put("/investing/rules", json={"rules": [RULE]}, headers=HEADERS).json()["rules"][0]["amount"] == 100_000
    assert api.put("/investing/limits", json=limits().json(), headers=HEADERS).json()["missing_limits"] == []
    assert api.put("/investing/mode", json=practice, headers=HEADERS).json()["mode"] == "DRY_RUN"

    assert api.post("/holdings", json=push(holdings(as_of=now).json())).status_code == 204
    assert api.post("/opportunities", json=push([build(1).json()], now)).status_code == 204
    [order] = api.get("/investing/orders", headers=HEADERS).json()["orders"]
    assert (order["id_funding_request"], order["amount"], order["rule"]) == (1, 100_000, "Short")
    assert api.get("/investing/decisions", headers=HEADERS).json()["decisions"][0]["reasons"] == []
    assert api.post("/investing/pause", headers=HEADERS).json()["mode"] == "OFF"
    assert len(store.orders) == 1


@pytest.mark.parametrize(
    "change", [{"filter": {}}, {"amount": 99_999}, {"from_hour": 9, "to_hour": 9}, {"expires_in_minutes": 0}]
)
def test_wrong_rules(api: TestClient, change: dict) -> None:
    """Should explain what is wrong and keep nothing."""
    assert api.put("/investing/rules", json={"rules": [RULE | change]}, headers=HEADERS).status_code == 422
    assert api.get("/investing", headers=HEADERS).json()["rules"] == []


def test_wrong_limits(api: TestClient) -> None:
    """Should refuse negative amounts."""
    assert api.put("/investing/limits", json={"per_day": -1}, headers=HEADERS).status_code == 422


def test_opportunities_come_only_from_the_system(api: TestClient, store: MemoryStore, user: User) -> None:
    """Should refuse anybody else, and readings without a date."""
    store.person = person()
    assert api.post("/opportunities", json=push([])).status_code == 400
    user.is_admin = False
    assert api.post("/opportunities", json=push([build().json()], datetime.now(UTC))).status_code == 403
    assert api.get("/investing").status_code in {401, 403}
    assert not store.orders


def test_cannot_invest() -> None:
    """Should contain no way to contact Cumplo, and only one to contact the rest of the system."""
    files = {x.name: x.read_text().lower() for x in Path("cumplo_investor").rglob("*.py")}
    for word in ("httpx", "requests.", "urllib.request", "cumplo.cl", "password"):
        assert not [name for name, code in files.items() if word in code]
    assert [name for name, code in files.items() if "cloudpubsub" in code] == ["pubsub.py"]
    assert files["pubsub.py"].count("publish(") == 1


def test_automatic(api: TestClient, store: MemoryStore, dispatcher: MagicMock) -> None:
    """Should request an order, hold its alert and note the answers, which only the system can give."""
    now = datetime.now(UTC)
    store.person, store.holdings = person(), holdings(as_of=now)
    assert api.put("/investing/mode", json={"mode": "AUTOMATIC"}, headers=HEADERS).json()["mode"] == "AUTOMATIC"
    assert api.post("/opportunities/held", json=[build(1).json()], headers=HEADERS).json() == {"held": [1]}
    assert api.post("/opportunities", json=push([build(1).json()], now)).status_code == 204
    dispatcher.dispatch.assert_called_once()

    result = {"id": 1, "status": "accepted", "at": now.isoformat()}
    assert api.post("/settlements", json=result, headers=HEADERS).status_code == 403
    assert api.post("/settlements", json=push(result)).status_code == 204
    [order] = api.get("/investing/orders", headers=HEADERS).json()["real_orders"]
    assert (order["id_funding_request"], order["status"]) == (1, "accepted")
    assert api.post("/opportunities/held", json=[build(1).json()]).status_code == 401
    assert api.put("/investing/mode", json={"mode": "MAYBE"}, headers=HEADERS).status_code == 422
