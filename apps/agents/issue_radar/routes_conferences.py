"""The events finder's routes: search for events, read a search, and move events along the events board."""

import io
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, model_validator
from sqlmodel import Session, func, select

from . import csv_safe
from .conferences import COUNTRIES, STAGES, run_search
from .db import get_session
from .hibernate import refuse_if_hibernated
from .models import Conference, ConferenceFind, ConferenceSearch, utcnow
from .search_job import begin, in_background, request_stop

router = APIRouter(prefix="/api/conferences")

Country = Literal["France", "United Kingdom", "Germany", "Netherlands", "Belgium", "Spain", "Switzerland", "United States"]  # conferences.COUNTRIES
Stage = Literal["found", "interested", "going", "went", "not_for_us"]
LONGEST = timedelta(days=2 * 366)


class SearchRequest(BaseModel):
    date_from: date
    date_to: date
    countries: list[Country]

    @model_validator(mode="after")
    def sensible(self) -> "SearchRequest":
        if not self.countries:
            raise ValueError("Choose at least one country.")
        if self.date_from > self.date_to:
            raise ValueError("The start date must come before the end date.")
        if self.date_to - self.date_from > LONGEST:
            raise ValueError("Choose dates at most two years apart.")
        return self


class StageUpdate(BaseModel):
    stage: Stage


def search_view(search: ConferenceSearch) -> dict:
    return {
        "id": search.id, "started_at": search.started_at.isoformat(), "finished_at": search.finished_at.isoformat() if search.finished_at else None,
        "date_from": search.date_from.isoformat(), "date_to": search.date_to.isoformat(),
        "countries": [country for country in search.countries.split(",") if country], "status": search.status,
        "total": search.total, "done": search.done, "note": search.note, "error": search.error,
    }


def event_view(event: Conference) -> dict:
    return {
        "id": event.id, "name": event.name, "start_date": event.start_date.isoformat(),
        "end_date": event.end_date.isoformat() if event.end_date else None, "date_known": event.date_known,
        "city": event.city, "country": event.country, "topic": event.topic, "summary": event.summary, "url": event.url, "stage": event.stage,
    }


def search_in_background(app, search_id: int) -> None:
    in_background(app, ConferenceSearch, search_id, lambda session, search, should_stop: run_search(session, app.state.finder_factory(session), search, should_stop))


@router.post("/searches", status_code=202)
def start_search(body: SearchRequest, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)) -> dict:
    refuse_if_hibernated(session, "conferences")
    chosen = [country for country in COUNTRIES if country in body.countries]
    search = begin(session, ConferenceSearch(date_from=body.date_from, date_to=body.date_to, countries=",".join(chosen)),
                   "A conference search is already running.")
    background.add_task(search_in_background, request.app, search.id)
    return search_view(search)


@router.post("/searches/{search_id}/stop", status_code=202)
def stop_search(search_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    return search_view(request_stop(request.app, session.get(ConferenceSearch, search_id)))


@router.get("/searches")
def list_searches(session: Session = Depends(get_session)) -> list[dict]:
    searches = session.exec(select(ConferenceSearch).order_by(ConferenceSearch.id.desc()).limit(50)).all()
    ids = [search.id for search in searches]
    counted = (
        session.exec(select(ConferenceFind.search_id, func.count(ConferenceFind.id)).where(ConferenceFind.search_id.in_(ids)).group_by(ConferenceFind.search_id)).all()
        if ids
        else []
    )
    found = dict(counted)
    return [{**search_view(search), "found": found.get(search.id, 0)} for search in searches]


def events_of(session: Session, search_id: int) -> list[Conference]:
    return list(
        session.exec(
            select(Conference).join(ConferenceFind, ConferenceFind.conference_id == Conference.id)
            .where(ConferenceFind.search_id == search_id).order_by(Conference.start_date)
        ).all()
    )


def search_or_404(session: Session, search_id: int) -> ConferenceSearch:
    search = session.get(ConferenceSearch, search_id)
    if search is None:
        raise HTTPException(404, "No such search.")
    return search


@router.get("/searches/{search_id}.csv")  # before /searches/{search_id}, which would take "1.csv" for an id
def search_csv(search_id: int, session: Session = Depends(get_session)) -> Response:
    search = search_or_404(session, search_id)
    out = io.StringIO()
    writer = csv_safe.writer(out, lineterminator="\n")
    writer.writerow(["name", "start_date", "end_date", "city", "country", "topic", "summary", "url", "stage"])
    for event in events_of(session, search_id):
        writer.writerow([
            event.name, {"day": event.start_date.isoformat(), "month": event.start_date.strftime("%Y-%m")}.get(event.date_known, str(event.start_date.year)),
            event.end_date.isoformat() if event.end_date else "", event.city, event.country, event.topic, event.summary, event.url, event.stage,
        ])
    name = f"conferences-{search.date_from.isoformat()}-to-{search.date_to.isoformat()}.csv"
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/searches/{search_id}")
def search_detail(search_id: int, session: Session = Depends(get_session)) -> dict:
    search = search_or_404(session, search_id)
    return {**search_view(search), "events": [event_view(event) for event in events_of(session, search_id)]}


@router.get("/board")
def board(session: Session = Depends(get_session)) -> dict:
    events = session.exec(select(Conference).order_by(Conference.start_date)).all()
    return {"stages": list(STAGES), "events": [event_view(event) for event in events]}


def event_or_404(session: Session, event_id: int) -> Conference:
    event = session.get(Conference, event_id)
    if event is None:
        raise HTTPException(404, "No such event.")
    return event


@router.patch("/events/{event_id}")
def move_event(event_id: int, body: StageUpdate, session: Session = Depends(get_session)) -> dict:
    event = event_or_404(session, event_id)
    event.stage = body.stage
    session.add(event)
    session.commit()
    session.refresh(event)
    return event_view(event)


def ics_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@router.get("/events/{event_id}.ics")
def event_ics(event_id: int, session: Session = Depends(get_session)) -> Response:
    """The event as a calendar file: all-day, from its first day to the day after its last (as the format wants)."""
    event = event_or_404(session, event_id)
    last = event.end_date or event.start_date
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Hyko//Agents//EN", "BEGIN:VEVENT",
        f"UID:conference-{event.id}@hyko-agents", f"DTSTAMP:{utcnow().strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART;VALUE=DATE:{event.start_date.strftime('%Y%m%d')}", f"DTEND;VALUE=DATE:{(last + timedelta(days=1)).strftime('%Y%m%d')}",
        f"SUMMARY:{ics_text(event.name)}", f"LOCATION:{ics_text(', '.join(part for part in (event.city, event.country) if part))}",
        f"DESCRIPTION:{ics_text(event.summary + ' ' + event.url)}", f"URL:{event.url}", "END:VEVENT", "END:VCALENDAR",
    ]
    return Response("\r\n".join(lines) + "\r\n", media_type="text/calendar", headers={"Content-Disposition": f'attachment; filename="event-{event.id}.ics"'})
