"""Agent builders are the focus. Automation platforms are searched too unless the user turns that off."""

import sqlite3

from sqlmodel import Session, select

from issue_radar.agents.collector import system_prompt
from issue_radar.agents.fake import FakeAgent
from issue_radar.db import make_engine
from issue_radar.focus import DEFAULT_COMPETITORS, FOCUS, seed_competitors
from issue_radar.models import TrackedApp
from issue_radar.pipeline import run_collection


def test_apps_are_agent_builders_unless_marked_as_automation(client):
    assert client.post("/api/apps", json={"name": "Lindy"}).json()["kind"] == "agent_builder"
    automation = client.post("/api/apps", json={"name": "Zapier", "kind": "automation"}).json()
    assert automation["kind"] == "automation"
    assert client.patch(f"/api/apps/{automation['id']}", json={"kind": "agent_builder"}).json()["kind"] == "agent_builder"


def test_unknown_app_kind_is_rejected(client):
    assert client.post("/api/apps", json={"name": "X", "kind": "crypto"}).status_code == 422


def test_automation_search_is_on_by_default_and_can_be_turned_off(client):
    assert client.get("/api/settings").json()["search_automation"] is True
    assert client.put("/api/settings", json={"search_automation": False}).json()["search_automation"] is False
    assert client.put("/api/settings", json={"search_automation": True}).json()["search_automation"] is True


def test_runs_include_automation_platforms_by_default(client, session):
    client.post("/api/apps", json={"name": "Lindy"})
    client.post("/api/apps", json={"name": "Zapier", "kind": "automation"})
    agent = FakeAgent({})
    run_collection(session, agent)
    assert {app for app, _ in agent.calls} == {"Lindy", "Zapier"}
    assert agent.kinds == {"Lindy": "agent_builder", "Zapier": "automation"}


def test_runs_read_only_agent_builders_once_automation_search_is_off(client, session):
    client.post("/api/apps", json={"name": "Lindy"})
    client.post("/api/apps", json={"name": "Zapier", "kind": "automation"})
    client.put("/api/settings", json={"search_automation": False})
    agent = FakeAgent({})
    run_collection(session, agent)
    assert {app for app, _ in agent.calls} == {"Lindy"}


def test_apps_can_be_starred_as_main_competitors(client):
    app = client.post("/api/apps", json={"name": "Gumloop", "starred": True}).json()
    assert app["starred"] is True
    assert client.post("/api/apps", json={"name": "Dust"}).json()["starred"] is False
    assert client.patch(f"/api/apps/{app['id']}", json={"starred": False}).json()["starred"] is False


def test_starred_apps_are_listed_and_searched_first(client, session):
    client.post("/api/apps", json={"name": "Dust"})
    client.post("/api/apps", json={"name": "Lindy", "starred": True})
    assert [app["name"] for app in client.get("/api/apps").json()] == ["Lindy", "Dust"]
    agent = FakeAgent({})
    run_collection(session, agent)
    assert agent.calls[0][0] == "Lindy"


def test_the_search_prompt_matches_the_kind_of_app():
    builder = system_prompt("reddit", "agent_builder")
    assert "AI agent builders" in builder and "workflow automation platforms" not in builder
    assert "workflow automation platforms" in system_prompt("reddit", "automation")


def test_an_older_database_gains_the_kind_column_and_known_platforms_become_automation(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as raw:
        raw.execute("CREATE TABLE app (id INTEGER PRIMARY KEY, name TEXT, name_key TEXT UNIQUE, aliases TEXT, status TEXT)")
        raw.execute("INSERT INTO app VALUES (1, 'Zapier', 'zapier', '[]', 'tracked')")
        raw.execute("INSERT INTO app VALUES (2, 'Lindy', 'lindy', '[]', 'tracked')")
    engine = make_engine(f"sqlite:///{path}")
    with Session(engine) as session:
        apps = {app.name: (app.kind, app.starred) for app in session.exec(select(TrackedApp))}
    assert apps == {"Zapier": ("automation", False), "Lindy": ("agent_builder", False)}


def test_the_default_competitors_are_added_once_with_their_kinds_and_focus_stars(session):
    assert seed_competitors(session) == 16
    apps = {app.name: (app.kind, app.starred) for app in session.exec(select(TrackedApp))}
    assert len(apps) == 16 == len(DEFAULT_COMPETITORS)
    assert {name for name, (kind, _) in apps.items() if kind == "automation"} == {"n8n", "Zapier", "Make", "Activepieces"}
    assert apps["Lindy"] == ("agent_builder", True) and apps["Mistral Le Chat agents"] == ("agent_builder", False)
    assert {name.lower() for name, (_, starred) in apps.items() if starred} == set(FOCUS)
    assert seed_competitors(session) == 0  # a second start adds nothing
    assert len(session.exec(select(TrackedApp)).all()) == 16


def test_no_defaults_are_added_when_any_app_is_tracked(client, session):
    client.post("/api/apps", json={"name": "Vellum"})
    assert seed_competitors(session) == 0
    assert [app.name for app in session.exec(select(TrackedApp))] == ["Vellum"]
