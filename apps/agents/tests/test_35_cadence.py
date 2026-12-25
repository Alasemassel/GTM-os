"""Each agent on its own rhythm: Issue Radar and the Israel screen weekly, the conference search monthly."""

from datetime import date, datetime, timedelta, timezone

from sqlmodel import select

from issue_radar.agents.fake import FakeAgent
from issue_radar.cadence import CADENCE, due, month_before, next_at, screen_dates, tick
from issue_radar.models import ConferenceSearch, Run, ScreenRun

LOCAL = timezone(timedelta(hours=1))


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=LOCAL)


def run(started: datetime, status: str = "completed") -> Run:
    return Run(started_at=started.astimezone(timezone.utc), status=status, trigger="manual")


def test_each_agent_has_its_rhythm():
    assert CADENCE == {"radar": "weekly", "screen": "weekly", "conferences": "monthly"}


def test_weekly_waits_a_week_after_the_last_run():
    last = [run(at(12, 1, 10))]  # a Tuesday, after the set time
    assert due(at(12, 7, 9), "09:00", last, "weekly") is None  # six days on
    assert due(at(12, 8, 9), "09:00", last, "weekly") == "weekly"  # a week on, at the set time
    assert due(at(12, 8, 15), "09:00", last, "weekly") == "catch_up"
    assert due(at(12, 8, 8), "09:00", last, "weekly") is None  # not before the set time


def test_monthly_waits_a_month_after_the_last_search():
    last = [run(at(11, 9, 9))]
    assert due(at(12, 8, 9), "09:00", last, "monthly") is None
    assert due(at(12, 9, 9), "09:00", last, "monthly") == "monthly"
    assert month_before(datetime(2026, 3, 31, 9)) == datetime(2026, 2, 28, 9)
    assert month_before(datetime(2026, 1, 15, 9)) == datetime(2025, 12, 15, 9)


def test_daily_runs_once_a_day_and_nothing_runs_twice_at_once():
    assert due(at(12, 9, 9), "09:00", [run(at(12, 8, 9))], "daily") == "daily"
    assert due(at(12, 9, 12), "09:00", [run(at(12, 9, 10))], "daily") is None
    assert due(at(12, 9, 9), "09:00", [run(at(12, 1, 9), status="running")], "monthly") is None
    assert due(at(12, 9, 9), "09:00", [], "monthly") == "monthly"  # never ran: starts now


def test_next_run_follows_the_rhythm():
    assert next_at(at(12, 9, 12), "09:00", [run(at(12, 9, 10))], "weekly") == at(12, 16, 9)
    assert next_at(at(12, 9, 12), "09:00", [run(at(12, 9, 10))], "daily") == at(12, 10, 9)
    assert next_at(at(12, 9, 12), "09:00", [run(at(12, 9, 10))], "monthly") == datetime(2027, 1, 9, 9, tzinfo=LOCAL)
    assert next_at(at(12, 9, 12), "09:00", [], "weekly") == at(12, 9, 12)  # overdue: now


def test_the_weekly_screen_covers_the_news_since_the_last_screen():
    today = date(2026, 12, 9)
    assert screen_dates(today, None) == (date(2026, 12, 2), today)  # the first: the last week
    assert screen_dates(today, ScreenRun(date_from=date(2026, 12, 1), date_to=date(2026, 12, 6))) == (date(2026, 12, 6), today)
    assert screen_dates(today, ScreenRun(date_from=date(2026, 1, 1), date_to=date(2026, 2, 1))) == (date(2026, 11, 9), today)
    assert screen_dates(today, ScreenRun(date_from=date(2026, 12, 1), date_to=today)) == (date(2026, 12, 8), today)


def test_tick_starts_each_agent_that_is_due(app, session):
    app.state.agent_factory = lambda _session: FakeAgent({})
    started = tick(app, at(12, 9, 9), wait=True)
    assert started == {"radar": "weekly", "screen": "weekly", "conferences": "monthly"}
    screen = session.exec(select(ScreenRun)).one()
    assert (screen.date_from, screen.date_to) == (date(2026, 12, 2), date(2026, 12, 9))
    search = session.exec(select(ConferenceSearch)).one()
    assert (search.date_from, search.date_to) == (date(2026, 12, 9), date(2027, 12, 9))
    assert search.countries == "United States,United Arab Emirates,Qatar,Saudi Arabia"
    assert tick(app, at(12, 9, 10), wait=True) == {}  # all done for now


def test_the_schedule_endpoint_names_each_agents_next_run(client):
    data = client.get("/api/schedule").json()
    assert set(data["agents"]) == {"radar", "screen", "conferences"}
    assert data["next_run_at"] == data["agents"]["radar"]
    assert data["every"]["screen"] == "weekly"


def test_a_restart_closes_screens_and_searches_it_cut_off(app, session):
    from issue_radar.db import close_interrupted_runs

    session.add(ScreenRun(date_from=date(2026, 1, 1), date_to=date(2026, 12, 1), total=214, done=89, started_at=at(12, 8, 20)))
    session.add(ConferenceSearch(date_from=date(2026, 12, 9), date_to=date(2027, 12, 9), countries="Qatar", started_at=at(12, 8, 20)))
    session.commit()
    close_interrupted_runs(app.state.engine)
    session.expire_all()
    screen = session.exec(select(ScreenRun)).one()
    assert screen.status == "stopped" and "89 of 214" in screen.error
    assert session.exec(select(ConferenceSearch)).one().status == "stopped"
    assert tick(app, at(12, 15, 9), wait=True)["screen"] == "weekly"  # no longer blocks next week's screen
