"""This week: each agent's top few undecided items, decided with Act, Later or Drop, and what came of past decisions."""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar.main import create_app
from issue_radar.models import (
    Complaint, Conference, ContentQuestion, Issue, LinkedInLead, OutreachOrg, Setting, TrackedApp, TriageItem, utcnow,
)


def make():
    app = create_app("sqlite://")
    return app, TestClient(app, base_url="http://127.0.0.1")


def seed(app):
    now = utcnow()
    with Session(app.state.engine) as session:
        zapier = TrackedApp(name="Zapier", name_key="zapier")
        big, small = Issue(title="Runs fail without an error"), Issue(title="Login loops")
        vague = Issue(title="General dissatisfaction, no detail")
        session.add_all([zapier, big, small, vague])
        session.commit()
        for n in range(4):
            session.add(Complaint(app_id=zapier.id, source="app_store", posted_at=now, text="x", issue_id=big.id, content_hash=f"b{n}"))
        session.add(Complaint(app_id=zapier.id, source="app_store", posted_at=now, text="x", issue_id=small.id, content_hash="s0"))
        for n in range(9):
            session.add(Complaint(app_id=zapier.id, source="app_store", posted_at=now, text="x", issue_id=vague.id, content_hash=f"v{n}"))
        session.add_all([
            ContentQuestion(key="a", question="How do I build an AI agent without code?", audience="Operations leads", topic="ai_agents",
                            url="https://www.reddit.com/r/nocode/1", seen=3),
            ContentQuestion(key="b", question="Can I self-host an agent builder?", audience="Operations leads", topic="sovereignty",
                            url="https://www.reddit.com/r/selfhosted/1"),
            OutreachOrg(kind="starter", key="s1", name="Collectif des Consultants Indépendants", city="Paris", state="FR", fit=5,
                        url="https://cci.example", contact="contact@cci.example", why="Over 900 independent consultants."),
            OutreachOrg(kind="starter", key="s2", name="Weak Network", state="BE", fit=1, url="https://w.example", contact="contact@w.example"),
            OutreachOrg(kind="starter", key="s3", name="Done Network", state="GB", fit=5, url="https://d.example", status="partner"),
            OutreachOrg(kind="starter", key="s4", name="No Contact Club", state="FR", fit=5, url="https://n.example", contact="jean.dupont@n.example"),
            Conference(key="e1", name="AI Agents Summit Paris", start_date=date.today() + timedelta(days=30), country="France", url="https://e.example"),
            LinkedInLead(key="p1", name="Sam", headline="Engineer", profile_url="https://linkedin.com/in/p1", topic="agents", post_text="AI agents for my team?"),
            LinkedInLead(key="p2", kind="starter", name="Ines", headline="Independent consultant", profile_url="https://linkedin.com/in/p2",
                         topic="starter_posts", post_text="As a freelance consultant I want AI to draft my reports."),
        ])
        session.commit()
        return big.id, small.id


def agent(body, agent_id):
    return next(one for one in body["agents"] if one["id"] == agent_id)


def ids(app):
    with Session(app.state.engine) as session:
        org = session.exec(select(OutreachOrg).where(OutreachOrg.key == "s1")).one()
        sam = session.exec(select(LinkedInLead).where(LinkedInLead.key == "p1")).one()
        ines = session.exec(select(LinkedInLead).where(LinkedInLead.key == "p2")).one()
        return org.id, sam.id, ines.id


def test_each_agent_brings_its_best_undecided_items():
    app, client = make()
    big, small = seed(app)
    org, _sam, ines = ids(app)
    body = client.get("/api/week").json()
    assert [one["id"] for one in body["agents"]] == ["radar", "linkedin", "starter", "content", "conferences"]
    assert [item["key"] for item in agent(body, "radar")["items"]] == [str(big), str(small)]  # most complaints first, vague buckets out
    assert agent(body, "radar")["items"][0]["days_left"] == 14
    assert [item["title"] for item in agent(body, "content")["items"]] == ["How do I build an AI agent without code?", "Can I self-host an agent builder?"]
    # weak fit, no general contact and decided ones stay out; the people found on LinkedIn come after the organizations
    starter = agent(body, "starter")["items"]
    assert [(item["key"], item["title"]) for item in starter] == [(str(org), "Collectif des Consultants Indépendants"), (f"p{ines}", "Ines")]
    assert [action["label"] for action in starter[0]["actions"]] == ["Reach out", "Later", "Drop"]
    assert [item["title"] for item in agent(body, "linkedin")["items"]] == ["Sam"]  # Starter Pack prospects have their own queue
    assert agent(body, "conferences")["items"][0]["title"] == "AI Agents Summit Paris"


def test_acting_and_dropping_change_the_item_where_it_lives():
    app, client = make()
    seed(app)
    org, sam, ines = ids(app)
    with Session(app.state.engine) as session:
        question = session.exec(select(ContentQuestion).where(ContentQuestion.key == "a")).one()
        event = session.exec(select(Conference)).one()
    assert client.post(f"/api/week/content/{question.id}", json={"action": "act"}).status_code == 200
    assert client.post(f"/api/week/starter/{org}", json={"action": "drop"}).status_code == 200
    assert client.post(f"/api/week/starter/p{ines}", json={"action": "act"}).status_code == 200
    assert client.post(f"/api/week/linkedin/{sam}", json={"action": "act"}).status_code == 200
    assert client.post(f"/api/week/conferences/{event.id}", json={"action": "act"}).status_code == 200
    with Session(app.state.engine) as session:
        assert session.get(ContentQuestion, question.id).status == "saved"
        assert session.get(OutreachOrg, org).status == "not_for_us"
        assert session.get(LinkedInLead, ines).status == "interested"
        assert session.get(LinkedInLead, sam).status == "interested"
        assert session.get(Conference, event.id).stage == "interested"
    body = client.get("/api/week").json()
    assert agent(body, "content")["items"][0]["title"] == "Can I self-host an agent builder?"
    assert agent(body, "starter")["items"] == []
    assert body["decided_this_week"] == 5


def test_each_queue_decides_only_its_own_items():
    app, client = make()
    seed(app)
    _org, sam, ines = ids(app)
    assert client.post(f"/api/week/linkedin/{ines}", json={"action": "act"}).status_code == 404  # a Starter Pack prospect
    assert client.post(f"/api/week/starter/p{sam}", json={"action": "act"}).status_code == 404  # a LinkedIn lead
    assert client.post("/api/week/starter/pX", json={"action": "act"}).status_code == 404
    assert client.post("/api/week/screen/NVDA", json={"action": "act"}).status_code == 404  # no such agent any more


def test_focus_on_an_issue_in_one_press():
    app, client = make()
    big, small = seed(app)
    assert client.post(f"/api/week/radar/{big}", json={"action": "act"}).status_code == 200
    assert client.post(f"/api/week/radar/{small}", json={"action": "drop"}).status_code == 200
    with Session(app.state.engine) as session:
        assert session.get(Issue, big).column == "focus"
        assert session.get(Issue, small).column == "dismissed"


def test_later_hides_an_item_for_four_weeks():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        question = session.exec(select(ContentQuestion).where(ContentQuestion.key == "a")).one()
    client.post(f"/api/week/content/{question.id}", json={"action": "later"})
    assert [item["title"] for item in agent(client.get("/api/week").json(), "content")["items"]] == ["Can I self-host an agent builder?"]
    with Session(app.state.engine) as session:
        row = session.exec(select(TriageItem).where(TriageItem.agent == "content", TriageItem.key == str(question.id))).one()
        row.later_until = utcnow() - timedelta(days=1)
        session.add(row)
        session.commit()
        assert session.get(ContentQuestion, question.id).status == "new"
    assert "How do I build an AI agent without code?" in [item["title"] for item in agent(client.get("/api/week").json(), "content")["items"]]


def test_an_item_left_undecided_for_two_weeks_makes_room_for_the_next():
    app, client = make()
    seed(app)
    client.get("/api/week")  # shown once: its two weeks start now
    with Session(app.state.engine) as session:
        for row in session.exec(select(TriageItem).where(TriageItem.agent == "content")).all():
            if row.key == str(session.exec(select(ContentQuestion.id).where(ContentQuestion.key == "a")).one()):
                row.shown_at = utcnow() - timedelta(days=15)
                session.add(row)
        session.commit()
    content = agent(client.get("/api/week").json(), "content")
    assert [item["title"] for item in content["items"]] == ["Can I self-host an agent builder?"]
    assert content["expired"] == 1


def test_one_agent_shows_its_whole_queue_for_quick_review():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        session.add_all([ContentQuestion(key=f"q{n}", question=f"Question {n}?", audience="Operations leads", topic="automation",
                                         url=f"https://reddit.com/{n}") for n in range(8)])
        session.commit()
    assert len(agent(client.get("/api/week").json(), "content")["items"]) == 5
    whole = client.get("/api/week?agent=content").json()
    assert [one["id"] for one in whole["agents"]] == ["content"]
    assert len(whole["agents"][0]["items"]) == 10
    assert whole["agents"][0]["left"] == 10
    assert client.get("/api/week?agent=screen").status_code == 404


def test_results_follow_each_agent_from_found_to_won():
    app, client = make()
    seed(app)
    starter = agent(client.get("/api/week").json(), "starter")["results"]
    # four organizations and one person on LinkedIn, one organization a partner
    assert starter == [{"label": "Found", "count": 5}, {"label": "Interested", "count": 1}, {"label": "Contacted", "count": 1},
                       {"label": "Talking", "count": 1}, {"label": "Joined", "count": 1}]


def test_hibernated_agents_are_left_out_and_unknown_actions_refused():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        session.add(Setting(key="hibernated", value="linkedin,starter"))
        session.commit()
    shown = [one["id"] for one in client.get("/api/week").json()["agents"]]
    assert "linkedin" not in shown and "starter" not in shown
    assert client.post("/api/week/content/1", json={"action": "exclude"}).status_code == 422
    assert client.post("/api/week/content/999", json={"action": "act"}).status_code == 404
    assert client.post("/api/week/linkedin/1", json={"action": "act"}).status_code == 409
    assert client.post("/api/week/starter/p1", json={"action": "act"}).status_code == 409
