"""The direct sweep: fixed searches per app and across the market, read in passages, no agents deciding what to search."""

import httpx

from issue_radar.agents.search import SearchHit
from issue_radar.agents.sweep import APP_QUERIES, MARKET_QUERIES, passages, source_of, sweep_app, sweep_market
from issue_radar.agents.youtube import YouTubeClient, YouTubeRefused, collect_youtube, youtube_market

THREAD = """Zapier zap taking forever to run

Posted by u/someone

I set up a zap in Zapier on Monday and it is still failing a week later. Support keeps saying wait.

Same thing happened to me, Zapier held my workflow for 9 days and nobody answered my emails.

Honestly I love the app, the templates feature is great.

lol

n8n has been very smooth for me."""


class FakeSearch:
    def __init__(self, hits: dict[str, list[SearchHit]] | None = None):
        self.queries: list[str] = []
        self.hits = hits or {}

    def search(self, query, include_domains=None, max_results=8):
        self.queries.append(query)
        return self.hits.get(query, [])


def test_every_app_gets_the_fixed_searches():
    search = FakeSearch()
    sweep_app(search, "Gumloop")
    assert search.queries == [template.format(app="Gumloop") for template in APP_QUERIES]
    assert "Gumloop review" in search.queries and "my experience with Gumloop" in search.queries


def test_a_page_is_read_in_passages_and_only_problems_about_the_app_are_kept():
    hit = SearchHit(url="https://www.reddit.com/r/zapier/comments/1/x/", title="Zapier zap taking forever to run", text="", raw=THREAD)
    items = sweep_app(FakeSearch({"Zapier review": [hit]}), "Zapier")
    texts = [item.text for item in items]
    assert any("still failing a week later" in text for text in texts)
    assert any("held my workflow for 9 days" in text for text in texts)
    assert not any("templates feature is great" in text for text in texts)
    assert not any(text == "lol" for text in texts)
    assert all(item.source == "reddit" for item in items)
    assert all(item.url == hit.url for item in items)


def test_a_snippet_counts_when_there_is_no_page_text():
    hit = SearchHit(url="https://www.quora.com/q/1", title="Is Gumloop reliable?", text="I had a problem with credits in Gumloop, it took weeks.")
    items = sweep_app(FakeSearch({"Gumloop review": [hit]}), "Gumloop")
    assert [(item.source, item.text) for item in items] == [("quora", "I had a problem with credits in Gumloop, it took weeks.")]


def test_the_same_passage_found_twice_is_kept_once():
    hit = SearchHit(url="https://x.com/a", title="Gumloop", text="Gumloop charged me hidden credits on every run.")
    items = sweep_app(FakeSearch({q.format(app="Gumloop"): [hit] for q in APP_QUERIES}), "Gumloop")
    assert len(items) == 1


def test_market_searches_file_passages_under_the_app_they_name():
    hit = SearchHit(url="https://www.reddit.com/r/automation/1", title="Worst automation tool?", text="", raw=THREAD)
    found = sweep_market(FakeSearch({MARKET_QUERIES[0]: [hit]}), ["Zapier", "n8n"])
    assert {app for app, _item in found} == {"Zapier"}  # the n8n line is praise, not a problem
    assert len(found) == 3  # the title and the two replies about Zapier


def test_sources_are_named_from_the_site():
    assert source_of("https://www.reddit.com/r/x") == "reddit"
    assert source_of("https://www.quora.com/x") == "quora"
    assert source_of("https://uk.trustpilot.com/review/x") == "review_sites"
    assert source_of("https://www.youtube.com/watch?v=1") == "youtube"
    assert source_of("https://someblog.com/post") == "web"


def test_long_pages_are_cut_into_short_passages():
    page = "\n\n".join(f"Zapier problem number {n}: the zap was stuck again and support never answered." for n in range(40))
    assert len(passages(page)) <= 15


# ---------- YouTube, through the official Data API ----------

def youtube_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.params["key"] == "yt-key"
    if request.url.path.endswith("/search"):
        return httpx.Response(200, json={"items": [{"id": {"videoId": "v1"}, "snippet": {"title": "Zapier review after 3 years"}}]})
    assert request.url.params["videoId"] == "v1"
    thread = lambda cid, text: {"id": cid, "snippet": {"topLevelComment": {"snippet": {  # noqa: E731
        "textOriginal": text, "authorDisplayName": f"@{cid}", "publishedAt": "2026-11-30T10:00:00Z"}}}}
    return httpx.Response(200, json={"items": [
        thread("c1", "I left Zapier because the prices kept going up and support never answered."),
        thread("c2", "Great video, thanks!"),
    ]})


def youtube() -> YouTubeClient:
    return YouTubeClient("yt-key", http=httpx.Client(transport=httpx.MockTransport(youtube_handler)))


def test_youtube_comments_on_videos_about_the_app():
    items = collect_youtube(youtube(), "Zapier")
    assert [item.text for item in items] == ["I left Zapier because the prices kept going up and support never answered."]
    item = items[0]
    assert item.url == "https://www.youtube.com/watch?v=v1&lc=c1"
    assert item.author == "@c1" and item.source == "youtube"


def test_youtube_market_files_comments_under_the_app_they_name():
    found = youtube_market(youtube(), ["Zapier", "n8n"])
    assert [app for app, _item in found] == ["Zapier"]


def test_a_refused_youtube_key_says_what_to_do():
    refuse = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})))
    try:
        collect_youtube(YouTubeClient("yt-key", http=refuse), "Zapier")
        raise AssertionError("expected YouTubeRefused")
    except YouTubeRefused as error:
        assert "quota" in str(error).lower()
