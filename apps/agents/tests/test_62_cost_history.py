"""Claude spend from before the costs card existed, read back from what each run noted."""

from datetime import datetime, timedelta, timezone

import pytest

from issue_radar import usage
from issue_radar.models import ContentSearch, Run
from tests.test_53_costs import api_row


NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)  # mid-month: days ago are still this month, whatever day the tests run


class Frozen(datetime):
    @classmethod
    def now(cls, tz=None):  # type: ignore[override]
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    """The runs and the card read the same fixed clock."""
    monkeypatch.setattr(usage, "datetime", Frozen)


def noted(calls: int, tokens_in: str, tokens_out: str, dollars: str) -> str:
    return f"Found 12 complaints. {calls} Claude calls: {tokens_in} tokens in (1,000 of them read from the cache) and {tokens_out} out, about ${dollars}."


def test_older_runs_claude_spend_shows_on_the_day_they_ran_and_only_once(client, session):
    now = NOW
    three_days_ago, today = now - timedelta(days=3), now.date().isoformat()
    usage.record("anthropic", 100, cost=0.01)  # counting started today
    session.add(Run(started_at=three_days_ago, status="completed", note=noted(127, "888,491", "234,579", "0.18")))
    session.add(ContentSearch(started_at=three_days_ago, status="completed", audiences="new", topics="ai_agents",
                              note="8 Claude calls: 55,526 tokens in and 17,457 out, about $0.01"))
    session.add(Run(started_at=now, status="completed", note=noted(3, "16,339", "6,873", "0.05")))  # counted already, live
    session.commit()

    for _ in range(2):  # reading the card twice adds nothing the second time
        report = client.get("/api/costs").json()
        claude = api_row(report, "anthropic")
        assert claude["month"]["spend"] == 0.2  # 0.18 + 0.01 from the notes, 0.01 counted live
        assert claude["month"]["calls"] == 127 + 8 + 1
        assert claude["month"]["units"] == 888_491 + 234_579 + 55_526 + 17_457 + 100
    spent = {day["day"]: day["spend"] for day in report["daily"]}
    assert spent[three_days_ago.date().isoformat()] == 0.19 and spent[today] == 0.01
    assert report["counting_since"] == three_days_ago.date().isoformat() and report["from_notes_until"] == today
    assert claude["key_setting"] == "anthropic_api_key" and claude["daily"][-4:] == [0.19, 0.0, 0.0, 0.01]  # its own chart


def test_a_run_whose_backup_model_also_spent_counts_both_lines(client, session):
    usage.record("anthropic", 100, cost=0.01)
    two_lines = (
        "This run made 10 Claude calls: 1,000 tokens in and 500 out, about $0.02. "
        "This run made 4 Claude calls: 2,000 tokens in and 100 out, about $0.03."
    )
    session.add(Run(started_at=NOW - timedelta(days=2), status="completed", note=two_lines))
    session.commit()
    claude = api_row(client.get("/api/costs").json(), "anthropic")
    assert claude["month"]["spend"] == 0.06 and claude["month"]["calls"] == 10 + 4 + 1
