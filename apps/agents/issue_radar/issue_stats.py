"""How big each issue is, for the board cards and the issue panel's properties."""

from collections import Counter, defaultdict
from datetime import datetime
from typing import Optional

from sqlmodel import Session, func, select

from .models import Complaint, TrackedApp


def card_stats(session: Session) -> dict[int, dict]:
    """Per issue: complaint count, app names (most complaints first), complaints per source (for the board's source
    filter) and when the latest complaint was found."""
    names = {app.id: app.name for app in session.exec(select(TrackedApp))}
    per_app: dict[int, Counter] = defaultdict(Counter)
    per_source: dict[int, Counter] = defaultdict(Counter)
    latest: dict[int, datetime] = {}
    rows = session.exec(
        select(Complaint.issue_id, Complaint.app_id, Complaint.source, func.count(), func.max(Complaint.found_at))
        .where(Complaint.issue_id.is_not(None))
        .group_by(Complaint.issue_id, Complaint.app_id, Complaint.source)
    )
    for issue_id, app_id, source, count, found in rows:
        per_app[issue_id][names.get(app_id, "Unknown app")] += count
        per_source[issue_id][source] += count
        if issue_id not in latest or found > latest[issue_id]:
            latest[issue_id] = found
    return {
        issue_id: {
            "complaint_count": sum(apps.values()),
            "apps": [name for name, _ in sorted(apps.items(), key=lambda pair: (-pair[1], pair[0]))],
            "sources": dict(per_source[issue_id].most_common()),
            "last_found_at": latest[issue_id].isoformat(),
        }
        for issue_id, apps in per_app.items()
    }


EMPTY_CARD = {"complaint_count": 0, "apps": [], "sources": {}, "last_found_at": None}


def detail_stats(session: Session, issue_id: int) -> dict:
    names = {app.id: app.name for app in session.exec(select(TrackedApp))}
    complaints = session.exec(select(Complaint.source, Complaint.app_id, Complaint.found_at).where(Complaint.issue_id == issue_id)).all()
    sources = Counter(source for source, _, _ in complaints)
    apps = Counter(names.get(app_id, "Unknown app") for _, app_id, _ in complaints)
    found = [moment for _, _, moment in complaints]
    first: Optional[datetime] = min(found) if found else None
    last: Optional[datetime] = max(found) if found else None
    return {
        "complaints": len(complaints),
        "sources": dict(sources.most_common()),
        "apps": dict(apps.most_common()),
        "first_found_at": first.isoformat() if first else None,
        "last_found_at": last.isoformat() if last else None,
    }
