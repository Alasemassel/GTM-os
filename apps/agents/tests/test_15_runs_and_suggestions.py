"""Ticket 09: run history with per-source results, and apps the complaints keep naming join the competitors."""

from datetime import datetime, timezone

from sqlmodel import select

from issue_radar.agents import RawComplaint
from issue_radar.agents.collector import parse_complaints
from issue_radar.agents.fake import FakeAgent
from issue_radar.models import TrackedApp
from issue_radar.pipeline import run_collection

NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)


def complaint(index: int, mentions: list[str]) -> RawComplaint:
    return RawComplaint(url=f"https://x.com/{index}", author="u", posted_at=NOW, text=f"complaint {index}", summary=f"problem {index}", mentions=mentions)


def statuses(session) -> dict[str, str]:
    return {app.name: app.status for app in session.exec(select(TrackedApp))}


def test_an_app_named_in_three_complaints_joins_the_competitors(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    agent = FakeAgent({("Betterment", "reddit"): [complaint(i, ["Wealthfront"]) for i in range(3)]})
    run = run_collection(session, agent)
    assert statuses(session)["Wealthfront"] == "tracked"
    assert "Added to your competitors because complaints keep naming them: Wealthfront." in run.note


def test_two_mentions_are_not_enough(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    agent = FakeAgent({("Betterment", "reddit"): [complaint(i, ["Acorns"]) for i in range(2)]})
    run_collection(session, agent)
    assert "Acorns" not in statuses(session)


def test_mentions_are_counted_across_sources_case_and_repeats_aside(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    agent = FakeAgent({
        ("Betterment", "reddit"): [complaint(1, ["acorns", "Acorns"])],  # one complaint naming it twice counts once
        ("Betterment", "web"): [complaint(2, ["ACORNS"]), complaint(3, [" Acorns "])],
    })
    run_collection(session, agent)
    assert statuses(session)["Acorns"] == "tracked"  # shown as most people spell it


def test_apps_already_known_are_left_alone(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    ignored = client.post("/api/apps", json={"name": "Stash"}).json()
    client.patch(f"/api/apps/{ignored['id']}", json={"status": "ignored"})
    names = ["Betterment", "Stash"]  # the app itself and an ignored app
    agent = FakeAgent({("Betterment", "reddit"): [complaint(i, names) for i in range(4)]})
    run_collection(session, agent)
    assert statuses(session) == {"Betterment": "tracked", "Stash": "ignored"}


def test_a_competitor_you_removed_is_not_added_again(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    agent = FakeAgent({("Betterment", "reddit"): [complaint(i, ["Wealthfront", "Acorns"]) for i in range(3)]})
    run_collection(session, agent)
    added = {app["name"]: app["id"] for app in client.get("/api/apps").json()}
    assert client.patch(f"/api/apps/{added['Acorns']}", json={"status": "ignored"}).json()["status"] == "ignored"
    agent = FakeAgent({("Betterment", "reddit"): [complaint(i + 10, ["Acorns"]) for i in range(3)]})
    run_collection(session, agent)
    assert statuses(session)["Acorns"] == "ignored"


def test_the_run_history_counts_what_each_run_found_and_what_failed(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    agent = FakeAgent({
        ("Betterment", "reddit"): [complaint(1, []), complaint(2, [])],
        ("Betterment", "web"): RuntimeError("429 Too Many Requests"),
    })
    run = run_collection(session, agent)
    listed = client.get("/api/runs").json()[0]
    assert listed["id"] == run.id
    assert listed["found"] == 2
    assert listed["failed_sources"] == 1
    detail = client.get(f"/api/runs/{run.id}").json()
    failed = [row for row in detail["sources"] if row["status"] == "failed"]
    assert failed == [{"app": "Betterment", "source": "web", "status": "failed", "count": 0, "error": "429 Too Many Requests"}]


def test_the_model_can_report_apps_a_complaint_names():
    reply = '{"complaints": [{"url": "https://x.com/1", "text": "Moving to Wealthfront", "summary": "s", "mentions": ["Wealthfront"]}]}'
    assert parse_complaints(reply)[0].mentions == ["Wealthfront"]
