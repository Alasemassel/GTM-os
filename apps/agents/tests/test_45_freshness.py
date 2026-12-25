"""The first read reaches back as far as Settings say; later runs read only the days since the last read, and the deep agent skips
pages complaints were already saved from. All of it comes from the database, so it holds wherever the app is hosted."""

from datetime import datetime, timedelta, timezone

from issue_radar.agents import RawComplaint
from issue_radar.agents.apify_reddit import actor_input
from issue_radar.agents.fake import FakeAgent
from issue_radar.agents.real import CappedSearch
from issue_radar.agents.search import DuckDuckGoSearch, FirecrawlSearch, SearchChain, SearchHit, TavilySearch, span
from issue_radar.freshness import first_lookback, known_urls, last_read, lookback_since
from issue_radar.models import Run, SourceResult
from issue_radar.pipeline import run_collection

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)


def test_a_first_read_reaches_as_far_back_as_settings_say(client, session):
    assert first_lookback(session) == 365
    assert client.put("/api/settings", json={"first_run_years": 2}).status_code == 200
    assert first_lookback(session) == 730
    client.put("/api/settings", json={"first_run_years": 0})
    assert first_lookback(session) is None  # all time
    assert client.put("/api/settings", json={"first_run_years": 9}).status_code == 422
    assert lookback_since(None, NOW, 730) == 730


def test_a_later_read_covers_only_the_days_since_the_last_one():
    assert lookback_since(NOW - timedelta(days=3), NOW, 730) == 5  # three days, plus two of slack
    assert lookback_since(NOW - timedelta(days=90), NOW, None) == 92
    assert lookback_since(datetime(2026, 12, 12), NOW, 365) == 4  # naive times from SQLite count as UTC


def test_each_tool_gets_its_narrowest_filter():
    assert [span(days) for days in (1, 5, 20, 200, 400, None)] == ["day", "week", "month", "year", None, None]
    firecrawl = FirecrawlSearch("f")
    firecrawl.lookback = 5
    assert firecrawl.tbs(None) == "qdr:w"
    firecrawl.lookback = 730
    assert firecrawl.tbs(None).startswith("cdr:1,cd_min:")
    firecrawl.lookback = None
    assert firecrawl.tbs(None) == ""


def test_only_a_successful_read_by_an_earlier_run_counts(session):
    old = Run(started_at=NOW - timedelta(days=10), status="completed")
    failed = Run(started_at=NOW - timedelta(days=2), status="partial")
    current = Run(started_at=NOW, status="running")
    for run in (old, failed, current):
        session.add(run)
    session.commit()
    session.add(SourceResult(run_id=old.id, app_name="Wahed", source="web", status="ok"))
    session.add(SourceResult(run_id=failed.id, app_name="Wahed", source="web", status="failed"))
    session.add(SourceResult(run_id=current.id, app_name="Wahed", source="web", status="ok"))
    session.commit()
    assert last_read(session, "Wahed", "web", current.id) == NOW - timedelta(days=10)
    assert last_read(session, "Wahed", "reddit", current.id) is None
    assert last_read(session, "Sarwa", "web", current.id) is None


def test_apify_asks_for_the_period():
    assert actor_input("Wahed")["timeFilter"] == "year"
    assert actor_input("Wahed", lookback=5)["timeFilter"] == "week"
    assert actor_input("Wahed", lookback=730)["timeFilter"] == "all"


def test_the_chain_sets_every_tool_to_the_period(monkeypatch):
    tools = [FirecrawlSearch("f"), TavilySearch("t"), DuckDuckGoSearch()]
    SearchChain(tools).set_lookback(20)
    assert [tool.lookback for tool in tools] == [20, 20, 20]
    asked: dict = {}

    class FakeTavily:
        def search(self, query, **options):
            asked.update(options)
            return {"results": []}

    monkeypatch.setattr("issue_radar.agents.search.make_tavily", lambda key: FakeTavily())
    tools[1].search("wahed problems")
    assert asked["time_range"] == "month"
    tools[1].lookback = 730
    asked.clear()
    tools[1].search("wahed problems")
    assert "time_range" not in asked and asked["start_date"]


def test_the_deep_agent_never_sees_a_page_already_read():
    class Search:
        def search(self, query, include_domains=None, max_results=8, when=None):
            return [SearchHit(url="https://old.com", title="", text=""), SearchHit(url="https://new.com", title="", text="")]

    capped = CappedSearch(Search(), cap=3, skip=frozenset({"https://old.com"}))
    assert [hit.url for hit in capped.search("q")] == ["https://new.com"]
    assert capped.urls == {"https://new.com"}


class Watching(FakeAgent):
    """A fake agent that records how far back each step was told to look."""

    def __init__(self, found):
        super().__init__(found)
        self.asked: list[tuple[str, set[str]]] = []

    def freshen(self, lookback, known):
        self.asked.append((lookback, set(known)))


def test_the_second_run_looks_back_only_past_the_first(client, session):
    client.post("/api/apps", json={"name": "Wahed"})
    item = RawComplaint(url="https://x.com/1", author="", posted_at=NOW, text="withdrawals take a week", summary="slow withdrawals")
    first = Watching({("Wahed", "reddit"): [item]})
    run_collection(session, first)
    assert first.asked and all(days == 365 for days, _known in first.asked)
    second = Watching({("Wahed", "reddit"): [item]})
    run_collection(session, second)
    assert all(days in (2, 3) for days, _known in second.asked)  # same day: the slack, rounded up
    assert any("https://x.com/1" in known for _period, known in second.asked)
    assert known_urls(session) == {"https://x.com/1"}
