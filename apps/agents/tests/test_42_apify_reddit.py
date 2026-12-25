"""Reddit through Apify: one actor run per app, only problem posts and comments about the app are kept."""

import json

import httpx
import pytest

from issue_radar.agents.apify_reddit import ApifyError, ApifyReddit, actor_input, as_items
from issue_radar.agents.real import RealAgent
from issue_radar.settings import Settings

RECORDS = [
    {"type": "post", "id": "p1", "title": "Wahed withdrawal stuck for 2 weeks", "selfText": "I asked support twice and nothing happened.",
     "author": "a", "createdAt": "2026-11-01T10:00:00.000Z", "permalink": "/r/islamicfinance/comments/p1/x/"},
    {"type": "comment", "id": "c1", "postId": "p1", "postTitle": "Wahed withdrawal stuck for 2 weeks", "body": "Same here, my money has been stuck for ten days and nobody answers.",
     "author": "b", "createdAt": "2026-11-02T10:00:00.000Z", "permalink": "/r/islamicfinance/comments/p1/x/c1/"},
    {"type": "comment", "id": "c2", "postId": "p1", "body": "[deleted]", "createdAt": "2026-11-02T11:00:00.000Z", "permalink": "/r/x/c2/"},
    {"type": "post", "id": "p2", "title": "Love my Betterment returns this year", "selfText": "Nothing to complain about.",
     "createdAt": "2026-11-03T10:00:00.000Z", "permalink": "/r/x/p2/"},
]


def test_the_search_asks_for_the_last_year_with_capped_comments():
    sent = actor_input("Wahed", ["Wahed Invest"])
    assert sent["searchQueries"] == ['"Wahed"'] and sent["timeFilter"] == "year" and sent["includeComments"] is True
    assert sent["filterKeywords"] == ["Wahed", "Wahed Invest"] and sent["maxPostsPerSource"] * sent["maxCommentsPerPost"] <= 300


def test_problem_posts_and_comments_under_them_are_kept_newest_first():
    items = as_items(RECORDS, "Wahed")
    assert [item.url for item in items] == ["https://www.reddit.com/r/islamicfinance/comments/p1/x/c1/", "https://www.reddit.com/r/islamicfinance/comments/p1/x/"]
    assert all(item.source == "reddit" for item in items)


def apify(statuses: list[str], records: list[dict], asked: list[str]):
    """A stand-in for Apify: the run reports each status in turn, then the dataset holds the records."""

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(f"{request.method} {request.url.path}")
        assert request.headers["Authorization"] == "Bearer tok"
        if request.url.path.endswith("/items"):
            return httpx.Response(200, json=records)
        if request.url.path.endswith("/abort"):
            return httpx.Response(200, json={"data": {"id": "run1", "status": "ABORTED"}})
        if request.method == "POST":
            asked.append(json.dumps(json.loads(request.content)))
        return httpx.Response(201, json={"data": {"id": "run1", "status": statuses.pop(0), "defaultDatasetId": "set1"}})

    return answer


def test_the_run_starts_waits_and_reads_the_dataset():
    asked: list[str] = []
    reddit = ApifyReddit("tok", httpx.Client(transport=httpx.MockTransport(apify(["RUNNING", "RUNNING", "SUCCEEDED"], RECORDS, asked))))
    assert len(reddit.collect("Wahed")) == 2
    assert asked[0] == "POST /v2/acts/automation-lab~reddit-scraper/runs" and '"searchQueries": ["\\"Wahed\\""]' in asked[1]
    assert asked[2:] == ["GET /v2/actor-runs/run1", "GET /v2/actor-runs/run1", "GET /v2/datasets/set1/items"]


def test_a_run_that_takes_too_long_is_stopped_and_what_it_found_is_kept(monkeypatch):
    monkeypatch.setattr("issue_radar.agents.apify_reddit.MAX_CHECKS", 2)
    asked: list[str] = []
    reddit = ApifyReddit("tok", httpx.Client(transport=httpx.MockTransport(apify(["RUNNING"] * 3, RECORDS, asked))))
    assert len(reddit.collect("Wahed")) == 2
    assert "POST /v2/actor-runs/run1/abort" in asked


def test_a_failed_run_with_nothing_found_says_so():
    reddit = ApifyReddit("tok", httpx.Client(transport=httpx.MockTransport(apify(["FAILED"], [], []))))
    with pytest.raises(ApifyError, match="ended as failed"):
        reddit.collect("Wahed")


@pytest.mark.parametrize("status,words", [(401, "token"), (402, "credit"), (500, "500")])
def test_apify_errors_say_what_happened(status, words):
    reddit = ApifyReddit("tok", httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(status, json={}))))
    with pytest.raises(ApifyError, match=words):
        reddit.collect("Wahed")


def test_reddit_is_a_source_only_with_a_token():
    assert "reddit" not in RealAgent(model=None, search=None, http=None).sources
    agent = RealAgent(model=None, search=None, http=None, apify_reddit=ApifyReddit("tok", httpx.Client()))
    assert agent.sources == ("app_store", "google_play", "web", "reddit")
    assert Settings().apify_api_token.get_secret_value() == ""
