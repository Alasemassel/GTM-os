"""Hibernating an agent: it leaves the sidebar and never runs, by itself or when asked, until it is woken up."""

from datetime import datetime, timezone

UTC = timezone.utc

from fastapi.testclient import TestClient

from issue_radar.cadence import regroup_due, tick
from issue_radar.main import create_app
from issue_radar.models import TIDY_TRIGGER, Complaint, Run, Setting, TrackedApp
from sqlmodel import Session


def make():
    app = create_app("sqlite://")
    return app, TestClient(app, base_url="http://127.0.0.1")


def test_agents_hibernate_and_wake_up_in_a_fixed_order():
    _app, client = make()
    assert client.get("/api/agents/hibernated").json() == []
    client.put("/api/agents/starter/hibernate")
    assert client.put("/api/agents/radar/hibernate").json() == ["radar", "starter"]
    assert client.put("/api/agents/radar/hibernate").json() == ["radar", "starter"]  # twice is once
    assert client.delete("/api/agents/radar/hibernate").json() == ["starter"]
    assert client.put("/api/agents/nobody/hibernate").status_code == 422
    assert client.put("/api/agents/screen/hibernate").status_code == 422  # removed agents are no longer agents


def test_a_hibernated_agent_refuses_to_run():
    _app, client = make()
    for agent in ("radar", "linkedin", "starter", "content", "conferences"):
        client.put(f"/api/agents/{agent}/hibernate")
    starts = [
        client.post("/api/runs"),
        client.post("/api/linkedin/searches", json={"topics": ["agents"]}),
        client.post("/api/conferences/searches", json={"date_from": "2027-01-01", "date_to": "2027-12-31", "countries": ["United States"]}),
        client.post("/api/content/searches", json={"audiences": [1], "topics": ["ai_agents"]}),
        client.post("/api/outreach/starter/searches", json={"states": ["FR"]}),
        client.post("/api/agents/starter/run"),
    ]
    assert [response.status_code for response in starts] == [409] * 6
    assert all("hibernating" in response.json()["detail"] for response in starts)


def test_the_schedule_skips_hibernated_agents():
    app, client = make()
    for agent in ("radar", "conferences"):  # the two agents the schedule starts by itself
        client.put(f"/api/agents/{agent}/hibernate")
    with Session(app.state.engine) as session:
        session.add(Setting(key="schedule_time", value="00:00"))
        session.commit()
    assert tick(app, now=datetime(2026, 12, 14, 12, 0, tzinfo=UTC)) == {}


def test_ungrouped_complaints_are_grouped_daily_but_once():
    app, _client = make()
    noon = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    with Session(app.state.engine) as session:
        assert regroup_due(session, noon, "09:00") is False  # nothing waiting
        zapier = TrackedApp(name="Zapier", name_key="zapier")
        session.add(zapier)
        session.commit()
        session.add(Complaint(app_id=zapier.id, source="google_play", posted_at=noon, text="x", content_hash="h"))
        session.commit()
        assert regroup_due(session, noon, "09:00") is True
        assert regroup_due(session, datetime(2026, 12, 14, 8, 0, tzinfo=UTC), "09:00") is False  # not before the set time
        session.add(Run(trigger=TIDY_TRIGGER, status="completed", started_at=datetime(2026, 12, 14, 9, 5, tzinfo=UTC)))
        session.commit()
        assert regroup_due(session, noon, "09:00") is False  # already ran today
