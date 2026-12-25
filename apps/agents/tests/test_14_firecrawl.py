"""Firecrawl is the first search choice when its key is saved: it returns whole pages, not only snippets."""

from types import SimpleNamespace

from issue_radar import settings
from issue_radar.agents.real import build_real_agent
from issue_radar.agents.search import FirecrawlSearch, SearchHit


class FakeFirecrawl:
    def __init__(self, web):
        self.web, self.calls = web, []

    def search(self, query, **options):
        self.calls.append((query, options))
        return SimpleNamespace(web=self.web)


def page(url, markdown, title="Title", published=None):
    return SimpleNamespace(markdown=markdown, metadata=SimpleNamespace(url=url, source_url=None, title=title, published_time=published))


def test_firecrawl_returns_the_page_text_and_publish_date(monkeypatch):
    client = FakeFirecrawl([page("https://trustpilot.com/review/betterment", "Stuck withdrawal. " * 10, published="2026-11-30")])
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: client)
    hits = FirecrawlSearch("fc-key").search("betterment withdrawal", include_domains=["trustpilot.com"], max_results=5)
    assert hits[0].url == "https://trustpilot.com/review/betterment"
    assert hits[0].text.startswith("Stuck withdrawal.")
    assert hits[0].published == "2026-11-30"
    query, options = client.calls[0]
    assert options["include_domains"] == ["trustpilot.com"]
    assert options["limit"] == 5
    assert options["tbs"] == "qdr:y"  # the past year, like the other searches
    assert options["scrape_options"].formats == ["markdown"]


def test_firecrawl_keeps_plain_results_that_were_not_scraped(monkeypatch):
    plain = SimpleNamespace(url="https://reddit.com/r/x", title="T", description="A snippet")
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: FakeFirecrawl([plain]))
    assert FirecrawlSearch("fc-key").search("q") == [SearchHit(url="https://reddit.com/r/x", title="T", text="A snippet")]


def test_firecrawl_trims_long_pages(monkeypatch):
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: FakeFirecrawl([page("https://x.com", "a" * 20000)]))
    assert len(FirecrawlSearch("fc-key").search("q")[0].text) <= FirecrawlSearch.PAGE_CHARS


def test_the_firecrawl_key_is_a_secret_setting(client):
    assert client.get("/api/settings").json()["firecrawl_api_key"] == {"set": False, "last4": None}
    client.put("/api/settings", json={"firecrawl_api_key": "fc-1234abcd"})
    assert client.get("/api/settings").json()["firecrawl_api_key"] == {"set": True, "last4": "abcd"}


def test_the_search_uses_firecrawl_first_then_tavily_then_duckduckgo(session, monkeypatch):
    """Every search tool with a key is used. Those with limits come first; DuckDuckGo, which has none, is the last fallback."""
    settings.update(session, {"openrouter_api_key": "sk-or-1", "firecrawl_api_key": "fc-1", "tavily_api_key": "tvly-1"})
    client = FakeFirecrawl([page("https://x.com/a", "From Firecrawl")])
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: client)
    monkeypatch.setattr("issue_radar.agents.search.make_tavily", lambda key: (_ for _ in ()).throw(AssertionError("Tavily used first")))
    search = build_real_agent(session).search
    assert search.search("q")[0].text == "From Firecrawl"
    assert [tool.name for tool in search.tools] == ["Firecrawl", "Tavily", "DuckDuckGo"]


def test_firecrawl_pages_reach_the_sweep_in_full(monkeypatch):
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: FakeFirecrawl([page("https://x.com", "word " * 3000)]))
    hit = FirecrawlSearch("fc-key").search("q")[0]
    assert len(hit.raw) > FirecrawlSearch.PAGE_CHARS  # the sweep reads raw page text, cut into passages


def test_a_tool_that_keeps_failing_is_skipped_for_the_rest_of_the_run():
    from issue_radar.agents.search import SearchChain

    class Broken:
        name = "Firecrawl"

        def __init__(self):
            self.calls = 0

        def search(self, query, include_domains=None, max_results=8, when=None):
            self.calls += 1
            raise RuntimeError("Payment required: insufficient credits")

    class Works:
        name = "Tavily"

        def search(self, query, include_domains=None, max_results=8, when=None):
            return [SearchHit(url="https://x.com", title="T", text=query)]

    notes: list[str] = []
    broken = Broken()
    chain = SearchChain([broken, Works()], notes=notes)
    for n in range(5):
        assert chain.search(f"q{n}")[0].text == f"q{n}"
    assert broken.calls == 2  # given up after two failures in a row
    assert notes == [
        "Firecrawl stopped working (out of credits), so this run searched with Tavily instead. "
        "Add credits to Firecrawl, or remove its key in Settings to skip it."
    ]


def test_a_tool_that_finds_nothing_passes_the_search_on_without_being_dropped():
    from issue_radar.agents.search import SearchChain

    class Empty:
        name = "Firecrawl"

        def __init__(self):
            self.calls = 0

        def search(self, query, include_domains=None, max_results=8, when=None):
            self.calls += 1
            return []

    class Works:
        name = "DuckDuckGo"

        def search(self, query, include_domains=None, max_results=8, when=None):
            return [SearchHit(url="https://x.com", title="T", text="found")]

    empty = Empty()
    chain = SearchChain([empty, Works()], notes=[])
    chain.search("a")
    chain.search("b")
    chain.search("c")
    assert empty.calls == 3


def test_without_a_firecrawl_key_the_agent_falls_back_to_tavily(session, monkeypatch):
    settings.update(session, {"openrouter_api_key": "sk-or-1", "tavily_api_key": "tvly-1"})

    class Tavily:
        def search(self, query, **options):
            return {"results": [{"url": "https://x.com/t", "title": "T", "content": "From Tavily"}]}

    monkeypatch.setattr("issue_radar.agents.search.make_tavily", lambda key: Tavily())
    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: (_ for _ in ()).throw(AssertionError("no key, no Firecrawl")))
    assert build_real_agent(session).search.search("q")[0].text == "From Tavily"


def test_a_failing_firecrawl_falls_back_to_the_next_search(session, monkeypatch):
    settings.update(session, {"openrouter_api_key": "sk-or-1", "firecrawl_api_key": "fc-1"})

    class Broken:
        def search(self, query, **options):
            raise RuntimeError("402 Payment Required: out of credits")

    class Ddgs:
        def text(self, query, **options):
            return [{"href": "https://x.com/d", "title": "D", "body": "From DuckDuckGo"}]

    monkeypatch.setattr("issue_radar.agents.search.make_firecrawl", lambda key: Broken())
    monkeypatch.setattr("issue_radar.agents.search.make_ddgs", lambda: Ddgs())
    assert build_real_agent(session).search.search("q")[0].text == "From DuckDuckGo"


def test_a_switch_shared_by_several_chains_is_noted_once():
    from issue_radar.agents.search import SearchChain

    class Broke:
        name = "Firecrawl"

        def search(self, *_args, **_kwargs):
            raise RuntimeError("429 Too Many Requests")

    class Works:
        name = "Tavily"

        def search(self, *_args, **_kwargs):
            return []

    notes: list[str] = []
    for _app in range(3):  # one chain per app, all writing to the run's notes
        chain = SearchChain([Broke(), Works()], notes)
        chain.search("a")
        chain.search("b")
    assert notes == ["Firecrawl stopped working (rate-limited), so this run searched with Tavily instead."]
