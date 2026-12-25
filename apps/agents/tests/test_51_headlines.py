"""Headlines differ by where you are: each view (scope plus filters) gets its own, written from that view's facts only."""

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.agents.fake import FakeAgent
from issue_radar.headlines import scope_key, snapshot_for
from issue_radar.main import create_app
from issue_radar.models import Complaint, Conference, ContentQuestion, Issue, OutreachOrg, TrackedApp

NOW = datetime.now(timezone.utc)
REPLY = json.dumps([{"headline": "Zapier runs fail for a week", "dek": "Three complaints this week."}])


@pytest.fixture()
def agent() -> FakeAgent:
    found = FakeAgent({})
    found.digest_reply = REPLY
    return found


@pytest.fixture()
def setup(agent):
    app = create_app(database_url="sqlite://", agent_factory=lambda _session: agent)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client, Session(app.state.engine) as session:
        zapier, n8n = TrackedApp(name="Zapier", name_key="zapier"), TrackedApp(name="n8n", name_key="n8n")
        slow, fees = Issue(title="Runs fail silently"), Issue(title="Credits ran out")
        session.add_all([zapier, n8n, slow, fees])
        session.commit()
        rows = [(zapier, "reddit", slow), (zapier, "reddit", slow), (zapier, "app_store", fees), (n8n, "web", fees)]
        for index, (owner, source, issue) in enumerate(rows):
            session.add(Complaint(app_id=owner.id, source=source, posted_at=NOW, found_at=NOW, text=f"text {index}", author_handle="u/hidden",
                                  content_hash=f"h{index}", issue_id=issue.id, summary=f"summary {index}"))
        session.commit()
        yield client, session, slow.id


def test_the_view_decides_the_facts(setup):
    _client, session, slow_id = setup
    everything = snapshot_for(session, "complaints", {})
    assert "Complaints in this view: 4." in everything.facts and any("By app: Zapier 3, n8n 1" in fact for fact in everything.facts)
    reddit = snapshot_for(session, "complaints", {"app": "zapier", "source": "reddit"})
    assert reddit.label.endswith("about Zapier, from reddit")
    assert "Complaints in this view: 2." in reddit.facts and not any("Credits ran out" in fact for fact in reddit.facts)
    one = snapshot_for(session, "complaints", {"issue": str(slow_id)})
    assert any('Issue "Runs fail silently"' in fact for fact in one.facts)
    assert not any("u/hidden" in fact for fact in everything.facts)


def test_each_view_keeps_its_own_headlines(setup, agent):
    client, _session, _slow = setup
    assert client.get("/api/headlines", params={"scope": "complaints", "source": "reddit"}).json() is None
    written = client.post("/api/headlines", json={"scope": "complaints", "source": "reddit", "app": "zapier"}).json()
    assert written["items"][0]["headline"] == "Zapier runs fail for a week"
    assert written["key"] == "complaints?app=zapier&source=reddit"
    assert "from reddit" in agent.prompts[-1] and "u/hidden" not in agent.prompts[-1]
    same = client.get("/api/headlines", params={"scope": "complaints", "app": "zapier", "source": "reddit"}).json()
    assert same["key"] == written["key"]
    assert client.get("/api/headlines", params={"scope": "complaints"}).json() is None  # another view: none yet


def test_other_agents_and_the_overview(setup):
    _client, session, _slow = setup
    session.add_all([
        ContentQuestion(key="q", question="Can an AI agent do my invoicing?", audience="Department leaders", topic="automation", url="https://reddit.com/x", seen=4),
        Conference(key="c", name="AI Agents Summit", start_date=datetime.now(timezone.utc).date() + timedelta(days=30), country="France", url="https://x.com", stage="going"),
    ])
    session.commit()
    assert snapshot_for(session, "starter", {}).empty
    assert {fact.split(":")[0] for fact in snapshot_for(session, "overview", {}).facts} == {"Complaints", "Content ideas", "Events"}
    session.add(OutreachOrg(kind="starter", key="s", name="Paris Freelance Collective", city="Paris", state="FR", url="https://freelance.example", fit=5))
    session.commit()
    assert any("Asked 4 times" in fact for fact in snapshot_for(session, "content", {"audience": "Department leaders"}).facts)
    assert any("30 days away" in fact for fact in snapshot_for(session, "events", {}).facts)
    starter = snapshot_for(session, "starter", {})
    assert any("Paris Freelance Collective (Paris, FR)" in fact for fact in starter.facts)
    assert any(fact.startswith("By country: FR") for fact in starter.facts)
    overview = snapshot_for(session, "overview", {})
    assert {fact.split(":")[0] for fact in overview.facts} == {"Complaints", "Content ideas", "Events", "Starter Pack organizations"}


def test_an_empty_view_or_a_missing_item_is_refused(setup):
    client, _session, _slow = setup
    assert client.post("/api/headlines", json={"scope": "starter"}).status_code == 422  # no organizations yet
    assert client.post("/api/headlines", json={"scope": "network"}).status_code == 422  # not a part of the dashboard any more
    assert client.post("/api/headlines", json={"scope": "complaints", "app": "nobody"}).status_code == 404
    assert scope_key("complaints", {"source": "", "app": "x"}) == "complaints?app=x"
