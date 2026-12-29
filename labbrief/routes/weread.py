"""Personal desktop endpoints for browser sign-in and explicit shelf subscriptions."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from labbrief.feeds import weread, weread_feed, weread_web

router = APIRouter(prefix="/api/weread")


class LoginStatus(BaseModel):
    state: str
    message: str
    connected: bool
    available: bool


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=f"^{weread_web.BOOK.pattern}$")


def _call(operation, *args):
    try:
        return operation(*args)
    except weread_web.Unavailable as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/status", response_model=LoginStatus)
def status():
    return _call(weread.status)


@router.post("/login", response_model=LoginStatus)
def login():
    return _call(weread.login)


@router.post("/cancel", response_model=LoginStatus)
def cancel():
    return _call(weread.cancel)


@router.post("/logout", response_model=LoginStatus)
def logout():
    return _call(weread.logout)


@router.post("/shelf")
def shelf():
    return {"accounts": [{"id": row["id"], "name": row["name"]} for row in _call(weread.accounts)]}


@router.post("/subscribe")
def subscribe(form: Selection):
    return _call(weread_feed.subscribe, form.id)
