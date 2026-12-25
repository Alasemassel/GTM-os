"""Running the agents from one place: one agent, or every agent that isn't hibernating, each with the same choices the
schedule makes (all audiences and topics, every country, the countries the last Starter Pack search covered). The status says which
are running and about how long each has left: from its progress once it has some, otherwise from how long its last
runs took."""

import statistics
from datetime import date, datetime
from typing import Optional, Sequence, Union

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, select

from .cadence import in_thread, start_conferences, tick
from .content import TOPICS, ensure_audiences
from .db import get_session
from .freshness import aware
from .hibernate import AGENTS, NAMES, AgentId, hibernated
from .linkedin import NO_TOKEN
from .linkedin import TOPICS as LINKEDIN_TOPICS
from .models import TIDY_TRIGGER, ConferenceSearch, ContentSearch, LinkedInSearch, OutreachSearch, Run, utcnow
from .outreach import DEFAULT_STATES

router = APIRouter(prefix="/api/agents")

Row = Union[Run, ConferenceSearch, ContentSearch, OutreachSearch, LinkedInSearch]
HISTORY = 5  # finished runs the typical length is taken from
ENDED = ("completed", "partial")  # runs that went the whole way; stopped and failed ones are no guide


def recent(session: Session, agent: str, limit: int = 20) -> list[Row]:
    if agent == "radar":
        rows: Sequence[Row] = session.exec(select(Run).where(Run.trigger != TIDY_TRIGGER).order_by(Run.id.desc()).limit(limit)).all()
    elif agent == "conferences":
        rows = session.exec(select(ConferenceSearch).order_by(ConferenceSearch.id.desc()).limit(limit)).all()
    elif agent == "content":
        rows = session.exec(select(ContentSearch).order_by(ContentSearch.id.desc()).limit(limit)).all()
    elif agent == "linkedin":
        rows = session.exec(select(LinkedInSearch).order_by(LinkedInSearch.id.desc()).limit(limit)).all()
    else:
        rows = session.exec(select(OutreachSearch).where(OutreachSearch.kind == agent).order_by(OutreachSearch.id.desc()).limit(limit)).all()
    return list(rows)


def running(session: Session, agent: str) -> Optional[Row]:
    if agent == "radar":  # a regroup is an Issue Radar run too: only one at a time
        return session.exec(select(Run).where(Run.status == "running")).first()
    return next((row for row in recent(session, agent) if row.status == "running"), None)


def typical_seconds(rows: Sequence[Row]) -> Optional[int]:
    """The median length of the last few runs that went the whole way."""
    lengths = [
        (aware(row.finished_at) - aware(row.started_at)).total_seconds()
        for row in rows
        if row.status in ENDED and row.finished_at is not None
    ][:HISTORY]
    return round(statistics.median(lengths)) if lengths else None


def remaining_seconds(row: Row, typical: Optional[int], now: datetime) -> Optional[int]:
    """From its own pace once a step is done, otherwise from how long runs usually take. Never below zero."""
    elapsed = (aware(now) - aware(row.started_at)).total_seconds()
    done, total = getattr(row, "done", 0), getattr(row, "total", 0)
    if total > 0 and done > 0:
        return max(0, round(elapsed / done * (total - done)))
    if typical is not None:
        return max(0, round(typical - elapsed))
    return None


def agent_status(session: Session, agent: str, asleep: list[str], now: datetime) -> dict:
    rows = recent(session, agent)
    typical = typical_seconds(rows)
    current = running(session, agent)
    finished = next((row for row in rows if row.status != "running"), None)
    return {
        "agent": agent,
        "name": NAMES[agent],
        "asleep": agent in asleep,
        "running": current is not None,
        "started_at": current.started_at.isoformat() if current else None,
        "done": getattr(current, "done", 0) if current else 0,
        "total": getattr(current, "total", 0) if current else 0,
        "typical_seconds": typical,
        "remaining_seconds": remaining_seconds(current, typical, now) if current else None,
        "last_status": finished.status if finished else None,
        "last_finished_at": finished.finished_at.isoformat() if finished and finished.finished_at else None,
    }


def status(session: Session) -> dict:
    now = utcnow()
    asleep = hibernated(session)
    agents = [agent_status(session, agent, asleep, now) for agent in AGENTS]
    left = [row["remaining_seconds"] for row in agents if row["running"]]
    # The agents run side by side, so all of them are done when the slowest is.
    return {"agents": agents, "running": len(left), "remaining_seconds": max((one for one in left if one is not None), default=None)}


def start_content(app) -> ContentSearch:
    from .routes_content import search_in_background  # the routes own how a search runs

    with Session(app.state.engine) as session:
        audiences = ensure_audiences(session)
        search = ContentSearch(audiences=",".join(str(audience.id) for audience in audiences), topics=",".join(TOPICS))
        session.add(search)
        session.commit()
        session.refresh(search)
    in_thread(search_in_background, app, search.id, f"content-{search.id}", False)
    return search


def start_outreach(app, kind: str) -> OutreachSearch:
    from .routes_outreach import search_in_background

    with Session(app.state.engine) as session:
        last = session.exec(select(OutreachSearch).where(OutreachSearch.kind == kind).order_by(OutreachSearch.id.desc())).first()
        states = last.states if last and last.states else ",".join(DEFAULT_STATES)
        search = OutreachSearch(kind=kind, states=states)
        session.add(search)
        session.commit()
        session.refresh(search)
    in_thread(search_in_background, app, search.id, f"{kind}-{search.id}", False)
    return search


def linkedin_topics(session: Session) -> list[str]:
    """The post topics the last search covered, or with none, as many as fit the spend limit."""
    from .routes_linkedin import within_budget

    last = session.exec(select(LinkedInSearch).order_by(LinkedInSearch.id.desc())).first()
    keys = [key for key in (last.topics.split(",") if last and last.topics else []) if key in LINKEDIN_TOPICS
            and not LINKEDIN_TOPICS[key].people  # billed per person: a people search runs only when asked for
            and not LINKEDIN_TOPICS[key].starter]  # the Starter Pack finder runs its own
    return keys or within_budget(session)


def start_linkedin(app, keys: Optional[list[str]] = None) -> None:
    from .routes_linkedin import search_in_background, start_search

    with Session(app.state.engine) as session:
        search = start_search(app, session, keys or linkedin_topics(session))
    in_thread(search_in_background, app, search.id, f"linkedin-{search.id}", False)


STARTER_LINKEDIN = ("starter_posts",)  # the Starter Pack finder's people half: posts, billed per post, not per person


def start_starter(app) -> Optional[str]:
    """The Starter Pack finder: its organizations by country, then its people on LinkedIn when an Apify token is set,
    the spend limit allows and no LinkedIn search is running. Returns why the people half didn't start, if it didn't."""
    from .routes_linkedin import over_budget

    start_outreach(app, "starter")
    with Session(app.state.engine) as session:
        if app.state.linkedin_fetch(session) is None:
            return NO_TOKEN
        refused = over_budget(session, list(STARTER_LINKEDIN))
        if refused:
            return refused
        if running(session, "linkedin") is not None:
            return "A LinkedIn search is already running: the Starter Pack people search waits for the next run."
    start_linkedin(app, list(STARTER_LINKEDIN))
    return None


def missing_setup(app, session: Session, agent: str) -> Optional[str]:
    """What an agent needs before it can run at all, said so the user can fix it."""
    if agent == "linkedin":
        from .routes_linkedin import over_budget

        if app.state.linkedin_fetch(session) is None:
            return NO_TOKEN
        return over_budget(session, linkedin_topics(session))  # the limit may have been lowered since the last search
    return None


def start(app, agent: str, today: date) -> None:
    from .routes_work import start_run_in_background

    if agent == "radar":
        start_run_in_background(app, "manual")
    elif agent == "conferences":
        start_conferences(app, today)
    elif agent == "content":
        start_content(app)
    elif agent == "linkedin":
        start_linkedin(app)
    elif agent == "starter":
        start_starter(app)
    else:
        raise ValueError(f"Unknown agent: {agent}")


@router.get("/status")
def agents_status(session: Session = Depends(get_session)) -> dict:
    return status(session)


@router.post("/tick")
def schedule_tick(request: Request) -> dict:
    """GTM OS's scheduler calling, every minute: starts each agent that is due (cadence.tick: the set time, hibernation,
    catch-up after the computer was off, any run counting for its period). Returns the trigger of each one started."""
    return {"started": tick(request.app)}


@router.post("/run-all", status_code=202)
def run_all(request: Request, session: Session = Depends(get_session)) -> dict:
    """Starts every agent that isn't hibernating and isn't already running."""
    asleep = hibernated(session)
    for agent in AGENTS:
        if agent not in asleep and running(session, agent) is None and missing_setup(request.app, session, agent) is None:
            start(request.app, agent, date.today())
    return status(session)


@router.post("/{agent}/run", status_code=202)
def run_one(agent: AgentId, request: Request, session: Session = Depends(get_session)) -> dict:
    if agent in hibernated(session):
        raise HTTPException(409, f"{NAMES[agent]} is hibernating. Wake it up in Settings to run it.")
    if running(session, agent) is not None:
        raise HTTPException(409, f"{NAMES[agent]} is already running.")
    missing = missing_setup(request.app, session, agent)
    if missing:
        raise HTTPException(409, missing)
    start(request.app, agent, date.today())
    return status(session)
