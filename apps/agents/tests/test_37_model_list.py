"""The Settings page's model picker: each provider's models, cheapest first, loaded with the saved key."""

import httpx

from issue_radar import model_list
from issue_radar.model_list import CLAUDE_PRICES, ListFailed, ModelOption, list_models, openrouter_models
from issue_radar.providers import PROVIDERS


def test_openrouter_prices_are_shown_per_million_tokens():
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/models" and "authorization" not in request.headers  # no key needed
        return httpx.Response(200, json={"data": [
            {"id": "a/paid", "name": "Paid", "pricing": {"prompt": "0.000002", "completion": "0.000008"}},
            {"id": "b/free:free", "name": "Free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "c/router", "name": "Router", "pricing": {"prompt": "-1", "completion": "-1"}},
        ]})

    with httpx.Client(transport=httpx.MockTransport(answer)) as http:
        found = openrouter_models(http)
    assert found[0] == ModelOption("a/paid", "Paid", 2.0, 8.0)
    assert found[2].input is None


def test_models_are_listed_free_first_then_cheapest_and_unpriced_last(monkeypatch):
    monkeypatch.setattr(model_list, "anthropic_models", lambda key: [
        ModelOption("claude-opus-5-5", "Claude Opus 5.5", *CLAUDE_PRICES["claude-opus-5-5"]),
        ModelOption("claude-new", "Claude New"),
        ModelOption("claude-haiku-5-5", "Claude Haiku 5.5", *CLAUDE_PRICES["claude-haiku-5-5"]),
    ])
    found = list_models(PROVIDERS["anthropic"], "sk-ant-test")
    assert [option.id for option in found] == ["claude-haiku-5-5", "claude-opus-5-5", "claude-new"]


def test_a_provider_that_needs_a_key_says_so_before_any_call():
    try:
        list_models(PROVIDERS["groq"], "")
    except ListFailed as failure:
        assert "Save your Groq key" in str(failure)
    else:
        raise AssertionError("expected ListFailed")


def test_the_endpoint_uses_the_saved_key_and_reports_failures(app, client):
    seen: list[tuple[str, str]] = []

    def lister(provider, key):
        seen.append((provider.id, key))
        if provider.id == "groq":
            raise ListFailed("Groq refused the saved key.")
        return [ModelOption("claude-haiku-5-5", "Claude Haiku 5.5", 0.1, 0.5)]

    app.state.model_lister = lister
    client.put("/api/settings", json={"anthropic_api_key": "sk-ant-test"})
    body = client.get("/api/settings/models", params={"provider": "anthropic"}).json()
    assert body == {"models": [{"id": "claude-haiku-5-5", "name": "Claude Haiku 5.5", "input": 0.1, "output": 0.5}], "message": None}
    assert seen == [("anthropic", "sk-ant-test")]
    assert client.get("/api/settings/models", params={"provider": "groq"}).json() == {"models": [], "message": "Groq refused the saved key."}
    assert client.get("/api/settings/models", params={"provider": "nope"}).status_code == 404
