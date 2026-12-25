import json
from datetime import datetime, timezone

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from issue_radar.agents import IssueRef, RawComplaint
from issue_radar.agents.appstore import fetch_app_store_complaints
from issue_radar.agents.collector import collect_with_deep_agent, parse_complaints
from issue_radar.agents.real import NotConfigured, RealAgent, build_real_agent
from issue_radar.agents.retry import RateLimited, retry_rate_limited
from issue_radar.agents.search import DuckDuckGoSearch, FallbackSearch, SearchHit, TavilySearch


# ---------- search with fallback ----------

class StubSearch:
    def __init__(self, hits=None, error=None):
        self.hits, self.error, self.calls = hits or [], error, []

    def search(self, query, include_domains=None, max_results=8, when=None):
        self.calls.append((query, include_domains))
        if self.error:
            raise self.error
        return self.hits


def test_fallback_uses_the_second_search_when_the_first_fails():
    hit = SearchHit(url="https://a.com", title="t", text="x")
    primary, backup = StubSearch(error=RuntimeError("quota")), StubSearch(hits=[hit])
    assert FallbackSearch(primary, backup).search("q") == [hit]
    assert len(backup.calls) == 1


def test_fallback_uses_the_second_search_when_the_first_is_empty():
    hit = SearchHit(url="https://a.com", title="t", text="x")
    assert FallbackSearch(StubSearch(hits=[]), StubSearch(hits=[hit])).search("q") == [hit]


def test_fallback_without_a_primary_goes_straight_to_the_backup():
    hit = SearchHit(url="https://a.com", title="t", text="x")
    assert FallbackSearch(None, StubSearch(hits=[hit])).search("q") == [hit]


def test_duckduckgo_adds_domain_filters_to_the_query(monkeypatch):
    seen = {}

    class FakeDDGS:
        def text(self, query, max_results=8, **options):
            seen["query"] = query
            seen["options"] = options
            return [{"title": "T", "href": "https://reddit.com/r/x", "body": "B"}]

    monkeypatch.setattr("issue_radar.agents.search.make_ddgs", lambda: FakeDDGS())
    hits = DuckDuckGoSearch().search("robinhood problems", include_domains=["reddit.com", "trustpilot.com"])
    assert "site:reddit.com" in seen["query"] and "site:trustpilot.com" in seen["query"]
    assert seen["options"] == {"timelimit": "y"}
    assert hits == [SearchHit(url="https://reddit.com/r/x", title="T", text="B")]


def test_tavily_maps_results(monkeypatch):
    class FakeClient:
        def search(self, query, **options):
            assert options["include_domains"] == ["reddit.com"]
            assert options["time_range"] == "year"
            return {"results": [{"url": "https://reddit.com/r/y", "title": "T", "content": "C"}]}

    monkeypatch.setattr("issue_radar.agents.search.make_tavily", lambda key: FakeClient())
    assert TavilySearch("tvly-key").search("q", include_domains=["reddit.com"]) == [
        SearchHit(url="https://reddit.com/r/y", title="T", text="C")
    ]


# ---------- rate limits ----------

def test_rate_limit_is_retried_with_backoff_then_succeeds():
    attempts, waits = [], []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("Error code: 429 - rate limit exceeded")
        return "ok"

    assert retry_rate_limited(flaky, attempts=4, sleep=waits.append) == "ok"
    assert waits == [5.0, 10.0]  # long enough for a per-minute limit to ease


def test_rate_limit_waits_as_long_as_the_provider_says():
    waits: list[float] = []
    calls: list[int] = []

    class GroqLimit(Exception):
        status_code = 429

    def groq():
        calls.append(1)
        if len(calls) == 1:
            raise GroqLimit("Error code: 429 - Rate limit reached for model on tokens per minute (TPM): Limit 8000. Please try again in 7.66s.")
        return "ok"

    assert retry_rate_limited(groq, sleep=waits.append) == "ok"
    assert waits == [pytest.approx(8.66)]


def test_rate_limit_follows_a_retry_after_header():
    waits: list[float] = []
    calls: list[int] = []

    class Limited(Exception):
        status_code = 429
        response = type("Response", (), {"headers": {"retry-after": "12"}})()

    def call():
        calls.append(1)
        if len(calls) == 1:
            raise Limited("Error code: 429 - Too Many Requests")
        return "ok"

    assert retry_rate_limited(call, sleep=waits.append) == "ok"
    assert waits == [13.0]


def test_long_waits_are_capped_at_a_minute():
    waits: list[float] = []

    def always():
        raise RuntimeError("429 Too Many Requests")

    with pytest.raises(RateLimited):
        retry_rate_limited(always, sleep=waits.append)
    assert waits == [5.0, 10.0, 20.0, 40.0, 60.0]


def test_rate_limit_gives_up_with_a_clear_error():
    def always():
        raise RuntimeError("429 Too Many Requests")

    with pytest.raises(RateLimited) as caught:
        retry_rate_limited(always, attempts=3, sleep=lambda _s: None)
    assert "rate limit" in str(caught.value).lower()


def test_other_errors_are_not_retried():
    calls = []

    def broken():
        calls.append(1)
        raise ValueError("bad json")

    with pytest.raises(ValueError):
        retry_rate_limited(broken, attempts=4, sleep=lambda _s: None)
    assert len(calls) == 1


# ---------- structured output ----------

GOOD = {"complaints": [{"url": "https://reddit.com/r/a/1", "author": "u/a", "posted_at": "2026-12-05", "text": "Withdrawal stuck for six days.", "summary": "Withdrawals are slow", "severity": 3}]}


def test_parse_complaints_accepts_json_inside_text():
    items = parse_complaints("Here you go:\n```json\n" + json.dumps(GOOD) + "\n```")
    assert items == [RawComplaint(url="https://reddit.com/r/a/1", author="u/a", posted_at=datetime(2026, 12, 5, tzinfo=timezone.utc),
                                  text="Withdrawal stuck for six days.", summary="Withdrawals are slow", severity=3)]


def test_parse_complaints_drops_items_without_a_real_url_or_text():
    bad = {"complaints": [{"url": "not a url", "text": "x", "summary": "s"}, {"url": "https://a.com/1", "text": "  ", "summary": "s"}]}
    assert parse_complaints(json.dumps(bad)) == []


def test_parse_complaints_rejects_garbage():
    with pytest.raises(ValueError):
        parse_complaints("I could not find anything, sorry.")


# ---------- the deep agent wiring ----------

class ToolModel(GenericFakeChatModel):
    """A fake chat model that accepts tools, as deepagents requires."""

    def bind_tools(self, tools, **kwargs):
        return self


def fake_model(*replies):
    return ToolModel(messages=iter([AIMessage(content=r) for r in replies]))


def test_deep_agent_returns_validated_complaints():
    search = StubSearch(hits=[SearchHit(url="https://reddit.com/r/a/1", title="t", text="x")])
    items = collect_with_deep_agent(fake_model(json.dumps(GOOD)), search, "reddit", "Robinhood")
    assert [i.summary for i in items] == ["Withdrawals are slow"]


def test_deep_agent_asks_once_more_when_the_first_answer_is_not_json():
    items = collect_with_deep_agent(fake_model("Sorry, nothing.", json.dumps(GOOD)), StubSearch(), "web", "Robinhood")
    assert len(items) == 1


def test_deep_agent_gives_up_after_the_repair_attempt():
    with pytest.raises(ValueError):
        collect_with_deep_agent(fake_model("no", "still no"), StubSearch(), "web", "Robinhood")


# ---------- Apple reviews ----------

def apple_handler(request: httpx.Request) -> httpx.Response:
    if "search" in request.url.path:
        return httpx.Response(200, json={"results": [{"trackId": 123, "trackName": "Robinhood"}]})
    entries = [
        {"im:name": {"label": "Robinhood"}},  # the app's own entry has no rating, so it is skipped
        {"im:rating": {"label": "1"}, "title": {"label": "Money stuck"}, "content": {"label": "Cannot withdraw for a week."},
         "author": {"name": {"label": "sam"}}, "updated": {"label": "2026-12-06T10:00:00-07:00"},
         "link": {"attributes": {"href": "https://apps.apple.com/review/1"}}},
        {"im:rating": {"label": "5"}, "title": {"label": "Great"}, "content": {"label": "Love it."},
         "author": {"name": {"label": "kim"}}, "updated": {"label": "2026-12-06T10:00:00-07:00"}},
    ]
    return httpx.Response(200, json={"feed": {"entry": entries}})


def test_app_store_keeps_only_low_star_reviews():
    client = httpx.Client(transport=httpx.MockTransport(apple_handler))
    items = fetch_app_store_complaints(client, "Robinhood")
    assert len(items) == 1
    assert items[0].summary == "Money stuck" and items[0].severity == 3
    assert items[0].url == "https://apps.apple.com/review/1"


def test_app_store_returns_nothing_when_the_app_is_not_found():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []})))
    assert fetch_app_store_complaints(client, "Nope") == []


# ---------- the agent as the pipeline sees it ----------

def test_real_agent_routes_app_store_to_apple_without_the_model():
    client = httpx.Client(transport=httpx.MockTransport(apple_handler))
    agent = RealAgent(model=fake_model(), search=StubSearch(), http=client, sleep=lambda _s: None)
    assert len(agent.collect("Robinhood", "app_store")) == 1  # the other sources go through the orchestrator: test_19


def test_assign_reuses_an_exact_title_match_without_calling_the_model():
    agent = RealAgent(model=fake_model(), search=StubSearch(), http=httpx.Client(), sleep=lambda _s: None)
    item = RawComplaint(url="u", author="a", posted_at=datetime.now(timezone.utc), text="t", summary="Withdrawals are slow")
    assert agent.assign(item, [IssueRef(id=7, title="withdrawals are slow")]).issue_id == 7


def test_assign_uses_the_model_for_new_wording_and_falls_back_on_garbage():
    item = RawComplaint(url="u", author="a", posted_at=datetime.now(timezone.utc), text="Cash took ages", summary="Slow payout")
    good = '{"issue_id": 7, "title": "Withdrawals are slow", "theme": "Funding"}'
    agent = RealAgent(model=fake_model(good), search=StubSearch(), http=httpx.Client(), sleep=lambda _s: None)
    assert agent.assign(item, [IssueRef(id=7, title="Withdrawals are slow")]).issue_id == 7
    broken = RealAgent(model=fake_model("???"), search=StubSearch(), http=httpx.Client(), sleep=lambda _s: None)
    result = broken.assign(item, [IssueRef(id=7, title="Withdrawals are slow")])
    assert result.issue_id is None and result.title == "Slow payout"


def test_assign_ignores_an_issue_id_that_is_not_in_the_list():
    item = RawComplaint(url="u", author="a", posted_at=datetime.now(timezone.utc), text="x", summary="Something new")
    agent = RealAgent(model=fake_model('{"issue_id": 99, "title": "Something new", "theme": "Other"}'), search=StubSearch(), http=httpx.Client(), sleep=lambda _s: None)
    assert agent.assign(item, [IssueRef(id=7, title="Other")]).issue_id is None


# ---------- configuration ----------

def test_building_the_agent_without_a_key_explains_what_to_do(session):
    with pytest.raises(NotConfigured) as caught:
        build_real_agent(session)
    assert "OpenRouter" in str(caught.value) and "Settings" in str(caught.value)


def test_a_run_without_a_key_fails_with_that_message(app, client):
    from issue_radar.agents.real import build_real_agent as factory

    app.state.agent_factory = factory
    client.post("/api/apps", json={"name": "Robinhood"})
    client.post("/api/runs")
    run = client.get("/api/runs").json()[0]
    detail = client.get(f"/api/runs/{run['id']}").json()
    assert detail["status"] == "failed"
    assert "OpenRouter" in detail["error"]


# ---------- the search tool the agent sees ----------

def test_search_tool_shows_the_publication_date_when_known():
    from issue_radar.agents.collector import make_search_tool

    hit = SearchHit(url="https://reddit.com/r/a", title="Stuck", text="body", published="2026-11-30")
    tool = make_search_tool(StubSearch(hits=[hit]), ["reddit.com"])
    assert "Published: 2026-11-30" in tool("robinhood")
    assert make_search_tool(StubSearch(), None)("x") == "No results."


# ---------- opt-in live check (spends free-tier requests; skipped unless a key is set) ----------

@pytest.mark.skipif(not __import__("os").environ.get("OPENROUTER_API_KEY"), reason="set OPENROUTER_API_KEY to run the live smoke test")
def test_live_smoke_one_app_one_source():
    import os

    import httpx as _httpx
    from langchain_openai import ChatOpenAI

    model = ChatOpenAI(model="nvidia/nemotron-3-ultra-550b-a55b:free", api_key=os.environ["OPENROUTER_API_KEY"],
                       base_url="https://openrouter.ai/api/v1", temperature=0.2, timeout=180, max_retries=0)
    agent = RealAgent(model=model, search=FallbackSearch(None, DuckDuckGoSearch()), http=_httpx.Client())
    items = agent.collect("Robinhood", "reddit")
    assert isinstance(items, list)
    assert all(item.url.startswith("http") and item.text for item in items)


def test_assign_raises_when_the_provider_fails_so_no_junk_cards_are_made():
    class Broken:
        def invoke(self, _prompt):
            raise RuntimeError("Error code: 401 - Missing Authentication header")

    item = RawComplaint(url="u", author="a", posted_at=datetime.now(timezone.utc), text="x", summary="Slow payout")
    agent = RealAgent(model=Broken(), search=StubSearch(), http=httpx.Client(), sleep=lambda _s: None)
    with pytest.raises(RuntimeError):
        agent.assign(item, [IssueRef(id=7, title="Other")])


def test_app_store_reads_every_page_in_every_store_the_app_is_in():
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if "search" in request.url.path:
            country = request.url.params["country"]
            name = {"us": "Sarwa: Invest & Trade", "ae": "Sarwa: Invest & Trade", "gb": "Some Other App"}.get(country)
            return httpx.Response(200, json={"results": [{"trackId": 7, "trackName": name}] if name else []})
        country = request.url.path.split("/")[1]
        page = int(request.url.path.split("page=")[1].split("/")[0])
        if page > 2:
            return httpx.Response(200, json={"feed": {}})  # past the last page
        review = {"im:rating": {"label": "2"}, "title": {"label": f"{country} {page}"}, "content": {"label": f"Problem in {country} page {page}"},
                  "author": {"name": {"label": f"{country}{page}"}}, "updated": {"label": "2026-12-06T10:00:00-07:00"},
                  "link": {"attributes": {"href": f"https://apps.apple.com/{country}/review/{page}"}}}
        return httpx.Response(200, json={"feed": {"entry": [review]}})

    items = fetch_app_store_complaints(httpx.Client(transport=httpx.MockTransport(handler)), "Sarwa")
    assert sorted(item.summary for item in items) == ["ae 1", "ae 2", "us 1", "us 2"]  # not gb: that is another app
    assert not any("/gb/rss" in url for url in asked)
    assert not any("page=4" in url for url in asked)  # stops at the first empty page


def test_a_slow_app_store_page_keeps_what_was_already_read():
    pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "search" in request.url.path:
            if request.url.params["country"] == "gb":
                raise httpx.ReadTimeout("The read operation timed out", request=request)
            return httpx.Response(200, json={"results": [{"trackId": 7, "trackName": "Wahed"}]})
        page = int(request.url.path.split("page=")[1].split("/")[0])
        pages.append(page)
        if page == 2:
            raise httpx.ReadTimeout("The read operation timed out", request=request)
        review = {"im:rating": {"label": "1"}, "title": {"label": "Stuck"}, "content": {"label": f"Withdrawal stuck {request.url.path}"},
                  "author": {"name": {"label": "a"}}, "updated": {"label": "2026-12-06T10:00:00-07:00"}}
        return httpx.Response(200, json={"feed": {"entry": [review]}})

    items = fetch_app_store_complaints(httpx.Client(transport=httpx.MockTransport(handler)), "Wahed", countries=("us", "gb"))
    assert len(items) == 1  # page 1 of the US store; page 2 timed out twice, the UK lookup timed out
    assert pages.count(2) == 2  # one retry
