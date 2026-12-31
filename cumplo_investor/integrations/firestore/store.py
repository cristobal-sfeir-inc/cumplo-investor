"""
Keeps rules, orders and decisions in Firestore.

- `people/{id_user}`: settings. Every order changes this document, which makes them wait for each other.
- `people/{id_user}/state/holdings` and `/state/board`: latest portfolio, and latest reasons by opportunity.
- `people/{id_user}/state/consideration`: when the opportunities were last considered.
- `people/{id_user}/orders/{run}-{id}`: by opportunity, in each run. The first run had no name, so it's only the ID.
- `people/{id_user}/real_orders/{id}`: by opportunity. Those are really requested.
- `people/{id_user}/decisions/{id}`: by opportunity.

"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from cumplo_common.models import BaseModel, Holdings
from google.cloud.firestore import Client, DocumentReference, FieldFilter, Transaction
from google.cloud.firestore import transactional as run_in_transaction

from cumplo_investor.business.evaluation import Evaluation
from cumplo_investor.models import Decision, Mode, Order, Person, RealOrder
from cumplo_investor.ports import Evaluate

BATCH_SIZE = 400


class FirestoreStore:
    """Everything that is known about each person, kept in Firestore."""

    def __init__(self, client: Client) -> None:
        self._client = client
        self._people = client.collection("people")

    def list_active(self) -> list[str]:
        """Get who has it turned on."""
        return [x.id for x in self._people.where(filter=FieldFilter("mode", "!=", Mode.OFF.value)).stream()]

    def get_person(self, id_user: str) -> Person:
        """
        Get how somebody wants to invest.

        Without settings, it's off.

        """
        return _read(self._people.document(id_user), Person) or Person()

    def update_person(self, id_user: str, change: Callable[[Person], Person]) -> Person:
        """Change the settings atomically."""
        document = self._people.document(id_user)

        @run_in_transaction
        def update(transaction: Transaction) -> Person:
            person = change(_read(document, Person, transaction) or Person())
            transaction.set(document, _dump(person))
            return person

        return update(self._client.transaction())

    def get_holdings(self, id_user: str) -> Holdings | None:
        """Get the latest known portfolio."""
        return _read(self._state(id_user, "holdings"), Holdings)

    def save_holdings(self, id_user: str, holdings: Holdings) -> None:
        """Keep a portfolio, unless there's a newer one."""
        document = self._state(id_user, "holdings")

        @run_in_transaction
        def save(transaction: Transaction) -> None:
            known = _read(document, Holdings, transaction)
            if not known or known.as_of < holdings.as_of:
                transaction.set(document, _dump(holdings))

        save(self._client.transaction())

    def get_orders(self, id_user: str) -> list[Order]:
        """Get every practice order."""
        return [Order.model_validate(x.to_dict()) for x in self._people.document(id_user).collection("orders").stream()]

    def get_real_orders(self, id_user: str) -> list[RealOrder]:
        """Get every real order."""
        orders = self._people.document(id_user).collection("real_orders").stream()
        return [RealOrder.model_validate(x.to_dict()) for x in orders]

    def update_real_order(self, id_user: str, id_order: int, change: Callable[[RealOrder], RealOrder]) -> None:
        """Change a real order atomically, if it exists."""
        document = self._people.document(id_user).collection("real_orders").document(str(id_order))

        @run_in_transaction
        def update(transaction: Transaction) -> None:
            if (order := _read(document, RealOrder, transaction)) and (changed := change(order)) != order:
                transaction.set(document, _dump(changed))

        update(self._client.transaction())

    def place(self, id_user: str, evaluate: Evaluate) -> Evaluation:
        """
        Decide with everything locked, and create the order if there's one.

        It uses the real orders or the practice ones, depending on the mode at that moment.

        """
        document = self._people.document(id_user)

        @run_in_transaction
        def place(transaction: Transaction) -> Evaluation:
            person = _read(document, Person, transaction) or Person()
            holdings = _read(self._state(id_user, "holdings"), Holdings, transaction)
            is_real = person.mode is Mode.AUTOMATIC
            collection, model = (
                document.collection("real_orders" if is_real else "orders"),
                RealOrder if is_real else Order,
            )
            orders = [model.model_validate(x.to_dict()) for x in collection.stream(transaction=transaction)]
            result = evaluate(person, holdings, orders)
            if result.order:
                # NOTE: A real order replaces its earlier attempt, which was never sent
                write = transaction.set if is_real else transaction.create
                write(collection.document(_get_id(result.order)), _dump(result.order))
                transaction.update(document, {"orders": person.orders + 1})
            return result

        return place(self._client.transaction())

    def get_considered_at(self, id_user: str) -> datetime | None:
        """Get when the opportunities were last considered for somebody, without errors."""
        data = self._state(id_user, "consideration").get().to_dict()
        return data["at"] if data else None

    def save_considered_at(self, id_user: str, at: datetime) -> None:
        """Note that the opportunities were considered for somebody."""
        self._state(id_user, "consideration").set({"at": at})

    def get_decisions(self, id_user: str) -> list[Decision]:
        """Get the latest decision about each opportunity."""
        decisions = self._people.document(id_user).collection("decisions").stream()
        return [Decision.model_validate(x.to_dict()) for x in decisions]

    def save_decisions(self, id_user: str, decisions: list[Decision]) -> None:
        """Keep the decisions that changed."""
        board = self._state(id_user, "board")
        known = board.get().to_dict() or {}
        current = {str(x.id_funding_request): x.reasons for x in decisions}
        changed = [x for x in decisions if known.get(str(x.id_funding_request)) != x.reasons]
        collection = self._people.document(id_user).collection("decisions")
        for start in range(0, len(changed), BATCH_SIZE):
            batch = self._client.batch()
            for decision in changed[start : start + BATCH_SIZE]:
                batch.set(collection.document(str(decision.id_funding_request)), _dump(decision))
            batch.commit()
        if current != known:
            board.set(current)

    def _state(self, id_user: str, name: str) -> DocumentReference:
        """Get one of the documents that are replaced on each reading."""
        return self._people.document(id_user).collection("state").document(name)


def _get_id(order: Order) -> str:
    """Get the ID of an order, which allows only one for each opportunity in a run."""
    return f"{order.run}-{order.id_funding_request}" if order.run else str(order.id_funding_request)


def _dump(model: BaseModel) -> dict[str, Any]:
    """Convert a model to what Firestore keeps."""
    return model.model_dump(mode="json")


def _read[Model: BaseModel](
    document: DocumentReference, model: type[Model], transaction: Transaction | None = None
) -> Model | None:
    """Read a document, if it exists."""
    data = document.get(transaction=transaction).to_dict()
    return model.model_validate(data) if data else None
