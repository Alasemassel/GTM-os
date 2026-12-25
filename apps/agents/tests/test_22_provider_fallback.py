"""When one provider's daily cap is used up, the run carries on with the other provider if its key is saved."""

from datetime import datetime, timezone

from issue_radar.agents import IssueRef, RawComplaint
from issue_radar.agents import real
from issue_radar.agents.fake import FakeAgent
from issue_radar.agents.real import RealAgent, build_real_agent
from issue_radar.pipeline import run_collection
from issue_radar.settings import update

DAILY = "Error code: 429 - Rate limit exceeded: free-models-per-day. Add 10 credits on openrouter"


class DailyError(Exception):
    status_code = 429


class Reply:
    def __init__(self, content: str):
        self.content = content


class Model:
    """A chat model that either answers or is out of its daily requests."""

    def __init__(self, name: str, out_of_requests: bool = False):
        self.name, self.out_of_requests, self.prompts = name, out_of_requests, []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        if self.out_of_requests:
            raise DailyError(DAILY)
        return Reply('{"issue_id": 1, "title": "Slow withdrawals"}')


ITEM = RawComplaint(url="https://reddit.com/a", author="u", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text="Six days", summary="slow")
ISSUES = [IssueRef(id=1, title="Slow withdrawals")]


def agent(primary: Model, backup: Model | None) -> RealAgent:
    backups = [("Groq", backup)] if backup else []
    return RealAgent(model=primary, search=None, http=None, sleep=lambda _s: None, backups=backups, primary_name="OpenRouter")


def test_grouping_moves_to_the_backup_when_the_daily_cap_is_hit():
    primary, backup = Model("openrouter", out_of_requests=True), Model("groq")
    bot = agent(primary, backup)
    assert bot.assign(ITEM, ISSUES).issue_id == 1
    assert len(backup.prompts) == 1
    bot.assign(ITEM, ISSUES)
    assert len(primary.prompts) == 1  # once switched, the capped provider is not asked again this run
    assert bot.notes == ["OpenRouter's daily limit was used up, so this run switched to Groq."]


def test_without_a_backup_keyword_rules_take_over_from_the_ai():
    model = Model("openrouter", out_of_requests=True)
    bot = agent(model, None)
    withdrawal = RawComplaint(url="https://reddit.com/b", author="", posted_at=ITEM.posted_at, text="My withdrawal is stuck for a week", summary="")
    assert bot.assign(withdrawal, ISSUES).title == "Withdrawals and transfers"
    assert bot.ai_out
    assert bot.notes == [real.NO_AI_NOTE]
    bot.assign_many([withdrawal], ISSUES)
    assert len(model.prompts) == 1  # once out, the AI is not asked again this run


def test_the_backup_is_the_other_provider_with_a_saved_key(session):
    update(session, {"provider": "openrouter", "openrouter_api_key": "sk-or-test"})
    assert build_real_agent(session).backups == []
    update(session, {"groq_api_key": "gsk_test"})
    built = build_real_agent(session)
    assert [name for name, _model in built.backups] == ["Groq"]
    assert built.primary_name == "OpenRouter"


def test_the_run_says_it_switched(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    fake = FakeAgent({("Betterment", "reddit"): [ITEM]})
    fake.notes = ["OpenRouter's daily limit was used up, so this run switched to Groq."]
    run = run_collection(session, fake)
    assert run.status == "completed"
    assert run.error == ""
    assert "switched to Groq" in run.note
    listed = client.get("/api/runs").json()[0]
    assert "switched to Groq" in listed["note"]
    assert "switched to Groq" in client.get(f"/api/runs/{run.id}").json()["note"]
