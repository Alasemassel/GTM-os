"""Agent 2's routes: start and stop a screen of the SPUS companies, list screens, read one with its findings."""

import io
from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, model_validator
from sqlmodel import Session, func, select

from . import csv_safe
from .db import get_session
from .hibernate import refuse_if_hibernated
from .models import ScreenCheck, ScreenFinding, ScreenListing, ScreenRun
from .schedule import local_now
from .screen import KINDS, run_screen
from .search_job import begin, in_background, request_stop

router = APIRouter(prefix="/api/screen")
EARLIEST = date(2000, 1, 1)


class ScreenRequest(BaseModel):
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def sensible(self) -> "ScreenRequest":
        if self.date_from > self.date_to:
            raise ValueError("The start date must come before the end date.")
        if self.date_from < EARLIEST:
            raise ValueError("Choose dates from 2000 on.")
        if self.date_to > local_now().date():
            raise ValueError("The end date can't be in the future.")
        return self


def run_view(run: ScreenRun) -> dict:
    return {
        "id": run.id, "started_at": run.started_at.isoformat(), "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "date_from": run.date_from.isoformat(), "date_to": run.date_to.isoformat(), "status": run.status,
        "total": run.total, "done": run.done, "note": run.note, "error": run.error,
    }


def screen_in_background(app, run_id: int) -> None:
    def progress(run: ScreenRun) -> None:
        app.state.bus.publish({"type": "screen_progress", "run_id": run_id, "done": run.done, "total": run.total})

    in_background(
        app, ScreenRun, run_id,
        lambda session, run, should_stop: run_screen(session, app.state.screener_factory(session), run, should_stop, progress),
        finished=lambda: app.state.bus.publish({"type": "screen_finished", "run_id": run_id}),
    )


@router.post("/runs", status_code=202)
def start_screen(body: ScreenRequest, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)) -> dict:
    refuse_if_hibernated(session, "screen")
    run = begin(session, ScreenRun(date_from=body.date_from, date_to=body.date_to), "A screen is already running.")
    background.add_task(screen_in_background, request.app, run.id)
    return run_view(run)


@router.post("/runs/{run_id}/stop", status_code=202)
def stop_screen(run_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    return run_view(request_stop(request.app, session.get(ScreenRun, run_id), "screen"))


@router.get("/runs")
def list_screens(session: Session = Depends(get_session)) -> list[dict]:
    runs = session.exec(select(ScreenRun).order_by(ScreenRun.id.desc()).limit(50)).all()
    ids = [run.id for run in runs]
    counted = (
        session.exec(
            select(ScreenFinding.run_id, func.count(func.distinct(ScreenFinding.ticker))).where(ScreenFinding.run_id.in_(ids)).group_by(ScreenFinding.run_id)
        ).all()
        if ids
        else []
    )
    with_findings = dict(counted)
    listed_rows = (
        session.exec(select(ScreenListing.run_id, func.count(ScreenListing.id)).where(ScreenListing.run_id.in_(ids)).group_by(ScreenListing.run_id)).all()
        if ids
        else []
    )
    listed = dict(listed_rows)
    return [{**run_view(run), "with_findings": with_findings.get(run.id, 0), "listed": listed.get(run.id, 0)} for run in runs]


def finding_view(finding: ScreenFinding) -> dict:
    return {"kind": finding.kind, "deal_date": finding.deal_date.isoformat(), "summary": finding.summary, "url": finding.url, "title": finding.title}


def listing_view(listing: ScreenListing) -> dict:
    return {
        "source": listing.source, "kinds": [kind for kind in listing.kinds.split(",") if kind],
        "links": [link for link in listing.links.splitlines() if link], "url": listing.url,
    }


def run_or_404(session: Session, run_id: int) -> ScreenRun:
    run = session.get(ScreenRun, run_id)
    if run is None:
        raise HTTPException(404, "No such screen.")
    return run


@router.get("/runs/{run_id}.csv")  # before /runs/{run_id}, which would take "1.csv" for an id
def screen_csv(run_id: int, session: Session = Depends(get_session)) -> Response:
    run = run_or_404(session, run_id)
    findings = session.exec(select(ScreenFinding).where(ScreenFinding.run_id == run_id).order_by(ScreenFinding.ticker, ScreenFinding.deal_date)).all()
    out = io.StringIO()
    writer = csv_safe.writer(out, lineterminator="\n")
    writer.writerow(["ticker", "company", "kind", "deal_date", "summary", "url"])
    for f in findings:
        writer.writerow([f.ticker, f.company, f.kind, f.deal_date.isoformat(), f.summary, f.url])
    names = {c.ticker: c.name for c in session.exec(select(ScreenCheck).where(ScreenCheck.run_id == run_id)).all()}
    for listing in session.exec(select(ScreenListing).where(ScreenListing.run_id == run_id).order_by(ScreenListing.ticker)).all():
        writer.writerow([listing.ticker, names.get(listing.ticker, ""), listing.kinds.replace(",", " and "), "", f"Listed in the {listing.source} (undated)", listing.url])
    name = f"spus-israel-screen-{run.date_from.isoformat()}-to-{run.date_to.isoformat()}.csv"
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/runs/{run_id}")
def screen_detail(run_id: int, session: Session = Depends(get_session)) -> dict:
    run = run_or_404(session, run_id)
    checks = session.exec(select(ScreenCheck).where(ScreenCheck.run_id == run_id)).all()
    findings = session.exec(select(ScreenFinding).where(ScreenFinding.run_id == run_id).order_by(ScreenFinding.deal_date.desc())).all()
    by_ticker: dict[str, list[dict]] = {}
    for finding in findings:
        by_ticker.setdefault(finding.ticker, []).append(finding_view(finding))
    listed: dict[str, list[dict]] = {}
    for listing in session.exec(select(ScreenListing).where(ScreenListing.run_id == run_id)).all():
        listed.setdefault(listing.ticker, []).append(listing_view(listing))
    companies = [
        {
            "ticker": c.ticker, "name": c.name, "weight": c.weight, "status": c.status, "error": c.error,
            "findings": by_ticker.get(c.ticker, []), "listings": listed.get(c.ticker, []),
        }
        for c in sorted(checks, key=lambda c: (-len(by_ticker.get(c.ticker, [])), -len(listed.get(c.ticker, [])), -c.weight))
    ]
    return {**run_view(run), "kinds": KINDS, "companies": companies}
