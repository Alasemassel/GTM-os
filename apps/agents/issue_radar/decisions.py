"""The Decisions page: the agents grouped by the decision they feed, not by agent.

Product (Issue Radar): which competitor pain to fix or promise. Compliance (Israel screen): which holdings need a ruling.
Growth (Content ideas, MSA and mosque finders, Conferences): what to say, to whom, where, and in which places first.

Every part answers for one period: what's new this week (found in the last 7 days), the last 12 months (the default,
so years-old reviews don't drown out today's problems), or all time. Rulings on holdings are kept here: they are the
one decision no agent had a place for. A hibernated agent's part is left out of the page.
"""

import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, func, select

from .db import get_session
from .hibernate import hibernated
from .models import (
    Audience, Complaint, Conference, ContentQuestion, Issue, OutreachOrg, ScreenCheck, ScreenFinding, ScreenRuling, ScreenRun, StoreReview,
    TrackedApp, utcnow,
)
from .no_ai import OTHER, THEMES
from .outreach_quality import usable_contact
from .quality import undated

router = APIRouter(prefix="/api/decisions")

TOP_ISSUES = 6
RISING = 3
TOP_HOLDINGS = 8
TOP_PLACES = 6
PLURAL = {"msa": "msas", "mosque": "mosques", "network": "networks"}  # an outreach kind, as counted per place
CHANNELS = ("reddit.com", "stackexchange.com", "bogleheads.org", "islamqa.info")
Ruling = Literal["exclude", "watch", "clear"]
Period = Literal["week", "year", "all"]
PERIOD_DAYS = {"week": 7, "year": 365}
AIM = 8  # specific issues ranked for the product decision
MIN_EVIDENCE = 3  # an issue needs this many complaints in the period to be ranked
NEXT_QUESTIONS = 6
CONTACT_FIRST = 8
# Buckets that hold complaints naming no specific problem: counted, never ranked. The first is pipeline.GENERAL's title.
NOISE_TITLES = frozenset({"general dissatisfaction, no detail", OTHER[1].lower()})
AREAS = ("Reliability", "Funding", "Fees", "Support", "Trust", "UX", "Tax")
NO_AREA = "No specific problem"


class RulingBody(BaseModel):
    ruling: Optional[Ruling] = None  # None takes the ruling back


def channel(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return next((name for name in CHANNELS if host == name or host.endswith(f".{name}")), "other")


def aware(moment: datetime, now: datetime) -> datetime:
    return moment.replace(tzinfo=now.tzinfo) if moment.tzinfo is None else moment


GROWING = 1.2  # an issue is rising when its share of complaints grew by a fifth or more


def share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def area_of(issue: Optional[Issue], text: str) -> str:
    """A complaint's problem area: its issue's theme, else the first theme rule its issue title or its own words match."""
    if issue is not None and issue.theme in AREAS:
        return issue.theme
    for source in ((issue.title if issue is not None else ""), text):
        theme = next((theme for theme, _title, rule in THEMES if rule.search(source)), None)
        if theme in AREAS:
            return str(theme)
    return NO_AREA


def score(complaints: int, severity: float, reach: float, rising: bool) -> float:
    """How strong a case an issue makes: how often, how badly, how widely (square-rooted, so one app's flood still
    counts), and a quarter more when it is rising."""
    return round(complaints * (severity / 3) * math.sqrt(reach) * (1.25 if rising else 1.0), 1)


def problems(session: Session, now: datetime, period: Period) -> dict:
    """The product decision's evidence: problem areas by app as each app's share (so a big app doesn't drown the rest),
    the specific issues ranked by how strong a case they make, store ratings, and how much names no problem at all."""
    apps = {app.id: app for app in session.exec(select(TrackedApp)).all()}
    issues = {issue.id: issue for issue in session.exec(select(Issue)).all()}
    since = now - timedelta(days=PERIOD_DAYS[period]) if period in PERIOD_DAYS else None
    area_by_app: dict[str, Counter[int]] = defaultdict(Counter)
    noise = specific = 0
    count: Counter[int] = Counter()
    pain: Counter[int] = Counter()
    reach: dict[int, set[int]] = defaultdict(set)
    direct: Counter[int] = Counter()
    last, prior = Counter[int](), Counter[int]()
    all_last = all_prior = 0  # every dated complaint in each window: the sources return recent posts more than old ones
    quarter, half = now - timedelta(days=90), now - timedelta(days=180)
    rows = session.exec(select(Complaint.issue_id, Complaint.app_id, Complaint.posted_at, Complaint.found_at, Complaint.severity, Complaint.text, Complaint.summary)).all()
    for issue_id, app_id, posted, found, severity, text, summary in rows:
        posted = aware(posted, now)
        issue = issues.get(issue_id) if issue_id is not None else None
        named = issue is not None and issue.title.strip().lower() not in NOISE_TITLES
        dated = not undated(posted, found)
        if dated and posted >= quarter:
            all_last += 1
            if named and issue_id is not None:
                last[issue_id] += 1
        elif dated and posted >= half:
            all_prior += 1
            if named and issue_id is not None:
                prior[issue_id] += 1
        if since is not None and (aware(found, now) if period == "week" else posted) < since:
            continue
        area = area_of(issue, f"{summary} {text}")
        if area == NO_AREA:
            noise += 1
            continue
        specific += 1
        area_by_app[area][app_id] += 1
        if named and issue_id is not None:
            count[issue_id] += 1
            pain[issue_id] += severity
            reach[issue_id].add(app_id)
            if app_id in apps and apps[app_id].starred:
                direct[issue_id] += 1
    seen_apps = {app_id for counts in area_by_app.values() for app_id in counts}
    totals = {app_id: sum(area_by_app[area][app_id] for area in area_by_app) for app_id in seen_apps}
    shown = sorted(seen_apps, key=lambda app_id: (not (app_id in apps and apps[app_id].starred), -totals[app_id]))
    areas = sorted(area_by_app, key=lambda area: -sum(area_by_app[area].values()))
    ranked = []
    for issue_id in count:
        if count[issue_id] < MIN_EVIDENCE:
            continue
        rising = last[issue_id] >= MIN_EVIDENCE and share(last[issue_id], all_last) > GROWING * share(prior[issue_id], all_prior)
        severity = pain[issue_id] / count[issue_id]
        ranked.append({
            "id": issue_id, "title": issues[issue_id].title, "column": issues[issue_id].column,
            "area": area_of(issues[issue_id], ""), "complaints": count[issue_id], "apps": len(reach[issue_id]),
            "direct": direct[issue_id], "severity": round(severity, 1), "last_90_days": last[issue_id], "days_91_to_180": prior[issue_id],
            "all_last_90_days": all_last, "all_days_91_to_180": all_prior,
            "score": score(count[issue_id], severity, len(reach[issue_id]) / max(1, len(seen_apps)), rising),
        })
    ranked.sort(key=lambda row: (-row["score"], row["id"]))
    reviews = session.exec(select(StoreReview.app_id, StoreReview.rating, StoreReview.review_date)).all()
    stars: dict[int, list[int]] = defaultdict(list)
    for app_id, rating, written in reviews:
        if since is None or aware(written, now) >= since:
            stars[app_id].append(rating)
    ratings = sorted(
        ({"app": apps[app_id].name, "starred": apps[app_id].starred, "reviews": len(given), "average": round(sum(given) / len(given), 2),
          "low": round(sum(1 for one in given if one <= 2) / len(given) * 100)} for app_id, given in stars.items() if given and app_id in apps),
        key=lambda row: (row["average"], row["app"]),
    )
    return {
        "area_apps": [apps[app_id].name if app_id in apps else "Unknown" for app_id in shown],
        "starred": [apps[app_id].name for app_id in shown if app_id in apps and apps[app_id].starred],
        "areas": [
            {"area": area, "complaints": sum(area_by_app[area].values()),
             "share": [round(area_by_app[area][app_id] / totals[app_id] * 100) if totals[app_id] else 0 for app_id in shown]}
            for area in areas
        ],
        "aim": ranked[:AIM],
        "ratings": ratings,
        "specific": specific,
        "noise": noise,
    }


def product(session: Session, now: datetime, period: Period) -> dict:
    """Competitor pain: the issues with most complaints in the period, by app; the ones rising this month; and how many
    of the period's complaints are grouped into issues at all (ungrouped ones count for nothing on the board)."""
    apps = {app.id: app.name for app in session.exec(select(TrackedApp)).all()}
    since = now - timedelta(days=PERIOD_DAYS[period]) if period in PERIOD_DAYS else None
    rows = session.exec(select(Complaint.issue_id, Complaint.app_id, Complaint.posted_at, Complaint.found_at)).all()
    total: Counter[int] = Counter()
    by_app: dict[int, Counter[int]] = defaultdict(Counter)
    recent: Counter[int] = Counter()
    before: Counter[int] = Counter()
    grouped: Counter[int] = Counter()
    seen: Counter[int] = Counter()
    all_recent = all_before = 0
    month, quarter = now - timedelta(days=30), now - timedelta(days=90)
    for issue_id, app_id, posted, found in rows:
        posted = aware(posted, now)
        if not undated(posted, found):
            if posted >= month:
                all_recent += 1
                if issue_id is not None:
                    recent[issue_id] += 1
            elif posted >= quarter:
                all_before += 1
                if issue_id is not None:
                    before[issue_id] += 1
        # This week means found this week; the longer periods go by when the complaint was posted.
        if since is not None and (aware(found, now) if period == "week" else posted) < since:
            continue
        seen[app_id] += 1
        if issue_id is None:
            continue
        grouped[app_id] += 1
        total[issue_id] += 1
        by_app[issue_id][app_id] += 1
    top = [issue_id for issue_id, _ in total.most_common(TOP_ISSUES)]
    # Rising: a bigger share of this month's dated complaints than of the two months before.
    rising = sorted(
        (issue_id for issue_id in recent if share(recent[issue_id], all_recent) > GROWING * share(before[issue_id], all_before)),
        key=lambda one: -recent[one],
    )[:RISING]
    titles = {issue.id: issue for issue in session.exec(select(Issue).where(Issue.id.in_(set(top) | set(rising)))).all()}
    shown = sorted({app_id for issue_id in top for app_id in by_app[issue_id]}, key=lambda app_id: -sum(by_app[i][app_id] for i in top))
    week = session.exec(select(func.count(Complaint.id)).where(Complaint.found_at >= now - timedelta(days=7))).one()
    return {
        "apps": [apps.get(app_id, "Unknown") for app_id in shown],
        "issues": [
            {"id": issue_id, "title": titles[issue_id].title, "column": titles[issue_id].column, "total": total[issue_id],
             "by_app": [by_app[issue_id][app_id] for app_id in shown]}
            for issue_id in top if issue_id in titles
        ],
        "rising": [{"id": issue_id, "title": titles[issue_id].title, "last_30_days": recent[issue_id], "days_31_to_90": before[issue_id]} for issue_id in rising if issue_id in titles],
        "grouping": [
            {"app": apps.get(app_id, "Unknown"), "grouped": grouped[app_id], "total": seen[app_id]}
            for app_id in sorted(seen, key=lambda one: -seen[one])
        ],
        "new_this_week": week,
    }


def flagged(session: Session, run_id: int) -> set[str]:
    return set(session.exec(select(ScreenFinding.ticker).where(ScreenFinding.run_id == run_id)).all())


def compliance(session: Session, now: datetime, period: Period) -> dict:
    """The latest finished screen's holdings with evidence. A holding's stake is its fund weight times its findings: a
    heavy holding with lots of evidence comes first. New means the screen before this one didn't flag it; this week
    shows only those, if the screen finished this week."""
    runs = session.exec(select(ScreenRun).where(ScreenRun.status.in_(("completed", "partial"))).order_by(ScreenRun.id.desc())).all()
    if not runs:
        return {"run_id": None, "finished_at": None, "holdings": [], "unruled": 0}
    run = runs[0]
    before = flagged(session, runs[1].id) if len(runs) > 1 else set()
    weights = {check.ticker: check.weight for check in session.exec(select(ScreenCheck).where(ScreenCheck.run_id == run.id)).all()}
    kinds: dict[str, Counter[str]] = defaultdict(Counter)
    names: dict[str, str] = {}
    for finding in session.exec(select(ScreenFinding).where(ScreenFinding.run_id == run.id)).all():
        kinds[finding.ticker][finding.kind] += 1
        names[finding.ticker] = finding.company
    tickers = list(kinds)
    if period == "week":
        fresh = run.finished_at is not None and aware(run.finished_at, now) >= now - timedelta(days=7)
        tickers = [ticker for ticker in tickers if fresh and ticker not in before]
    rulings = {ruling.ticker: ruling for ruling in session.exec(select(ScreenRuling)).all()}
    count = lambda ticker: sum(kinds[ticker].values())  # noqa: E731
    holdings = sorted(tickers, key=lambda ticker: (-weights.get(ticker, 0.0) * count(ticker), -count(ticker), ticker))
    return {
        "run_id": run.id, "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "holdings": [
            {"ticker": ticker, "company": names[ticker], "weight": round(weights.get(ticker, 0.0), 2), "findings": count(ticker),
             "kinds": sorted(kinds[ticker]), "ruling": rulings[ticker].ruling if ticker in rulings else None,
             "new": bool(before) and ticker not in before}
            for ticker in holdings[:TOP_HOLDINGS]
        ],
        "unruled": sum(1 for ticker in holdings if ticker not in rulings),
    }


def messaging(session: Session, now: datetime, period: Period) -> dict:
    """What people ask, by audience and topic, and where they ask it."""
    questions = session.exec(
        select(ContentQuestion).where(ContentQuestion.status != "dismissed", ContentQuestion.url.like("http%"), ContentQuestion.url.not_like("%.invalid/%"))
    ).all()
    if period in PERIOD_DAYS:
        questions = [question for question in questions if aware(question.found_at, now) >= now - timedelta(days=PERIOD_DAYS[period])]
    order = [audience.name for audience in session.exec(select(Audience).order_by(Audience.position, Audience.id)).all()]
    found = {question.audience for question in questions}
    audiences = [name for name in order if name in found] + sorted(found - set(order))  # removed audiences keep their questions
    grid: dict[str, Counter[str]] = defaultdict(Counter)
    where: dict[str, Counter[str]] = defaultdict(Counter)
    for question in questions:
        grid[question.audience][question.topic] += 1
        where[question.audience][channel(question.url)] += 1
    ready = sorted((question for question in questions if question.status in ("new", "saved")),
                   key=lambda question: (question.status != "saved", -question.seen, -aware(question.last_seen_at, now).timestamp()))
    return {
        "next": [
            {"id": question.id, "question": question.question, "angle": question.angle, "audience": question.audience,
             "topic": question.topic, "url": question.url, "seen": question.seen, "status": question.status}
            for question in ready[:NEXT_QUESTIONS]
        ],
        "audiences": [
            {"name": name, "islamic": grid[name]["islamic"], "us": grid[name]["us"], "channels": {key: where[name][key] for key in (*CHANNELS, "other")}}
            for name in audiences
        ],
        "new_this_week": sum(1 for question in questions if aware(question.found_at, now) >= now - timedelta(days=7)),
        "unsorted": sum(1 for question in questions if question.status == "new"),
    }


def field(session: Session, now: datetime, period: Period) -> dict:
    """Where to go first: metros (city and state) and states, ranked by strong MSAs and mosques, with the upcoming US
    events in each metro, and the outreach pipeline."""
    orgs = session.exec(select(OutreachOrg)).all()
    week = [org for org in orgs if aware(org.found_at, now) >= now - timedelta(days=7)]
    if period == "week":
        orgs = week
    strong = [org for org in orgs if org.fit >= 4 and org.status != "not_for_us"]
    events = sorted(
        session.exec(
            select(Conference).where(Conference.country == "United States", Conference.stage.in_(("found", "interested", "going")), Conference.start_date >= date.today())
        ).all(),
        key=lambda event: event.start_date,
    )
    states: dict[str, dict] = defaultdict(lambda: {"msas": 0, "mosques": 0, "networks": 0, "cities": Counter()})
    metros: dict[tuple[str, str], dict] = defaultdict(lambda: {"msas": 0, "mosques": 0, "networks": 0, "events": []})
    for org in strong:
        kind = PLURAL.get(org.kind)
        if kind is None:
            continue
        states[org.state][kind] += 1
        city = org.city.strip()
        if city:
            states[org.state]["cities"][city] += 1
            metros[(city.lower(), org.state)][kind] += 1
            metros[(city.lower(), org.state)].setdefault("city", city)
    for event in events:  # an event counts for the metros in its city
        for (city, _state), metro in metros.items():
            if event.city and event.city.split(",")[0].strip().lower() == city:
                metro["events"].append(event.name)
    orgs_in = lambda place: place["msas"] + place["mosques"] + place["networks"]  # noqa: E731
    ranked_states = sorted(states.items(), key=lambda item: (-orgs_in(item[1]), item[0]))[:TOP_PLACES]
    ranked_metros = sorted(metros.items(), key=lambda item: (-(orgs_in(item[1]) + len(item[1]["events"])), item[0]))[:TOP_PLACES]
    status = Counter(org.status for org in orgs)
    reachable = sorted((org for org in strong if org.status == "new" and usable_contact(org.contact)), key=lambda org: (-org.fit, -org.seen, org.name))
    return {
        "contact": [
            {"id": org.id, "kind": org.kind, "name": org.name, "school": org.school, "city": org.city, "state": org.state,
             "fit": org.fit, "why": org.why, "contact": org.contact, "url": org.url}
            for org in reachable[:CONTACT_FIRST]
        ],
        "reachable": len(reachable),
        "all_states": [{"state": state, "msas": place["msas"], "mosques": place["mosques"], "networks": place["networks"]} for state, place in sorted(states.items())],
        "states": [
            {"state": state, "msas": place["msas"], "mosques": place["mosques"], "networks": place["networks"], "cities": [city for city, _ in place["cities"].most_common(3)]}
            for state, place in ranked_states
        ],
        "metros": [
            {"city": metro["city"], "state": state, "msas": metro["msas"], "mosques": metro["mosques"], "networks": metro["networks"], "events": metro["events"]}
            for (_city, state), metro in ranked_metros
        ],
        "pipeline": {"found": len(orgs), "strong": len(strong), "contacted": status["contacted"] + status["talking"], "partners": status["partner"]},
        "events": [{"name": event.name, "start_date": event.start_date.isoformat(), "city": event.city, "stage": event.stage} for event in events[:3]],
        "new_this_week": len(week),
    }


def events(session: Session, now: datetime) -> dict:
    """Which events to commit to: everything still ahead (or not dated yet) that isn't ruled out, by date."""
    today = now.date()
    upcoming = [
        event for event in session.exec(select(Conference).where(Conference.stage.in_(("found", "interested", "going")))).all()
        if (event.end_date or event.start_date) >= today or (event.date_known == "year" and event.start_date.year >= today.year)
    ]
    upcoming.sort(key=lambda event: (event.start_date, event.name))
    return {
        "events": [
            {"id": event.id, "name": event.name, "start_date": event.start_date.isoformat(),
             "end_date": event.end_date.isoformat() if event.end_date else None, "date_known": event.date_known,
             "city": event.city, "country": event.country, "topic": event.topic, "url": event.url, "stage": event.stage}
            for event in upcoming
        ],
        "undecided": sum(1 for event in upcoming if event.stage == "found"),
    }


@router.get("")
def decisions(period: Period = "year", session: Session = Depends(get_session)) -> dict:
    now = utcnow()
    return {
        "period": period,
        "hibernated": hibernated(session),
        "product": {**product(session, now, period), **problems(session, now, period)},
        "compliance": compliance(session, now, period),
        "messaging": messaging(session, now, period),
        "field": field(session, now, period),
        "events": events(session, now),
    }


@router.put("/rulings/{ticker}")
def rule(ticker: str, body: RulingBody, session: Session = Depends(get_session)) -> dict:
    ticker = ticker.strip().upper()
    if not ticker or len(ticker) > 12:
        raise HTTPException(422, "No such ticker.")
    ruling = session.get(ScreenRuling, ticker)
    if body.ruling is None:
        if ruling is not None:
            session.delete(ruling)
            session.commit()
        return {"ticker": ticker, "ruling": None}
    ruling = ruling or ScreenRuling(ticker=ticker, ruling=body.ruling)
    ruling.ruling, ruling.decided_at = body.ruling, utcnow()
    session.add(ruling)
    session.commit()
    return {"ticker": ticker, "ruling": ruling.ruling}
