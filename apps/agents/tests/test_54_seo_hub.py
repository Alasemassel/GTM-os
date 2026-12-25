"""The SEO hub: Search Console's overview and what moved, keyword clusters and the content calendar."""

from datetime import date

import pytest
from sqlmodel import select

from issue_radar.main import create_app
from issue_radar.models import ContentQuestion, SearchConsoleDay, SearchConsolePull, SearchTerm, SearchTermSnapshot
from issue_radar.search_console import DayRow, Row, run_pull

TODAY = date(2026, 12, 19)


class Source:
    site = "sc-domain:hyko.ai"

    def __init__(self, rows, days=None):
        self._rows, self._days = rows, days

    def rows(self, start, end):
        return self._rows

    def days(self, start, end):
        return self._days or []


CONNECTED = {"site": Source.site}  # the property set now; a test switches it to see the hub follow


class Connected:
    @property
    def site(self):
        return CONNECTED["site"]


@pytest.fixture()
def app():
    CONNECTED["site"] = Source.site
    return create_app(database_url="sqlite://", search_console_factory=lambda _session: Connected())


def pull(session, rows, days=None):
    record = SearchConsolePull()
    session.add(record)
    session.commit()
    session.refresh(record)
    return run_pull(session, Source(rows, days), record, today=TODAY)


FIRST = [
    Row("hyko", "https://hyko.ai/", 10, 3000, 7.0),
    Row("ai agent builder", "https://hyko.ai/blog/agent-builders", 2, 400, 14.0),
    Row("can chatgpt do bookkeeping", "https://hyko.ai/blog/bookkeeping", 0, 150, 35.0),
]
SECOND = [
    Row("hyko", "https://hyko.ai/", 30, 3200, 3.0),
    Row("ai agent builder", "https://hyko.ai/blog/agent-builders", 9, 600, 8.0),
    Row("can chatgpt do bookkeeping", "https://hyko.ai/blog/bookkeeping", 0, 300, 41.0),
    Row("automate invoices", "https://hyko.ai/blog/invoices", 0, 80, 18.0),
]


def test_each_pull_keeps_a_snapshot_and_the_daily_totals(session):
    pull(session, FIRST, [DayRow("2026-12-15", 3, 100, 9.0), DayRow("2026-12-16", 4, 120, 8.5)])
    assert len(session.exec(select(SearchTermSnapshot)).all()) == 3
    assert [day.day for day in session.exec(select(SearchConsoleDay)).all()] == ["2026-12-15", "2026-12-16"]
    pull(session, SECOND)
    assert len(session.exec(select(SearchTermSnapshot)).all()) == 7
    assert len(session.exec(select(SearchTerm)).all()) == 4  # the current searches are replaced, as before


def test_overview_splits_brand_from_the_rest_and_compares_pulls(client, session):
    assert client.get("/api/seo/overview").json()["pull"] is None
    pull(session, FIRST)
    pull(session, SECOND)
    view = client.get("/api/seo/overview").json()
    assert view["brand"]["impressions"] == 3200 and view["brand"]["position"] == 3.0
    assert view["brand"]["previous"]["position"] == 7.0
    assert view["non_brand"]["impressions"] == 980
    assert [term["query"] for term in view["climbed"]] == ["ai agent builder", "hyko"]  # the biggest move first
    assert view["climbed"][0]["previous_position"] == 14.0
    assert [term["query"] for term in view["dropped"]] == ["can chatgpt do bookkeeping"]
    assert [term["query"] for term in view["new"]] == ["automate invoices"]
    assert [term["query"] for term in view["close_to_page_one"]] == ["ai agent builder", "automate invoices"]


def test_page_one_searches_with_few_clicks_are_flagged(client, session):
    pull(session, FIRST)
    view = client.get("/api/seo/overview").json()
    assert [term["query"] for term in view["unclicked"]] == ["hyko"]  # 10 clicks from 3,000 impressions at position 7


def test_a_pull_from_before_snapshots_still_shows(client, session):
    record = SearchConsolePull(status="completed", start_date="2026-09-18", end_date="2026-12-16", site=Source.site)
    session.add(record)
    session.commit()
    session.add(SearchTerm(query="hyko", impressions=3461, clicks=12, position=7.0, page="https://hyko.ai/", pull_id=record.id))
    session.commit()
    assert client.get("/api/seo/overview").json()["brand"]["clicks"] == 12


def test_the_hub_shows_only_the_property_set_now(client, session):
    pull(session, FIRST, [DayRow("2026-12-15", 3, 100, 9.0)])
    cluster = client.post("/api/seo/clusters", json={"name": "Agent builders", "keyword": "ai agent builder"}).json()
    post = client.post("/api/seo/posts", json={"title": "Agent builders", "status": "published", "url": "https://hyko.ai/blog/agent-builders"}).json()
    assert cluster["google"]["impressions"] == 400 and post["page"]["impressions"] == 400

    CONNECTED["site"] = "sc-domain:other.com"  # switched: the other site's numbers are not this one's
    view = client.get("/api/seo/overview").json()
    assert view["pull"] is None and view["brand"]["impressions"] == 0 and view["days"] == []
    assert client.get("/api/seo/clusters").json()[0]["google"]["impressions"] == 0
    assert client.get(f"/api/seo/posts/{post['id']}").json()["page"]["impressions"] == 0
    assert client.get("/api/seo/posts").json()[0]["page"]["impressions"] == 0

    CONNECTED["site"] = Source.site  # switching back shows them again
    assert client.get("/api/seo/overview").json()["brand"]["impressions"] == 3000
    assert client.get("/api/seo/clusters").json()[0]["google"]["impressions"] == 400


def test_a_cluster_gathers_its_searches_and_questions(client, session):
    pull(session, SECOND)
    session.add(ContentQuestion(key="q1", question="Is an AI agent builder actually worth it?", audience="Department leaders", topic="ai_agents", url="https://reddit.com/1", seen=3))
    session.add(ContentQuestion(key="q2", question="How do I pay suppliers faster?", audience="Department leaders", topic="automation", url="https://reddit.com/2"))
    session.commit()
    made = client.post("/api/seo/clusters", json={"name": "Agent builders", "keyword": "ai agent builder", "keywords": "nocode agent platform\nagent creator", "priority": 1})
    assert made.status_code == 201
    cluster = made.json()
    assert cluster["google"]["impressions"] == 600 and cluster["google"]["position"] == 8.0
    assert cluster["state"] == "ranking"
    assert cluster["forum"] == {"questions": 1, "seen": 3}
    edited = client.patch(f"/api/seo/clusters/{cluster['id']}", json={"keyword": "invoices"}).json()
    assert edited["google"]["impressions"] == 80 and edited["state"] == "ranking"
    assert client.delete(f"/api/seo/clusters/{cluster['id']}").status_code == 204
    assert client.get("/api/seo/clusters").json() == []


def test_a_cluster_with_no_searches_is_not_ranking(client):
    cluster = client.post("/api/seo/clusters", json={"name": "Agents vs workflows", "keyword": "ai agent vs workflow automation"}).json()
    assert cluster["state"] == "not ranking" and cluster["google"]["position"] is None


def test_posts_move_through_the_calendar(client, session):
    pull(session, SECOND)
    cluster = client.post("/api/seo/clusters", json={"name": "Agent builders", "keyword": "ai agent builder"}).json()
    made = client.post("/api/seo/posts", json={"title": "Is an AI agent builder worth it?", "keyword": "ai agent builder", "cluster_id": cluster["id"], "due": "2026-12-29", "body": "# Title\n\nShort answer."})
    assert made.status_code == 201
    post = made.json()
    assert post["status"] == "idea" and post["words"] == 4 and post["body"].startswith("# Title")
    assert post["keyword_rank"]["position"] == 8.0
    assert post["page"]["impressions"] == 0  # no live URL yet
    published = client.patch(f"/api/seo/posts/{post['id']}", json={"status": "published", "url": "https://www.hyko.ai/blog/agent-builders/"}).json()
    assert published["published_at"] is not None
    assert published["page"]["impressions"] == 600 and published["page"]["clicks"] == 9
    assert client.get("/api/seo/clusters").json()[0]["posts"]["published"] == 1
    listed = client.get("/api/seo/posts").json()
    assert "body" not in listed[0]
    back = client.patch(f"/api/seo/posts/{post['id']}", json={"status": "review", "clear_cluster": True}).json()
    assert back["published_at"] is None and back["cluster_id"] is None


def test_posts_check_what_they_are_given(client):
    assert client.post("/api/seo/posts", json={"title": "X", "due": "next week"}).status_code == 422
    assert client.post("/api/seo/posts", json={"title": "X", "url": "hyko.ai/x"}).status_code == 422
    assert client.post("/api/seo/posts", json={"title": "X", "cluster_id": 99}).status_code == 422
    assert client.post("/api/seo/posts", json={"title": "X", "status": "live"}).status_code == 422
    assert client.get("/api/seo/posts/99").status_code == 404


def test_deleting_a_cluster_keeps_its_posts(client):
    cluster = client.post("/api/seo/clusters", json={"name": "Invoices", "keyword": "automate invoices"}).json()
    post = client.post("/api/seo/posts", json={"title": "Automate invoices", "cluster_id": cluster["id"]}).json()
    client.delete(f"/api/seo/clusters/{cluster['id']}")
    assert client.get(f"/api/seo/posts/{post['id']}").json()["cluster_id"] is None


def test_misspellings_of_the_brand_count_as_brand():
    from issue_radar.priorities import is_brand

    assert all(is_brand(query) for query in ("hyko app", "hyko ai", "hykoai", "hyk o", "hy ko", "hiko", "hyoko", "hkyo", "hykoweb"))
    assert not any(is_brand(query) for query in ("ai agent builder", "haiku", "hockey", "hook", "make automation", "hyper automation"))
