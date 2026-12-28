"""Public routes: endpoints that users call, always about themselves."""

from http import HTTPStatus

from fastapi import APIRouter, HTTPException

from cumplo_investor.business.service import NotReadyError
from cumplo_investor.dependencies import CurrentService, CurrentStore, CurrentUser
from cumplo_investor.models import Limits, Person, Rules

router = APIRouter(prefix="/investing")


def _describe(person: Person) -> dict:
    """Show the settings, and what is missing to start."""
    return {
        "mode": person.mode,
        "rules": [x.json() for x in person.rules],
        "limits": person.limits.model_dump(),
        "missing_limits": person.limits.missing,
    }


@router.get("")
def _get_settings(id_user: CurrentUser, store: CurrentStore) -> dict:
    """Get how the user wants to invest."""
    return _describe(store.get_person(id_user))


@router.put("/rules")
def _set_rules(id_user: CurrentUser, payload: Rules, service: CurrentService) -> dict:
    """Replace every rule."""
    return _describe(service.set_rules(id_user, payload.rules))


@router.put("/limits")
def _set_limits(id_user: CurrentUser, payload: Limits, service: CurrentService) -> dict:
    """Replace every limit."""
    return _describe(service.set_limits(id_user, payload))


@router.post("/start")
def _start(id_user: CurrentUser, service: CurrentService) -> dict:
    """
    Start recording what would be done.

    Nothing is invested.

    """
    try:
        return _describe(service.start(id_user))
    except NotReadyError as error:
        raise HTTPException(HTTPStatus.CONFLICT, detail=str(error)) from None


@router.post("/pause")
def _pause(id_user: CurrentUser, service: CurrentService) -> dict:
    """Stop everything."""
    return _describe(service.pause(id_user))


@router.get("/orders")
def _get_orders(id_user: CurrentUser, store: CurrentStore) -> dict:
    """Get what would have been proposed, the latest first."""
    orders = sorted(store.get_orders(id_user), key=lambda x: x.created_at, reverse=True)
    return {"orders": [x.json() for x in orders]}


@router.get("/decisions")
def _get_decisions(id_user: CurrentUser, store: CurrentStore) -> dict:
    """Get why each opportunity was chosen or not, the latest first."""
    decisions = sorted(store.get_decisions(id_user), key=lambda x: x.at, reverse=True)
    return {"decisions": [x.json() for x in decisions]}
