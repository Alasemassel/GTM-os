"""The Costs card: every outside API call is counted by day, and priced from what is known or the unit price set."""

from datetime import date
from types import SimpleNamespace

from issue_radar import usage
from issue_radar.agents.apify_reddit import run_cost
from issue_radar.agents.claude import Meter
from issue_radar.agents.search import FirecrawlSearch, TavilySearch, firecrawl_credits
from issue_radar.agents.youtube import YouTubeClient


def api_row(report: dict, api: str) -> dict:
    return next(item for item in report["apis"] if item["id"] == api)


def test_every_api_is_listed_with_its_prices(client):
    report = client.get("/api/costs").json()
    assert [item["id"] for item in report["apis"]] == ["anthropic", "openrouter", "groq", "firecrawl", "tavily", "apify", "youtube", "search_console"]
    assert api_row(report, "tavily")["unit_price"] == 0.008
    assert api_row(report, "youtube")["allowance"] == 10000 and api_row(report, "youtube")["period"] == "day"
    assert report["month_spend"] == 0 and report["counting_since"] is None
    assert len(report["daily"]) == 30
    assert api_row(report, "anthropic")["key_setting"] == "anthropic_api_key"  # the setting's name, so Settings can match it


def test_the_report_never_shows_a_saved_key(client):
    client.put("/api/settings", json={"anthropic_api_key": "sk-ant-secret-5678"})
    response = client.get("/api/costs")
    assert api_row(response.json(), "anthropic")["connected"] is True
    assert "secret-5678" not in response.text and "5678" not in response.text


def test_calls_are_summed_per_day_and_api(app, client):
    usage.record("tavily", 1)
    usage.record("tavily", 1)
    usage.record("search_console", 1, cost=0.0)
    report = client.get("/api/costs").json()
    tavily = api_row(report, "tavily")
    assert tavily["month"]["calls"] == 2 and tavily["month"]["units"] == 2
    assert tavily["month"]["spend"] == 0.016  # unpriced credits at the default $0.008
    assert tavily["allowance_used"] == 2
    assert api_row(report, "search_console")["month"]["spend"] == 0
    assert report["month_spend"] == 0.016
    assert report["counting_since"] == usage.today()


def test_a_known_cost_is_kept_and_unknown_token_prices_make_the_total_partial(app, client):
    usage.record("anthropic", 1500, cost=0.25)
    usage.record("groq", 900)  # Groq lists no prices
    report = client.get("/api/costs").json()
    assert api_row(report, "anthropic")["month"]["spend"] == 0.25
    assert api_row(report, "groq")["month"]["spend"] is None
    assert report["month_spend"] == 0.25 and report["month_spend_partial"] is True


def test_a_unit_price_can_be_set_and_reset(app, client):
    usage.record("firecrawl", 100)
    assert api_row(client.get("/api/costs").json(), "firecrawl")["month"]["spend"] == 0.32
    changed = client.patch("/api/costs/prices", json={"api": "firecrawl", "unit_price": 0.00083})
    assert changed.status_code == 200
    assert api_row(changed.json(), "firecrawl")["month"]["spend"] == 0.083
    reset = client.patch("/api/costs/prices", json={"api": "firecrawl", "unit_price": None}).json()
    assert api_row(reset, "firecrawl")["unit_price"] == 0.0032


def test_only_plan_dependent_prices_can_be_changed(client):
    assert client.patch("/api/costs/prices", json={"api": "anthropic", "unit_price": 1}).status_code == 422
    assert client.patch("/api/costs/prices", json={"api": "tavily", "unit_price": 50}).status_code == 422


def test_other_months_are_left_out_of_this_month(app, session):
    usage.record("tavily", 5, day="2026-11-10")  # before the chart's 30 days, which start on Nov 20
    usage.record("tavily", 4, day="2026-11-30")  # on the chart, but last month
    usage.record("tavily", 2, day="2026-12-01")
    report = usage.report(session, on=date(2026, 12, 19))
    assert api_row(report, "tavily")["month"]["units"] == 2
    assert round(sum(day["spend"] for day in report["daily"]), 4) == 0.048


def test_daily_allowances_count_today_only(app, session):
    usage.record("youtube", 100, cost=0.0, day="2026-12-18")
    usage.record("youtube", 3, cost=0.0, day="2026-12-19")
    assert api_row(usage.report(session, on=date(2026, 12, 19)), "youtube")["allowance_used"] == 3


def test_nothing_is_counted_without_a_database(monkeypatch):
    monkeypatch.setattr(usage, "_engine", None)
    usage.record("tavily", 1)  # no error


# Where calls are counted


def test_claude_tokens_are_counted_at_the_model_price(app, session):
    meter = Meter(model="claude-haiku-5-5")
    meter.add(1_000_000, 0, 0, 1_000_000)
    anthropic = api_row(usage.report(session), "anthropic")
    assert anthropic["month"]["units"] == 2_000_000
    assert anthropic["month"]["spend"] == 0.6  # $0.10 in + $0.50 out


def test_a_meter_with_no_model_counts_nothing(app, session):
    Meter().add(10, 0, 0, 10)
    assert api_row(usage.report(session), "anthropic")["month"]["calls"] == 0


def test_free_openrouter_models_cost_nothing(app, session):
    usage.record_tokens("openrouter", "nvidia/nemotron:free", 500, 500)
    assert api_row(usage.report(session), "openrouter")["month"]["spend"] == 0


def test_firecrawl_credits_follow_its_billing():
    assert firecrawl_credits(0, 0) == 2
    assert firecrawl_credits(8, 8) == 10
    assert firecrawl_credits(11, 3) == 7


def test_searches_count_their_credits(app, session, monkeypatch):
    page = SimpleNamespace(markdown="text", metadata=SimpleNamespace(url="https://a.com", source_url=None, title="A", published_time=None))
    plain = SimpleNamespace(url="https://b.com", title="B", description="snippet")
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: SimpleNamespace(search=lambda query, **o: SimpleNamespace(web=[page, plain])))
    monkeypatch.setattr("issue_radar.agents.search.make_tavily", lambda key: SimpleNamespace(search=lambda query, **o: {"results": []}))
    FirecrawlSearch("fc").search("ai agent builder")
    TavilySearch("tv").search("ai agent builder")
    report = usage.report(session)
    assert api_row(report, "firecrawl")["month"]["units"] == 3  # 2 for the search, 1 page read
    assert api_row(report, "tavily")["month"]["units"] == 1


def test_youtube_searches_use_100_quota_units(app, session):
    class Http:
        def get(self, url, params):
            return SimpleNamespace(status_code=200, content=b"{}", json=lambda: {"items": []}, raise_for_status=lambda: None)

    client = YouTubeClient("key", http=Http())
    client.get("search", {})
    client.get("commentThreads", {})
    assert api_row(usage.report(session), "youtube")["month"]["units"] == 101


def test_an_apify_run_reports_its_own_cost():
    run = {
        "usageTotalUsd": 0.01,
        "chargedEventCounts": {"result": 120},
        "pricingInfo": {"pricingPerEvent": {"actorChargeEvents": {"result": {"eventPriceUsd": 0.002}}}},
    }
    assert run_cost(run) == 0.01  # Apify's total already includes the charged events
    assert run_cost({key: value for key, value in run.items() if key != "usageTotalUsd"}) == 0.24  # no total: the events
    assert run_cost({"status": "SUCCEEDED"}) is None
