"""The provider table: one entry per model provider. Tests sit at the two agreed points:
building the model, and the /api/settings address the page draws from."""

import sqlite3

from sqlmodel import Session

from issue_radar.agents.real import build_real_agent
from issue_radar.db import make_engine
from issue_radar.settings import read


def test_settings_list_every_provider_for_the_page(client):
    providers = client.get("/api/settings").json()["providers"]
    assert [(p["id"], p["label"], p["key_hint"]) for p in providers] == [
        ("openrouter", "OpenRouter (NVIDIA Nemotron)", "sk-or-..."),
        ("groq", "Groq", "gsk_..."),
        ("anthropic", "Anthropic (Claude)", "sk-ant-..."),
    ]
    groq = providers[1]
    assert (groq["key_setting"], groq["model_setting"]) == ("groq_api_key", "groq_model_id")
    assert "free limits" in groq["cost_note"]


def test_openrouter_model_is_built_from_its_own_settings(client, session):
    client.put("/api/settings", json={"openrouter_api_key": "sk-or-test-1111"})
    model = build_real_agent(session).model
    assert model.openai_api_base == "https://openrouter.ai/api/v1"
    assert model.model_name == "nvidia/nemotron-3-ultra-550b-a55b:free"


def test_groq_model_is_built_from_its_own_settings(client, session):
    client.put("/api/settings", json={"provider": "groq", "groq_api_key": "gsk_test_2222", "groq_model_id": "qwen/qwen3.8-27b"})
    model = build_real_agent(session).model
    assert model.openai_api_base == "https://api.groq.com/openai/v1"
    assert model.model_name == "qwen/qwen3.8-27b"


def test_a_saved_openrouter_model_carries_over_to_its_new_name(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as raw:
        raw.execute("CREATE TABLE setting (key VARCHAR PRIMARY KEY, value VARCHAR)")
        raw.execute("INSERT INTO setting VALUES ('model_id', 'meta/llama:free')")
    engine = make_engine(f"sqlite:///{path}")
    with Session(engine) as session:
        assert read(session).openrouter_model_id == "meta/llama:free"
