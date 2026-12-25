"""Anthropic as a model provider: a key in Settings, Claude through the official SDK."""

import httpx
import anthropic
import pytest

from issue_radar.agents.claude import ClaudeChat, check_anthropic_key
from issue_radar.agents.real import build_real_agent
from issue_radar.agents.retry import DailyLimitReached
from issue_radar.settings import update


class Block:
    def __init__(self, kind: str, text: str = ""):
        self.type, self.text, self.thinking = kind, text, ""


class Reply:
    def __init__(self, blocks, stop_reason="end_turn"):
        self.content, self.stop_reason, self.stop_details = blocks, stop_reason, None


class FakeMessages:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.sent = reply, error, []

    def create(self, **params):
        self.sent.append(params)
        if self.error:
            raise self.error
        return self.reply


class FakeClient:
    def __init__(self, messages):
        self.messages = messages
        self.beta = type("Beta", (), {"messages": messages})()


def test_anthropic_is_a_provider_with_its_own_key_and_model(client):
    data = client.get("/api/settings").json()
    assert data["anthropic_api_key"] == {"set": False, "last4": None}
    assert data["anthropic_model_id"] == "claude-haiku-5-5"
    assert "anthropic" in [provider["id"] for provider in data["providers"]]
    client.put("/api/settings", json={"provider": "anthropic", "anthropic_api_key": "sk-ant-secret-wxyz"})
    data = client.get("/api/settings").json()
    assert data["provider"] == "anthropic" and data["anthropic_api_key"] == {"set": True, "last4": "wxyz"}
    assert "sk-ant-secret" not in str(data)


def test_the_agent_talks_to_claude_when_anthropic_is_chosen(session):
    update(session, {"provider": "anthropic", "anthropic_api_key": "sk-ant-test"})
    agent = build_real_agent(session)
    assert isinstance(agent.model, ClaudeChat) and agent.model.model == "claude-haiku-5-5"


def test_a_saved_anthropic_key_is_a_backup_for_the_free_providers(session):
    update(session, {"provider": "openrouter", "openrouter_api_key": "sk-or-test", "anthropic_api_key": "sk-ant-test"})
    assert [name for name, _model in build_real_agent(session).backups] == ["Anthropic"]


def test_claude_replies_with_its_text_and_falls_back_on_a_decline():
    messages = FakeMessages(Reply([Block("thinking"), Block("text", '[{"n": 1, "keep": true}]')]))
    chat = ClaudeChat("sk-ant-test", "claude-opus-5-5", client=FakeClient(messages))
    assert chat.invoke("group these").content == '[{"n": 1, "keep": true}]'
    sent = messages.sent[0]
    assert sent["model"] == "claude-opus-5-5" and sent["messages"] == [{"role": "user", "content": "group these"}]
    assert sent["fallbacks"] == "default" and sent["betas"] == ["server-side-fallback-2026-07-01"]
    assert sent["output_config"] == {"effort": "low"} and sent["max_tokens"] == 8000


def test_a_model_without_server_fallbacks_gets_a_plain_request():
    messages = FakeMessages(Reply([Block("text", "ok")]))
    ClaudeChat("sk-ant-test", "claude-haiku-5-5", client=FakeClient(messages)).invoke("hi")
    assert "fallbacks" not in messages.sent[0] and "betas" not in messages.sent[0]


def test_a_refusal_is_an_error_not_an_empty_answer():
    messages = FakeMessages(Reply([], stop_reason="refusal"))
    with pytest.raises(RuntimeError, match="declined"):
        ClaudeChat("sk-ant-test", "claude-opus-5-5", client=FakeClient(messages)).invoke("hi")


def api_error(kind, status: int, message: str):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return kind(message, response=httpx.Response(status, request=request), body={"error": {"message": message}})


def test_running_out_of_credits_moves_the_run_to_the_next_provider():
    error = api_error(anthropic.BadRequestError, 400, "Your credit balance is too low to access the Anthropic API.")
    with pytest.raises(DailyLimitReached, match="credit"):
        ClaudeChat("sk-ant-test", "claude-opus-5-5", client=FakeClient(FakeMessages(error=error))).invoke("hi")


def test_the_key_check_says_when_anthropic_refuses_the_key():
    class Models:
        def __init__(self, error=None):
            self.error = error

        def list(self, limit=1):
            if self.error:
                raise self.error
            return []

    refused = type("Client", (), {"models": Models(api_error(anthropic.AuthenticationError, 401, "invalid x-api-key"))})()
    assert "refused that key" in check_anthropic_key("sk-ant-bad", client=refused)
    assert check_anthropic_key("sk-ant-good", client=type("Client", (), {"models": Models()})()) is None


class Usage:
    def __init__(self, fresh, write, read, out):
        self.input_tokens, self.cache_creation_input_tokens, self.cache_read_input_tokens, self.output_tokens = fresh, write, read, out


def test_each_run_says_what_its_claude_calls_cost():
    reply = Reply([Block("text", "[]")])
    reply.usage = Usage(1_000_000, 0, 0, 200_000)
    chat = ClaudeChat("sk-ant-test", "claude-haiku-5-5", client=FakeClient(FakeMessages(reply)))
    chat.invoke("a")
    chat.invoke("b")
    assert chat.meter.calls == 2 and chat.meter.fresh == 2_000_000 and chat.meter.output == 400_000
    assert chat.spend_note() == "This run made 2 Claude calls: 2,000,000 tokens in and 400,000 out, about $0.40."


def test_the_deep_agents_tokens_are_counted_too():
    from types import SimpleNamespace

    from issue_radar.agents.claude import Meter, MeterCallback

    meter = Meter()
    message = SimpleNamespace(usage_metadata={"input_tokens": 10_000, "output_tokens": 500, "input_token_details": {"cache_read": 8_000, "cache_creation": 1_000}})
    MeterCallback(meter).on_llm_end(SimpleNamespace(generations=[[SimpleNamespace(message=message)]]))
    assert (meter.fresh, meter.cache_write, meter.cache_read, meter.output) == (1_000, 1_000, 8_000, 500)
    assert "8,000 of them read from the cache" in meter.note("claude-opus-5-5")


def test_the_deep_agents_run_at_medium_effort():
    model = ClaudeChat("sk-ant-test", "claude-opus-5-5", client=FakeClient(FakeMessages())).chat_model()
    assert model.reasoning_effort == "medium" and model.max_tokens == 8000


def test_a_run_without_claude_adds_no_cost_note(session):
    update(session, {"provider": "openrouter", "openrouter_api_key": "sk-or-test"})
    assert build_real_agent(session).spend_note() == ""
