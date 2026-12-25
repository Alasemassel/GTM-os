import re
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from .models import Complaint, Issue, TrackedApp
from .quality import undated

DAYS = 14
RECENT_LIMIT = 20
TOP_LIMIT = 10


def is_rising(recent: int, previous: int) -> bool:
    """Rising: at least 3 mentions in the last 3 days, and at least 1.5x the 3 days before."""
    return recent >= 3 and recent >= previous * 1.5


EXAMPLES_PER_ISSUE = 5
TOP_EXAMPLES = 8  # complaints shown when a top issue is expanded on the dashboard


def slug(name: str) -> str:
    """The app's address on its page: "Relevance AI" is /relevance-ai."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def daily_counts(rows: list[Complaint], today) -> list[int]:
    """Complaints by posting day. One whose source showed no date is left out: its date is only when it was read."""
    daily = [0] * DAYS
    for row in rows:
        if undated(row.posted_at, row.found_at):
            continue
        age = (today - row.posted_at.date()).days
        if 0 <= age < DAYS:
            daily[DAYS - 1 - age] += 1
    return daily


def complaint_view(row: Complaint) -> dict:
    return {"id": row.id, "source": row.source, "url": row.url, "text": row.text[:400], "posted_at": row.posted_at.isoformat(),
            "found_at": row.found_at.isoformat()}


def build_competitor(session: Session, app: TrackedApp, now: Optional[datetime] = None) -> dict:
    """One app's finds, grouped by issue, biggest first. Dismissed issues are left out; complaints not grouped yet are listed."""
    today = (now or datetime.now(timezone.utc)).date()
    issues = {issue.id: issue for issue in session.exec(select(Issue)) if issue.column != "dismissed"}
    rows = [row for row in session.exec(select(Complaint).where(Complaint.app_id == app.id))
            if row.issue_id is None or row.issue_id in issues]
    newest = lambda row: (row.posted_at, row.id or 0)  # noqa: E731
    by_issue: dict[int, list[Complaint]] = {}
    for row in rows:
        if row.issue_id is not None:
            by_issue.setdefault(row.issue_id, []).append(row)
    grouped = []
    for issue_id, found in by_issue.items():
        issue = issues[issue_id]
        daily = daily_counts(found, today)
        grouped.append({
            "id": issue.id, "title": issue.title, "theme": issue.theme, "column": issue.column, "total": len(found), "daily": daily,
            "rising": is_rising(sum(daily[-3:]), sum(daily[-6:-3])),
            "examples": [complaint_view(row) for row in sorted(found, key=newest, reverse=True)[:EXAMPLES_PER_ISSUE]],
        })
    grouped.sort(key=lambda item: (-item["total"], item["id"]))
    ungrouped = sorted((row for row in rows if row.issue_id is None), key=newest, reverse=True)
    return {
        "name": app.name, "slug": slug(app.name), "total": len(rows),
        "by_source": dict(Counter(row.source for row in rows)),
        "issues": grouped,
        "ungrouped": [complaint_view(row) for row in ungrouped[:RECENT_LIMIT]],
    }


def build_dashboard(session: Session, now: Optional[datetime] = None, feed: str = "found", posted_days: Optional[int] = None) -> dict:
    """`posted_days` keeps the top issues to complaints posted in that many days up to today; None counts them all."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    complaints = session.exec(select(Complaint)).all()
    in_period = lambda row: posted_days is None or (today - row.posted_at.date()).days < posted_days  # noqa: E731
    issues = {issue.id: issue for issue in session.exec(select(Issue))}
    apps = {item.id: item.name for item in session.exec(select(TrackedApp))}

    dismissed = lambda row: row.issue_id in issues and issues[row.issue_id].column == "dismissed"  # noqa: E731
    by_issue: dict[int, list[Complaint]] = {}
    for complaint in complaints:
        if complaint.issue_id is not None and in_period(complaint):
            by_issue.setdefault(complaint.issue_id, []).append(complaint)

    top = []
    for issue_id, rows in by_issue.items():
        issue = issues.get(issue_id)
        if issue is None or issue.column == "dismissed":
            continue
        daily = daily_counts(rows, today)
        recent, previous = sum(daily[-3:]), sum(daily[-6:-3])
        top.append(
            {
                "id": issue.id, "title": issue.title, "theme": issue.theme, "column": issue.column,
                "total": len(rows), "daily": daily, "rising": is_rising(recent, previous),
                "apps": dict(Counter(apps.get(row.app_id, "Unknown") for row in rows).most_common()),
                "rows": rows,
            }
        )
    top.sort(key=lambda item: (-item["total"], item["id"]))
    top = top[:TOP_LIMIT]
    newest = lambda row: (row.posted_at, row.id or 0)  # noqa: E731
    for item in top:  # what opens when a row is expanded: the newest complaints, each with its app and source link
        found = sorted(item.pop("rows"), key=newest, reverse=True)[:TOP_EXAMPLES]
        item["examples"] = [{**complaint_view(row), "app": apps.get(row.app_id, "Unknown")} for row in found]

    # "found": newest finds first, so a run's results show at the top even when the posts are old.
    # "posted": newest posts first, whenever the bot found them.
    if feed == "posted":
        order = lambda row: (row.posted_at, row.found_at, row.id or 0)  # noqa: E731
    else:
        order = lambda row: (row.found_at, row.posted_at, row.id or 0)  # noqa: E731
    recent_rows = sorted(complaints, key=order, reverse=True)[:RECENT_LIMIT]
    return {
        "top_issues": top,
        "ungrouped": sum(1 for row in complaints if row.issue_id is None),
        "recent": [
            {
                "id": row.id, "app": apps.get(row.app_id, "Unknown"), "source": row.source, "url": row.url,
                "text": row.text[:280], "posted_at": row.posted_at.isoformat(),
                "found_at": row.found_at.isoformat(),
                "issue_id": row.issue_id, "issue_title": issues[row.issue_id].title if row.issue_id in issues else None,
            }
            for row in recent_rows
        ],
        "by_source": dict(Counter(row.source for row in complaints)),
        "by_app": dict(Counter(apps.get(row.app_id, "Unknown") for row in complaints)),
        "apps": [
            {"name": name, "slug": slug(name), "total": count}
            for app_id, name in apps.items()
            if (count := sum(1 for row in complaints if row.app_id == app_id and not dismissed(row)))
        ],
    }
