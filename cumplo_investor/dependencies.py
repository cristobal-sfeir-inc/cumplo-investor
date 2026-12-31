"""
Dependencies injected into the routers.

This is where the ports get their adapters.

"""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from google.cloud.firestore import Client

from cumplo_investor.business.service import InvestingService
from cumplo_investor.integrations.firestore import FirestoreStore
from cumplo_investor.integrations.pubsub import PubSubDispatcher
from cumplo_investor.ports import Dispatcher, Store
from cumplo_investor.utils.constants import INVESTING_DATABASE, PROJECT_ID


@lru_cache(maxsize=1)
def get_store() -> Store:
    """Get where everything is kept, sharing its connections."""
    return FirestoreStore(Client(project=PROJECT_ID or None, database=INVESTING_DATABASE))


CurrentStore = Annotated[Store, Depends(get_store)]


def get_dispatcher() -> Dispatcher:
    """Get who takes the orders."""
    return PubSubDispatcher()


def get_service(store: CurrentStore, dispatcher: Annotated[Dispatcher, Depends(get_dispatcher)]) -> InvestingService:
    """Get who applies the rules."""
    return InvestingService(store, dispatcher)


def get_id_user(request: Request) -> str:
    """Get who makes the request."""
    return str(request.state.user.id)


CurrentService = Annotated[InvestingService, Depends(get_service)]
CurrentUser = Annotated[str, Depends(get_id_user)]
