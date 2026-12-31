"""
Requests orders through Pub/Sub.

It's the only file here that may contact anybody, and a test checks it.

"""

from decimal import Decimal

from cumplo_common.integrations.cloud_pubsub import CloudPubSub
from cumplo_common.models import InvestmentRequest, PrivateEvent

from cumplo_investor.models import RealOrder


class PubSubDispatcher:
    """Publishes one message for each order."""

    def dispatch(self, id_user: str, order: RealOrder) -> None:  # noqa: PLR6301
        """
        Request an order.

        It may be repeated, because each one is only sent once.

        """
        request = InvestmentRequest(
            id=order.id_funding_request,
            amount=order.amount,
            entry_fee=order.entry_fee,
            irr=Decimal(str(order.terms.irr)),
            due_date=order.terms.due_date,
            installments=order.terms.installments,
            expires_at=order.expires_at,
        )
        CloudPubSub.publish(content=request.json(), topic=PrivateEvent.INVESTMENT_REQUESTED, id_user=id_user)
