"""The Settings module: one description per setting, reached through read, view and update.

Tests sit at the two agreed test points: the /api/settings address (what the web sees) and read (what the API uses).
"""

import pytest

from issue_radar.settings import read


def test_read_gives_defaults_on_a_fresh_database(session):
    settings = read(session)
    assert settings.provider == "openrouter"
    assert settings.openrouter_model_id == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert settings.interview_threshold == 5
    assert settings.search_automation is True
    assert settings.app_stage == "launched"
    assert settings.openrouter_api_key.get_secret_value() == ""


@pytest.mark.parametrize(
    ("key", "sent", "shown"),
    [
        ("provider", "groq", "groq"),
        ("openrouter_api_key", "sk-or-xyz9", {"set": True, "last4": "xyz9"}),
        ("openrouter_model_id", "meta/llama:free", "meta/llama:free"),
        ("groq_api_key", "gsk_7777", {"set": True, "last4": "7777"}),
        ("groq_model_id", "qwen/qwen3.8-27b", "qwen/qwen3.8-27b"),
        ("tavily_api_key", "tvly-0001", {"set": True, "last4": "0001"}),
        ("schedule_time", "18:45", "18:45"),
        ("interview_threshold", 12, 12),
        ("search_automation", False, False),
    ],
)
def test_every_setting_saves_and_comes_back(client, key, sent, shown):
    assert client.put("/api/settings", json={key: sent}).json()[key] == shown
    assert client.get("/api/settings").json()[key] == shown


def test_a_refused_value_says_why(client):
    response = client.put("/api/settings", json={"interview_threshold": 0})
    assert response.status_code == 422
    assert response.json()["detail"] == "Use a number from 1 to 20."


def test_a_refused_change_saves_nothing(client):
    client.put("/api/settings", json={"interview_threshold": 4, "schedule_time": "25:00"})
    assert client.get("/api/settings").json()["interview_threshold"] == 5


def test_an_unknown_setting_is_refused(client):
    response = client.put("/api/settings", json={"serch_automation": True})
    assert response.status_code == 422
    assert response.json()["detail"] == "Unknown setting: serch_automation."


def test_read_gives_typed_values_after_a_save(client, session):
    client.put("/api/settings", json={"search_automation": False, "interview_threshold": 3, "groq_api_key": "gsk_abcd"})
    settings = read(session)
    assert settings.search_automation is False
    assert settings.interview_threshold == 3
    assert settings.groq_api_key.get_secret_value() == "gsk_abcd"
