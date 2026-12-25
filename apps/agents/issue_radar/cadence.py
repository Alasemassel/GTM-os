"""When each agent runs by itself: Issue Radar and the Israel screen every week, the conference search every month.

All three start at the set time from Settings, on the user's own clock. An agent is due when it hasn't run during its
current period: in the last week for Issue Radar and the screen, in the last month for the conference search. Any run counts, the ones you start yourself included, so a quota is never spent twice. If the
computer was off at the set time, a due agent catches up as soon as the app is open again.

The weekly screen covers the news since the last screen ended (the last week for the first one, at most the last 30
days after a long gap); the monthly conference search
looks a year ahead in every country.
"""

import threading
from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Literal, Optional, Protocol, Sequence

from sqlmodel import Session, select

from .conferences import COUNTRIES
from .models import TIDY_TRIGGER, Complaint, ConferenceSearch, Run, ScreenRun
from .schedule import ON_TIME, as_utc, local_now, set_time_on
from .hibernate import hibernated
from .settings import read

Every = Literal["daily", "weekly", "monthly"]
AgentName = Literal["radar", "screen", "conferences"]

CADENCE: dict[AgentName, Every] = {"radar": "weekly", "screen": "weekly", "conferences": "monthly"}
CHECK_EVERY = 30  # seconds
LOOK_AHEAD_DAYS = 40  # longer than any period, so the next run is always found
SCREEN_BACK_DAYS = 30  # a screen after a long gap covers at most this many days
SCREEN_FIRST_DAYS = 7  # the first scheduled screen covers the last week


class Started(Protocol):
    """Anything with a start time and a status: a run, a screen, a search."""

    started_at: datetime
    status: str


def month_before(day: datetime) -> datetime:
    """The same day a month earlier; the 31st becomes the last day of a shorter month."""
    year, month = (day.year, day.month - 1) if day.month > 1 else (day.year - 1, 12)
    return day.replace(year=year, month=month, day=min(day.day, monthrange(year, month)[1]))


def period_start(set_time: datetime, every: Every) -> datetime:
    """A run since this moment counts for the period that ends at `set_time`."""
    if every == "daily":
        return set_time
    if every == "weekly":
        return set_time - timedelta(days=6)
    return month_before(set_time) + timedelta(days=1)


def ran_since(moment: datetime, runs: Sequence[Started]) -> bool:
    return any(as_utc(run.started_at) >= moment for run in runs)


def due(now: datetime, schedule_time: str, runs: Sequence[Started], every: Every) -> Optional[str]:
    """The trigger to record ("daily", "weekly", "monthly" or "catch_up") if the agent should start now, else None."""
    if any(run.status == "running" for run in runs):
        return None
    today = set_time_on(now, schedule_time)
    if now < today or ran_since(period_start(today, every), runs):
        return None
    return every if now - today < ON_TIME else "catch_up"


def next_at(now: datetime, schedule_time: str, runs: Sequence[Started], every: Every) -> datetime:
    """When the agent runs next: now if it is overdue, else the first set time it will be due at."""
    for offset in range(LOOK_AHEAD_DAYS):
        moment = set_time_on(now + timedelta(days=offset), schedule_time)
        if ran_since(period_start(moment, every), runs):
            continue
        return now if moment <= now else moment
    return set_time_on(now + timedelta(days=LOOK_AHEAD_DAYS), schedule_time)


def history(session: Session, agent: AgentName) -> list[Started]:
    model = {"radar": Run, "screen": ScreenRun, "conferences": ConferenceSearch}[agent]
    rows = list(session.exec(select(model).order_by(model.id.desc()).limit(40)))
    # "Regroup with AI" searches nothing, so it never counts as the week's Issue Radar search.
    return [row for row in rows if getattr(row, "trigger", "") != TIDY_TRIGGER]


def screen_dates(today: date, last: Optional[ScreenRun]) -> tuple[date, date]:
    """From where the last screen ended (a week back for the first, at most 30 days back, at least yesterday) to today."""
    earliest = today - timedelta(days=SCREEN_BACK_DAYS)
    start = last.date_to if last else today - timedelta(days=SCREEN_FIRST_DAYS)
    return max(earliest, min(start, today - timedelta(days=1))), today


def in_thread(target, app, item_id: int, name: str, wait: bool) -> None:
    if wait:
        target(app, item_id)
    else:
        threading.Thread(target=target, args=(app, item_id), name=name, daemon=True).start()


def start_screen(app, today: date, wait: bool = False) -> ScreenRun:
    from .routes_screen import screen_in_background  # the routes own how a screen runs

    with Session(app.state.engine) as session:
        last = session.exec(select(ScreenRun).order_by(ScreenRun.id.desc())).first()
        date_from, date_to = screen_dates(today, last)
        run = ScreenRun(date_from=date_from, date_to=date_to)
        session.add(run)
        session.commit()
        session.refresh(run)
    in_thread(screen_in_background, app, run.id, f"screen-{run.id}", wait)
    return run


def start_conferences(app, today: date, wait: bool = False) -> ConferenceSearch:
    from .routes_conferences import search_in_background

    with Session(app.state.engine) as session:
        search = ConferenceSearch(date_from=today, date_to=today + timedelta(days=365), countries=",".join(COUNTRIES))
        session.add(search)
        session.commit()
        session.refresh(search)
    in_thread(search_in_background, app, search.id, f"conferences-{search.id}", wait)
    return search


def tick(app, now: Optional[datetime] = None, wait: bool = False) -> dict[AgentName, str]:
    """Starts every agent that is due. Returns the trigger of each one it started."""
    from .routes_work import start_run_in_background  # the routes own how a run is started

    now = now or local_now()
    with Session(app.state.engine) as session:
        current = read(session)
        if not current.schedule_enabled:
            return {}
        asleep = hibernated(session)  # a hibernated agent never runs by itself
        triggers = {agent: due(now, current.schedule_time, history(session, agent), every) for agent, every in CADENCE.items() if agent not in asleep}
        regroup = "radar" not in asleep and regroup_due(session, now, current.schedule_time)
    started: dict[AgentName, str] = {}
    for agent, trigger in triggers.items():
        if trigger is None:
            continue
        if agent == "radar":
            if start_run_in_background(app, trigger, wait=wait) is None:
                continue
        elif agent == "screen":
            start_screen(app, now.date(), wait=wait)
        else:
            start_conferences(app, now.date(), wait=wait)
        started[agent] = trigger
    if regroup and "radar" not in started and start_run_in_background(app, TIDY_TRIGGER, wait=wait) is not None:
        started["radar"] = TIDY_TRIGGER
    return started


def regroup_due(session: Session, now: datetime, schedule_time: str) -> bool:
    """Complaints a run saved but couldn't group (the AI's daily limit ran out) are grouped every day at the set time,
    instead of waiting a week for the next search: the free daily quota is spent where the board is behind. It searches
    nothing, and runs at most once a day, counting any Issue Radar run that day."""
    if session.exec(select(Complaint.id).where(Complaint.issue_id == None)).first() is None:  # noqa: E711
        return False
    runs = list(session.exec(select(Run).order_by(Run.id.desc()).limit(10)))
    return due(now, schedule_time, runs, "daily") is not None


def upcoming(session: Session, now: datetime, schedule_time: str) -> dict[AgentName, str]:
    """When each agent runs next, as ISO times on the user's clock."""
    return {agent: next_at(now, schedule_time, history(session, agent), every).isoformat() for agent, every in CADENCE.items()}


class AgentScheduler:
    """Checks every 30 seconds whether an agent is due. Runs in a daemon thread next to the API."""

    def __init__(self, app):
        self.app = app
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.loop, name="agent-schedule", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stopped.set()

    def loop(self) -> None:
        while not self.stopped.is_set():
            try:
                tick(self.app)
            except Exception as error:  # a bad tick must never stop the schedule
                print(f"[schedule] {error}")
            self.stopped.wait(CHECK_EVERY)
