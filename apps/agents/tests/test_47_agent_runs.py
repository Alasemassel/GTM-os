"""Running the agents from one place: run-all starts every awake agent that isn't already running, and the status says
about how long each has left."""

import json
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar import agent_runs
from issue_radar.agent_runs import remaining_seconds, typical_seconds
from issue_radar.agents.search import SearchHit
from issue_radar.main import create_app
from issue_radar.models import ContentSearch, LinkedInSearch, OutreachSearch, Run, utcnow
from issue_radar.settings import update


def make(monkeypatch):
    app = create_app("sqlite://")
    started: list[str] = []
    monkeypatch.setattr(agent_runs, "start", lambda _app, agent, _today: started.append(agent))
    return app, TestClient(app, base_url="http://127.0.0.1"), started


def test_run_all_skips_sleeping_running_and_unset_agents(monkeypatch):
    app, client, started = make(monkeypatch)
    client.put("/api/agents/conferences/hibernate")
    with Session(app.state.engine) as session:
        session.add(ContentSearch(audiences="1", topics="ai_agents"))  # already running
        session.commit()
    assert client.post("/api/agents/run-all").status_code == 202
    assert started == ["radar", "starter"]  # the LinkedIn finder has no Apify token yet


def test_run_one_refuses_a_sleeping_or_busy_agent(monkeypatch):
    app, client, started = make(monkeypatch)
    client.put("/api/agents/starter/hibernate")
    assert client.post("/api/agents/starter/run").status_code == 409
    with Session(app.state.engine) as session:
        session.add(Run(trigger="manual"))
        session.commit()
    assert client.post("/api/agents/radar/run").status_code == 409
    assert client.post("/api/agents/content/run").status_code == 202
    assert client.post("/api/agents/screen/run").status_code == 422  # no such agent any more
    assert started == ["content"]


def test_status_estimates_time_left(monkeypatch):
    app, client, _ = make(monkeypatch)
    now = utcnow()
    with Session(app.state.engine) as session:
        for minutes in (10, 20, 30):
            session.add(Run(trigger="manual", status="completed", started_at=now - timedelta(days=1), finished_at=now - timedelta(days=1) + timedelta(minutes=minutes)))
        session.add(Run(trigger="manual", status="failed", started_at=now - timedelta(hours=5), finished_at=now - timedelta(hours=1)))
        session.add(Run(trigger="manual", started_at=now - timedelta(minutes=5)))
        session.add(OutreachSearch(kind="starter", states="FR,GB", started_at=now - timedelta(minutes=4), total=10, done=2))
        session.commit()
    body = client.get("/api/agents/status").json()
    assert [row["agent"] for row in body["agents"]] == ["radar", "linkedin", "starter", "content", "conferences"]
    radar = next(row for row in body["agents"] if row["agent"] == "radar")
    starter = next(row for row in body["agents"] if row["agent"] == "starter")
    assert radar["running"] and radar["typical_seconds"] == 20 * 60  # the failed run is no guide
    assert 14 * 60 <= radar["remaining_seconds"] <= 15 * 60
    assert 15 * 60 <= starter["remaining_seconds"] <= 16 * 60 + 10  # 4 minutes for 2 of 10: 16 more
    assert body["running"] == 2 and body["remaining_seconds"] == starter["remaining_seconds"]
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
    assert set(search.topics.split(",")) == {"ai_agents", "automation", "sovereignty"}


# The Starter Pack finder, end to end: its organizations by country, then its people on LinkedIn.

COLLECTIF = SearchHit(url="https://consultants-independants.fr/about", title="Collectif des Consultants Indépendants - France",
                      text="Over 900 members, monthly meetups in Paris.")
ORG = {"n": 1, "name": "Collectif des Consultants Indépendants", "school": "freelance network", "city": "Paris", "state": "FR",
       "size": "Over 900 members", "fit": 5, "why": "Over 900 independent consultants with monthly meetups.", "contact": "contact@consultants-independants.fr"}
POST = {
    "type": "post", "id": "1", "linkedinUrl": "https://www.linkedin.com/posts/ines_activity-1",
    "content": "As a freelance consultant I want AI to draft my client reports.", "postedAt": {"date": "2026-12-01T10:00:00.000Z"},
    "author": {"type": "profile", "name": "Ines Martin", "publicIdentifier": "ines", "info": "Independent consultant | Strategy"},
}


class Finder:
    def __init__(self):
        self.replies = [json.dumps([ORG])]  # the first country (France) names the collective; the others nothing
        self.notes: list[str] = []

    def search(self, query, include_domains=None, max_results=8, when=None):
        return [COLLECTIF]

    def ask(self, prompt):
        return self.replies.pop(0) if self.replies else "[]"


def starter_app(monkeypatch, fetch=None):
    asked: list[dict] = []

    def fake_fetch(actor_input):
        asked.append(actor_input)
        return [POST]

    finder = Finder()
    app = create_app("sqlite://", finder_factory=lambda _session: finder, linkedin_fetch=lambda _session: fetch if fetch is not None else fake_fetch)
    monkeypatch.setattr(agent_runs, "in_thread", lambda target, app, item_id, _name, _wait: target(app, item_id))  # run here, not in a thread
    return app, TestClient(app, base_url="http://127.0.0.1"), asked


def test_the_starter_pack_finder_finds_organizations_then_independent_experts_on_linkedin(monkeypatch):
    app, client, asked = starter_app(monkeypatch)
    assert client.post("/api/agents/starter/run").status_code == 202

    [search] = client.get("/api/outreach/starter/searches").json()
    assert search["kind"] == "starter" and search["status"] == "completed" and search["states"] == ["FR", "BE", "CH", "LU", "GB", "US"]
    [linkedin] = client.get("/api/linkedin/searches").json()
    assert linkedin["topics"] == ["starter_posts"] and linkedin["status"] == "completed"
    assert [sent["searchQueries"] for sent in asked] == [list(agent_runs.LINKEDIN_TOPICS["starter_posts"].queries)]

    [person] = client.get("/api/linkedin/leads", params={"kind": "starter"}).json()["leads"]
    assert person["name"] == "Ines Martin" and person["topic"] == "starter_posts" and "Starter Pack" in person["pitch"]
    assert client.get("/api/linkedin/leads").json()["leads"] == []  # not on the leads board

    [org] = client.get("/api/outreach/starter/orgs").json()["orgs"]
    queue = next(agent for agent in client.get("/api/week").json()["agents"] if agent["id"] == "starter")
    assert [(item["key"], item["title"]) for item in queue["items"]] == [
        (str(org["id"]), "Collectif des Consultants Indépendants"), (f"p{person['id']}", "Ines Martin"),
    ]

    with Session(app.state.engine) as session:  # run again: the countries the last search covered
        session.add(OutreachSearch(kind="starter", states="GB", status="completed"))
        session.commit()
    client.post("/api/agents/starter/run")
    assert client.get("/api/outreach/starter/searches").json()[0]["states"] == ["GB"]


def test_the_starter_pack_finder_searches_organizations_alone_without_a_token_or_over_the_limit(monkeypatch):
    finder = Finder()
    app = create_app("sqlite://", finder_factory=lambda _session: finder)  # no Apify token
    monkeypatch.setattr(agent_runs, "in_thread", lambda target, app, item_id, _name, _wait: target(app, item_id))
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.post("/api/agents/starter/run").status_code == 202
    assert len(client.get("/api/outreach/starter/searches").json()) == 1
    assert client.get("/api/linkedin/searches").json() == []

    app, client, asked = starter_app(monkeypatch)
    with Session(app.state.engine) as session:
        update(session, {"linkedin_budget": 0.5})  # the people half could cost up to $1.00
    assert client.post("/api/agents/starter/run").status_code == 202
    assert len(client.get("/api/outreach/starter/searches").json()) == 1
    assert client.get("/api/linkedin/searches").json() == [] and asked == []


def test_the_starter_pack_finder_waits_for_a_linkedin_search_already_running(monkeypatch):
    app, client, asked = starter_app(monkeypatch)
    with Session(app.state.engine) as session:
        session.add(LinkedInSearch(topics="agents"))  # running
        session.commit()
    assert agent_runs.start_starter(app).startswith("A LinkedIn search is already running")
    assert asked == [] and len(client.get("/api/linkedin/searches").json()) == 1
