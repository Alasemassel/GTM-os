"""The Starter Pack finder's routes: search countries for organizations that gather independent experts, and sort the organizations found. {kind} is starter."""

import io
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlmodel import Session, func, select

from . import csv_safe
from .db import get_session
from .hibernate import refuse_if_hibernated
from .models import OutreachOrg, OutreachSearch
from .outreach import DEFAULT_STATES, KINDS, STATES, STATUSES, field_of, reason_for, run_outreach_search
from .outreach_quality import general_contact
from .search_job import begin, in_background, request_stop

router = APIRouter(prefix="/api/outreach/{kind}")

KindKey = Literal["starter"]
Status = Literal["new", "interested", "contacted", "talking", "partner", "not_for_us"]


class SearchRequest(BaseModel):
    states: list[str]


class StatusUpdate(BaseModel):
    status: Status


def search_view(search: OutreachSearch) -> dict:
    return {
        "id": search.id, "kind": search.kind, "started_at": search.started_at.isoformat(),
        "finished_at": search.finished_at.isoformat() if search.finished_at else None,
        "states": [state for state in search.states.split(",") if state], "status": search.status,
        "total": search.total, "done": search.done, "note": search.note, "error": search.error,
    }


def org_view(org: OutreachOrg) -> dict:
    return {
        "id": org.id, "kind": org.kind, "name": org.name, "school": org.school, "city": org.city, "state": org.state, "size": org.size,
        "fit": org.fit, "why": org.why, "field": field_of(org.kind, org.school), "reason": reason_for(org.kind, org.school), "contact": general_contact(org.contact), "url": org.url, "source_title": org.source_title, "seen": org.seen,
        "status": org.status, "found_at": org.found_at.isoformat(), "last_seen_at": org.last_seen_at.isoformat(),
    }


@router.get("/states")
def states(kind: KindKey) -> dict:
    return {"states": [{"code": code, "name": country.name} for code, country in STATES.items()], "default": list(DEFAULT_STATES)}


def search_in_background(app, search_id: int) -> None:
    in_background(app, OutreachSearch, search_id, lambda session, search, should_stop: run_outreach_search(session, app.state.finder_factory(session), search, should_stop))


@router.post("/searches", status_code=202)
def start_search(kind: KindKey, body: SearchRequest, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)) -> dict:
    refuse_if_hibernated(session, kind)
    chosen = [code for code in STATES if code in body.states]
    if not chosen:
        raise HTTPException(422, "Choose at least one country.")
    search = begin(session, OutreachSearch(kind=kind, states=",".join(chosen)),
                   f"A search for {KINDS[kind].many} is already running.", OutreachSearch.kind == kind)
    background.add_task(search_in_background, request.app, search.id)
    return search_view(search)


def search_or_404(session: Session, kind: str, search_id: int) -> OutreachSearch:
    search = session.get(OutreachSearch, search_id)
    if search is None or search.kind != kind:
        raise HTTPException(404, "No such search.")
    return search


@router.post("/searches/{search_id}/stop", status_code=202)
def stop_search(kind: KindKey, search_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    return search_view(request_stop(request.app, search_or_404(session, kind, search_id)))


@router.get("/searches")
def list_searches(kind: KindKey, session: Session = Depends(get_session)) -> list[dict]:
    searches = session.exec(select(OutreachSearch).where(OutreachSearch.kind == kind).order_by(OutreachSearch.id.desc()).limit(20)).all()
    ids = [search.id for search in searches]
    counted = (
        dict(session.exec(select(OutreachOrg.search_id, func.count(OutreachOrg.id)).where(OutreachOrg.search_id.in_(ids)).group_by(OutreachOrg.search_id)).all())
        if ids
        else {}
    )
    return [{**search_view(search), "new_orgs": counted.get(search.id, 0)} for search in searches]


def chosen_orgs(session: Session, kind: str, state: Optional[str], status: Optional[str], set_aside: bool = False) -> list[OutreachOrg]:
    """The organizations shown. Without a status, those marked not for us only come with set_aside (the board)."""
    query = select(OutreachOrg).where(OutreachOrg.kind == kind)
    if state:
        query = query.where(OutreachOrg.state == state)
    if status:
        query = query.where(OutreachOrg.status == status)
    elif not set_aside:
        query = query.where(OutreachOrg.status != "not_for_us")
    return list(session.exec(query.order_by(OutreachOrg.fit.desc(), OutreachOrg.seen.desc(), OutreachOrg.name)).all())


@router.get("/orgs.csv")  # before /orgs/{id}
def orgs_csv(kind: KindKey, state: Optional[str] = None, status: Optional[Status] = None, session: Session = Depends(get_session)) -> Response:
    out = io.StringIO()
    out.write("\ufeff")  # so a spreadsheet opens it as UTF-8, not as mojibake ("CJD â€“ Centre des Jeunes Dirigeants")
    writer = csv_safe.writer(out, lineterminator="\n")
    writer.writerow(["name", "type", "city", "country", "size", "fit", "why", "contact", "status", "times_found", "source"])
    for org in chosen_orgs(session, kind, state, status):
        writer.writerow([org.name, org.school, org.city, org.state, org.size, org.fit or "", org.why, general_contact(org.contact), org.status, org.seen, org.url])
    name = f"{KINDS[kind].many.lower()}.csv"
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/orgs")
def orgs(kind: KindKey, state: Optional[str] = None, status: Optional[Status] = None, session: Session = Depends(get_session)) -> dict:
    counts = dict(
        session.exec(select(OutreachOrg.status, func.count(OutreachOrg.id)).where(OutreachOrg.kind == kind).group_by(OutreachOrg.status)).all()
    )
    return {"orgs": [org_view(org) for org in chosen_orgs(session, kind, state, status, set_aside=True)], "counts": {name: counts.get(name, 0) for name in STATUSES}}


@router.patch("/orgs/{org_id}")
def mark_org(kind: KindKey, org_id: int, body: StatusUpdate, session: Session = Depends(get_session)) -> dict:
    org = session.get(OutreachOrg, org_id)
    if org is None or org.kind != kind:
        raise HTTPException(404, "No such organization.")
    org.status = body.status
    session.add(org)
    session.commit()
    session.refresh(org)
    return org_view(org)
