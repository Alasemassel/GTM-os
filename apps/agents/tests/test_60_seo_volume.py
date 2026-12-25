"""Search volume: AI-named search phrases for forum questions, and Google's monthly searches for them through Firecrawl.
Both the model and Firecrawl are faked here, so no quota or credits are spent."""

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar import settings as settings_module
from issue_radar import seo_volume
from issue_radar.agents.fake import FakeAgent
from issue_radar.main import create_app
from issue_radar.models import ApiUsage, ContentQuestion, SeoKeyword, SeoQuestionPhrase, SeoVolume
from issue_radar.priorities import Volumes, build, demand_of, monthly_of

PHRASES = {"phrases": {"1": ["automate invoices", "How to automate invoices?", "invoices", "automate invoices"], "2": ["ai agent builder", "ai agent builders"]}}


def reply(records, status=200, **extra):
    data = {"success": True, "data": {"alexandria": [{"data": {"status_code": 20000, "tasks": [{"result": records}]}}], "metadata": {"creditsUsed": 38}}, **extra}
    return httpx.Response(status, json=data)


@pytest.fixture()
def agent() -> FakeAgent:
    return FakeAgent({})


@pytest.fixture()
def app(agent):
    return create_app(database_url="sqlite://", agent_factory=lambda _session: agent)


@pytest.fixture()
def client(app):
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        with Session(app.state.engine) as session:
            session.add(ContentQuestion(key="a", question="How do I automate my invoices?", angle="", audience="new", topic="automation", url="https://x/1", seen=3, status="new"))
            session.add(ContentQuestion(key="b", question="Are there AI agent builders worth paying for?", angle="", audience="new", topic="ai_agents", url="https://x/2", seen=1, status="new"))
            session.add(ContentQuestion(key="c", question="Old one", angle="", audience="new", topic="automation", url="https://x/3", seen=9, status="dismissed"))
            session.commit()
        yield test_client


def with_key(app):
    with Session(app.state.engine) as session:
        settings_module.update(session, {"firecrawl_api_key": "fc-test"})


def test_phrases_are_named_cleaned_and_kept(client, agent, app):
    agent.digest_reply = __import__("json").dumps(PHRASES)
    plan = client.get("/api/seo/volumes").json()
    assert plan["questions_without_phrases"] == 2 and plan["phrase_prompts"] == 1 and plan["phrases"] == 0

    done = client.post("/api/seo/phrases", json={}).json()
    assert done["named"] == 2 and done["left"] == 0
    with Session(app.state.engine) as session:
        rows = {(row.question_id, row.phrase) for row in session.exec(select(SeoQuestionPhrase)).all()}
    # cleaned to lower case without punctuation, one-word searches and repeats dropped
    assert rows == {(1, "automate invoices"), (1, "how to automate invoices"), (2, "ai agent builder"), (2, "ai agent builders")}
    assert "How do I automate my invoices?" in agent.prompts[-1]
    assert done["plan"]["phrases"] == 4 and done["plan"]["to_look_up"] == 4 and done["plan"]["credits"] == 38

    assert client.post("/api/seo/phrases", json={}).json()["named"] == 0  # nothing left to name, no AI call
    agent.digest_reply = __import__("json").dumps({"phrases": {"1": ["automate invoices", "invoice automation"], "2": ["no code agent builder"]}})
    assert client.post("/api/seo/phrases", json={"redo": True}).json()["named"] == 2


def test_looking_up_volumes_needs_a_firecrawl_key(client):
    assert client.post("/api/seo/volumes").status_code == 422


def test_volumes_are_looked_up_once_saved_and_counted(client, agent, app, monkeypatch):
    agent.digest_reply = __import__("json").dumps(PHRASES)
    client.post("/api/seo/phrases", json={})
    with Session(app.state.engine) as session:
        session.add(SeoKeyword(keyword="ai agent platform"))
        session.commit()
    with_key(app)
    sent = []

    def fake_post(url, json, headers, timeout):
        sent.append(json)
        assert headers["Authorization"] == "Bearer fc-test" and url == seo_volume.ALEXANDRIA_URL
        return reply([
            {"keyword": "automate invoices", "search_volume": 880},
            {"keyword": "how to automate invoices", "search_volume": 590},
            {"keyword": "ai agent builder", "search_volume": 1900},
            {"keyword": "ai agent builders", "search_volume": 1900},
            {"keyword": "ai agent platform", "search_volume": None},
        ])

    monkeypatch.setattr(seo_volume.httpx, "post", fake_post)
    done = client.post("/api/seo/volumes").json()
    assert done["looked_up_now"] == 5 and done["with_numbers"] == 4 and done["to_look_up"] == 0
    options = sent[0]["alexandria"]["options"]
    assert sent[0]["alexandria"]["capability"] == "keywords/search-volume" and options["location_code"] == 2840
    assert set(options["keywords"]) == {"automate invoices", "how to automate invoices", "ai agent builder", "ai agent builders", "ai agent platform"}
    with Session(app.state.engine) as session:
        assert session.exec(select(SeoVolume).where(SeoVolume.phrase == "ai agent platform")).one().searches is None
        assert sum(row.units for row in session.exec(select(ApiUsage).where(ApiUsage.api == "firecrawl")).all()) == 38

    assert client.post("/api/seo/volumes").json()["looked_up_now"] == 0 and len(sent) == 1  # fresh: no second call

    topics = {topic["title"]: topic for topic in client.get("/api/seo/priorities").json()["topics"]}
    b = topics["How do I automate my invoices?"]["breakdown"]
    assert b["basis"] == "keyword_tool" and b["monthly_searches"] == 880 + 590 and b["demand"] == (880 + 590) * 3
    assert topics["Are there AI agent builders worth paying for?"]["breakdown"]["monthly_searches"] == 1900  # close variants count once
    assert topics["Are there AI agent builders worth paying for?"]["score"] > topics["How do I automate my invoices?"]["score"]

    tracked = client.get("/api/seo/dashboard").json()["keywords"]["tracked"][0]
    assert tracked["looked_up"] and tracked["monthly_searches"] is None


@pytest.mark.parametrize("response, said", [
    (httpx.Response(402, json={"success": False}), "out of credits"),
    (httpx.Response(401, json={"success": False}), "API key"),
    (httpx.Response(200, json={"success": True, "data": {"alexandria": [{"error": {"code": "terms_required", "message": "Accept the provider terms", "url": "https://www.firecrawl.dev/app/settings?tab=data-sources"}}]}}), "Accept the provider terms https://www.firecrawl.dev"),
])
def test_firecrawl_problems_are_said_plainly(client, agent, app, monkeypatch, response, said):
    agent.digest_reply = __import__("json").dumps(PHRASES)
    client.post("/api/seo/phrases", json={})
    with_key(app)
    monkeypatch.setattr(seo_volume.httpx, "post", lambda *args, **kwargs: response)
    failed = client.post("/api/seo/volumes")
    assert failed.status_code == 502 and said in failed.json()["detail"]
    with Session(app.state.engine) as session:
        assert not session.exec(select(SeoVolume)).all()


def test_demand_prefers_the_keyword_tool():
    assert demand_of(40, 3, None) == (75, "forums")
    assert demand_of(40, 3, 0) == (40, "google")  # Search Console counted more than the tool's zero
    assert demand_of(0, 3, 0) == (0, "keyword_tool")  # looked up: the forum guess no longer stands in
    assert demand_of(40, 3, 100) == (300, "keyword_tool")
    volumes = Volumes(searches={"ai agent builder": 1900, "ai agent builders": 1900, "no code agent builder": None})
    assert monthly_of(["ai agent builder", "ai agent builders", "no code agent builder"], volumes) == 1900
    assert monthly_of(["not looked up"], volumes) is None


def test_build_reads_phrases_for_each_question():
    question = ContentQuestion(id=7, key="k", question="How do I automate my invoices?", angle="", audience="new", topic="automation", url="https://x/1", seen=1, status="new")
    [topic] = build([question], [], volumes=Volumes(phrases={7: ["automate invoices"]}, searches={"automate invoices": 1000}))
    assert topic["breakdown"]["phrases"] == [{"phrase": "automate invoices", "searches": 1000, "looked_up": True}]
    assert topic["score"] == pytest.approx(3000 * 0.11, abs=0.1)
