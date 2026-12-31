"""Public routes: endpoints that users call, always about themselves."""

from http import HTTPStatus

from cumplo_common.models import BaseModel
from fastapi import APIRouter, HTTPException

from cumplo_investor.business.service import NotReadyError
from cumplo_investor.dependencies import CurrentService, CurrentStore, CurrentUser
from cumplo_investor.models import Limits, Mode, Person, Rules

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


class ModeChange(BaseModel):
    """What to do with the opportunities from now on."""

    mode: Mode


@router.put("/mode")
def _set_mode(id_user: CurrentUser, payload: ModeChange, service: CurrentService) -> dict:
    """Choose between nothing, a practice and ordering automatically."""
    try:
        return _describe(service.set_mode(id_user, payload.mode))
    except NotReadyError as error:
        raise HTTPException(HTTPStatus.CONFLICT, detail=str(error)) from None


@router.post("/pause")
def _pause(id_user: CurrentUser, service: CurrentService) -> dict:
    """
    Stop ordering, and say which orders may still be sent.

    Only the permission in cumplo-accountant stops those.

    """
    return _describe(service.pause(id_user)) | {"may_still_be_sent": service.get_requested(id_user)}


@router.get("/orders")
def _get_orders(id_user: CurrentUser, store: CurrentStore) -> dict:
    """
    Get what was ordered, and what would have been while practising.

    The latest first.

    """
    orders = {"orders": store.get_orders(id_user), "real_orders": store.get_real_orders(id_user)}
    return {k: [x.json() for x in sorted(v, key=lambda x: x.created_at, reverse=True)] for k, v in orders.items()}


@router.get("/decisions")
def _get_decisions(id_user: CurrentUser, store: CurrentStore) -> dict:
    """Get why each opportunity was chosen or not, the latest first."""
    decisions = sorted(store.get_decisions(id_user), key=lambda x: x.at, reverse=True)
    return {"decisions": [x.json() for x in decisions]}
