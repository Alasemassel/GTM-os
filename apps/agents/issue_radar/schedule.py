"""The daily run.

The set time is on the user's own clock. A run is due once a day: at the set time ("daily"), or as soon as the app is
running again if the computer was off then ("catch_up"). Any run that started after today's set time, Run now
included, counts as today's, so the free model's allowance is not spent twice.
"""

import threading
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from sqlmodel import Session, select

from .models import Run
from .settings import read

Trigger = Literal["daily", "catch_up"]

ON_TIME = timedelta(minutes=5)  # a run that starts this soon after the set time is the daily run, not a catch-up
CHECK_EVERY = 30  # seconds


def as_utc(moment: datetime) -> datetime:
    """SQLite hands times back without their offset; they were stored in UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def set_time_on(day: datetime, schedule_time: str) -> datetime:
    hour, minute = (int(part) for part in schedule_time.split(":"))
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def ran_since(moment: datetime, runs: list[Run]) -> bool:
    return any(as_utc(run.started_at) >= moment for run in runs)


def due_trigger(now: datetime, schedule_time: str, runs: list[Run]) -> Optional[Trigger]:
    """Which run should start now, if any. `now` carries the user's local offset."""
    if any(run.status == "running" for run in runs):
        return None
    today = set_time_on(now, schedule_time)
    if now < today or ran_since(today, runs):
        return None
    return "daily" if now - today < ON_TIME else "catch_up"


def next_run_at(now: datetime, schedule_time: str, runs: list[Run]) -> datetime:
    today = set_time_on(now, schedule_time)
    if now < today:
        return today
    if ran_since(today, runs):
        return today + timedelta(days=1)
    return now  # missed today: it catches up straight away


def local_now() -> datetime:
    return datetime.now().astimezone()


def recent_runs(session: Session) -> list[Run]:
    return list(session.exec(select(Run).order_by(Run.id.desc()).limit(20)))


def tick(app, now: Optional[datetime] = None, wait: bool = False) -> Optional[Run]:
    """Starts the daily or catch-up run if one is due. Returns the run it started."""
    from .routes_work import start_run_in_background  # the routes own how a run is started

    now = now or local_now()
    with Session(app.state.engine) as session:
        current = read(session)
        if not current.schedule_enabled:
            return None
        trigger = due_trigger(now, current.schedule_time, recent_runs(session))
    if trigger is None:
        return None
    return start_run_in_background(app, trigger, wait=wait)


class DailyScheduler:
    """Checks every 30 seconds whether a run is due. Runs in a daemon thread next to the API."""

    def __init__(self, app):
        self.app = app
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.loop, name="daily-run", daemon=True)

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

