import json
import threading
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session, select

from .board import EditRefused, merge_issues, split_issue
from .agents.real import NotConfigured
from .agents.retry import DailyLimitReached, RateLimited
from .dashboard import build_competitor, build_dashboard, slug
from .digest import digest_prompt
from .issue_stats import detail_stats
from .db import get_session
from .hibernate import refuse_if_hibernated
from .models import TIDY_TRIGGER, Complaint, Digest, InterviewNote, Issue, Run, SourceResult, TrackedApp, utcnow
from .pipeline import run_collection
from .routes import issue_view
from .cadence import CADENCE, upcoming
from .schedule import local_now
from .settings import read
from .stores import RATING_DAYS, export_csv, rating_stats, store_ids

router = APIRouter(prefix="/api")


class NoteCreate(BaseModel):
    who: str
    date: str
    said: str
    pain: int = Field(default=3, ge=1, le=5)

    @field_validator("who", "said", "date")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("This can't be empty.")
        return value.strip()


def note_view(note: InterviewNote) -> dict:
    return {"id": note.id, "who": note.who, "date": note.date, "said": note.said, "pain": note.pain}


class MergeRequest(BaseModel):
    into: int
    merge: list[int]


class SplitRequest(BaseModel):
    complaint_ids: list[int]
    title: str


def issue_or_404(session: Session, issue_id: int) -> Issue:
    issue = session.get(Issue, issue_id)
    if not issue:
        raise HTTPException(404, "Issue not found.")
    return issue


# Defined before /issues/{issue_id} routes so "merge" is never read as an id.
@router.post("/issues/merge")
def merge(body: MergeRequest, session: Session = Depends(get_session)) -> dict:
    survivor = issue_or_404(session, body.into)
    merged = [issue_or_404(session, issue_id) for issue_id in dict.fromkeys(body.merge) if issue_id != body.into]
    if body.into in body.merge:
        merged.append(survivor)  # refused below with a clear message
    try:
        return issue_view(merge_issues(session, survivor, merged))
    except EditRefused as refusal:
        session.rollback()
        raise HTTPException(422, str(refusal)) from refusal


@router.post("/issues/{issue_id}/split", status_code=201)
def split(issue_id: int, body: SplitRequest, session: Session = Depends(get_session)) -> dict:
    issue = issue_or_404(session, issue_id)
    try:
        return issue_view(split_issue(session, issue, body.complaint_ids, body.title))
    except EditRefused as refusal:
        session.rollback()
        raise HTTPException(422, str(refusal)) from refusal


ISSUE_COMPLAINTS = 3000  # newest first: the issue page breaks them all down by app, source and month, so it needs every one


@router.get("/issues/{issue_id}")
def issue_detail(issue_id: int, session: Session = Depends(get_session)) -> dict:
    issue = session.get(Issue, issue_id)
    if not issue:
        raise HTTPException(404, "Issue not found.")
    notes = session.exec(select(InterviewNote).where(InterviewNote.issue_id == issue_id).order_by(InterviewNote.id)).all()
    complaints = session.exec(
        select(Complaint).where(Complaint.issue_id == issue_id).order_by(Complaint.posted_at.desc(), Complaint.id.desc()).limit(ISSUE_COMPLAINTS)
    ).all()
    apps = {item.id: item.name for item in session.exec(select(TrackedApp))}
    return {
        **issue_view(issue),
        "notes": [note_view(note) for note in notes],
        "note_count": len(notes),
        "notes_needed": read(session).interview_threshold,
        "stats": detail_stats(session, issue_id),
        "complaints": [
            {"id": c.id, "app": apps.get(c.app_id, "Unknown"), "source": c.source, "url": c.url, "text": c.text[:1000],
             "posted_at": c.posted_at.isoformat(), "found_at": c.found_at.isoformat()} for c in complaints
        ],
    }


@router.post("/issues/{issue_id}/notes", status_code=201)
def add_note(issue_id: int, body: NoteCreate, session: Session = Depends(get_session)) -> dict:
    if not session.get(Issue, issue_id):
        raise HTTPException(404, "Issue not found.")
    note = InterviewNote(issue_id=issue_id, **body.model_dump())
    session.add(note)
    session.commit()
    session.refresh(note)
    return note_view(note)


@router.delete("/notes/{note_id}", status_code=204)
def delete_note(note_id: int, session: Session = Depends(get_session)) -> Response:
    note = session.get(InterviewNote, note_id)
    if not note:
        raise HTTPException(404, "Note not found.")
    session.delete(note)
    session.commit()
    return Response(status_code=204)


@router.get("/dashboard")
def dashboard(
    now: Optional[str] = None, feed: Literal["found", "posted"] = "found",
    posted: Optional[int] = Query(None, ge=1, le=3650, description="Top issues from complaints posted in the last N days"),
    session: Session = Depends(get_session),
) -> dict:
    moment = datetime.fromisoformat(now) if now else None
    return {**build_dashboard(session, moment, feed, posted), "ratings": rating_stats(session, days=RATING_DAYS, now=moment)}


def app_by_slug(session: Session, app_slug: str) -> TrackedApp:
    app = next((item for item in session.exec(select(TrackedApp)) if slug(item.name) == app_slug), None)
    if app is None:
        raise HTTPException(404, "No app on the watchlist has that address.")
    return app


def digest_view(digest: Optional[Digest]) -> Optional[dict]:
    return {"text": digest.text, "created_at": digest.created_at.isoformat(), "days": digest.days} if digest else None


@router.get("/competitors/{app_slug}")
def competitor(app_slug: str, now: Optional[str] = None, session: Session = Depends(get_session)) -> dict:
    app = app_by_slug(session, app_slug)
    moment = datetime.fromisoformat(now) if now else None
    latest = session.exec(select(Digest).where(Digest.app_id == app.id).order_by(Digest.created_at.desc())).first()  # type: ignore[attr-defined]
    return {
        **build_competitor(session, app, moment),
        "ratings": rating_stats(session, app_ids=[app.id], days=RATING_DAYS, now=moment),
        "app_id": app.id,
        "store_ids": store_ids(app),
        "digest": digest_view(latest),
    }


@router.get("/reviews.csv")
def reviews_csv(app: Optional[str] = None, session: Session = Depends(get_session)) -> Response:
    """Every stored store review, or one app's, in the reference project's CSV columns."""
    owner = app_by_slug(session, app) if app else None
    name = f"reviews-{slug(owner.name)}.csv" if owner else "reviews.csv"
    return Response(export_csv(session, owner), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class DigestRequest(BaseModel):
    days: int = Field(default=30, ge=7, le=365)


@router.post("/competitors/{app_slug}/digest")
def make_digest(app_slug: str, body: DigestRequest, request: Request, session: Session = Depends(get_session)) -> dict:
    """The model reads the app's recent reviews and complaints (text and stars only, never who wrote them)."""
    app = app_by_slug(session, app_slug)
    prompt = digest_prompt(session, app, body.days)
    if prompt is None:
        raise HTTPException(422, f"Nothing found about {app.name} in the last {body.days} days to summarize.")
    try:
        agent = request.app.state.agent_factory(session)
        text = str(agent.ask(prompt)).strip()
    except NotConfigured as error:
        raise HTTPException(422, str(error)) from error
    except (DailyLimitReached, RateLimited) as error:
        raise HTTPException(429, str(error)) from error
    except Exception as error:
        raise HTTPException(502, f"The model could not write the digest: {str(error)[:200]}") from error
    if not text:
        raise HTTPException(502, "The model sent back an empty digest. Try again.")
    digest = Digest(app_id=app.id, days=body.days, text=text)
    session.add(digest)
    session.commit()
    session.refresh(digest)
    return digest_view(digest) or {}


def run_view(run: Run) -> dict:
    return {
        "id": run.id, "started_at": run.started_at.isoformat(), "trigger": run.trigger, "status": run.status,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None, "note": run.note,
    }


def run_in_background(request_app, run_id: int) -> None:
    with Session(request_app.state.engine) as session:
        run = session.get(Run, run_id)
        try:
            agent = request_app.state.agent_factory(session)
            run_collection(
                session, agent, bus=request_app.state.bus, run=run, should_stop=lambda: run_id in request_app.state.stop_requests,
                collect=run.trigger != TIDY_TRIGGER,
            )
        except Exception as error:  # never leave a run stuck as "running"
            session.rollback()
            run = session.get(Run, run_id)
            run.status, run.error = "failed", str(error)[:300]
            run.finished_at = utcnow()
            session.add(run)
            session.commit()
            request_app.state.bus.publish({"type": "run_finished", "run_id": run_id, "status": "failed", "error": run.error})


def start_run_in_background(app, trigger: str, wait: bool = False) -> Optional[Run]:
    """Starts a run outside a request (the daily schedule). Returns None if one is already going."""
    with Session(app.state.engine) as session:
        if session.exec(select(Run).where(Run.status == "running")).first():
            return None
        run = Run(trigger=trigger)
        session.add(run)
        session.commit()
        session.refresh(run)
    if wait:
        run_in_background(app, run.id)
    else:
        threading.Thread(target=run_in_background, args=(app, run.id), name=f"run-{run.id}", daemon=True).start()
    return run


@router.get("/schedule")
def schedule(session: Session = Depends(get_session)) -> dict:
    current = read(session)
    if not current.schedule_enabled:
        return {"enabled": False, "time": current.schedule_time, "next_run_at": None, "agents": None, "every": CADENCE}
    agents = upcoming(session, local_now(), current.schedule_time)
    # next_run_at is Issue Radar's, which the dashboard has always shown.
    return {"enabled": True, "time": current.schedule_time, "next_run_at": agents["radar"], "agents": agents, "every": CADENCE}


@router.post("/runs/{run_id}/stop", status_code=202)
def stop_run(run_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    """Asks a running search to stop. It finishes the step it is on (one model call at most), then stops."""
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "No such run.")
    if run.status != "running":
        raise HTTPException(409, "This search is not running.")
    request.app.state.stop_requests.add(run_id)
    request.app.state.bus.publish({"type": "run_stopping", "run_id": run_id})
    return run_view(run)


@router.post("/runs", status_code=202)
def start_run(
    request: Request, background: BackgroundTasks, session: Session = Depends(get_session), regroup: bool = False
) -> dict:
    """Starts a search. `regroup=true` searches nothing: the model groups what is still ungrouped, then merges issues
    that describe the same problem and retitles vague ones."""
    refuse_if_hibernated(session, "radar")
    if session.exec(select(Run).where(Run.status == "running")).first():
        raise HTTPException(409, "A run is already in progress.")
    run = Run(trigger=TIDY_TRIGGER if regroup else "manual")
    session.add(run)
    session.commit()
    session.refresh(run)
    background.add_task(run_in_background, request.app, run.id)
    return run_view(run)


@router.get("/runs")
def list_runs(session: Session = Depends(get_session)) -> list[dict]:
    runs = session.exec(select(Run).order_by(Run.id.desc()).limit(50)).all()
    results = session.exec(select(SourceResult).where(SourceResult.run_id.in_([run.id for run in runs]))).all() if runs else []
    found: dict[int, int] = {}
    failed: dict[int, int] = {}
    for row in results:
        found[row.run_id] = found.get(row.run_id, 0) + row.count
        failed[row.run_id] = failed.get(row.run_id, 0) + (row.status == "failed")
    return [
        {**run_view(run), "found": found.get(run.id, 0), "failed_sources": failed.get(run.id, 0), "error": run.error}
        for run in runs
    ]


@router.get("/runs/{run_id}")
def run_detail(run_id: int, session: Session = Depends(get_session)) -> dict:
    run = session.get(Run, run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    results = session.exec(select(SourceResult).where(SourceResult.run_id == run_id).order_by(SourceResult.id)).all()
    return {
        **run_view(run), "error": run.error,
        "sources": [{"app": r.app_name, "source": r.source, "status": r.status, "count": r.count, "error": r.error} for r in results],
    }


@router.get("/events")
def events(request: Request) -> StreamingResponse:
    bus = request.app.state.bus
    subscriber = bus.subscribe()

    def stream():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event = subscriber.get(timeout=15)
                    yield f"data: {json.dumps(event)}\n\n"
                except Exception:
                    yield ": keepalive\n\n"
        finally:
            bus.unsubscribe(subscriber)

    return StreamingResponse(stream(), media_type="text/event-stream")
