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
    {"title": "Is a 401k halal? A plain guide", "angle": "What to check in your plan.", "kind": "guide", "answers": ["Is my 401k halal?", "made up"]},
    {"title": "Halal 401k: 5 mistakes to avoid", "angle": "Common traps.", "kind": "List"},
    {"title": "is a 401k halal? a plain guide", "angle": "a repeat"},
    {"title": ""},
]}
POST = {
    "title": "Halal 401k guide", "meta_title": "Halal 401k: what to check", "meta_description": "How to tell if your 401k is halal.",
    "slug": "Halal 401k Guide!", "body": "Is your halal 401k really halal?\n\n## What to check\n\nThe funds.\n\n## Frequently asked questions\n\n### Is my 401k halal?\n\nIt depends.",
}


SITE = "sc-domain:wasat.com"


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
            for query, impressions, position in (("halal 401k", 40, 12.0), ("best halal 401k funds", 9, 25.0)):
                session.add(SearchTerm(pull_id=done.id, query=query, impressions=impressions, clicks=0, position=position, page="https://wasat.com/401k"))
                session.add(SearchTermSnapshot(pull_id=done.id, query=query, impressions=impressions, clicks=0, position=position, page="https://wasat.com/401k"))
            session.add(ContentQuestion(key="q", question="Is my 401k halal?", angle="", audience="new", topic="islamic", url="https://x/1", seen=3, status="new"))
            session.commit()
        yield test_client


def test_titles_come_from_the_keyword_its_searches_and_questions(client, agent):
    agent.digest_reply = json.dumps(TITLES)
    titles = client.post("/api/seo/keywords/titles", json={"keyword": " Halal 401K "}).json()
    prompt = agent.prompts[-1]
    assert '"halal 401k"' in prompt and "best halal 401k funds: 25" in prompt and "Is my 401k halal?" in prompt and "position 12" in prompt
    assert [title["title"] for title in titles] == ["Is a 401k halal? A plain guide", "Halal 401k: 5 mistakes to avoid"]
    assert titles[0]["answers"] == ["Is my 401k halal?"]  # only questions that were asked
    assert titles[1]["kind"] == "list"
    keyword = client.get("/api/seo/dashboard").json()["keywords"]["found"]
    assert [row["titles"] for row in keyword if row["keyword"] == "halal 401k"][0][0]["title"] == titles[0]["title"]


def test_new_titles_replace_the_unpicked_ones_and_a_picked_title_becomes_a_post(client, agent):
    agent.digest_reply = json.dumps(TITLES)
    first = client.post("/api/seo/keywords/titles", json={"keyword": "halal 401k"}).json()
    post = client.post(f"/api/seo/titles/{first[0]['id']}/post").json()
    assert post["title"] == first[0]["title"] and post["keyword"] == "halal 401k" and post["status"] == "idea"
    assert client.post(f"/api/seo/titles/{first[0]['id']}/post").json()["id"] == post["id"]  # picking again opens the same post
    again = client.post("/api/seo/keywords/titles", json={"keyword": "halal 401k"}).json()
    assert len(again) == 3 and again[0]["post_id"] == post["id"]
    client.delete(f"/api/seo/posts/{post['id']}")
    assert client.get("/api/seo/dashboard").json()["keywords"]["found"][0]["titles"][0]["post_id"] is None


def test_a_post_gets_its_first_draft_and_moves_to_drafting(client, agent):
    agent.digest_reply = json.dumps(TITLES)
    title = client.post("/api/seo/keywords/titles", json={"keyword": "halal 401k"}).json()[0]
    post = client.post(f"/api/seo/titles/{title['id']}/post").json()
    agent.digest_reply = json.dumps(POST)
    written = client.post(f"/api/seo/posts/{post['id']}/write", json={"length": 50}).json()
    prompt = agent.prompts[-1]
    assert "About 500 words" in prompt and "What to check in your plan." in prompt and "Is my 401k halal?" in prompt
    assert written["body"].startswith("Is your halal 401k") and written["status"] == "drafting"
    assert written["meta_title"] == "Halal 401k: what to check" and written["slug"] == "is-a-401k-halal-a-plain-guide"
    assert client.post(f"/api/seo/posts/{post['id']}/write", json={}).status_code == 409
    assert client.post(f"/api/seo/posts/{post['id']}/write", json={"replace": True}).status_code == 200


def test_bad_replies_and_missing_items_save_nothing(client, agent):
    agent.digest_reply = "Sorry, I can't."
    assert client.post("/api/seo/keywords/titles", json={"keyword": "halal 401k"}).status_code == 502
    agent.digest_reply = json.dumps({"titles": []})
    assert client.post("/api/seo/keywords/titles", json={"keyword": "halal 401k"}).status_code == 502
    assert client.post("/api/seo/titles/999/post").status_code == 404
    assert client.post("/api/seo/posts/999/write", json={}).status_code == 404
    post = client.post("/api/seo/posts", json={"title": "Zakat on stocks", "keyword": "zakat on stocks"}).json()
    agent.digest_reply = json.dumps({"body": ""})
    assert client.post(f"/api/seo/posts/{post['id']}/write", json={}).status_code == 502
    assert client.get(f"/api/seo/posts/{post['id']}").json()["body"] == ""


def test_a_save_made_while_the_model_writes_is_kept(client, agent):
    post = client.post("/api/seo/posts", json={"title": "Halal 401k guide", "keyword": "halal 401k"}).json()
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
