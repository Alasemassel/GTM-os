"""Content priorities' routes: connect Search Console, read it, and see what content to make first (priorities.py)."""

import csv
import io
import os
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from . import settings as settings_module
from .content import TOPICS
from .db import get_session
from .hibernate import refuse_if_hibernated
from .models import ContentQuestion, SearchConsolePull, SearchTerm, utcnow
from .priorities import LIMIT, RULES, build
from .search_console import run_pull, service_email

router = APIRouter(prefix="/api/seo")

Action = Literal["write", "improve", "winning"]


def pull_view(pull: Optional[SearchConsolePull]) -> Optional[dict]:
    if pull is None:
        return None
    return {
        "id": pull.id, "status": pull.status, "started_at": pull.started_at.isoformat(),
        "finished_at": pull.finished_at.isoformat() if pull.finished_at else None,
        "site": pull.site, "start_date": pull.start_date, "end_date": pull.end_date, "rows": pull.rows, "error": pull.error,
    }


def latest_pull(session: Session) -> Optional[SearchConsolePull]:
    return session.exec(select(SearchConsolePull).order_by(SearchConsolePull.id.desc())).first()  # type: ignore[union-attr]


def last_completed(session: Session) -> Optional[SearchConsolePull]:
    query = select(SearchConsolePull).where(SearchConsolePull.status == "completed").order_by(SearchConsolePull.id.desc())  # type: ignore[union-attr]
    return session.exec(query).first()


def current_site(request: Request, session: Session) -> str:
    """The property set now, or "" when Search Console isn't connected."""
    source = request.app.state.search_console_factory(session)
    return getattr(source, "site", "") if source is not None else ""


def terms_for(request: Request, session: Session) -> list[SearchTerm]:
    """The stored searches, only while they came from the property set now: after a switch, or a disconnect, the old
    property's numbers are not shown under the new one. They stay stored, so switching back shows them again."""
    done = last_completed(session)
    if done is None or not current_site(request, session) or done.site != current_site(request, session):
        return []
    return list(session.exec(select(SearchTerm).where(SearchTerm.pull_id == done.id)).all())  # only the checked pull's searches


@router.get("/status")
def status(request: Request, session: Session = Depends(get_session)) -> dict:
    current = settings_module.read(session)
    site = current_site(request, session)
    done = last_completed(session)
    return {
        "connected": bool(site),
        "demo": bool(getattr(request.app.state, "demo", False)),
        "site": site or current.search_console_site,
        "service_email": service_email(current.search_console_key.get_secret_value()),
        "pull": pull_view(latest_pull(session)),
        "stale": bool(site) and (done is None or done.site != site),  # nothing read yet for the property set now
    }


def pull_in_background(app, pull_id: int) -> None:
    with Session(app.state.engine) as session:
        pull = session.get(SearchConsolePull, pull_id)
        try:
            source = app.state.search_console_factory(session)
            if source is None:
                raise RuntimeError("Search Console isn't connected.")
            run_pull(session, source, pull)
        except Exception as error:  # never leave a pull stuck as "running"
            session.rollback()
            pull = session.get(SearchConsolePull, pull_id)
            pull.status, pull.error, pull.finished_at = "failed", str(error)[:300], utcnow()
            session.add(pull)
            session.commit()


@router.post("/pulls", status_code=202)
def start_pull(request: Request, background: BackgroundTasks, session: Session = Depends(get_session)) -> dict:
    refuse_if_hibernated(session, "content")
    if request.app.state.search_console_factory(session) is None:
        raise HTTPException(409, "Connect Search Console first: add the service account key and the property.")
    running = latest_pull(session)
    if running is not None and running.status == "running":
        raise HTTPException(409, "Search Console is already being read.")
    pull = SearchConsolePull(owner=os.getpid())  # the background task runs in this process
    session.add(pull)
    try:
        session.commit()  # the database allows one running pull, so two Refresh presses at once can't both start one
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Search Console is already being read.") from None
    session.refresh(pull)
    background.add_task(pull_in_background, request.app, pull.id)
    return pull_view(pull)  # type: ignore[return-value]


def chosen(request: Request, session: Session, action: Optional[str], topic: Optional[str]) -> list[dict]:
    questions = list(session.exec(select(ContentQuestion).where(ContentQuestion.url.like("http%"), ContentQuestion.url.not_like("%.invalid/%"))).all())
    from .seo_volume import load  # seo_volume reads the topics from here

    topics = build(questions, terms_for(request, session), limit=None, volumes=load(session))  # filters first, then the limit
    if action:
        topics = [item for item in topics if item["action"] == action]
    if topic:
        topics = [item for item in topics if item["topic"] == topic]
    return topics


@router.get("/priorities")
def priorities(
    request: Request, action: Optional[Action] = None, topic: Optional[Literal["ai_agents", "automation", "sovereignty"]] = None, session: Session = Depends(get_session)
) -> dict:
    every = chosen(request, session, None, topic)
    counts = {name: sum(1 for item in every if item["action"] == name) for name in ("write", "improve", "winning")}
    return {"topics": [item for item in every if not action or item["action"] == action][:LIMIT], "counts": counts, "rules": RULES}


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def cell(text: str) -> str:
    """Text a spreadsheet won't run as a formula: a search such as "=1+1" is written as '=1+1."""
    return f"'{text}" if text.startswith(FORMULA_START) else text


@router.get("/priorities.csv")
def priorities_csv(
    request: Request, action: Optional[Action] = None, topic: Optional[Literal["ai_agents", "automation", "sovereignty"]] = None, session: Session = Depends(get_session)
) -> Response:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([
        "rank", "topic", "action", "extra_clicks_90_days", "why", "subject", "forum_questions", "times_asked", "google_impressions", "google_clicks",
        "average_position", "page", "searches", "questions",
    ])
    for rank, item in enumerate(chosen(request, session, action, topic)[:LIMIT], start=1):
        writer.writerow([
            rank, cell(item["title"]), item["action"], item["score"], cell(item["reason"]), TOPICS[item["topic"]].label if item["topic"] in TOPICS else "",
            item["forum"]["questions"], item["forum"]["seen"], item["google"]["impressions"], item["google"]["clicks"],
            item["google"]["position"] if item["google"]["position"] is not None else "", cell(item["page"]),
            cell(" | ".join(term["query"] for term in item["terms"])), cell(" | ".join(question["question"] for question in item["questions"])),
        ])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="content-priorities.csv"'})
