"""The daily run, and a catch-up run when the computer was off at the set time."""

from datetime import datetime, timedelta, timezone

from sqlmodel import select

from issue_radar import settings
from issue_radar.agents.fake import FakeAgent
from issue_radar.models import Run
from issue_radar.schedule import due_trigger, next_run_at, tick

# The user's clock: UTC+1, like Algeria. The set time is local.
LOCAL = timezone(timedelta(hours=1))


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=LOCAL)


def run(started: datetime, status: str = "completed") -> Run:
    return Run(started_at=started.astimezone(timezone.utc), status=status, trigger="manual")


def test_nothing_is_due_before_the_set_time():
    assert due_trigger(at(8, 8, 59), "09:00", runs=[]) is None


def test_the_daily_run_starts_at_the_set_time():
    assert due_trigger(at(8, 9, 0), "09:00", runs=[run(at(7, 9, 0))]) == "daily"
    assert due_trigger(at(8, 9, 4), "09:00", runs=[]) == "daily"


def test_a_missed_time_is_caught_up_later_that_day():
    assert due_trigger(at(8, 14, 30), "09:00", runs=[run(at(7, 9, 0))]) == "catch_up"


def test_any_run_after_the_set_time_counts_for_the_day():
    assert due_trigger(at(8, 14, 30), "09:00", runs=[run(at(8, 10, 15))]) is None


def test_a_run_before_the_set_time_does_not_count():
    assert due_trigger(at(8, 9, 1), "09:00", runs=[run(at(8, 8, 30))]) == "daily"


def test_nothing_starts_while_a_run_is_going():
    assert due_trigger(at(8, 9, 1), "09:00", runs=[run(at(8, 8, 50), status="running")]) is None


def test_server_times_without_an_offset_are_read_as_utc():
    stored = Run(started_at=datetime(2026, 12, 8, 8, 30), status="completed")  # 09:30 local, as SQLite hands it back
    assert due_trigger(at(8, 14, 0), "09:00", runs=[stored]) is None


def test_the_next_run_is_today_until_it_has_happened():
    assert next_run_at(at(8, 8, 0), "09:00", runs=[]) == at(8, 9, 0)
    assert next_run_at(at(8, 12, 0), "09:00", runs=[run(at(8, 9, 0))]) == at(9, 9, 0)
    assert next_run_at(at(8, 12, 0), "09:00", runs=[]) == at(8, 12, 0)  # missed: it catches up now


def test_tick_starts_a_catch_up_run(app, session):
    app.state.agent_factory = lambda _session: FakeAgent({})
    started = tick(app, at(8, 14, 0), wait=True)
    assert started is not None
    stored = session.exec(select(Run)).all()
    assert [(item.trigger, item.status) for item in stored] == [("catch_up", "completed")]
    assert tick(app, at(8, 14, 1), wait=True) is None  # done for today


def test_tick_does_nothing_when_the_daily_run_is_off(app, session):
    settings.update(session, {"schedule_enabled": False})
    assert tick(app, at(8, 9, 0), wait=True) is None
    assert session.exec(select(Run)).all() == []


def test_the_schedule_endpoint_says_when_the_next_run_is(client):
    client.put("/api/settings", json={"schedule_time": "23:59"})
    data = client.get("/api/schedule").json()
    assert data["enabled"] is True
    assert data["time"] == "23:59"
    assert data["next_run_at"]
    client.put("/api/settings", json={"schedule_enabled": False})
    off = client.get("/api/schedule").json()
    assert (off["enabled"], off["time"], off["next_run_at"], off["agents"]) == (False, "23:59", None, None)
