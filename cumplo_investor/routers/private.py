"""Private routes: endpoints that only the system calls, through Pub/Sub."""

from datetime import datetime
from http import HTTPStatus

from cumplo_common.dependencies import is_admin
from cumplo_common.models import FundingRequest, Holdings
from fastapi import APIRouter, Depends, HTTPException
from fastapi.requests import Request

from cumplo_investor.dependencies import CurrentService, CurrentStore, CurrentUser

router = APIRouter()


@router.post("/opportunities", status_code=HTTPStatus.NO_CONTENT, dependencies=[Depends(is_admin)])
def _consider(request: Request, payload: list[FundingRequest], service: CurrentService) -> None:
    """Consider the available opportunities for everybody."""
    event = getattr(request.state, "event", None)
    if not event or not event.message.publish_time:
        raise HTTPException(HTTPStatus.BAD_REQUEST, detail="The reading has no date")
    service.consider(payload, datetime.fromisoformat(event.message.publish_time))


@router.post("/holdings", status_code=HTTPStatus.NO_CONTENT)
def _save_holdings(id_user: CurrentUser, payload: Holdings, store: CurrentStore) -> None:
    """Keep what the user in the event has."""
    store.save_holdings(id_user, payload)
