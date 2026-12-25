"""Robo-advisors are the focus. Trading apps are only searched when the user turns that on."""

import sqlite3

from sqlmodel import Session, select

from issue_radar.agents.collector import system_prompt
from issue_radar.agents.fake import FakeAgent
from issue_radar.db import make_engine
from issue_radar.models import TrackedApp
from issue_radar.pipeline import run_collection


def test_apps_are_robo_advisors_unless_marked_as_trading(client):
    assert client.post("/api/apps", json={"name": "Betterment"}).json()["kind"] == "robo"
    trading = client.post("/api/apps", json={"name": "Robinhood", "kind": "trading"}).json()
    assert trading["kind"] == "trading"
    assert client.patch(f"/api/apps/{trading['id']}", json={"kind": "robo"}).json()["kind"] == "robo"


def test_unknown_app_kind_is_rejected(client):
    assert client.post("/api/apps", json={"name": "X", "kind": "crypto"}).status_code == 422


def test_trading_search_is_off_by_default_and_can_be_turned_on(client):
    assert client.get("/api/settings").json()["search_trading"] is False
    assert client.put("/api/settings", json={"search_trading": True}).json()["search_trading"] is True
    assert client.put("/api/settings", json={"search_trading": False}).json()["search_trading"] is False


def test_runs_skip_trading_apps_while_trading_search_is_off(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    client.post("/api/apps", json={"name": "Robinhood", "kind": "trading"})
    agent = FakeAgent({})
    run_collection(session, agent)
    assert {app for app, _ in agent.calls} == {"Betterment"}


def test_runs_include_trading_apps_once_turned_on(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    client.post("/api/apps", json={"name": "Robinhood", "kind": "trading"})
    client.put("/api/settings", json={"search_trading": True})
    agent = FakeAgent({})
    run_collection(session, agent)
    assert {app for app, _ in agent.calls} == {"Betterment", "Robinhood"}
    assert agent.kinds == {"Betterment": "robo", "Robinhood": "trading"}


def test_apps_can_be_starred_as_main_competitors(client):
    app = client.post("/api/apps", json={"name": "Sarwa", "starred": True}).json()
    assert app["starred"] is True
    assert client.post("/api/apps", json={"name": "Acorns"}).json()["starred"] is False
    assert client.patch(f"/api/apps/{app['id']}", json={"starred": False}).json()["starred"] is False


def test_starred_apps_are_listed_and_searched_first(client, session):
    client.post("/api/apps", json={"name": "Acorns"})
    client.post("/api/apps", json={"name": "Wahed", "starred": True})
    assert [app["name"] for app in client.get("/api/apps").json()] == ["Wahed", "Acorns"]
    agent = FakeAgent({})
    run_collection(session, agent)
    assert agent.calls[0][0] == "Wahed"


def test_the_search_prompt_matches_the_kind_of_app():
    robo = system_prompt("reddit", "robo")
    assert "robo-advisor" in robo and "trading app" not in robo
    assert "trading app" in system_prompt("reddit", "trading")


def test_an_older_database_gains_the_kind_column_and_known_brokers_become_trading(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as raw:
        raw.execute("CREATE TABLE app (id INTEGER PRIMARY KEY, name TEXT, name_key TEXT UNIQUE, aliases TEXT, status TEXT)")
        raw.execute("INSERT INTO app VALUES (1, 'Robinhood', 'robinhood', '[]', 'tracked')")
        raw.execute("INSERT INTO app VALUES (2, 'Betterment', 'betterment', '[]', 'tracked')")
    engine = make_engine(f"sqlite:///{path}")
    with Session(engine) as session:
        apps = {app.name: (app.kind, app.starred) for app in session.exec(select(TrackedApp))}
    assert apps == {"Robinhood": ("trading", False), "Betterment": ("robo", False)}
