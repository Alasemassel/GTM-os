"""The direct sweep: fixed searches per app and across the market, read in passages, no agents deciding what to search."""

import httpx

from issue_radar.agents.search import SearchHit
from issue_radar.agents.sweep import APP_QUERIES, MARKET_QUERIES, passages, source_of, sweep_app, sweep_market
from issue_radar.agents.youtube import YouTubeClient, YouTubeRefused, collect_youtube, youtube_market

THREAD = """Betterment withdrawal taking forever

Posted by u/someone

I asked for a withdrawal from Betterment on Monday and it is still pending a week later. Support keeps saying wait.

Same thing happened to me, Betterment held my transfer for 9 days and nobody answered my emails.

Honestly I love the app, the goals feature is great.

lol

Wealthfront has been very smooth for me."""


class FakeSearch:
    def __init__(self, hits: dict[str, list[SearchHit]] | None = None):
        self.queries: list[str] = []
        self.hits = hits or {}

    def search(self, query, include_domains=None, max_results=8):
        self.queries.append(query)
        return self.hits.get(query, [])


def test_every_app_gets_the_fixed_searches():
    search = FakeSearch()
    sweep_app(search, "Sarwa")
    assert search.queries == [template.format(app="Sarwa") for template in APP_QUERIES]
    assert "Sarwa review" in search.queries and "my experience with Sarwa" in search.queries


def test_a_page_is_read_in_passages_and_only_problems_about_the_app_are_kept():
    hit = SearchHit(url="https://www.reddit.com/r/Betterment/comments/1/x/", title="Betterment withdrawal taking forever", text="", raw=THREAD)
    items = sweep_app(FakeSearch({"Betterment review": [hit]}), "Betterment")
    texts = [item.text for item in items]
    assert any("still pending a week later" in text for text in texts)
    assert any("held my transfer for 9 days" in text for text in texts)
    assert not any("goals feature is great" in text for text in texts)
    assert not any(text == "lol" for text in texts)
    assert all(item.source == "reddit" for item in items)
    assert all(item.url == hit.url for item in items)


def test_a_snippet_counts_when_there_is_no_page_text():
    hit = SearchHit(url="https://www.quora.com/q/1", title="Is Sarwa safe?", text="I had a problem withdrawing from Sarwa, it took weeks.")
    items = sweep_app(FakeSearch({"Sarwa review": [hit]}), "Sarwa")
    assert [(item.source, item.text) for item in items] == [("quora", "I had a problem withdrawing from Sarwa, it took weeks.")]


def test_the_same_passage_found_twice_is_kept_once():
    hit = SearchHit(url="https://x.com/a", title="Sarwa", text="Sarwa charged me a hidden fee on every deposit.")
    items = sweep_app(FakeSearch({q.format(app="Sarwa"): [hit] for q in APP_QUERIES}), "Sarwa")
    assert len(items) == 1


def test_market_searches_file_passages_under_the_app_they_name():
    hit = SearchHit(url="https://www.reddit.com/r/investing/1", title="Worst robo advisor?", text="", raw=THREAD)
    found = sweep_market(FakeSearch({MARKET_QUERIES[0]: [hit]}), ["Betterment", "Wealthfront"])
    assert {app for app, _item in found} == {"Betterment"}  # the Wealthfront line is praise, not a problem
    assert len(found) == 3  # the title and the two replies about Betterment


def test_sources_are_named_from_the_site():
    assert source_of("https://www.reddit.com/r/x") == "reddit"
    assert source_of("https://www.quora.com/x") == "quora"
    assert source_of("https://uk.trustpilot.com/review/x") == "review_sites"
    assert source_of("https://www.youtube.com/watch?v=1") == "youtube"
    assert source_of("https://someblog.com/post") == "web"


def test_long_pages_are_cut_into_short_passages():
    page = "\n\n".join(f"Betterment problem number {n}: the withdrawal was stuck again and support never answered." for n in range(40))
    assert len(passages(page)) <= 15


# ---------- YouTube, through the official Data API ----------

def youtube_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.params["key"] == "yt-key"
    if request.url.path.endswith("/search"):
        return httpx.Response(200, json={"items": [{"id": {"videoId": "v1"}, "snippet": {"title": "Betterment review after 3 years"}}]})
    assert request.url.params["videoId"] == "v1"
    thread = lambda cid, text: {"id": cid, "snippet": {"topLevelComment": {"snippet": {  # noqa: E731
        "textOriginal": text, "authorDisplayName": f"@{cid}", "publishedAt": "2026-11-30T10:00:00Z"}}}}
    return httpx.Response(200, json={"items": [
        thread("c1", "I left Betterment because the fees kept going up and support never answered."),
        thread("c2", "Great video, thanks!"),
    ]})


def youtube() -> YouTubeClient:
    return YouTubeClient("yt-key", http=httpx.Client(transport=httpx.MockTransport(youtube_handler)))


def test_youtube_comments_on_videos_about_the_app():
    items = collect_youtube(youtube(), "Betterment")
    assert [item.text for item in items] == ["I left Betterment because the fees kept going up and support never answered."]
    item = items[0]
    assert item.url == "https://www.youtube.com/watch?v=v1&lc=c1"
    assert item.author == "@c1" and item.source == "youtube"


def test_youtube_market_files_comments_under_the_app_they_name():
    found = youtube_market(youtube(), ["Betterment", "Wealthfront"])
    assert [app for app, _item in found] == ["Betterment"]


def test_a_refused_youtube_key_says_what_to_do():
    refuse = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})))
    try:
        collect_youtube(YouTubeClient("yt-key", http=refuse), "Betterment")
        raise AssertionError("expected YouTubeRefused")
    except YouTubeRefused as error:
        assert "quota" in str(error).lower()
