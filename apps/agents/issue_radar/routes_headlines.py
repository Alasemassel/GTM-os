"""Headlines for the part of the dashboard you are looking at: read the newest set for a view, or have the AI write one."""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session

from .agents.real import NotConfigured
from .agents.retry import DailyLimitReached, RateLimited
from .db import get_session
from .headlines import headline_prompt, headline_view, latest, read_headlines, save_headlines, scope_key, snapshot_for

router = APIRouter(prefix="/api/headlines")

Scope = Literal["overview", "complaints", "content", "events", "msa", "mosque", "network"]


class View(BaseModel):
    """One view: a scope and the filters set on it. Every filter is optional."""

    scope: Scope
    app: str = ""
    source: str = ""
    issue: str = ""
    days: str = ""
    audience: str = ""
    topic: str = ""
    status: str = ""

    def filters(self) -> dict[str, str]:
        return {name: str(value)[:80] for name, value in self.model_dump().items() if name != "scope" and value}


@router.get("")
def read(view: View = Depends(), session: Session = Depends(get_session)) -> Optional[dict]:
    return headline_view(latest(session, scope_key(view.scope, view.filters())))


@router.post("", status_code=201)
def write(view: View, request: Request, session: Session = Depends(get_session)) -> dict:
    """One AI call writes headlines from the facts counted for this view."""
    try:
        snapshot = snapshot_for(session, view.scope, view.filters())
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    prompt = headline_prompt(snapshot)
    if prompt is None:
        raise HTTPException(422, "Nothing in this view to write headlines about yet.")
    try:
        reply = str(request.app.state.agent_factory(session).ask(prompt))
    except NotConfigured as error:
        raise HTTPException(422, str(error)) from error
    except (DailyLimitReached, RateLimited) as error:
        raise HTTPException(429, str(error)) from error
    except Exception as error:
        raise HTTPException(502, f"The model could not write headlines: {str(error)[:200]}") from error
    try:
        items = read_headlines(reply)
    except ValueError as error:
        raise HTTPException(502, str(error)) from error
    return headline_view(save_headlines(session, scope_key(view.scope, view.filters()), snapshot.label, items)) or {}
