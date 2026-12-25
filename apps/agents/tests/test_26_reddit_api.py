"""Reddit through its official API: threads that name the app, and the comments in them, not just search snippets."""

import httpx

from issue_radar.agents.reddit import MARKET_QUERIES, RedditClient, collect_market, collect_reddit, looks_like_a_problem

NOW = 1796774400  # 2026-12-09


def post(pid: str, title: str, body: str = "", sub: str = "investing", comments: int = 3) -> dict:
    return {"kind": "t3", "data": {
        "id": pid, "title": title, "selftext": body, "subreddit": sub, "author": "op", "created_utc": NOW - 3600,
        "permalink": f"/r/{sub}/comments/{pid}/x/", "num_comments": comments,
    }}


def comment(cid: str, body: str, replies: list | None = None) -> dict:
    return {"kind": "t1", "data": {
        "id": cid, "body": body, "author": f"user_{cid}", "created_utc": NOW - 60,
        "permalink": f"/r/investing/comments/p1/x/{cid}/", "replies": {"kind": "Listing", "data": {"children": replies or []}} if replies else "",
    }}


class FakeReddit:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.posts = [
            post("p1", "Betterment withdrawal stuck for 9 days", "Still waiting on my money"),
            post("p2", "Which robo advisor do you like?", "Just curious"),
            post("p3", "Totally unrelated thread about cooking", sub="cooking"),
        ]
        self.threads = {
            "p1": [comment("c1", "Same here, Betterment support never answers and my transfer is still pending.",
                           [comment("c2", "Mine took two weeks, terrible experience with the withdrawal.")]),
                   comment("c3", "lol"),
                   {"kind": "more", "data": {"children": ["c9"]}}],
            "p2": [comment("c4", "Betterment's fee is too high and the app keeps logging me out."),
                   comment("c5", "I like Wealthfront, works great for me.")],
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/api/v1/access_token":
            return httpx.Response(200, json={"access_token": "token", "expires_in": 3600})
        assert request.headers["Authorization"] == "Bearer token"
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"data": {"children": self.posts, "after": None}})
        pid = request.url.path.split("/comments/")[1].strip("/")
        return httpx.Response(200, json=[{"data": {"children": [p for p in self.posts if p["data"]["id"] == pid]}},
                                         {"data": {"children": self.threads.get(pid, [])}}])


def client(fake: FakeReddit) -> RedditClient:
    return RedditClient("id", "secret", http=httpx.Client(transport=httpx.MockTransport(fake)))


def test_it_signs_in_with_the_app_credentials_once():
    fake = FakeReddit()
    reddit = client(fake)
    collect_reddit(reddit, "Betterment")
    token_calls = [r for r in fake.requests if r.url.path == "/api/v1/access_token"]
    assert len(token_calls) == 1
    assert token_calls[0].headers["Authorization"].startswith("Basic ")
    assert b"grant_type=client_credentials" in token_calls[0].content


def test_it_keeps_problem_posts_and_comments_that_concern_the_app():
    items = collect_reddit(client(FakeReddit()), "Betterment")
    texts = [item.text for item in items]
    assert any("withdrawal stuck for 9 days" in text for text in texts)  # the post itself
    assert any("support never answers" in text for text in texts)  # a comment
    assert any("took two weeks" in text for text in texts)  # a reply to a comment
    assert any("fee is too high" in text for text in texts)  # a comment naming the app in a general thread
    assert not any(text == "lol" for text in texts)
    assert not any("Wealthfront, works great" in text for text in texts)  # praise of another app
    assert not any("cooking" in text for text in texts)
    reply = next(item for item in items if "took two weeks" in item.text)
    assert reply.url == "https://www.reddit.com/r/investing/comments/p1/x/c2/"
    assert reply.author == "user_c2"


def test_market_wide_search_files_complaints_under_the_app_they_name():
    found = collect_market(client(FakeReddit()), ["Betterment", "Wealthfront"])
    assert len(MARKET_QUERIES) >= 3
    assert all(app in ("Betterment", "Wealthfront") for app, _item in found)
    assert any(app == "Betterment" and "fee is too high" in item.text for app, item in found)


def test_the_problem_filter():
    assert looks_like_a_problem("My withdrawal has been pending for a week")
    assert looks_like_a_problem("They charged me a fee I never agreed to")
    assert not looks_like_a_problem("Great app, love it")
    assert not looks_like_a_problem("lol")


# Wiring: the run uses the API when Reddit credentials are saved.

from datetime import datetime, timezone  # noqa: E402

from sqlmodel import select  # noqa: E402

from issue_radar.agents import RawComplaint  # noqa: E402
from issue_radar.agents import real  # noqa: E402
from issue_radar.agents.fake import FakeAgent  # noqa: E402
from issue_radar.agents.real import RealAgent, build_real_agent  # noqa: E402
from issue_radar.models import Complaint, SourceResult, TrackedApp  # noqa: E402
from issue_radar.pipeline import MARKET, run_collection  # noqa: E402
from issue_radar.settings import update  # noqa: E402

ITEM = RawComplaint(url="https://www.reddit.com/r/x/comments/1/", author="u", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
                    text="Wealthfront froze my withdrawal", summary="Frozen withdrawal", source="reddit")


def test_with_reddit_credentials_the_web_step_adds_whole_threads(monkeypatch):
    monkeypatch.setattr(real, "sweep_app", lambda search, app_name, *_args, **_kwargs: [])
    monkeypatch.setattr(real, "collect_reddit", lambda reddit, app_name, *_args: [ITEM])
    with_reddit = RealAgent(model=None, search=None, http=None, sleep=lambda _s: None, reddit=client(FakeReddit()))
    assert with_reddit.collect("Wealthfront", "web") == [ITEM]
    without = RealAgent(model=None, search=None, http=None, sleep=lambda _s: None)
    assert without.collect("Wealthfront", "web") == []


def test_saved_credentials_give_the_agent_a_reddit_client(session):
    update(session, {"openrouter_api_key": "sk-or-test"})
    assert build_real_agent(session).reddit is None
    update(session, {"reddit_client_id": "abc", "reddit_client_secret": "xyz"})
    assert build_real_agent(session).reddit is not None


class MarketAgent(FakeAgent):
    searches_market = True

    def collect_market(self, apps):
        assert apps == ["Betterment", "Wealthfront"]
        return [("Wealthfront", ITEM), ("Nobody", ITEM)]


def test_the_run_files_market_wide_finds_under_the_app_they_name(client, session):
    for name in ("Betterment", "Wealthfront"):
        client.post("/api/apps", json={"name": name})
    run = run_collection(session, MarketAgent({}))
    stored = session.exec(select(Complaint)).all()
    wealthfront = session.exec(select(TrackedApp).where(TrackedApp.name == "Wealthfront")).one()
    assert [(c.app_id, c.source) for c in stored] == [(wealthfront.id, "reddit")]
    market = session.exec(select(SourceResult).where(SourceResult.run_id == run.id, SourceResult.app_name == MARKET)).one()
    assert (market.status, market.count) == ("ok", 1)


def test_the_reddit_secret_is_masked_like_the_other_keys(client):
    client.put("/api/settings", json={"reddit_client_id": "app-id-0001", "reddit_client_secret": "rd-hidden-9876"})
    data = client.get("/api/settings").json()
    assert data["reddit_client_secret"] == {"set": True, "last4": "9876"}
    assert "rd-hidden" not in client.get("/api/settings").text
