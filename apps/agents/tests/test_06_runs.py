from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import select

from issue_radar.agents import RawComplaint
from issue_radar.agents.fake import FakeAgent
from issue_radar.board import create_inbox_issue
from issue_radar.events import EventBus
from issue_radar.models import Complaint, Issue, Run, SourceResult
from issue_radar.pipeline import run_collection

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def raw(text, summary, url="https://example.com/a", days_ago=0):
    return RawComplaint(url=url, author="u1", posted_at=NOW - timedelta(days=days_ago), text=text, summary=summary, severity=2)


@pytest.fixture()
def tracked(client):
    client.post("/api/apps", json={"name": "Robinhood"})


def test_new_complaint_makes_an_inbox_issue(app, session, tracked):
    agent = FakeAgent({("Robinhood", "reddit"): [raw("Money stuck for a week", "Withdrawals are slow")]})
    run = run_collection(session, agent, trigger="manual")
    issues = session.exec(select(Issue)).all()
    assert [(i.title, i.column) for i in issues] == [("Withdrawals are slow", "inbox")]
    assert run.status == "completed"  # sources that return nothing are fine; only errors make a run partial
    complaint = session.exec(select(Complaint)).one()
    assert complaint.issue_id == issues[0].id


def test_same_complaint_twice_is_stored_once(session, tracked):
    agent = FakeAgent({("Robinhood", "reddit"): [raw("Money stuck", "Withdrawals are slow")]})
    run_collection(session, agent, trigger="manual")
    run_collection(session, agent, trigger="manual")
    assert len(session.exec(select(Complaint)).all()) == 1


def test_matching_complaint_joins_the_existing_issue(session, tracked):
    existing = create_inbox_issue(session, "Withdrawals are slow", "Funding")
    agent = FakeAgent({("Robinhood", "web"): [raw("Took ages to get my cash", "Withdrawals are slow", url="https://x.com/1")]})
    run_collection(session, agent, trigger="manual")
    assert len(session.exec(select(Issue)).all()) == 1
    assert session.exec(select(Complaint)).one().issue_id == existing.id


def test_dismissed_issue_absorbs_new_complaints_without_a_new_card(session, tracked):
    existing = create_inbox_issue(session, "Withdrawals are slow", "Funding")
    existing.column = "dismissed"
    session.add(existing)
    session.commit()
    agent = FakeAgent({("Robinhood", "web"): [raw("Still slow", "Withdrawals are slow", url="https://x.com/2")]})
    run_collection(session, agent, trigger="manual")
    assert len(session.exec(select(Issue)).all()) == 1
    assert session.exec(select(Issue)).one().column == "dismissed"
    assert session.exec(select(Complaint)).one().issue_id == existing.id


def test_one_failing_source_does_not_stop_the_others(session, tracked):
    agent = FakeAgent(
        {
            ("Robinhood", "reddit"): RuntimeError("429 rate limited"),
            ("Robinhood", "web"): [raw("Fees hidden", "Fees are unclear", url="https://x.com/3")],
        }
    )
    run = run_collection(session, agent, trigger="manual")
    results = {r.source: r for r in session.exec(select(SourceResult).where(SourceResult.run_id == run.id))}
    assert results["reddit"].status == "failed"
    assert "429" in results["reddit"].error
    assert results["web"].status == "ok" and results["web"].count == 1
    assert run.status == "partial"
    assert len(session.exec(select(Complaint)).all()) == 1


def test_run_with_every_source_ok_is_completed(session, tracked):
    canned = {("Robinhood", s): [raw(f"text {s}", f"problem {s}", url=f"https://x.com/{s}")] for s in ("reddit", "app_store", "review_sites", "web")}
    run = run_collection(session, FakeAgent(canned), trigger="manual")
    assert run.status == "completed"
    assert run.finished_at is not None


def test_only_tracked_apps_are_searched(client, session):
    client.post("/api/apps", json={"name": "Robinhood"})
    ignored = client.post("/api/apps", json={"name": "eToro"}).json()["id"]
    client.patch(f"/api/apps/{ignored}", json={"status": "ignored"})
    agent = FakeAgent({})
    run_collection(session, agent, trigger="manual")
    assert {name for name, _ in agent.calls} == {"Robinhood"}


def test_events_are_published_as_the_run_progresses(session, tracked):
    bus = EventBus()
    queue = bus.subscribe()
    run_collection(session, FakeAgent({("Robinhood", "web"): [raw("x", "y")]}), trigger="manual", bus=bus)
    kinds = []
    while not queue.empty():
        kinds.append(queue.get_nowait()["type"])
    assert kinds[0] == "run_started" and kinds[-1] == "run_finished"
    assert "complaint_added" in kinds


def test_run_now_endpoint_creates_a_run(client, tracked):
    response = client.post("/api/runs")
    assert response.status_code == 202
    runs = client.get("/api/runs").json()
    assert len(runs) == 1
    assert client.get(f"/api/runs/{runs[0]['id']}").status_code == 200


def test_model_failure_while_grouping_stops_the_source_and_makes_no_junk_cards(session, tracked):
    agent = FakeAgent(
        {("Robinhood", "web"): [raw("one", "Problem one", url="https://x.com/a"), raw("two", "Problem two", url="https://x.com/b")]},
        assign_error=RuntimeError("429 rate limited"),
    )
    run = run_collection(session, agent, trigger="manual")
    assert session.exec(select(Issue)).all() == []
    assert session.exec(select(Complaint)).all() == []
    result = session.exec(select(SourceResult).where(SourceResult.run_id == run.id, SourceResult.source == "web")).one()
    assert result.status == "failed" and "429" in result.error
    assert run.status == "partial"


def test_a_failed_complaint_is_retried_on_the_next_run(session, tracked):
    canned = {("Robinhood", "web"): [raw("one", "Problem one", url="https://x.com/a")]}
    run_collection(session, FakeAgent(canned, assign_error=RuntimeError("boom")), trigger="manual")
    run_collection(session, FakeAgent(canned), trigger="manual")
    assert len(session.exec(select(Complaint)).all()) == 1
