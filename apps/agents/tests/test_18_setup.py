"""Ticket 12: the first-run setup. The key is tested before it is saved; setup shows only until it is done."""

import httpx

from issue_radar.models import Run
from issue_radar.providers import PROVIDERS
from issue_radar.setup import check_key


def test_a_new_install_needs_setup(client):
    assert client.get("/api/setup").json() == {"done": False, "has_key": False, "apps": 0}


def test_a_good_key_is_saved(client, app):
    app.state.key_checker = lambda provider, key: None
    response = client.post("/api/setup/key", json={"provider": "groq", "api_key": " gsk_good1234 "})
    assert response.status_code == 200
    settings = client.get("/api/settings").json()
    assert settings["provider"] == "groq"
    assert settings["groq_api_key"] == {"set": True, "last4": "1234"}
    assert client.get("/api/setup").json()["has_key"] is True


def test_a_bad_key_is_refused_with_the_reason_and_not_saved(client, app):
    app.state.key_checker = lambda provider, key: "OpenRouter refused that key."
    response = client.post("/api/setup/key", json={"provider": "openrouter", "api_key": "sk-or-bad"})
    assert response.status_code == 422
    assert response.json()["detail"] == "OpenRouter refused that key."
    assert client.get("/api/settings").json()["openrouter_api_key"]["set"] is False


def test_an_empty_key_or_unknown_provider_is_refused(client, app):
    app.state.key_checker = lambda provider, key: None
    assert client.post("/api/setup/key", json={"provider": "openrouter", "api_key": "  "}).status_code == 422
    assert client.post("/api/setup/key", json={"provider": "acme", "api_key": "k"}).status_code == 422


def test_finishing_setup_hides_it_for_good(client):
    assert client.post("/api/setup/done").status_code == 200
    assert client.get("/api/setup").json()["done"] is True


def test_an_install_that_has_already_run_skips_setup(client, session):
    session.add(Run(status="completed"))
    session.commit()
    assert client.get("/api/setup").json()["done"] is True


def test_check_key_reads_the_providers_answer():
    def answer(status: int):
        return httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(status, json={})))

    openrouter = PROVIDERS["openrouter"]
    assert check_key(openrouter, "sk-or-good", answer(200)) is None
    assert "refused" in check_key(openrouter, "sk-or-bad", answer(401))
    assert "500" in check_key(openrouter, "sk-or-x", answer(500))


def test_check_key_sends_the_key_to_the_providers_key_check():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    check_key(PROVIDERS["groq"], "gsk_abc", httpx.Client(transport=httpx.MockTransport(handler)))
    assert str(seen[0].url) == "https://api.groq.com/openai/v1/models"
    assert seen[0].headers["authorization"] == "Bearer gsk_abc"


def test_check_key_says_when_the_provider_cannot_be_reached():
    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    message = check_key(PROVIDERS["openrouter"], "k", httpx.Client(transport=httpx.MockTransport(offline)))
    assert "Couldn't reach OpenRouter" in message
