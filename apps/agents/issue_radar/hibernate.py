"""Hibernating agents: a hibernated agent leaves the sidebar and doesn't run, neither by itself on the schedule nor when
asked, until it is woken up in Settings. What it found is kept. Saved as one setting: the agents' ids, comma-separated."""

from typing import Literal, get_args

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from .db import get_session
from .models import Setting

router = APIRouter(prefix="/api/agents")

AgentId = Literal["radar", "screen", "conferences", "content", "msa", "mosque", "network", "linkedin"]
AGENTS: tuple[str, ...] = get_args(AgentId)
NAMES = {
    "radar": "Issue Radar", "screen": "The Israel screen", "conferences": "The conference search", "content": "Content ideas",
    "msa": "The MSA finder", "mosque": "The mosque finder", "network": "The network finder", "linkedin": "The LinkedIn finder",
}
KEY = "hibernated"


def hibernated(session: Session) -> list[str]:
    row = session.get(Setting, KEY)
    asleep = set(row.value.split(",")) if row is not None and row.value else set()
    return [agent for agent in AGENTS if agent in asleep]


def refuse_if_hibernated(session: Session, agent: str) -> None:
    if agent in hibernated(session):
        raise HTTPException(409, f"{NAMES[agent]} is hibernating. Wake it up in Settings to run it.")


def save(session: Session, asleep: list[str]) -> list[str]:
    row = session.get(Setting, KEY) or Setting(key=KEY)
    row.value = ",".join(agent for agent in AGENTS if agent in asleep)
    session.add(row)
    session.commit()
    return hibernated(session)


@router.get("/hibernated")
def list_hibernated(session: Session = Depends(get_session)) -> list[str]:
    return hibernated(session)


@router.put("/{agent}/hibernate")
def hibernate(agent: AgentId, session: Session = Depends(get_session)) -> list[str]:
    return save(session, [*hibernated(session), agent])


@router.delete("/{agent}/hibernate")
def wake(agent: AgentId, session: Session = Depends(get_session)) -> list[str]:
    return save(session, [one for one in hibernated(session) if one != agent])
