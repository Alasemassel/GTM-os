"""This week: each awake agent brings its few best undecided items, and each gets Act, Later or Drop.

The boards hold hundreds of items nobody can work through. This page holds a handful per agent that can be finished in
one sitting. An item shown but left undecided for two weeks leaves the queue so the next one gets its turn; Later puts
it off for four weeks. Act and Drop change the item where it lives (its board, its status), so every other page agrees.

Results follow each agent's items from found to won, from the statuses its board already keeps: replies, meetings and
deals are recorded by moving a card, and show up here.
"""

import math
from collections import Counter
from datetime import datetime, timedelta
from typing import Callable, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, func, select

from .board import MoveRefused, move_issue
from .db import get_session
from .decisions import NOISE_TITLES, aware
from .hibernate import AGENTS, NAMES, hibernated, refuse_if_hibernated
from .models import (
    Complaint, Conference, ContentQuestion, Issue, LinkedInLead, OutreachOrg, ScreenCheck, ScreenFinding, ScreenRuling, ScreenRun,
    TriageItem, utcnow,
)
from .outreach_quality import usable_contact

router = APIRouter(prefix="/api/week")

PER_AGENT = 5
WHOLE_QUEUE = 50  # one agent at a time, for a quick run through everything it has
SHOWN_FOR = timedelta(days=14)
LATER = timedelta(days=28)
MIN_FIT = 3  # an organization the finder rated this well or better
Action = Literal["act", "later", "drop", "exclude", "watch", "clear"]
RULINGS = ("exclude", "watch", "clear")
TITLES = {
    "radar": "Issue Radar", "screen": "Israel screen", "conferences": "Conferences", "content": "Content ideas",
    "msa": "MSA finder", "mosque": "Mosque finder", "network": "Network finder", "linkedin": "LinkedIn finder",
}
# What Act means for each agent, as its button says it.
ACT = {
    "radar": "Focus on it", "conferences": "Interested", "content": "Save", "msa": "Reach out", "mosque": "Reach out",
    "network": "Reach out", "linkedin": "Reach out",
}
# Each agent's stages from found to won: an item counts at every stage up to the one it is in.
STAGES = {
    "radar": [("Found", ()), ("Focus", ("focus", "validated", "building", "solved")), ("Validated", ("validated", "building", "solved")),
              ("Building", ("building", "solved")), ("Solved", ("solved",))],
    "screen": [("Flagged", ()), ("Ruled", RULINGS), ("Excluded", ("exclude",))],
    "conferences": [("Found", ()), ("Interested", ("interested", "going", "went")), ("Going", ("going", "went")), ("Went", ("went",))],
    "content": [("Found", ()), ("Saved", ("saved", "used")), ("Used", ("used",))],
    "outreach": [("Found", ()), ("Interested", ("interested", "contacted", "talking", "partner")), ("Contacted", ("contacted", "talking", "partner")),
                 ("Talking", ("talking", "partner")), ("Partner", ("partner",))],
    "linkedin": [("Found", ()), ("Interested", ("interested", "contacted", "talking", "client")), ("Contacted", ("contacted", "talking", "client")),
                 ("Talking", ("talking", "client")), ("Client", ("client",))],
}


class Decision(BaseModel):
    action: Action


def card(key: object, title: str, detail: str, why: str, url: str = "", page: str = "") -> dict:
    return {"key": str(key), "title": title, "detail": detail, "why": why, "url": url, "page": page}


def funnel(stages: list[tuple[str, tuple[str, ...]]], statuses: list[str]) -> list[dict]:
    count = Counter(statuses)
    return [{"label": label, "count": len(statuses) if not within else sum(count[one] for one in within)} for label, within in stages]


# Each agent: its undecided items, best first, as cards; and its statuses for the results.
def radar(session: Session) -> tuple[list[dict], list[str]]:
    complaints = dict(session.exec(select(Complaint.issue_id, func.count(Complaint.id)).where(Complaint.issue_id.is_not(None)).group_by(Complaint.issue_id)).all())
    issues = session.exec(select(Issue)).all()
    inbox = sorted((issue for issue in issues if issue.column == "inbox"), key=lambda issue: (-complaints.get(issue.id, 0), issue.id))
    items = [card(issue.id, issue.title, f"{complaints.get(issue.id, 0)} complaints", issue.theme or "Competitor pain", page=f"/issues/{issue.id}")
             for issue in inbox if complaints.get(issue.id, 0) and issue.title.strip().lower() not in NOISE_TITLES]  # buckets naming no problem stay out
    return items, [issue.column for issue in issues if issue.column not in ("dismissed", "competitor_solved")]


def screen(session: Session) -> tuple[list[dict], list[str]]:
    run = session.exec(select(ScreenRun).where(ScreenRun.status.in_(("completed", "partial"))).order_by(ScreenRun.id.desc())).first()
    if run is None:
        return [], []
    weights = {check.ticker: check.weight for check in session.exec(select(ScreenCheck).where(ScreenCheck.run_id == run.id)).all()}
    findings: dict[str, list[ScreenFinding]] = {}
    for finding in session.exec(select(ScreenFinding).where(ScreenFinding.run_id == run.id)).all():
        findings.setdefault(finding.ticker, []).append(finding)
    rulings = {ruling.ticker: ruling.ruling for ruling in session.exec(select(ScreenRuling)).all()}
    open_ = sorted((ticker for ticker in findings if ticker not in rulings), key=lambda ticker: (-weights.get(ticker, 0.0) * len(findings[ticker]), ticker))
    items = [
        card(ticker, f"{findings[ticker][0].company} ({ticker})",
             f"{len(findings[ticker])} findings · {weights.get(ticker, 0.0):.2f}% of the fund",
             findings[ticker][0].summary, findings[ticker][0].url, "/view/results")
        for ticker in open_
    ]
    return items, [rulings.get(ticker, "") for ticker in findings]


def conferences(session: Session) -> tuple[list[dict], list[str]]:
    today = utcnow().date()
    events = session.exec(select(Conference)).all()
    ahead = sorted((event for event in events if event.stage == "found" and (event.end_date or event.start_date) >= today), key=lambda event: (event.start_date, event.name))
    items = [card(event.id, event.name, f"{event.start_date.isoformat()} · {event.city or event.country}", event.topic or event.summary, event.url, "/view/events-board")
             for event in ahead]
    return items, [event.stage for event in events if event.stage != "not_for_us"]


def content(session: Session) -> tuple[list[dict], list[str]]:
    questions = session.exec(select(ContentQuestion).where(ContentQuestion.url.like("http%"))).all()
    new = sorted((question for question in questions if question.status == "new"), key=lambda question: (-question.seen, question.id))
    items = [card(question.id, question.question, f"{question.audience} · asked {question.seen}×", question.angle, question.url, "/view/content-ideas") for question in new]
    return items, [question.status for question in questions if question.status != "dismissed"]


def outreach(kind: str, page: str) -> Callable[[Session], tuple[list[dict], list[str]]]:
    def find(session: Session) -> tuple[list[dict], list[str]]:
        orgs = session.exec(select(OutreachOrg).where(OutreachOrg.kind == kind)).all()
        new = sorted((org for org in orgs if org.status == "new" and org.fit >= MIN_FIT and usable_contact(org.contact)), key=lambda org: (-org.fit, -org.seen, org.name))
        items = [card(org.id, org.name, f"{', '.join(part for part in (org.city, org.state) if part)} · fit {org.fit} of 5", org.why, org.url, page) for org in new]
        return items, [org.status for org in orgs if org.status != "not_for_us"]

    return find


def linkedin(session: Session) -> tuple[list[dict], list[str]]:
    leads = session.exec(select(LinkedInLead)).all()
    new = sorted((lead for lead in leads if lead.status == "new"), key=lambda lead: (lead.kind != "lead", -(lead.posted_at.timestamp() if lead.posted_at else 0), lead.id))
    items = [card(lead.id, lead.name or "Someone on LinkedIn", lead.headline or ("Partner" if lead.kind == "partner" else "Lead"), lead.post_text[:280], lead.post_url or lead.profile_url, "/view/linkedin-leads")
             for lead in new]
    return items, [lead.status for lead in leads if lead.status != "not_for_us"]


FINDERS: dict[str, Callable[[Session], tuple[list[dict], list[str]]]] = {
    "radar": radar, "screen": screen, "conferences": conferences, "content": content,
    "msa": outreach("msa", "/view/msas"), "mosque": outreach("mosque", "/view/mosques"), "network": outreach("network", "/view/networks"), "linkedin": linkedin,
}


def actions(agent: str) -> list[dict]:
    if agent == "screen":
        return [{"id": "exclude", "label": "Exclude"}, {"id": "watch", "label": "Watch"}, {"id": "clear", "label": "Clear"}, {"id": "later", "label": "Later"}]
    return [{"id": "act", "label": ACT[agent]}, {"id": "later", "label": "Later"}, {"id": "drop", "label": "Drop"}]


def queue(session: Session, agent: str, now: datetime, limit: int, mark: bool) -> dict:
    """An agent's undecided items, best first, without those put off or left too long; the ones shown start their two
    weeks when `mark` is set (the weekly view, not a run through the whole queue)."""
    items, statuses = FINDERS[agent](session)
    rows = {row.key: row for row in session.exec(select(TriageItem).where(TriageItem.agent == agent)).all()}
    waiting: list[dict] = []
    expired = 0
    for item in items:
        row = rows.get(item["key"])
        if row is not None and row.later_until is not None and aware(row.later_until, now) > now:
            continue
        if row is not None and row.shown_at is not None and aware(row.shown_at, now) < now - SHOWN_FOR:
            expired += 1
            continue
        waiting.append(item)
    shown = waiting[:limit]
    for item in shown:
        row = rows.get(item["key"])
        if mark and (row is None or row.shown_at is None):
            row = row or TriageItem(agent=agent, key=item["key"])
            row.shown_at = now
            session.add(row)
        started = row.shown_at if row is not None and row.shown_at is not None else now
        item["days_left"] = max(0, math.ceil((SHOWN_FOR - (now - aware(started, now))).total_seconds() / 86400))
        item["actions"] = actions(agent)
    stages = STAGES["outreach" if agent in ("msa", "mosque", "network") else agent]
    return {"id": agent, "name": TITLES[agent], "items": shown, "left": len(waiting), "expired": expired, "results": funnel(stages, statuses)}


@router.get("")
def week(agent: Optional[str] = None, session: Session = Depends(get_session)) -> dict:
    now = utcnow()
    asleep = hibernated(session)
    if agent is not None and agent not in AGENTS:
        raise HTTPException(404, "No such agent.")
    chosen = [agent] if agent is not None else [one for one in AGENTS if one not in asleep]
    agents = [queue(session, one, now, WHOLE_QUEUE if agent is not None else PER_AGENT, agent is None) for one in chosen]
    session.commit()
    decided = session.exec(select(func.count(TriageItem.id)).where(TriageItem.decided_at >= now - timedelta(days=7))).one()
    return {"agents": agents, "decided_this_week": decided, "per_agent": PER_AGENT, "shown_days": SHOWN_FOR.days, "later_days": LATER.days}


def apply(session: Session, agent: str, key: str, body: Decision) -> str:
    """Changes the item where it lives and returns what it was called. Act and Drop for the boards; rulings for holdings."""
    if agent == "screen":
        if body.action not in RULINGS:
            raise HTTPException(422, "A holding is excluded, watched or cleared.")
        ticker = key.strip().upper()
        if not session.exec(select(ScreenFinding.id).where(ScreenFinding.ticker == ticker)).first():
            raise HTTPException(404, "The screen flagged no such holding.")
        ruling = session.get(ScreenRuling, ticker) or ScreenRuling(ticker=ticker, ruling=body.action)
        ruling.ruling, ruling.decided_at = body.action, utcnow()
        session.add(ruling)
        return ticker
    if body.action not in ("act", "drop"):
        raise HTTPException(422, "Act or Drop.")
    if not key.isdigit():
        raise HTTPException(404, "No such item.")
    act = body.action == "act"
    if agent == "radar":
        issue = session.get(Issue, int(key))
        if issue is None:
            raise HTTPException(404, "No such issue.")
        try:
            move_issue(session, issue, "focus" if act else "dismissed")
        except MoveRefused as refused:
            raise HTTPException(422, str(refused)) from refused
        return issue.title
    model, field, yes, no = {
        "conferences": (Conference, "stage", "interested", "not_for_us"),
        "content": (ContentQuestion, "status", "saved", "dismissed"),
        "msa": (OutreachOrg, "status", "interested", "not_for_us"),
        "mosque": (OutreachOrg, "status", "interested", "not_for_us"),
        "network": (OutreachOrg, "status", "interested", "not_for_us"),
        "linkedin": (LinkedInLead, "status", "interested", "not_for_us"),
    }[agent]
    row = session.get(model, int(key))
    if row is None or (isinstance(row, OutreachOrg) and row.kind != agent):
        raise HTTPException(404, "No such item.")
    setattr(row, field, yes if act else no)
    session.add(row)
    return str(getattr(row, "question", None) or getattr(row, "name", ""))


@router.post("/{agent}/{key}")
def decide(agent: str, key: str, body: Decision, session: Session = Depends(get_session)) -> dict:
    if agent not in AGENTS:
        raise HTTPException(404, f"No such agent. The agents are {', '.join(AGENTS)}.")
    refuse_if_hibernated(session, agent)
    now = utcnow()
    row = session.exec(select(TriageItem).where(TriageItem.agent == agent, TriageItem.key == key)).first()
    if body.action == "later":
        row = row or TriageItem(agent=agent, key=key)
        row.later_until = now + LATER
        row.shown_at = None  # its two weeks start again when it comes back
        session.add(row)
        session.commit()
        return {"agent": agent, "key": key, "action": "later", "until": row.later_until.isoformat()}
    title = apply(session, agent, key, body)
    row = row or TriageItem(agent=agent, key=key.strip().upper() if agent == "screen" else key)
    row.title, row.action, row.decided_at, row.later_until = title, body.action, now, None
    session.add(row)
    session.commit()
    return {"agent": agent, "key": key, "action": body.action, "name": NAMES[agent]}
