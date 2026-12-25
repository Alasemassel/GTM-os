"""How far back each step of a run looks. The first read of an app and source reaches as far back as Settings says
(1 to 5 years, or all time); every later read covers only the days since the last run that read it without failing, so a
week's gap reads a week and a three-month gap reads three months.

Everything here comes from the database (the run history, the settings and the saved complaints), never from files or
memory, so it works the same wherever the app is hosted and survives restarts and redeploys.
"""

import math
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, func, select

from .agents.search import YEAR, Lookback
from .models import Complaint, Run, SourceResult
from .settings import read

# A post can reach a search index a day or two after it was written: each later read reaches that much further back.
SLACK = timedelta(days=2)


def aware(moment: datetime) -> datetime:
    """SQLite gives back naive times; every time this app stores is UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def first_lookback(session: Session) -> Lookback:
    """Days the first read reaches back, from Settings; None for all time."""
    years = read(session).first_run_years
    return years * YEAR if years else None


def last_read(session: Session, app_name: str, source: str, before_run: int) -> Optional[datetime]:
    """When an earlier run last read this source for this app without failing. None: never."""
    latest = session.exec(
        select(func.max(Run.started_at))
        .join(SourceResult, SourceResult.run_id == Run.id)  # type: ignore[arg-type]
        .where(SourceResult.app_name == app_name, SourceResult.source == source, SourceResult.status == "ok", Run.id < before_run)
    ).one()
    return aware(latest) if latest else None


def lookback_since(last: Optional[datetime], now: datetime, first: Lookback) -> Lookback:
    """Days to look back: `first` when nothing was read yet, else the days since the last read, plus slack."""
    if last is None:
        return first
    gap = aware(now) - aware(last) + SLACK
    return max(1, math.ceil(gap.total_seconds() / 86400))


def known_urls(session: Session, app_id: Optional[int] = None) -> set[str]:
    """Pages complaints were already saved from: for one app, or for every app (the market-wide searches)."""
    query = select(Complaint.url).where(Complaint.url != "")
    if app_id is not None:
        query = query.where(Complaint.app_id == app_id)
    return set(session.exec(query).all())
