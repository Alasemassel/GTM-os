"""Keys can come from environment variables, so a hosted copy never has to keep them in its database."""

from issue_radar import settings
from issue_radar.settings import SECRETS


def test_every_key_has_an_environment_name():
    assert "anthropic_api_key" in SECRETS and "apify_api_token" in SECRETS
    assert "provider" not in SECRETS and "anthropic_model_id" not in SECRETS


def test_environment_key_wins_over_the_saved_one(session, monkeypatch):
    settings.update(session, {"anthropic_api_key": "saved-key-1111"})
    assert settings.read(session).anthropic_api_key.get_secret_value() == "saved-key-1111"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "  env-key-2222 ")
    assert settings.read(session).anthropic_api_key.get_secret_value() == "env-key-2222"
    shown = settings.view(session)["anthropic_api_key"]
    assert shown == {"set": True, "last4": "2222", "env": True}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert settings.read(session).anthropic_api_key.get_secret_value() == "saved-key-1111"
    assert settings.view(session)["anthropic_api_key"] == {"set": True, "last4": "1111"}


def test_environment_key_is_never_written_to_the_database(session, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "env-tavily-3333")
    settings.update(session, {"interview_threshold": 7})
    from issue_radar.models import Setting
    assert session.get(Setting, "tavily_api_key") is None
    assert settings.read(session).tavily_api_key.get_secret_value() == "env-tavily-3333"
