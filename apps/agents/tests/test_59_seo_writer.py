"""Title ideas from a keyword, and a first blog draft for a post: one AI call each, faked here so no quota is spent."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.agents.fake import FakeAgent
from issue_radar.main import create_app
from issue_radar.models import ContentQuestion, SearchConsolePull, SearchTerm, SearchTermSnapshot, SeoPost, utcnow

TITLES = {"titles": [
    {"title": "How to automate invoices: a plain guide", "angle": "What to teach the agent.", "kind": "guide", "answers": ["How do I automate invoices?", "made up"]},
    {"title": "Automate invoices: 5 mistakes to avoid", "angle": "Common traps.", "kind": "List"},
    {"title": "how to automate invoices: a plain guide", "angle": "a repeat"},
    {"title": ""},
]}
POST = {
    "title": "Automate invoices guide", "meta_title": "Automate invoices: what to check", "meta_description": "How to take invoices off your plate.",
    "slug": "Automate Invoices Guide!", "body": "Are your invoices still done by hand?\n\n## What to check\n\nThe steps.\n\n## Frequently asked questions\n\n### How do I automate invoices?\n\nIt depends.",
}


SITE = "sc-domain:hyko.ai"


@pytest.fixture()
def agent() -> FakeAgent:
    return FakeAgent({})


@pytest.fixture()
def client(agent):
    app = create_app(database_url="sqlite://", agent_factory=lambda _session: agent, search_console_factory=lambda _session: SimpleNamespace(site=SITE))
    agent.app = app
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        with Session(app.state.engine) as session:
            done = SearchConsolePull(status="completed", start_date="2026-09-01", end_date="2026-11-30", finished_at=utcnow(), site=SITE)
            session.add(done)
            session.commit()
            for query, impressions, position in (("automate invoices", 40, 12.0), ("best tools to automate invoices", 9, 25.0)):
                session.add(SearchTerm(pull_id=done.id, query=query, impressions=impressions, clicks=0, position=position, page="https://hyko.ai/invoices"))
                session.add(SearchTermSnapshot(pull_id=done.id, query=query, impressions=impressions, clicks=0, position=position, page="https://hyko.ai/invoices"))
            session.add(ContentQuestion(key="q", question="How do I automate invoices?", angle="", audience="new", topic="automation", url="https://x/1", seen=3, status="new"))
            session.commit()
        yield test_client


def test_titles_come_from_the_keyword_its_searches_and_questions(client, agent):
    agent.digest_reply = json.dumps(TITLES)
    titles = client.post("/api/seo/keywords/titles", json={"keyword": " Automate  INVOICES "}).json()
    prompt = agent.prompts[-1]
    assert '"automate invoices"' in prompt and "best tools to automate invoices: 25" in prompt and "How do I automate invoices?" in prompt and "position 12" in prompt
    assert [title["title"] for title in titles] == ["How to automate invoices: a plain guide", "Automate invoices: 5 mistakes to avoid"]
    assert titles[0]["answers"] == ["How do I automate invoices?"]  # only questions that were asked
    assert titles[1]["kind"] == "list"
    keyword = client.get("/api/seo/dashboard").json()["keywords"]["found"]
    assert [row["titles"] for row in keyword if row["keyword"] == "automate invoices"][0][0]["title"] == titles[0]["title"]


def test_new_titles_replace_the_unpicked_ones_and_a_picked_title_becomes_a_post(client, agent):
    agent.digest_reply = json.dumps(TITLES)
    first = client.post("/api/seo/keywords/titles", json={"keyword": "automate invoices"}).json()
    post = client.post(f"/api/seo/titles/{first[0]['id']}/post").json()
    assert post["title"] == first[0]["title"] and post["keyword"] == "automate invoices" and post["status"] == "idea"
    assert client.post(f"/api/seo/titles/{first[0]['id']}/post").json()["id"] == post["id"]  # picking again opens the same post
    again = client.post("/api/seo/keywords/titles", json={"keyword": "automate invoices"}).json()
    assert len(again) == 3 and again[0]["post_id"] == post["id"]
    client.delete(f"/api/seo/posts/{post['id']}")
    assert client.get("/api/seo/dashboard").json()["keywords"]["found"][0]["titles"][0]["post_id"] is None


def test_a_post_gets_its_first_draft_and_moves_to_drafting(client, agent):
    agent.digest_reply = json.dumps(TITLES)
    title = client.post("/api/seo/keywords/titles", json={"keyword": "automate invoices"}).json()[0]
    post = client.post(f"/api/seo/titles/{title['id']}/post").json()
    agent.digest_reply = json.dumps(POST)
    written = client.post(f"/api/seo/posts/{post['id']}/write", json={"length": 50}).json()
    prompt = agent.prompts[-1]
    assert "About 500 words" in prompt and "What to teach the agent." in prompt and "How do I automate invoices?" in prompt
    assert "Hyko's website (hyko.ai)" in prompt and "Don't claim certifications" in prompt
    assert written["body"].startswith("Are your invoices") and written["status"] == "drafting"
    assert written["meta_title"] == "Automate invoices: what to check" and written["slug"] == "how-to-automate-invoices-a-plain-guide"
    assert client.post(f"/api/seo/posts/{post['id']}/write", json={}).status_code == 409
    assert client.post(f"/api/seo/posts/{post['id']}/write", json={"replace": True}).status_code == 200


def test_bad_replies_and_missing_items_save_nothing(client, agent):
    agent.digest_reply = "Sorry, I can't."
    assert client.post("/api/seo/keywords/titles", json={"keyword": "automate invoices"}).status_code == 502
    agent.digest_reply = json.dumps({"titles": []})
    assert client.post("/api/seo/keywords/titles", json={"keyword": "automate invoices"}).status_code == 502
    assert client.post("/api/seo/titles/999/post").status_code == 404
    assert client.post("/api/seo/posts/999/write", json={}).status_code == 404
    post = client.post("/api/seo/posts", json={"title": "AI weekly report", "keyword": "ai weekly report"}).json()
    agent.digest_reply = json.dumps({"body": ""})
    assert client.post(f"/api/seo/posts/{post['id']}/write", json={}).status_code == 502
    assert client.get(f"/api/seo/posts/{post['id']}").json()["body"] == ""


def test_a_save_made_while_the_model_writes_is_kept(client, agent):
    post = client.post("/api/seo/posts", json={"title": "Automate invoices guide", "keyword": "automate invoices"}).json()
    agent.digest_reply = json.dumps(POST)
    real_ask = agent.ask

    def ask_while_someone_saves(prompt):
        with Session(agent.app.state.engine) as other_tab:  # another tab saves its text before the model answers
            saved = other_tab.get(SeoPost, post["id"])
            saved.body, saved.updated_at = "My own words.", utcnow()
            other_tab.add(saved)
            other_tab.commit()
        return real_ask(prompt)

    agent.ask = ask_while_someone_saves
    answer = client.post(f"/api/seo/posts/{post['id']}/write", json={})
    assert answer.status_code == 409 and "changed" in answer.json()["detail"]
    assert client.get(f"/api/seo/posts/{post['id']}").json()["body"] == "My own words."
