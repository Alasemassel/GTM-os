"""The SEO dashboard and the score breakdown behind every content priority."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from issue_radar.main import create_app

from issue_radar.models import ContentQuestion, SearchConsolePull, SearchTerm, SearchTermSnapshot, SeoCluster, SeoPost, utcnow
import pytest

from issue_radar.priorities import CTR, FORUM_SEARCHES, build
from issue_radar.seo_hub import dashboard

SITE = "sc-domain:hyko.ai"


@pytest.fixture()
def app():
    return create_app(database_url="sqlite://", search_console_factory=lambda _session: SimpleNamespace(site=SITE))  # connected to SITE


def pull(session: Session, **terms: tuple[int, float]) -> SearchConsolePull:
    done = SearchConsolePull(status="completed", start_date="2026-09-01", end_date="2026-11-30", finished_at=utcnow(), site=SITE)
    session.add(done)
    session.commit()
    for query, (impressions, position) in terms.items():
        query = query.replace("_", " ")
        session.add(SearchTerm(pull_id=done.id, query=query, impressions=impressions, clicks=0, position=position, page="https://hyko.ai/"))
        session.add(SearchTermSnapshot(pull_id=done.id, query=query, impressions=impressions, clicks=0, position=position, page="https://hyko.ai/"))
    session.commit()
    return done


def test_every_priority_shows_how_its_score_was_worked_out(session):
    done = pull(session, automate_invoices=(40, 12.0), is_n8n_free=(30, 45.0))
    session.add(ContentQuestion(key="invoices", question="How do I automate invoices?", angle="", audience="new", topic="automation", url="https://x/1", seen=3, status="new"))
    session.commit()
    topics = {topic["title"].lower(): topic for topic in build(
        list(session.exec(select(ContentQuestion)).all()), list(session.exec(select(SearchTerm).where(SearchTerm.pull_id == done.id)).all())
    )}
    close = next(topic for title, topic in topics.items() if "invoice" in title)
    b = close["breakdown"]
    assert b["forum_estimate"] == FORUM_SEARCHES * b["forum_seen"] == 75
    assert b["demand"] == 75 and b["basis"] == "forums"  # the forums show more than Google's 40
    assert b["ctr_now"] == 0.01 and b["target"] == 3 and b["ctr_target"] == 0.11
    assert close["score"] == b["extra_clicks"] == pytest.approx(75 * (0.11 - 0.01), abs=0.06)
    assert "position 12" in b["gain_reason"]
    far = next(topic for title, topic in topics.items() if "n8n" in title)
    assert far["breakdown"]["ctr_now"] == 0 and far["breakdown"]["basis"] == "google"


def test_the_priority_list_carries_the_scoring_rules(client):
    rules = client.get("/api/seo/priorities").json()["rules"]
    assert rules["forum_searches"] == FORUM_SEARCHES and rules["ctr"]["1"] == CTR[1] and "Sistrix" in rules["ctr_source"]


def test_with_no_google_data_the_dashboard_says_to_connect(session):
    if True:
        state = dashboard(session, SITE)
    assert state["pull"] is None
    assert state["signals"][0]["level"] == "bad" and "Search Console" in state["signals"][0]["detail"]


def test_the_dashboard_judges_where_seo_stands(session):
    today = date(2026, 12, 19)
    if True:
        pull(session, hyko=(100, 6.0), automate_invoices=(20, 2.0), ai_agent_builder=(10, 8.0), agentic_ai_tools=(5, 15.0), what_is_rpa=(4, 70.0))
        session.add(SeoCluster(name="Finance", keyword="automate invoices", priority=1))
        session.add(SeoPost(title="Automate invoices guide", keyword="automate invoices", status="planned", due=(today - timedelta(days=2)).isoformat()))
        session.add(SeoPost(title="AI agent builders compared", keyword="ai agent builder", status="drafting", due=(today + timedelta(days=5)).isoformat()))
        session.commit()
        state = dashboard(session, SITE, today)
    titles = {signal["title"]: signal["level"] for signal in state["signals"]}
    assert titles["Not first for your own name"] == "bad"
    assert titles["1 of 1 keyword clusters rank"] == "good"
    assert titles["Nothing published yet"] == "warn"
    assert titles["1 post is past due"] == "warn"
    levels = [signal["level"] for signal in state["signals"]]
    assert levels == sorted(levels, key={"bad": 0, "warn": 1, "good": 2}.get)  # worst first
    assert state["non_brand"]["page_one"] == 2 and state["non_brand"]["close"] == 2
    by_label = {bucket["label"]: bucket["searches"] for bucket in state["positions"]}
    assert by_label == {"Top 3": 1, "4 to 10": 1, "11 to 20": 1, "21 to 50": 0, "Past 50": 1}
    assert [post["title"] for post in state["content"]["overdue"]] == ["Automate invoices guide"]
    assert [post["title"] for post in state["content"]["upcoming"]] == ["AI agent builders compared"]
    assert state["clusters"]["by_state"]["top 3"] == 1


def test_the_dashboard_route_answers(client):
    assert client.get("/api/seo/dashboard").status_code == 200


def test_you_can_track_keywords_and_see_where_you_rank(client, session):
    pull(session, automate_invoices=(40, 12.0), automate_invoices_with_ai=(9, 25.0), what_is_rpa=(6, 70.0))
    session.add(ContentQuestion(key="q1", question="How do I automate invoices?", angle="", audience="new", topic="automation", url="https://x/1", seen=4, status="new"))
    session.commit()
    assert client.post("/api/seo/keywords", json={"keyword": "  Automate   Invoices "}).json()["keyword"] == "automate invoices"
    assert client.post("/api/seo/keywords", json={"keyword": "automate invoices"}).status_code == 409
    assert client.post("/api/seo/keywords", json={"keyword": "agentic ai tools"}).status_code == 201
    state = client.get("/api/seo/dashboard").json()["keywords"]
    tracked = {row["keyword"]: row for row in state["tracked"]}
    close = tracked["automate invoices"]
    assert close["match"] == "exact" and close["position"] == 12.0 and close["state"] == "close"
    assert [term["query"] for term in close["related"]] == ["automate invoices with ai"]
    kinds = [idea["kind"] for idea in close["ideas"]]
    assert "expand" in kinds and "answer" in kinds
    assert any(idea["title"] == "How do I automate invoices?" for idea in close["ideas"])
    missing = tracked["agentic ai tools"]
    assert missing["position"] is None and missing["state"] == "not ranking"
    assert missing["ideas"][0]["kind"] == "write" and missing["ideas"][0]["title"] == "Agentic ai tools"
    found = [row["keyword"] for row in state["found"]]
    assert "automate invoices" not in found and "automate invoices with ai" in found
    assert client.delete(f"/api/seo/keywords/{missing['id']}").status_code == 204
    assert client.delete(f"/api/seo/keywords/{missing['id']}").status_code == 404


def test_a_keyword_nobody_searched_exactly_takes_its_close_searches_position(client, session):
    pull(session, ai_invoice_automation_software=(30, 6.0))
    client.post("/api/seo/keywords", json={"keyword": "invoice automation"})
    row = client.get("/api/seo/dashboard").json()["keywords"]["tracked"][0]
    assert row["match"] == "related" and row["position"] == 6.0 and row["state"] == "page one"
    assert row["ideas"][0]["kind"] == "improve"
