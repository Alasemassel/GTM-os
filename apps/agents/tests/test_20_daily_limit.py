"""A provider's daily cap is not a burst limit: no retries, a plain reason, and the run stops instead of failing 20 times."""

from datetime import datetime, timezone

from sqlmodel import select

from issue_radar.agents import RawComplaint
from issue_radar.agents.fake import FakeAgent
from issue_radar.agents.retry import RETRY_ATTEMPTS, DailyLimitReached, RateLimited, retry_rate_limited
from issue_radar.models import SourceResult
from issue_radar.pipeline import run_collection

OPENROUTER_DAILY = (
    "Error code: 429 - {'error': {'message': 'Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free "
    "model requests per day', 'code': 429, 'metadata': {'headers': {'X-RateLimit-Limit': '50', 'X-RateLimit-Remaining': '0', "
    "'X-RateLimit-Reset': '1796774400000'}, 'limit_source': 'openrouter_free_tier_daily'}}}"
)


class ProviderError(Exception):
    status_code = 429


def test_a_daily_cap_is_not_retried_and_says_why():
    calls, waits = [], []

    def call():
        calls.append(1)
        raise ProviderError(OPENROUTER_DAILY)

    try:
        retry_rate_limited(call, sleep=waits.append)
        raise AssertionError("expected DailyLimitReached")
    except DailyLimitReached as error:
        message = str(error)
    assert calls == [1] and waits == []
    assert "daily limit of 50 free requests" in message
    assert "resets at" in message
    assert "10 credits" in message


def test_a_burst_limit_is_still_retried():
    calls = []

    def call():
        calls.append(1)
        raise ProviderError("Error code: 429 - Rate limit exceeded: free-models-per-min")

    try:
        retry_rate_limited(call, sleep=lambda _s: None)
    except DailyLimitReached:
        raise AssertionError("a per-minute limit is not a daily cap")
    except RateLimited:
        pass
    assert len(calls) == RETRY_ATTEMPTS


def test_the_run_stops_at_the_daily_cap_and_says_so_for_every_source_left(client, session):
    for name in ("Betterment", "Wealthfront"):
        client.post("/api/apps", json={"name": name})
    item = RawComplaint(url="https://reddit.com/a", author="u", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text="Six days", summary="slow")
    agent = FakeAgent({
        ("Betterment", "reddit"): [item],
        ("Betterment", "app_store"): DailyLimitReached("OpenRouter's daily limit of 50 free requests is used up."),
    })
    run = run_collection(session, agent)
    rows = session.exec(select(SourceResult).where(SourceResult.run_id == run.id).order_by(SourceResult.id)).all()
    assert [(r.app_name, r.source, r.status) for r in rows][:2] == [("Betterment", "reddit", "ok"), ("Betterment", "app_store", "failed")]
    assert len(rows) == 8  # every source of every app is accounted for
    skipped = rows[2:]
    assert all(r.status == "failed" and "daily limit" in r.error for r in skipped)
    assert run.status == "partial"
    assert "daily limit" in run.error
    assert agent.calls == [("Betterment", "reddit"), ("Betterment", "app_store")]  # nothing asked after the cap


class LiveProviderError(Exception):
    """The shape the OpenAI client really raises: a short message, with the limit and reset only in the response headers."""

    status_code = 429

    def __init__(self):
        super().__init__(
            "Error code: 429 - Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day"
        )
        self.response = type("Response", (), {"headers": {"x-ratelimit-limit": "50", "x-ratelimit-reset": "1796774400000"}})()


def test_the_reset_time_is_read_from_the_response_headers():
    try:
        retry_rate_limited(lambda: (_ for _ in ()).throw(LiveProviderError()), sleep=lambda _s: None)
        raise AssertionError("expected DailyLimitReached")
    except DailyLimitReached as error:
        message = str(error)
    assert "daily limit of 50 free requests" in message
    assert "resets at" in message


def test_the_run_list_says_why_a_run_stopped(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    agent = FakeAgent({("Betterment", "reddit"): DailyLimitReached("OpenRouter's daily limit of 50 free requests is used up.")})
    run_collection(session, agent)
    assert "daily limit" in client.get("/api/runs").json()[0]["error"]
