"""Running the agents from one place: run-all starts every awake agent that isn't already running, and the status says
about how long each has left."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar import agent_runs
from issue_radar.agent_runs import remaining_seconds, typical_seconds
from issue_radar.main import create_app
from issue_radar.models import ContentSearch, Run, ScreenRun, utcnow


def make(monkeypatch):
    app = create_app("sqlite://")
    started: list[str] = []
    monkeypatch.setattr(agent_runs, "start", lambda _app, agent, _today: started.append(agent))
    return app, TestClient(app, base_url="http://127.0.0.1"), started


def test_run_all_skips_sleeping_and_running_agents(monkeypatch):
    app, client, started = make(monkeypatch)
    client.put("/api/agents/screen/hibernate")
    with Session(app.state.engine) as session:
        session.add(ContentSearch(audiences="1", topics="us"))  # already running
        session.commit()
    assert client.post("/api/agents/run-all").status_code == 202
    assert started == ["radar", "conferences", "msa", "mosque", "network"]


def test_run_one_refuses_a_sleeping_or_busy_agent(monkeypatch):
    app, client, started = make(monkeypatch)
    client.put("/api/agents/msa/hibernate")
    assert client.post("/api/agents/msa/run").status_code == 409
    with Session(app.state.engine) as session:
        session.add(Run(trigger="manual"))
        session.commit()
    assert client.post("/api/agents/radar/run").status_code == 409
    assert client.post("/api/agents/mosque/run").status_code == 202
    assert started == ["mosque"]


def test_status_estimates_time_left(monkeypatch):
    app, client, _ = make(monkeypatch)
    now = utcnow()
    with Session(app.state.engine) as session:
        for minutes in (10, 20, 30):
            session.add(Run(trigger="manual", status="completed", started_at=now - timedelta(days=1), finished_at=now - timedelta(days=1) + timedelta(minutes=minutes)))
        session.add(Run(trigger="manual", status="failed", started_at=now - timedelta(hours=5), finished_at=now - timedelta(hours=1)))
        session.add(Run(trigger="manual", started_at=now - timedelta(minutes=5)))
        session.add(ScreenRun(date_from=now.date(), date_to=now.date(), started_at=now - timedelta(minutes=4), total=10, done=2))
        session.commit()
    body = client.get("/api/agents/status").json()
    radar = next(row for row in body["agents"] if row["agent"] == "radar")
    screen = next(row for row in body["agents"] if row["agent"] == "screen")
    assert radar["running"] and radar["typical_seconds"] == 20 * 60  # the failed run is no guide
    assert 14 * 60 <= radar["remaining_seconds"] <= 15 * 60
    assert 15 * 60 <= screen["remaining_seconds"] <= 16 * 60 + 10  # 4 minutes for 2 of 10: 16 more
    assert body["running"] == 2 and body["remaining_seconds"] == screen["remaining_seconds"]
    assert radar["last_status"] == "failed"


def test_estimates_without_history_or_progress():
    assert typical_seconds([]) is None
    row = Run(started_at=utcnow() - timedelta(minutes=50))
    assert remaining_seconds(row, None, utcnow()) is None
    assert remaining_seconds(row, 30 * 60, utcnow()) == 0  # overdue: never below zero


def test_a_content_run_started_from_here_searches_the_content_topics(monkeypatch):
    app = create_app("sqlite://")
    monkeypatch.setattr(agent_runs, "in_thread", lambda *_args: None)  # don't search, just record what would be
    search = agent_runs.start_content(app)
    assert set(search.topics.split(",")) == {"islamic", "us"}
