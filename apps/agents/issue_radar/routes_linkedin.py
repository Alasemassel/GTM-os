"""Agent 8's routes: search recent public LinkedIn posts by topic, and move the people found along the board."""

import io
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlmodel import Session, func, select

from . import csv_safe
from .db import get_session
from .hibernate import refuse_if_hibernated
from .linkedin import FIELDS, NEEDS, NO_TOKEN, PARTNER_PITCH, PARTNER_REASON, STATUSES, TOPICS, estimated_cost, most_items, run_linkedin_search
from .models import LinkedInLead, LinkedInSearch  # gitleaks:allow (class names, not a LinkedIn client id)
from .search_job import begin, in_background, request_stop
from .settings import read

router = APIRouter(prefix="/api/linkedin")

Status = Literal["new", "interested", "contacted", "talking", "client", "not_for_us"]
KindKey = Literal["lead", "partner"]


class SearchRequest(BaseModel):
    topics: list[str]


class StatusUpdate(BaseModel):
    status: Status


def search_view(search: LinkedInSearch) -> dict:
    return {
        "id": search.id, "started_at": search.started_at.isoformat(), "finished_at": search.finished_at.isoformat() if search.finished_at else None,
        "topics": [key for key in search.topics.split(",") if key], "status": search.status, "total": search.total, "done": search.done,
        "note": search.note, "error": search.error,
    }


def lead_view(lead: LinkedInLead) -> dict:
    topic = TOPICS.get(lead.topic)
    partner = lead.kind == "partner"
    return {
        "id": lead.id, "kind": lead.kind, "name": lead.name, "headline": lead.headline, "profile_url": lead.profile_url, "topic": lead.topic,
        "topic_label": topic.label if topic else lead.topic, "opener": topic.opener if topic else "",
        # A partner found by a post talks about the topic for work; one found by their profile keeps the topic's reason.
        "reason": topic.reason if topic and topic.people else PARTNER_REASON if partner else topic.reason if topic else "",
        "pitch": PARTNER_PITCH if partner else topic.pitch if topic else "",
        "post_url": lead.post_url, "post_text": lead.post_text, "posted_at": lead.posted_at.isoformat() if lead.posted_at else None,
        "seen": lead.seen, "status": lead.status, "found_at": lead.found_at.isoformat(), "last_seen_at": lead.last_seen_at.isoformat(),
    }


@router.get("/topics")
def topics(session: Session = Depends(get_session)) -> dict:
    current = read(session)
    return {
        "budget": current.linkedin_budget,  # the most one search may cost: Settings, or the LinkedIn page
        "topics": [
            {"key": topic.key, "label": topic.label, "queries": list(topic.queries), "reason": topic.reason, "needs": NEEDS.get(topic.people, []),
             "people": bool(topic.people),  # found by profile; never ticked for you, being billed per person
             **({"fields": list(FIELDS)} if topic.people == "graduates" else {})}  # what it can be narrowed to
            for topic in TOPICS.values()
        ],
        # what the people searches look for, typed on the LinkedIn page
        "filters": {"schools": current.linkedin_schools, "fields": current.linkedin_fields},
        "items": {key: most_items(topic) for key, topic in TOPICS.items()},  # the most posts and comments each can read
        "cost": {key: estimated_cost([topic]) for key, topic in TOPICS.items()},
    }


def over_budget(session: Session, keys: list[str]) -> Optional[str]:
    """Why these topics may not run: none fits the spend limit, or together they could cost more. None when they fit."""
    budget, most = read(session).linkedin_budget, estimated_cost([TOPICS[key] for key in keys if key in TOPICS])
    if not any(key in TOPICS for key in keys):
        return f"No topic fits your ${budget:.2f} limit per search. Raise the limit on the LinkedIn page."
    if most <= budget:
        return None
    return f"These topics could cost up to ${most:.2f}, over your ${budget:.2f} limit per search. Pick fewer topics, or raise the limit."


def within_budget(session: Session) -> list[str]:
    """The topics in order, as many as fit the spend limit together: what a first search from the Agents page covers."""
    budget, chosen, spent = read(session).linkedin_budget, [], 0.0
    for key, topic in TOPICS.items():
        if topic.people:
            continue  # billed per person, some need boxes filled in: only when ticked on the LinkedIn page
        cost = estimated_cost([topic])
        if spent + cost <= budget:
            chosen.append(key)
            spent += cost
    return chosen


def start_search(app, session: Session, keys: list[str]) -> LinkedInSearch:
    """Starts a search in the background; refused without an Apify token, over the spend limit, or while one runs.
    Every start goes through here, the LinkedIn page's and the Agents page's alike, so the limit always holds."""
    refused = over_budget(session, keys)
    if refused:
        raise HTTPException(422, refused)
    if app.state.linkedin_fetch(session) is None:
        raise HTTPException(409, NO_TOKEN)
    return begin(session, LinkedInSearch(topics=",".join(keys)), "A LinkedIn search is already running.")


def search_in_background(app, search_id: int) -> None:
    def work(session: Session, search: LinkedInSearch, should_stop) -> object:
        fetch = app.state.linkedin_fetch(session)
        if fetch is None:
            raise RuntimeError(NO_TOKEN)
        return run_linkedin_search(session, fetch, search, should_stop)

    in_background(app, LinkedInSearch, search_id, work)


@router.post("/searches", status_code=202)
def new_search(body: SearchRequest, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)) -> dict:
    refuse_if_hibernated(session, "linkedin")
    keys = [key for key in TOPICS if key in body.topics]
    if not keys:
        raise HTTPException(422, "Choose at least one topic.")
    search = start_search(request.app, session, keys)
    background.add_task(search_in_background, request.app, search.id)
    return search_view(search)


@router.post("/searches/{search_id}/stop", status_code=202)
def stop_search(search_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    return search_view(request_stop(request.app, session.get(LinkedInSearch, search_id)))


@router.get("/searches")
def list_searches(session: Session = Depends(get_session)) -> list[dict]:
    searches = session.exec(select(LinkedInSearch).order_by(LinkedInSearch.id.desc()).limit(20)).all()
    return [search_view(search) for search in searches]


def chosen_leads(session: Session, kind: str, topic: Optional[str], set_aside: bool) -> list[LinkedInLead]:
    query = select(LinkedInLead).where(LinkedInLead.kind == kind)
    if topic:
        query = query.where(LinkedInLead.topic == topic)
    if not set_aside:
        query = query.where(LinkedInLead.status != "not_for_us")
    return list(session.exec(query.order_by(LinkedInLead.posted_at.desc(), LinkedInLead.seen.desc())).all())


@router.get("/leads.csv")  # before /leads/{id}
def leads_csv(kind: KindKey = "lead", topic: Optional[str] = None, session: Session = Depends(get_session)) -> Response:
    """For a CRM: everyone not set aside, with the post that is the reason to write."""
    out = io.StringIO()
    out.write("﻿")
    writer = csv_safe.writer(out, lineterminator="\n")
    writer.writerow(["name", "headline", "profile", "topic", "post", "posted", "status", "times_found"])
    for lead in chosen_leads(session, kind, topic, set_aside=False):
        label = TOPICS[lead.topic].label if lead.topic in TOPICS else lead.topic
        writer.writerow([lead.name, lead.headline, lead.profile_url, label, lead.post_url, lead.posted_at.date().isoformat() if lead.posted_at else "", lead.status, lead.seen])
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="linkedin-{kind}s.csv"'})


@router.get("/leads")
def leads(kind: KindKey = "lead", topic: Optional[str] = None, session: Session = Depends(get_session)) -> dict:
    """One board: leads, or partners. Its counts by stage, and how many the other board has."""
    counts = dict(session.exec(select(LinkedInLead.status, func.count(LinkedInLead.id)).where(LinkedInLead.kind == kind).group_by(LinkedInLead.status)).all())
    kinds = dict(session.exec(select(LinkedInLead.kind, func.count(LinkedInLead.id)).where(LinkedInLead.status != "not_for_us").group_by(LinkedInLead.kind)).all())
    return {
        "leads": [lead_view(lead) for lead in chosen_leads(session, kind, topic, set_aside=True)],
        "counts": {name: counts.get(name, 0) for name in STATUSES},
        "kinds": {"lead": kinds.get("lead", 0), "partner": kinds.get("partner", 0)},
    }


@router.patch("/leads/{lead_id}")
def mark_lead(lead_id: int, body: StatusUpdate, session: Session = Depends(get_session)) -> dict:
    lead = session.get(LinkedInLead, lead_id)
    if lead is None:
        raise HTTPException(404, "No such lead.")
    lead.status = body.status
    session.add(lead)
    session.commit()
    session.refresh(lead)
    return lead_view(lead)
