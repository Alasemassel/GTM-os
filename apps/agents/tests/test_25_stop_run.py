"""A running search can be stopped from the UI. It stops before the next source and keeps what it found."""

from datetime import datetime, timezone

from issue_radar.agents import RawComplaint
from issue_radar.agents.fake import FakeAgent
from issue_radar.models import Run
from issue_radar.pipeline import run_collection

ITEM = RawComplaint(url="https://reddit.com/a", author="u", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text="Six days", summary="slow")


def test_the_run_stops_when_asked_and_keeps_what_it_found(client, session):
    for name in ("Betterment", "Wealthfront"):
        client.post("/api/apps", json={"name": name})
    agent = FakeAgent({("Betterment", "reddit"): [ITEM]})
    run = run_collection(session, agent, should_stop=lambda: len(agent.calls) >= 2)
    assert agent.calls == [("Betterment", "reddit"), ("Betterment", "app_store")]
    assert run.status == "stopped"
    assert "stopped" in run.note
    assert run.finished_at is not None
    assert client.get("/api/issues").json()[0]["complaint_count"] == 1


def test_the_stop_route_marks_only_a_running_run(client, session, app):
    running = Run(status="running")
    done = Run(status="completed")
    session.add_all([running, done])
    session.commit()
    assert client.post(f"/api/runs/{running.id}/stop").status_code == 202
    assert running.id in app.state.stop_requests
    assert client.post(f"/api/runs/{done.id}/stop").status_code == 409
    assert client.post("/api/runs/999/stop").status_code == 404


def test_stop_reaches_inside_the_agents(tmp_path):
    from langchain_core.messages import AIMessage
    from test_19_orchestrator import NoSearch, ScriptedModel, delegate, found

    from issue_radar.agents.orchestrator import orchestrate
    from issue_radar.agents.retry import StopRequested

    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1")],
        "reddit": [AIMessage(content=found("https://reddit.com/a", "slow"))],
        "web": [],
        "review_sites": [],
    })
    model.seen = []
    # The user presses Stop once the orchestrator has handed Reddit its task.
    stop_after_first_call = lambda: len(model.seen) >= 1
    try:
        orchestrate(model, NoSearch(), "Betterment", memory_dir=tmp_path, sleep=lambda _s: None, should_stop=stop_after_first_call)
        raise AssertionError("expected StopRequested")
    except StopRequested:
        pass
    assert [role for role, _prompt in model.seen] == ["orchestrator"]  # the Reddit agent never reached the model


def test_a_stop_during_a_search_ends_the_run_as_stopped(client, session):
    from issue_radar.agents.retry import StopRequested

    client.post("/api/apps", json={"name": "Betterment"})
    agent = FakeAgent({("Betterment", "reddit"): [ITEM], ("Betterment", "app_store"): StopRequested()})
    run = run_collection(session, agent)
    assert run.status == "stopped"
    assert agent.calls == [("Betterment", "reddit"), ("Betterment", "app_store")]
    assert all(row["source"] != "app_store" for row in client.get(f"/api/runs/{run.id}").json()["sources"])
