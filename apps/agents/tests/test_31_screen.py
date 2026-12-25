"""Agent 2: screens the companies in SPUS for deals with or in Israel within the dates the user chose."""

import json
from datetime import date
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from issue_radar.agents.retry import DailyLimitReached
from issue_radar.agents.search import DuckDuckGoSearch, FirecrawlSearch, SearchChain, SearchHit, TavilySearch
from issue_radar.main import create_app
from issue_radar.models import ScreenCheck, ScreenFinding, ScreenRun
from issue_radar.screen import Holding, find_date, parse_holdings, run_screen, short_name

CSV = """Date,Account,StockTicker,CUSIP,SecurityName,Shares,Price,MarketValue,Weightings,NetAssets,SharesOutstanding,CreationUnits
12/09/2026,SPUS,AAPL,037833100,Apple Inc,1354976,354.05,479729252.8,14.61%,3284038700.0,61000000,2440.0
12/09/2026,SPUS,NVDA,67066G104,NVIDIA Corp,2246450,129.86,291723997.0,8.88%,3284038700.0,61000000,2440.0
12/09/2026,SPUS,Cash&Other,Cash&Other,Cash & Other,1,1,1000,0.05%,3284038700.0,61000000,2440.0
"""

WINDOW = (date(2024, 1, 1), date(2024, 12, 31))


class FakeScreener:
    """Canned holdings, search hits per company and AI replies per company."""

    def __init__(self, holdings, hits=None, replies=None, limit_after=None):
        self.list = holdings
        self.hits = hits or {}
        self.replies = replies or {}
        self.limit_after = limit_after
        self.asked: list[str] = []
        self.searched: list[tuple[str, object]] = []
        self.notes: list[str] = []
        self.list_data = {"companies": {}, "brands": {}}

    def public_list(self):
        return self.list_data

    def holdings(self):
        return self.list

    def search(self, query, include_domains=None, max_results=8, when=None):
        self.searched.append((query, when))
        return [hit for name, found in self.hits.items() if name in query for hit in found]

    def ask(self, prompt):
        if self.limit_after is not None and len(self.asked) >= self.limit_after:
            raise DailyLimitReached("per-day limit reached")
        self.asked.append(prompt)
        for name, reply in self.replies.items():
            if name in prompt:
                return reply
        return "[]"


def hit(url, title="T", text="Some news about Israel", published=""):
    return SearchHit(url=url, title=title, text=text, published=published)


def new_run(session, start=WINDOW[0], end=WINDOW[1]):
    run = ScreenRun(date_from=start, date_to=end)
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def test_the_holdings_file_gives_each_company_with_its_weight():
    assert parse_holdings(CSV) == [Holding("AAPL", "Apple Inc", 14.61), Holding("NVDA", "NVIDIA Corp", 8.88)]


def test_company_names_are_searched_without_their_legal_suffix():
    assert short_name("Apple Inc") == "Apple"
    assert short_name("NVIDIA Corp") == "NVIDIA"
    assert short_name("Alphabet Inc Class A") == "Alphabet"
    assert short_name("Procter & Gamble Co/The") == "Procter & Gamble"


def test_a_deal_is_dated_by_the_model_or_by_the_page():
    assert find_date("2024-03-05", "") == date(2024, 3, 5)
    assert find_date("2024-03", "") == date(2024, 3, 1)
    assert find_date("", "2024-07-09T10:00:00Z") == date(2024, 7, 9)
    assert find_date("2024", "") == date(2024, 1, 1)
    assert find_date("", "Wed, 24 Apr 2024 10:00:00 GMT") == date(2024, 4, 24)
    assert find_date("unknown", "") is None


def test_a_deal_known_only_by_its_month_or_year_counts_when_that_period_touches_the_dates(session):
    from issue_radar.screen import within

    window = (date(2024, 3, 15), date(2024, 12, 31))
    assert within(date(2024, 3, 1), window, "month")
    assert within(date(2024, 1, 1), window, "year")
    assert not within(date(2024, 3, 1), window, "day")
    assert not within(date(2023, 1, 1), window, "year")


def test_deals_inside_the_dates_are_kept_with_their_kind_and_source(session):
    screener = FakeScreener(
        [Holding("NVDA", "NVIDIA Corp", 8.88), Holding("AAPL", "Apple Inc", 14.61)],
        hits={"NVIDIA": [hit("https://news.example/nvidia-israel", "Nvidia expands Israel R&D"), hit("https://old.example/a")]},
        replies={"NVIDIA": json.dumps([
            {"n": 1, "kind": "operations", "date": "2024-05-02", "summary": "Opened a new R&D centre in Haifa."},
            {"n": 2, "kind": "israeli_company", "date": "2019-03-11", "summary": "Bought Mellanox."},  # before the dates
            {"n": 9, "kind": "operations", "date": "2024-05-02", "summary": "No such result."},
        ])},
    )
    run = new_run(session)
    run_screen(session, screener, run)
    findings = session.exec(select(ScreenFinding)).all()
    assert [(f.ticker, f.kind, f.deal_date, f.url) for f in findings] == [
        ("NVDA", "operations", date(2024, 5, 2), "https://news.example/nvidia-israel")
    ]
    assert run.status == "completed" and run.done == 2 and run.total == 2
    assert len(screener.asked) == 1  # Apple had no search results, so the model was not asked
    assert all(when == WINDOW for _query, when in screener.searched)
    assert "Haifa" not in screener.asked[0] and "Nvidia expands Israel R&D" in screener.asked[0]


def test_an_unknown_kind_is_dropped(session):
    screener = FakeScreener(
        [Holding("AAPL", "Apple Inc", 14.61)],
        hits={"Apple": [hit("https://x.example/a")]},
        replies={"Apple": '[{"n": 1, "kind": "rumour", "date": "2024-02-01", "summary": "?"}]'},
    )
    run_screen(session, screener, new_run(session))
    assert session.exec(select(ScreenFinding)).all() == []


def test_when_the_ai_runs_out_keywords_check_the_rest_and_the_next_screen_asks_the_ai(session):
    holdings = [Holding("AAPL", "Apple Inc", 14.61), Holding("NVDA", "NVIDIA Corp", 8.88)]
    nvidia = hit("https://n.example", title="NVIDIA opens new R&D center in Israel", text="NVIDIA opened a centre in Haifa.", published="2024-05-02")
    hits = {"Apple": [hit("https://a.example")], "NVIDIA": [nvidia]}
    replies = {"Apple": '[{"n": 1, "kind": "government_military", "date": "2024-06-01", "summary": "Cloud deal with the Ministry of Defense."}]'}
    first = new_run(session)
    run_screen(session, FakeScreener(holdings, hits, replies, limit_after=1), first)
    assert first.status == "completed" and first.done == 2
    assert "NVIDIA Corp was read with keyword rules" in first.note and "Run the screen again with the same dates" in first.note
    by_keywords = session.exec(select(ScreenFinding).where(ScreenFinding.run_id == first.id, ScreenFinding.ticker == "NVDA")).one()
    assert by_keywords.kind == "operations" and by_keywords.summary.startswith("Keyword match, not read by AI")

    second = new_run(session)
    screener = FakeScreener(holdings, hits, replies)
    run_screen(session, screener, second)
    assert second.status == "completed" and second.done == 2
    assert len(screener.asked) == 1  # only NVIDIA, which keywords checked: Apple was carried over
    carried = session.exec(select(ScreenFinding).where(ScreenFinding.run_id == second.id, ScreenFinding.ticker == "AAPL")).all()
    assert len(carried) == 1


def test_different_dates_screen_everything_again(session):
    holdings = [Holding("AAPL", "Apple Inc", 14.61)]
    run_screen(session, FakeScreener(holdings, {"Apple": [hit("https://a.example")]}), new_run(session))
    screener = FakeScreener(holdings, {"Apple": [hit("https://a.example")]})
    run_screen(session, screener, new_run(session, date(2023, 10, 1), date(2024, 6, 30)))
    assert len(screener.asked) == 1


def test_a_company_whose_search_fails_is_marked_and_the_rest_go_on(session):
    class Broken(FakeScreener):
        def search(self, query, include_domains=None, max_results=8, when=None):
            if "Apple" in query:
                raise RuntimeError("every search tool failed")
            return []

    run = new_run(session)
    run_screen(session, Broken([Holding("AAPL", "Apple Inc", 14.61), Holding("NVDA", "NVIDIA Corp", 8.88)]), run)
    checks = {c.ticker: c.status for c in session.exec(select(ScreenCheck)).all()}
    assert checks == {"AAPL": "failed", "NVDA": "done"}
    assert run.status == "completed" and "Couldn't search Apple Inc." in run.note


def test_stop_keeps_what_was_screened(session):
    run = new_run(session)
    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return calls["n"] > 1

    run_screen(session, FakeScreener([Holding("AAPL", "Apple Inc", 14.61), Holding("NVDA", "NVIDIA Corp", 8.88)]), run, should_stop=stop)
    assert run.status == "stopped" and run.done == 1


@pytest.fixture
def screen_client(tmp_path):
    from fastapi.testclient import TestClient

    screener = FakeScreener(
        [Holding("AAPL", "Apple Inc", 14.61)],
        hits={"Apple": [hit("https://a.example/deal", "Apple and Israel")]},
        replies={"Apple": '[{"n": 1, "kind": "israeli_company", "date": "2024-04-04", "summary": "Bought an Israeli camera startup."}]'},
    )
    app = create_app(f"sqlite:///{tmp_path / 'screen.db'}", screener_factory=lambda _session: screener)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


def test_the_api_starts_a_screen_and_shows_its_results(screen_client):
    started = screen_client.post("/api/screen/runs", json={"date_from": "2024-01-01", "date_to": "2024-12-31"})
    assert started.status_code == 202
    run_id = started.json()["id"]
    detail = screen_client.get(f"/api/screen/runs/{run_id}").json()
    assert detail["status"] == "completed" and detail["date_from"] == "2024-01-01"
    [company] = detail["companies"]
    assert company["ticker"] == "AAPL" and company["status"] == "done"
    assert company["findings"] == [{
        "kind": "israeli_company", "deal_date": "2024-04-04", "summary": "Bought an Israeli camera startup.",
        "url": "https://a.example/deal", "title": "Apple and Israel",
    }]
    assert screen_client.get("/api/screen/runs").json()[0]["with_findings"] == 1
    csv = screen_client.get(f"/api/screen/runs/{run_id}.csv")
    assert csv.headers["content-type"].startswith("text/csv")
    assert "AAPL,Apple Inc,israeli_company,2024-04-04" in csv.text


def test_the_dates_must_make_sense(screen_client):
    assert screen_client.post("/api/screen/runs", json={"date_from": "2024-12-31", "date_to": "2024-01-01"}).status_code == 422
    assert screen_client.post("/api/screen/runs", json={"date_from": "2024-01-01", "date_to": "2999-01-01"}).status_code == 422


def test_each_search_tool_is_given_the_dates(monkeypatch):
    sent = {}

    class Tavily:
        def search(self, query, **options):
            sent["tavily"] = options
            return {"results": []}

    class Firecrawl:
        def search(self, query, **options):
            sent["firecrawl"] = options
            return SimpleNamespace(web=[])

    class Ddgs:
        def news(self, query, **options):
            sent["ddg"] = (query, options)
            return []

    monkeypatch.setattr("issue_radar.agents.search.make_tavily", lambda key: Tavily())
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: Firecrawl())
    monkeypatch.setattr("issue_radar.agents.search.make_ddgs", lambda: Ddgs())
    chain = SearchChain([FirecrawlSearch("fc"), TavilySearch("tv"), DuckDuckGoSearch()])
    chain.search("Apple Israel", when=(date(2023, 10, 7), date(2024, 3, 31)))
    assert sent["firecrawl"]["tbs"] == "cdr:1,cd_min:10/7/2023,cd_max:3/31/2024"
    assert (sent["tavily"]["start_date"], sent["tavily"]["end_date"]) == ("2023-10-07", "2024-03-31")
    assert "time_range" not in sent["tavily"]
    assert sent["tavily"]["topic"] == "news"  # news comes with each article's date
    assert sent["ddg"][1]["timelimit"] is None  # DuckDuckGo only knows "past year": the dates are checked afterwards


# The TechForPalestine boycott dataset on GitHub: a public, undated list of companies with operations in Israel.
LIST = {
    "companies": {
        "nvidia": {"id": "nvidia", "name": "Nvidia", "status": "avoid",
                   "description": "Builds a supercomputer for Israel.[^1]\n\n[^1]: https://www.reuters.com/technology/nvidia-israel"},
        "adidas": {"id": "adidas", "name": "Adidas", "status": "avoid", "description": "Not in SPUS.[^1]\n\n[^1]: https://x.example"},
    },
    "brands": {
        "youtube": {"id": "youtube", "name": "YouTube", "reasons": ["operations_in_israel"],
                    "description": "Offices in Israel.[^1]\n\n[^1]: https://news.example/youtube", "stakeholders": [{"id": "google", "type": "owner"}]},
        "geforce": {"id": "geforce", "name": "GeForce", "reasons": ["operations_in_settlements"],
                    "description": "x", "stakeholders": [{"id": "nvidia", "type": "owner"}]},
    },
}


def test_spus_companies_on_the_public_list_are_found_by_name_or_by_their_brands():
    from issue_radar.screen import match_list

    holdings = [Holding("NVDA", "NVIDIA Corp", 8.88), Holding("GOOGL", "Alphabet Inc Class A", 4.7), Holding("AAPL", "Apple Inc", 14.6)]
    found = {listing.ticker: listing for listing in match_list(LIST, holdings)}
    assert set(found) == {"NVDA", "GOOGL"}  # Alphabet is listed through Google, its brand
    assert found["NVDA"].kinds == ["operations", "settlements"]
    assert found["NVDA"].links == ["https://www.reuters.com/technology/nvidia-israel"]
    assert found["NVDA"].url.endswith("/data/companies/nvidia.yaml")
    assert found["GOOGL"].kinds == ["operations"] and found["GOOGL"].links == ["https://news.example/youtube"]


def test_a_screen_keeps_the_listed_companies_whatever_the_news_says(session):
    screener = FakeScreener([Holding("NVDA", "NVIDIA Corp", 8.88), Holding("AAPL", "Apple Inc", 14.61)])
    screener.list_data = LIST
    run = new_run(session)
    run_screen(session, screener, run)
    from issue_radar.models import ScreenListing

    [listing] = session.exec(select(ScreenListing)).all()
    assert listing.ticker == "NVDA" and listing.run_id == run.id


def test_an_unreachable_list_does_not_stop_the_screen(session):
    class NoList(FakeScreener):
        def public_list(self):
            raise RuntimeError("GitHub is down")

    run = new_run(session)
    run_screen(session, NoList([Holding("AAPL", "Apple Inc", 14.61)]), run)
    assert run.status == "completed" and "Couldn't read the TechForPalestine list" in run.note


def test_the_api_shows_each_company_s_listing_next_to_its_deals(tmp_path):
    from fastapi.testclient import TestClient

    screener = FakeScreener([Holding("NVDA", "NVIDIA Corp", 8.88)])
    screener.list_data = LIST
    app = create_app(f"sqlite:///{tmp_path / 'listed.db'}", screener_factory=lambda _session: screener)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        run_id = client.post("/api/screen/runs", json={"date_from": "2024-01-01", "date_to": "2024-12-31"}).json()["id"]
        [company] = client.get(f"/api/screen/runs/{run_id}").json()["companies"]
        assert company["listings"] == [{
            "source": "TechForPalestine boycott dataset", "kinds": ["operations", "settlements"],
            "links": ["https://www.reuters.com/technology/nvidia-israel"], "url": company["listings"][0]["url"],
        }]
        assert client.get("/api/screen/runs").json()[0]["listed"] == 1
        assert "Listed in the TechForPalestine boycott dataset (undated)" in client.get(f"/api/screen/runs/{run_id}.csv").text


def test_results_that_never_name_israel_are_not_sent_to_the_ai(session):
    holdings = [Holding("AAPL", "Apple Inc", 14.61)]
    unrelated = hit("https://a.example", title="Apple earnings beat estimates", text="Revenue rose in Europe and Asia.")
    screener = FakeScreener(holdings, {"Apple": [unrelated]}, {})
    run_screen(session, screener, new_run(session))
    assert screener.asked == []
