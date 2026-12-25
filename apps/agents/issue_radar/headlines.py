"""Headlines for whatever part of the dashboard you are looking at, written like a news desk.

Each view (the whole dashboard, the board filtered to one source, one competitor, one issue, the content ideas for one
audience, the events, the MSAs or mosques, the decisions overview) is a scope with filters. The facts for that view are
counted here from the database; one AI call turns them into a few short headlines, each with a one-line dek. The model
sees only counts, issue titles and short complaint summaries: never who wrote anything.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlmodel import Session, select

from .content import TOPICS
from .dashboard import slug
from .models import Complaint, Conference, ContentQuestion, HeadlineSet, Issue, OutreachOrg, TrackedApp

SCOPES = ("overview", "complaints", "content", "events", "msa", "mosque", "network")
TOP = 8
SUMMARY_CHARS = 160

PROMPT = """You are the news desk for Wasat, a halal investing app in the US. Below are the facts for one view of its
research dashboard: {label}.

Write {count} headlines about what matters most in these facts, like CNN: short (under 12 words), present tense, active
verbs, specific (name the app, the issue, the number), no clickbait, no questions, no exclamation marks. Each gets a dek:
one sentence under 30 words that gives the key number and why it matters to Wasat. Most important first. Use only these
facts; never invent a number.

Answer with only a JSON array, no other text: [{{"headline": "...", "dek": "..."}}]

Facts:
{facts}"""


@dataclass
class Snapshot:
    label: str
    facts: list[str] = field(default_factory=list)
    empty: bool = False  # nothing in this view to write about

    def add(self, fact: str) -> None:
        self.facts.append(fact)


def aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def ranked(counts: Counter, limit: int = TOP) -> str:
    return ", ".join(f"{name} {count}" for name, count in counts.most_common(limit)) or "none"


def scope_key(scope: str, filters: dict[str, str]) -> str:
    """One key per view: the scope and its filters, in a fixed order, so the same view finds its headlines again."""
    kept = {name: value for name, value in sorted(filters.items()) if value}
    return scope + ("?" + "&".join(f"{name}={value}" for name, value in kept.items()) if kept else "")


def complaint_facts(session: Session, filters: dict[str, str], now: datetime, snapshot: Snapshot) -> None:
    apps = {app.id: app for app in session.exec(select(TrackedApp))}
    issues = {issue.id: issue for issue in session.exec(select(Issue))}
    query = select(Complaint)
    app = next((item for item in apps.values() if slug(item.name) == filters.get("app")), None)
    if filters.get("app") and app is None:
        raise ValueError("No such app.")
    if app is not None:
        query = query.where(Complaint.app_id == app.id)
        snapshot.label += f", about {app.name}"
    if filters.get("source"):
        query = query.where(Complaint.source == filters["source"])
        snapshot.label += f", from {filters['source'].replace('_', ' ')}"
    if filters.get("issue", "").isdigit():
        issue = issues.get(int(filters["issue"]))
        if issue is None:
            raise ValueError("No such issue.")
        query = query.where(Complaint.issue_id == issue.id)
        snapshot.label += f", the issue \"{issue.title}\""
    days = int(filters["days"]) if filters.get("days", "").isdigit() and int(filters["days"]) > 0 else None
    rows = [row for row in session.exec(query) if days is None or (now - aware(row.posted_at)).days < days]
    if days:
        snapshot.label += f", posted in the last {days} days"
    live = [row for row in rows if not (row.issue_id in issues and issues[row.issue_id].column == "dismissed")]
    snapshot.add(f"Complaints in this view: {len(live)}.")
    if not live:
        snapshot.empty = True
        return
    week, fortnight = now - timedelta(days=7), now - timedelta(days=14)
    this_week = [row for row in live if aware(row.found_at) >= week]
    last_week = [row for row in live if fortnight <= aware(row.found_at) < week]
    snapshot.add(f"Found in the last 7 days: {len(this_week)}; in the 7 days before: {len(last_week)}.")
    snapshot.add(f"By source: {ranked(Counter(row.source for row in live))}.")
    if app is None:
        snapshot.add(f"By app: {ranked(Counter(apps[row.app_id].name if row.app_id in apps else 'another app' for row in live))}.")
    by_issue = Counter(row.issue_id for row in live if row.issue_id in issues)
    recent = Counter(row.issue_id for row in this_week if row.issue_id in issues)
    before = Counter(row.issue_id for row in last_week if row.issue_id in issues)
    for issue_id, count in by_issue.most_common(TOP):
        issue = issues[issue_id]
        mine = [row for row in live if row.issue_id == issue_id]
        who = ranked(Counter(apps[row.app_id].name for row in mine if row.app_id in apps), 3)
        snapshot.add(
            f"Issue \"{issue.title}\" (on the board as {issue.column}): {count} complaints, {recent[issue_id]} this week "
            f"vs {before[issue_id]} the week before; apps: {who}."
        )
    worst = sorted(live, key=lambda row: (-row.severity, -aware(row.found_at).timestamp()))[:6]
    for row in worst:
        text = " ".join((row.summary or row.text).split())[:SUMMARY_CHARS]
        snapshot.add(f"A severe complaint ({row.source}): {text}")


def content_facts(session: Session, filters: dict[str, str], snapshot: Snapshot) -> None:
    query = select(ContentQuestion).where(ContentQuestion.status != "dismissed", ContentQuestion.url.like("http%"))
    for name in ("audience", "topic", "status"):
        if filters.get(name):
            query = query.where(getattr(ContentQuestion, name) == filters[name])
            snapshot.label += f", {name} {TOPICS[filters[name]].label if name == 'topic' and filters[name] in TOPICS else filters[name]}"
    questions = list(session.exec(query))
    snapshot.empty = not questions
    snapshot.add(f"Questions in this view: {len(questions)}; saved or used: {sum(question.status in ('saved', 'used') for question in questions)}.")
    snapshot.add(f"By audience: {ranked(Counter(question.audience for question in questions))}.")
    snapshot.add(f"By topic: {ranked(Counter(TOPICS[q.topic].label if q.topic in TOPICS else q.topic for q in questions))}.")
    for question in sorted(questions, key=lambda item: (-item.seen, -aware(item.last_seen_at).timestamp()))[:TOP]:
        snapshot.add(f"Asked {question.seen} times by {question.audience}: {question.question}")


def event_facts(session: Session, today: date, snapshot: Snapshot) -> None:
    events = [event for event in session.exec(select(Conference)) if event.stage != "not_for_us"]
    snapshot.empty = not events
    upcoming = sorted((event for event in events if (event.end_date or event.start_date) >= today), key=lambda event: event.start_date)
    snapshot.add(f"Events on the board: {len(events)}; still to come: {len(upcoming)}.")
    snapshot.add(f"By stage: {ranked(Counter(event.stage for event in events))}.")
    snapshot.add(f"Upcoming by country: {ranked(Counter(event.country for event in upcoming))}.")
    for event in upcoming[:TOP]:
        days = (event.start_date - today).days
        snapshot.add(f"{event.name}: {event.start_date.isoformat()} ({days} days away), {event.city or event.country}, stage {event.stage}; {event.topic}")


def outreach_facts(session: Session, kind: str, snapshot: Snapshot) -> None:
    orgs = [org for org in session.exec(select(OutreachOrg).where(OutreachOrg.kind == kind)) if org.status != "not_for_us"]
    snapshot.empty = not orgs
    snapshot.add(f"Organizations: {len(orgs)}; with a contact: {sum(bool(org.contact) for org in orgs)}.")
    snapshot.add(f"By status: {ranked(Counter(org.status for org in orgs))}.")
    snapshot.add(f"By state: {ranked(Counter(org.state for org in orgs))}.")
    for org in sorted(orgs, key=lambda item: (-item.fit, -item.seen))[:TOP]:
        snapshot.add(f"{org.name} ({org.city}, {org.state}): fit {org.fit} of 5, status {org.status}. {' '.join(org.why.split())[:SUMMARY_CHARS]}")


LABELS = {
    "overview": "the decisions overview across every agent",
    "complaints": "complaints about competing investing apps",
    "content": "questions people ask, for content ideas",
    "events": "conferences and events",
    "msa": "Muslim Student Associations to reach out to",
    "mosque": "mosques to reach out to",
    "network": "Muslim professional associations and networks to partner with",
}


def snapshot_for(session: Session, scope: str, filters: dict[str, str], now: Optional[datetime] = None) -> Snapshot:
    """The facts for one view. ValueError for an unknown scope or an item that doesn't exist."""
    if scope not in SCOPES:
        raise ValueError("Unknown part of the dashboard.")
    now = now or datetime.now(timezone.utc)
    snapshot = Snapshot(LABELS[scope])
    if scope == "complaints":
        complaint_facts(session, filters, now, snapshot)
    elif scope == "content":
        content_facts(session, filters, snapshot)
    elif scope == "events":
        event_facts(session, now.date(), snapshot)
    elif scope in ("msa", "mosque", "network"):
        outreach_facts(session, scope, snapshot)
    else:
        days = filters.get("days", "")
        snapshot.empty = True
        for part, gather in (
            ("Complaints", lambda shot: complaint_facts(session, {"days": days}, now, shot)),
            ("Content ideas", lambda shot: content_facts(session, {}, shot)),
            ("Events", lambda shot: event_facts(session, now.date(), shot)),
            ("MSAs", lambda shot: outreach_facts(session, "msa", shot)),
            ("Mosques", lambda shot: outreach_facts(session, "mosque", shot)),
            ("Networks", lambda shot: outreach_facts(session, "network", shot)),
        ):
            part_shot = Snapshot(part)
            gather(part_shot)
            if part_shot.empty:
                continue
            snapshot.empty = False
            snapshot.facts.extend(f"{part}: {fact}" for fact in part_shot.facts[:6])
    return snapshot


def headline_prompt(snapshot: Snapshot) -> Optional[str]:
    """None when the view has nothing to report."""
    if snapshot.empty or not snapshot.facts:
        return None
    count = "three" if len(snapshot.facts) < 6 else "five"
    return PROMPT.format(label=snapshot.label, count=count, facts="\n".join(f"- {fact}" for fact in snapshot.facts))


def read_headlines(reply: str) -> list[dict[str, str]]:
    try:
        rows = json.loads(reply[reply.find("[") : reply.rfind("]") + 1])
    except json.JSONDecodeError as error:
        raise ValueError("The model's reply had no headlines. Try again.") from error
    found = [
        {"headline": " ".join(str(row.get("headline", "")).split())[:140], "dek": " ".join(str(row.get("dek", "")).split())[:300]}
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict) and str(row.get("headline", "")).strip()
    ]
    if not found:
        raise ValueError("The model's reply had no headlines. Try again.")
    return found[:6]


def save_headlines(session: Session, key: str, label: str, headlines: list[dict[str, str]]) -> HeadlineSet:
    row = HeadlineSet(key=key, label=label, items=json.dumps(headlines))
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def latest(session: Session, key: str) -> Optional[HeadlineSet]:
    return session.exec(select(HeadlineSet).where(HeadlineSet.key == key).order_by(HeadlineSet.id.desc())).first()  # type: ignore[union-attr]


def headline_view(row: Optional[HeadlineSet]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    return {"key": row.key, "label": row.label, "items": json.loads(row.items), "created_at": row.created_at.isoformat()}
