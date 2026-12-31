"""Private routes: endpoints that only the system calls."""

from datetime import datetime
from http import HTTPStatus

from cumplo_common.dependencies import is_admin
from cumplo_common.models import FundingRequest, Holdings, InvestmentResult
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


@router.post("/opportunities/held")
def _get_held(id_user: CurrentUser, payload: list[FundingRequest], service: CurrentService) -> dict:
    """Get which opportunities are ordered automatically, so that nobody is alerted about them."""
    return {"held": service.get_held(id_user, payload)}


@router.post("/settlements", status_code=HTTPStatus.NO_CONTENT)
def _settle(request: Request, id_user: CurrentUser, payload: InvestmentResult, service: CurrentService) -> None:
    """Note what happened to an order of the user in the event."""
    if not getattr(request.state, "event", None):
        raise HTTPException(HTTPStatus.FORBIDDEN, detail="It only comes from the system")
    service.settle(id_user, payload)
