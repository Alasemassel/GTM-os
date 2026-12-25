import pytest

from issue_radar.agents.real import NotConfigured, build_real_agent


def test_provider_defaults_to_openrouter_with_the_nvidia_free_model(client):
    data = client.get("/api/settings").json()
    assert data["provider"] == "openrouter"
    assert data["openrouter_model_id"].endswith(":free")
    assert data["groq_model_id"] == "openai/gpt-oss-120b"
    assert data["groq_api_key"] == {"set": False, "last4": None}


def test_groq_key_is_masked_like_the_others(client):
    client.put("/api/settings", json={"groq_api_key": "gsk_secret_abcd"})
    data = client.get("/api/settings").json()
    assert data["groq_api_key"] == {"set": True, "last4": "abcd"}
    assert "gsk_secret" not in client.get("/api/settings").text  # no part of the saved key comes back


def test_unknown_provider_is_rejected(client):
    assert client.put("/api/settings", json={"provider": "other"}).status_code == 422
    assert client.put("/api/settings", json={"provider": "groq"}).status_code == 200


def test_groq_without_a_key_says_groq(client, session):
    client.put("/api/settings", json={"provider": "groq", "openrouter_api_key": "sk-or-present"})
    with pytest.raises(NotConfigured) as caught:
        build_real_agent(session)
    assert "Groq" in str(caught.value) and "OpenRouter" not in str(caught.value)


def test_groq_agent_points_at_groq(client, session):
    client.put("/api/settings", json={"provider": "groq", "groq_api_key": "gsk_test_1234", "groq_model_id": "qwen/qwen3.8-27b"})
    agent = build_real_agent(session)
    assert agent.model.openai_api_base == "https://api.groq.com/openai/v1"
    assert agent.model.model_name == "qwen/qwen3.8-27b"


def test_openrouter_agent_still_points_at_openrouter(client, session):
    client.put("/api/settings", json={"openrouter_api_key": "sk-or-test-1234"})
    agent = build_real_agent(session)
    assert agent.model.openai_api_base == "https://openrouter.ai/api/v1"
    assert agent.model.model_name == "nvidia/nemotron-3-ultra-550b-a55b:free"
