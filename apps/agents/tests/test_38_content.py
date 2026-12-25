"""The content agent: the questions Hyko's audiences ask about AI agents, automation and running AI in house, for audiences the user edits."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar.agents.retry import DailyLimitReached
from issue_radar.agents.search import SearchHit
from issue_radar.content import DEFAULT_AUDIENCES, TOPICS, ensure_audiences, keyword_questions, queries_for, run_content_search
from issue_radar.main import create_app
from issue_radar.models import ContentQuestion, ContentSearch

AGENT = SearchHit(url="https://reddit.com/r/automation/1", title="Which no-code AI agent builder for a small team? : r/automation", text="I run ops for a 20 person company and want an agent to triage our inbox.")
INVOICE = SearchHit(url="https://reddit.com/r/smallbusiness/2", title="How do I automate invoice reconciliation without a developer?", text="We still match invoices by hand in spreadsheets every week.")
NEWS = SearchHit(url="https://example.com/news", title="Markets rally on Friday", text="Stocks rose.")


class FakeFinder:
    def __init__(self, replies=None, limit=False):
        self.replies = replies or []
        self.limit = limit
        self.searched: list[tuple[str, list[str]]] = []
        self.asked: list[str] = []
        self.notes: list[str] = []

    def search(self, query, include_domains=None, max_results=8, when=None):
        self.searched.append((query, include_domains or []))
        return [AGENT, NEWS] if any(query.startswith(asked) for asked in TOPICS["ai_agents"].queries) else [INVOICE, NEWS]

    def ask(self, prompt):
        if self.limit:
            raise DailyLimitReached("per-day limit reached")
        self.asked.append(prompt)
        return self.replies.pop(0) if self.replies else "[]"


def make(finder=None):
    app = create_app("sqlite://", finder_factory=lambda _session: finder or FakeFinder())
    return app, TestClient(app, base_url="http://127.0.0.1")


def test_the_first_look_starts_with_four_audiences_the_user_can_change():
    app, client = make()
    names = [audience["name"] for audience in client.get("/api/content/audiences").json()]
    assert names == [name for name, _, _ in DEFAULT_AUDIENCES]
    added = client.post("/api/content/audiences", json={"name": "  Startup  founders ", "description": "Founders of early startups", "keywords": "founder"})
    assert added.status_code == 201 and added.json()["name"] == "Startup founders"
    assert client.post("/api/content/audiences", json={"name": "startup founders"}).status_code == 409
    assert client.post("/api/content/audiences", json={"name": " "}).status_code == 422
    first = client.get("/api/content/audiences").json()[0]
    renamed = client.patch(f"/api/content/audiences/{first['id']}", json={"name": "Beginners", "keywords": "beginner"})
    assert renamed.json()["name"] == "Beginners"
    assert client.delete(f"/api/content/audiences/{first['id']}").status_code == 204
    assert "Beginners" not in [audience["name"] for audience in client.get("/api/content/audiences").json()]


def test_removing_every_audience_is_refused_and_they_do_not_come_back_after_a_search():
    app, client = make()
    ids = [audience["id"] for audience in client.get("/api/content/audiences").json()]
    for audience_id in ids[:-1]:
        assert client.delete(f"/api/content/audiences/{audience_id}").status_code == 204
    assert client.delete(f"/api/content/audiences/{ids[-1]}").status_code == 409
    assert len(client.get("/api/content/audiences").json()) == 1


def test_searches_forums_with_the_audience_words_and_keeps_the_questions_the_ai_ties_to_a_result():
    reply = json.dumps([
        {"n": 1, "question": "Which no-code AI agent builder fits a small team", "angle": "A one-minute guide to picking an agent builder."},
        {"n": 9, "question": "Made up question with no result?", "angle": ""},
        {"n": 2, "question": "short"},
    ])
    finder = FakeFinder(replies=[reply])
    app, client = make(finder)
    with Session(app.state.engine) as session:
        audience = ensure_audiences(session)[0]
        search = ContentSearch(audiences=str(audience.id), topics="ai_agents")
        session.add(search)
        session.commit()
        run_content_search(session, finder, search)
        assert search.status == "completed" and search.done == 1 and search.total == 1
        questions = session.exec(select(ContentQuestion)).all()
    assert [question.question for question in questions] == ["Which no-code AI agent builder fits a small team?"]
    assert questions[0].audience == "Department leaders" and questions[0].topic == "ai_agents" and questions[0].url == AGENT.url
    assert all("team manager" in query for query, _ in finder.searched)
    assert "community.n8n.io" in finder.searched[0][1]
    assert "Department leaders" in finder.asked[0] and "AI agents at work" in finder.asked[0]


def test_a_question_found_again_counts_once_more_and_keeps_its_status():
    reply = json.dumps([{"n": 1, "question": "How do I automate invoice reconciliation without a developer?", "angle": "Show it step by step."}])
    finder = FakeFinder(replies=[reply, reply])
    app, client = make(finder)
    with Session(app.state.engine) as session:
        audience_id = ensure_audiences(session)[0].id
        first = ContentSearch(audiences=str(audience_id), topics="automation")
        session.add(first)
        session.commit()
        run_content_search(session, finder, first)
    question = client.get("/api/content/questions").json()["questions"][0]
    client.patch(f"/api/content/questions/{question['id']}", json={"status": "saved"})
    with Session(app.state.engine) as session:
        second = ContentSearch(audiences=str(audience_id), topics="automation")
        session.add(second)
        session.commit()
        run_content_search(session, finder, second)
    again = client.get("/api/content/questions").json()
    assert again["questions"][0]["seen"] == 2 and again["questions"][0]["status"] == "saved"
    assert again["counts"]["saved"] == 1
    assert INVOICE.url in finder.asked[0] and INVOICE.url not in finder.asked[1]  # a page read before isn't paid for twice


def test_without_the_ai_keyword_rules_keep_results_whose_title_is_a_question():
    kept = keyword_questions(TOPICS["ai_agents"], [AGENT, NEWS, INVOICE])
    assert [found["question"] for found in kept] == ["Which no-code AI agent builder for a small team?"]
    finder = FakeFinder(limit=True)
    app, client = make(finder)
    with Session(app.state.engine) as session:
        audience = ensure_audiences(session)[0]
        search = ContentSearch(audiences=str(audience.id), topics="ai_agents,automation")
        session.add(search)
        session.commit()
        run_content_search(session, finder, search)
        assert search.status == "completed" and "keyword rules" in search.note
    questions = [question["question"] for question in client.get("/api/content/questions").json()["questions"]]
    assert sorted(questions) == ["How do I automate invoice reconciliation without a developer?", "Which no-code AI agent builder for a small team?"]


def test_questions_filter_by_audience_topic_and_status_and_export():
    reply = json.dumps([{"n": 1, "question": "Which no-code AI agent builder fits a small team?", "angle": "Compare what to look for."}])
    finder = FakeFinder(replies=[reply, "[]"])
    app, client = make(finder)
    with Session(app.state.engine) as session:
        audiences = ensure_audiences(session)
        search = ContentSearch(audiences=f"{audiences[0].id},{audiences[3].id}", topics="ai_agents")
        session.add(search)
        session.commit()
        run_content_search(session, finder, search)
    assert len(client.get("/api/content/questions", params={"audience": "Department leaders"}).json()["questions"]) == 1
    assert client.get("/api/content/questions", params={"audience": "Consultants and agencies"}).json()["questions"] == []
    assert client.get("/api/content/questions", params={"topic": "automation"}).json()["questions"] == []
    question = client.get("/api/content/questions").json()["questions"][0]
    client.patch(f"/api/content/questions/{question['id']}", json={"status": "dismissed"})
    assert client.get("/api/content/questions").json()["questions"] == []
    assert len(client.get("/api/content/questions", params={"status": "dismissed"}).json()["questions"]) == 1
    csv_text = client.get("/api/content/questions.csv", params={"status": "dismissed"}).text
    assert csv_text.splitlines()[0].startswith("question,content_idea,audience")
    assert "Which no-code AI agent builder fits a small team?" in csv_text


def test_starting_a_search_checks_the_choice_and_runs_in_the_background():
    app, client = make()
    ids = [audience["id"] for audience in client.get("/api/content/audiences").json()]
    assert client.post("/api/content/searches", json={"audiences": [], "topics": ["automation"]}).status_code == 422
    assert client.post("/api/content/searches", json={"audiences": ids[:1], "topics": []}).status_code == 422
    assert client.post("/api/content/searches", json={"audiences": ids[:1], "topics": ["crypto"]}).status_code == 422
    started = client.post("/api/content/searches", json={"audiences": ids[:2], "topics": ["ai_agents", "automation"]})
    assert started.status_code == 202 and started.json()["audiences"] == ["Department leaders", "Operations leaders"]
    searches = client.get("/api/content/searches").json()
    assert searches[0]["status"] == "completed" and searches[0]["total"] == 4
    assert [topic["key"] for topic in client.get("/api/content/topics").json()] == ["ai_agents", "automation", "sovereignty"]


def test_each_query_carries_the_audience_words():
    with Session(create_app("sqlite://").state.engine) as session:
        audience = ensure_audiences(session)[3]
        assert all(query.endswith("consultant agency clients") for query in queries_for(TOPICS["automation"], audience))


@pytest.mark.sqlite_only
def test_demo_mode_keeps_its_canned_complaints_out_of_the_real_database(monkeypatch, tmp_path):
    from issue_radar.main import app_from_env

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ISSUE_RADAR_DB", raising=False)
    monkeypatch.setenv("ISSUE_RADAR_DEMO", "1")
    assert "issue-radar-demo.db" in str(app_from_env().state.engine.url)
    monkeypatch.setenv("ISSUE_RADAR_DEMO", "0")
    assert str(app_from_env().state.engine.url).endswith("data/issue-radar.db")


def test_results_without_a_link_a_reader_can_open_are_never_kept():
    from issue_radar.content import openable, search_pair

    assert not openable("/go/v1/AVfzK3hGmkBG")
    assert not openable("https://demo.invalid/web/x/0/1")
    assert openable("https://www.reddit.com/r/automation/1")

    class Redirects(FakeFinder):
        def search(self, query, include_domains=None, max_results=8, when=None):
            return [SearchHit(url="/go/v1/abc", title="Is n8n ok?", text=""), AGENT]

    with Session(create_app("sqlite://").state.engine) as session:
        audience = ensure_audiences(session)[0]
        assert [hit.url for hit in search_pair(Redirects(), TOPICS["ai_agents"], audience)] == [AGENT.url]
