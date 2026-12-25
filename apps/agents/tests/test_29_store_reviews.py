"""Store reviews, after github.com/AmineMerad/competitor-reviews: pinned store IDs, Apple and Google Play, every review kept
with its rating (edits picked up), rating stats, a CSV export and a digest per competitor."""

import csv
import io
from datetime import datetime, timedelta, timezone

import httpx
from sqlmodel import select

from issue_radar.agents import RawComplaint
from issue_radar.agents.fake import FakeAgent
from issue_radar.main import create_app
from issue_radar.models import Complaint, Digest, StoreReview, TrackedApp
from issue_radar.pipeline import run_collection
from issue_radar.stores import KNOWN_STORE_IDS, StoreReader, find_android_package, parse_ios, rating_stats, store_ids

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def ios_entry(review_id: str, rating: int, text: str, days_ago: int = 1, votes: int = 0) -> dict:
    return {
        "id": {"label": review_id}, "im:rating": {"label": str(rating)}, "title": {"label": f"Title {review_id}"},
        "content": {"label": text}, "author": {"name": {"label": f"user{review_id}"}}, "im:version": {"label": "5.2"},
        "im:voteSum": {"label": str(votes)}, "updated": {"label": (NOW - timedelta(days=days_ago)).isoformat()},
        "link": {"attributes": {"href": "https://apps.apple.com/us/app/zapier/id1234567890"}},
    }


def play_item(review_id: str, score: int, text: str, days_ago: int = 1, reply: str | None = None) -> dict:
    return {"reviewId": review_id, "score": score, "content": text, "userName": "someone", "reviewCreatedVersion": "3.1",
            "at": (NOW - timedelta(days=days_ago)).replace(tzinfo=None), "thumbsUpCount": 4, "replyContent": reply}


class FakePlay:
    """Stands in for google-play-scraper: `reviews` pages through, `search` finds apps."""

    def __init__(self, items: list[dict], hits: list[dict] | None = None):
        self.items, self.hits, self.calls = items, hits or [], []

    def reviews(self, package, lang, country, sort, count, continuation_token=None):
        self.calls.append((package, country))
        start = continuation_token or 0
        batch = self.items[start : start + count]
        return batch, (start + count if start + count < len(self.items) else None)

    def search(self, query, lang="en", country="us", n_hits=5):
        return self.hits


def apple(feed: dict[str, list[dict]]):
    """Apple's feed: page 1 per country from `feed`, every later page empty. Search finds no app (IDs come pinned)."""
    def handler(request: httpx.Request) -> httpx.Response:
        if "search" in request.url.path:
            return httpx.Response(200, json={"results": []})
        country = request.url.path.split("/")[1]
        page = int(request.url.path.split("page=")[1].split("/")[0])
        return httpx.Response(200, json={"feed": {"entry": feed.get(country, []) if page == 1 else []}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def reader(feed=None, play=None) -> StoreReader:
    return StoreReader(apple(feed or {}), play=play or FakePlay([]), sleep=lambda _s: None, ios_countries=("us", "ae"), android_countries=("us",))


def zapier(session) -> TrackedApp:
    """A competitor with its store IDs pinned: none come known, so a test sets them as Settings would."""
    app = TrackedApp(name="Zapier", name_key="zapier", ios_id="1234567890", android_package="com.zapier.mobile")
    session.add(app)
    session.commit()
    session.refresh(app)
    return app


def test_an_app_with_no_store_listing_is_skipped(session):
    assert KNOWN_STORE_IDS == {}  # Hyko's competitors are mostly web products
    app = TrackedApp(name="Relevance AI", name_key="relevance ai")
    session.add(app)
    session.commit()
    play = FakePlay([play_item("p1", 1, "Not this app")], hits=[{"appId": "com.relevance.other", "title": "Relevant News"}])
    stores = reader(play=play)
    assert stores.sync(session, app, "app_store") == [] and stores.sync(session, app, "google_play") == []
    assert (app.ios_id, app.android_package, play.calls) == ("", "", [])
    assert store_ids(app) == {"app_store": "", "google_play": ""}


def test_apple_entries_keep_id_rating_version_and_votes():
    rows = parse_ios([{"im:name": {"label": "Zapier"}}, ios_entry("r1", 2, "Stuck", votes=3)], country="us")
    assert len(rows) == 1  # the app's own entry has no rating
    assert (rows[0].review_id, rows[0].rating, rows[0].app_version, rows[0].thumbs_up) == ("r1", 2, "5.2", 3)
    assert parse_ios(ios_entry("r2", 5, "Great"), country="us")[0].review_id == "r2"  # a one-review feed is a dict


def test_every_review_is_stored_and_low_ones_come_back_as_complaints(session):
    app = zapier(session)
    feed = {"us": [ios_entry("r1", 1, "Zap failed for a week"), ios_entry("r2", 5, "Love it")], "ae": [ios_entry("r1", 1, "Zap failed for a week")]}
    play = FakePlay([play_item("p1", 2, "Login keeps failing", reply="Sorry, write to support"), play_item("p2", 4, "Fine")])
    stores = reader(feed, play)
    ios = stores.sync(session, app, "app_store")
    android = stores.sync(session, app, "google_play")
    assert [item.text for item in ios] == ["Zap failed for a week"]
    assert [(item.text, item.source) for item in android] == [("Login keeps failing", "google_play")]
    assert android[0].url == "https://play.google.com/store/apps/details?id=com.zapier.mobile&reviewId=p1"
    rows = session.exec(select(StoreReview)).all()
    assert sorted((row.store, row.review_id, row.rating) for row in rows) == [
        ("app_store", "r1", 1), ("app_store", "r2", 5), ("google_play", "p1", 2), ("google_play", "p2", 4)]
    assert play.calls == [("com.zapier.mobile", "us")]


def test_an_edited_review_is_updated_not_duplicated(session):
    app = zapier(session)
    reader({"us": [ios_entry("r1", 1, "Terrible")]}).sync(session, app, "app_store")
    reader({"us": [ios_entry("r1", 4, "They fixed it")]}).sync(session, app, "app_store")
    rows = session.exec(select(StoreReview)).all()
    assert [(row.rating, row.text) for row in rows] == [(4, "They fixed it")]


def test_an_unknown_app_is_looked_up_once_and_its_ids_saved(session):
    app = TrackedApp(name="Gumloop", name_key="gumloop")
    session.add(app)
    session.commit()
    play = FakePlay([], hits=[{"appId": "com.zapier.mobile", "title": "Zapier"}, {"appId": "com.gumloop.app", "title": "Gumloop: AI Automation"}])
    reader(play=play).sync(session, app, "google_play")
    session.refresh(app)
    assert app.android_package == "com.gumloop.app"


def test_play_search_needs_the_name_at_the_start_of_the_title():
    hits = [{"appId": "com.notion.id", "title": "Notion: Notes, Docs, Tasks"}, {"appId": "com.makeup.cam", "title": "Makeup Camera"}]
    assert find_android_package("Lindy", FakePlay([], hits=hits).search) == ""
    assert find_android_package("Make", FakePlay([], hits=hits).search) == ""  # "Makeup" is not "Make"


def test_rating_stats_per_store_for_the_last_days(session):
    app = zapier(session)
    feed = {"us": [ios_entry("a", 1, "Bad"), ios_entry("b", 2, "Meh"), ios_entry("c", 5, "Good"), ios_entry("d", 4, "Old", days_ago=60)]}
    play = FakePlay([play_item("p1", 1, "Broken", reply="We are on it"), play_item("p2", 3, "Ok")])
    reader(feed, play).sync(session, app, "app_store")
    reader(feed, play).sync(session, app, "google_play")
    stats = {row["store"]: row for row in rating_stats(session, app_ids=[app.id], days=30, now=NOW)}
    assert stats["app_store"]["count"] == 3 and stats["app_store"]["average"] == 2.67 and stats["app_store"]["low_share"] == 66.7
    assert stats["google_play"]["replied_share"] == 50.0


def test_the_run_reads_both_stores_and_keeps_complaints_when_grouping_fails(session):
    app = zapier(session)
    agent = FakeAgent({}, assign_error=RuntimeError("model down"))
    agent.sources = ("app_store", "google_play")
    agent.stores = reader({"us": [ios_entry("r1", 1, "Zap failed")]}, FakePlay([play_item("p1", 2, "Login broken")]))
    run = run_collection(session, agent)
    saved = session.exec(select(Complaint)).all()
    assert sorted(row.text for row in saved) == ["Login broken", "Zap failed"]
    assert all(row.issue_id is None for row in saved)  # kept, to be grouped when the model is back
    assert run.status == "failed"
    agent.assign_error = None
    run_collection(session, agent)
    assert all(row.issue_id is not None for row in session.exec(select(Complaint)))  # the next run groups them
    assert len(session.exec(select(Complaint)).all()) == 2


def seeded_client(tmp_path, digest_reply="## Top complaints\n- Failed runs"):
    agent = FakeAgent({})
    agent.digest_reply = digest_reply
    app = create_app(database_url=f"sqlite:///{tmp_path / 'radar.db'}", agent_factory=lambda _s: agent)
    from fastapi.testclient import TestClient
    from sqlmodel import Session

    client = TestClient(app, base_url="http://127.0.0.1:8000")
    with Session(app.state.engine) as session:
        zapier_app = zapier(session)
        reader({"us": [ios_entry("r1", 1, "Zap failed for a week, support silent"), ios_entry("r2", 5, "Love the ready-made templates")]}).sync(
            session, zapier_app, "app_store")
    return client, agent


def test_competitor_page_and_dashboard_show_rating_stats(tmp_path):
    client, _agent = seeded_client(tmp_path)
    page = client.get("/api/competitors/zapier").json()
    assert page["ratings"][0]["store"] == "app_store" and page["ratings"][0]["count"] == 2
    assert page["store_ids"] == {"app_store": "1234567890", "google_play": "com.zapier.mobile"} and page["app_id"] > 0
    assert client.get("/api/dashboard").json()["ratings"][0]["app"] == "Zapier"


def test_reviews_export_as_csv(tmp_path):
    client, _agent = seeded_client(tmp_path)
    response = client.get("/api/reviews.csv", params={"app": "zapier"})
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert {row["review_id"] for row in rows} == {"r1", "r2"}
    assert rows[0]["competitor"] == "Zapier" and "developer_reply" in rows[0]


def test_a_digest_reads_the_reviews_without_authors_and_is_kept(tmp_path):
    client, agent = seeded_client(tmp_path)
    made = client.post("/api/competitors/zapier/digest", json={"days": 30}).json()
    assert made["text"].startswith("## Top complaints")
    prompt = agent.prompts[0]
    assert "Zap failed for a week" in prompt and "Love the ready-made templates" in prompt
    assert "userr1" not in prompt  # no author names go to the model
    assert client.get("/api/competitors/zapier").json()["digest"]["text"] == made["text"]


def test_store_ids_can_be_corrected(client, session):
    app = zapier(session)
    changed = client.patch(f"/api/apps/{app.id}", json={"android_package": "com.zapier.other", "ios_id": ""}).json()
    assert changed["android_package"] == "com.zapier.other" and changed["ios_id"] == ""


def test_the_real_agent_reads_both_stores_first(session):
    from issue_radar.agents.real import build_real_agent
    from issue_radar.settings import update

    update(session, {"openrouter_api_key": "sk-or-test"})
    agent = build_real_agent(session)
    assert agent.sources[:2] == ("app_store", "google_play")
    assert isinstance(agent.stores, StoreReader)


def test_with_the_model_out_for_the_day_the_stores_are_still_read(session):
    from issue_radar.agents.retry import DailyLimitReached

    first, second = zapier(session), TrackedApp(name="Make", name_key="make", ios_id="1234567891", android_package="com.make.mobile")
    session.add(second)
    session.commit()
    agent = FakeAgent({}, assign_error=DailyLimitReached("OpenRouter's daily limit is used up."))
    agent.sources = ("app_store", "web")
    agent.stores = reader({"us": [ios_entry("r1", 1, "Zap failed")]})
    run_collection(session, agent)
    saved = session.exec(select(Complaint)).all()
    assert {row.app_id for row in saved} == {first.id, second.id}  # the second app's reviews too, ungrouped
    assert ("Make", "web") not in agent.calls  # the web sweep needs the model to sort its finds, so it waits


def test_digest_prompt_asks_for_news_style_headlines():
    from issue_radar.digest import PROMPT

    for label in ("Top complaints", "Top praise", "Feature requests", "Opportunities for us"):
        assert f"## {label}: <headline>" in PROMPT
    assert "CNN-style headline" in PROMPT and "bold headline" in PROMPT
