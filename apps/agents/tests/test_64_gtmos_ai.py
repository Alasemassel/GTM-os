"""Inside GTM OS every model call goes to its internal AI endpoint: no key of the engine's own is needed, and GTM OS
does the provider failover, so the engine keeps no backups."""

from issue_radar import settings
from issue_radar.agents.real import NotConfigured, build_real_agent
from issue_radar.setup import has_key


def test_gtm_os_serves_every_model_call(monkeypatch, session):
    monkeypatch.setenv("GTMOS_AI_URL", "http://api-go:8000/internal/agents/v1")
    monkeypatch.setenv("GTMOS_AI_TOKEN", "internal")
    agent = build_real_agent(session)
    assert agent.backups == [] and agent.primary_name == "GTM OS"
    assert str(agent.model.openai_api_base) == "http://api-go:8000/internal/agents/v1"
    assert has_key(settings.read(session))


def test_without_gtm_os_a_key_is_still_needed(monkeypatch, session):
    monkeypatch.delenv("GTMOS_AI_URL", raising=False)
    try:
        build_real_agent(session)
    except NotConfigured:
        return
    raise AssertionError("expected NotConfigured without a key or GTM OS")


def test_keys_set_in_gtm_os_win_over_the_engines_own(monkeypatch, session):
    import httpx

    calls = []

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"tavily_api_key": "tvly-gtm", "search_console_site": "sc-domain:hyko.ai", "groq_api_key": "gsk-gtm",
                    "linkedin_budget": "3.5", "schedule_enabled": "false", "search_automation": "false",
                    "app_does": "Learning mode; Hyko Browser;"}

    def fake_get(url, timeout, headers):
        calls.append((url, headers["Authorization"]))
        return Reply()

    monkeypatch.setenv("GTMOS_AI_URL", "http://api-go:8000/internal/agents/v1")
    monkeypatch.setenv("GTMOS_AI_TOKEN", "internal")
    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setitem(settings._gtmos_cache, "at", 0.0)
    settings.update(session, {"tavily_api_key": "tvly-own", "firecrawl_api_key": "fc-own"})
    current = settings.read(session)
    assert current.tavily_api_key.get_secret_value() == "tvly-gtm"
    assert current.firecrawl_api_key.get_secret_value() == "fc-own"  # not set in GTM OS: the engine's own stays
    assert current.search_console_site == "sc-domain:hyko.ai"
    assert current.groq_api_key.get_secret_value() == ""  # only the Research agents keys come from GTM OS
    assert current.linkedin_budget == 3.5 and current.schedule_enabled is False and current.search_automation is False
    assert current.app_does == "Learning mode\nHyko Browser"  # one item per line, as the writers read them
    settings.read(session)
    assert calls == [("http://api-go:8000/internal/agents/v1/settings", "Bearer internal")]  # cached for a minute


def test_a_finished_search_tells_gtm_os_which_agent_ran(monkeypatch):
    from issue_radar import gtmos
    from issue_radar.models import ConferenceSearch, ContentSearch, LinkedInSearch, OutreachSearch, Run

    assert gtmos.agent_of(OutreachSearch(kind="starter", states="FR,GB")) == "starter"
    assert gtmos.agent_of(ConferenceSearch(date_from="2027-01-01", date_to="2027-02-01", countries="France")) == "conferences"
    assert gtmos.agent_of(ContentSearch(audiences="1", topics="ai_agents")) == "content"
    assert gtmos.agent_of(LinkedInSearch()) == "linkedin"
    assert gtmos.agent_of(Run()) == "radar"
    assert gtmos.agent_of(object()) == ""

    sent = []
    monkeypatch.setattr(gtmos, "post", lambda agent: sent.append(agent))
    monkeypatch.setattr(gtmos.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})())
    monkeypatch.delenv("GTMOS_AI_URL", raising=False)
    gtmos.finished("starter")
    assert sent == []  # outside GTM OS: nothing to tell
    monkeypatch.setenv("GTMOS_AI_URL", "http://api-go:8000/internal/agents/v1")
    gtmos.finished("starter")
    gtmos.finished("")
    assert sent == ["starter"]


def test_gtm_os_keeps_the_time_inside_it(monkeypatch, tmp_path):
    from issue_radar import agent_runs, main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ISSUE_RADAR_DB", f"sqlite:///{tmp_path / 'radar.db'}")
    made = {}
    real_create_app = main.create_app
    monkeypatch.setattr(main, "create_app", lambda *args, **kwargs: made.update(kwargs) or real_create_app(database_url="sqlite://"))
    monkeypatch.delenv("GTMOS_AI_URL", raising=False)
    started = main.app_from_env()
    assert made["daily_schedule"] is True  # on its own: its own schedule thread
    assert "screener_factory" not in made and made["finder_factory"] is not None
    from sqlmodel import Session, select

    from issue_radar.focus import DEFAULT_COMPETITORS
    from issue_radar.models import TrackedApp

    with Session(started.state.engine) as db:  # Issues Radar starts with the default competitors
        assert {app.name for app in db.exec(select(TrackedApp)).all()} == {name for name, _kind in DEFAULT_COMPETITORS}
    monkeypatch.setenv("GTMOS_AI_URL", "http://api-go:8000/internal/agents/v1")
    main.app_from_env()
    assert made["daily_schedule"] is False  # inside GTM OS: its scheduler calls /api/agents/tick

    ticked = []
    monkeypatch.setattr(agent_runs, "tick", lambda app: ticked.append(app) or {"radar": "schedule"})
    from fastapi.testclient import TestClient

    app = real_create_app(database_url="sqlite://")
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post("/api/agents/tick").json() == {"started": {"radar": "schedule"}}
    assert ticked == [app]
