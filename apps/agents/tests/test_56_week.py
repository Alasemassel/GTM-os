"""This week: each agent's top few undecided items, decided with Act, Later or Drop, and what came of past decisions."""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar.main import create_app
from issue_radar.models import (
    Complaint, Conference, ContentQuestion, Issue, LinkedInLead, OutreachOrg, ScreenCheck, ScreenFinding, ScreenRuling, ScreenRun,
    Setting, TrackedApp, TriageItem, utcnow,
)


def make():
    app = create_app("sqlite://")
    return app, TestClient(app, base_url="http://127.0.0.1")


def seed(app):
    now = utcnow()
    with Session(app.state.engine) as session:
        wahed = TrackedApp(name="Wahed", name_key="wahed")
        big, small = Issue(title="Withdrawals take 5+ days"), Issue(title="Login loops")
        vague = Issue(title="General dissatisfaction, no detail")
        session.add_all([wahed, big, small, vague])
        session.commit()
        for n in range(4):
            session.add(Complaint(app_id=wahed.id, source="app_store", posted_at=now, text="x", issue_id=big.id, content_hash=f"b{n}"))
        session.add(Complaint(app_id=wahed.id, source="app_store", posted_at=now, text="x", issue_id=small.id, content_hash="s0"))
        for n in range(9):
            session.add(Complaint(app_id=wahed.id, source="app_store", posted_at=now, text="x", issue_id=vague.id, content_hash=f"v{n}"))
        run = ScreenRun(date_from=date(2026, 1, 1), date_to=date(2026, 12, 1), status="completed", finished_at=now)
        session.add(run)
        session.commit()
        session.add_all([
            ScreenCheck(run_id=run.id, ticker="NVDA", name="NVIDIA", weight=9.0),
            ScreenFinding(run_id=run.id, ticker="NVDA", company="NVIDIA", kind="operations", deal_date=date(2026, 3, 1), summary="s", url="https://a.example/2"),
            ContentQuestion(key="a", question="Is it halal?", audience="New investors", topic="islamic", url="https://islamqa.info/1", seen=3),
            ContentQuestion(key="b", question="Roth or 401k?", audience="New investors", topic="us", url="https://www.reddit.com/r/x/1"),
            OutreachOrg(kind="msa", key="m1", name="MSA at UT", state="TX", fit=5, url="https://ut.example", contact="msa@ut.example"),
            OutreachOrg(kind="msa", key="m2", name="Weak MSA", state="NV", fit=1, url="https://w.example", contact="w@w.example"),
            OutreachOrg(kind="msa", key="m3", name="Done MSA", state="NV", fit=5, url="https://d.example", status="partner"),
            Conference(key="e1", name="Halal Expo USA", start_date=date.today() + timedelta(days=30), country="United States", url="https://e.example"),
            LinkedInLead(key="p1", name="Sam", headline="Engineer", profile_url="https://linkedin.com/in/p1", topic="esg", post_text="ESG funds?"),
        ])
        session.commit()
        return big.id, small.id


def agent(body, agent_id):
    return next(one for one in body["agents"] if one["id"] == agent_id)


def test_each_agent_brings_its_best_undecided_items():
    app, client = make()
    big, small = seed(app)
    body = client.get("/api/week").json()
    assert [one["id"] for one in body["agents"]] == ["radar", "screen", "conferences", "content", "msa", "mosque", "network", "linkedin"]
    assert [item["key"] for item in agent(body, "radar")["items"]] == [str(big), str(small)]  # most complaints first, vague buckets out
    assert agent(body, "radar")["items"][0]["days_left"] == 14
    assert [item["title"] for item in agent(body, "content")["items"]] == ["Is it halal?", "Roth or 401k?"]
    assert [item["title"] for item in agent(body, "msa")["items"]] == ["MSA at UT"]  # weak fit and decided ones stay out
    assert agent(body, "screen")["items"][0]["key"] == "NVDA"
    assert [action["id"] for action in agent(body, "screen")["items"][0]["actions"]] == ["exclude", "watch", "clear", "later"]
    assert agent(body, "linkedin")["items"][0]["title"] == "Sam"


def test_acting_and_dropping_change_the_item_where_it_lives():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        question = session.exec(select(ContentQuestion).where(ContentQuestion.key == "a")).one()
        org = session.exec(select(OutreachOrg).where(OutreachOrg.key == "m1")).one()
        lead = session.exec(select(LinkedInLead)).one()
        event = session.exec(select(Conference)).one()
    assert client.post(f"/api/week/content/{question.id}", json={"action": "act"}).status_code == 200
    assert client.post(f"/api/week/msa/{org.id}", json={"action": "drop"}).status_code == 200
    assert client.post(f"/api/week/linkedin/{lead.id}", json={"action": "act"}).status_code == 200
    assert client.post(f"/api/week/conferences/{event.id}", json={"action": "act"}).status_code == 200
    assert client.post("/api/week/screen/NVDA", json={"action": "exclude"}).status_code == 200
    with Session(app.state.engine) as session:
        assert session.get(ContentQuestion, question.id).status == "saved"
        assert session.get(OutreachOrg, org.id).status == "not_for_us"
        assert session.get(LinkedInLead, lead.id).status == "interested"
        assert session.get(Conference, event.id).stage == "interested"
        assert session.get(ScreenRuling, "NVDA").ruling == "exclude"
    body = client.get("/api/week").json()
    assert agent(body, "content")["items"][0]["title"] == "Roth or 401k?"
    assert agent(body, "screen")["items"] == []
    assert body["decided_this_week"] == 5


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
    assert [item["title"] for item in agent(client.get("/api/week").json(), "content")["items"]] == ["Roth or 401k?"]
    with Session(app.state.engine) as session:
        row = session.exec(select(TriageItem).where(TriageItem.agent == "content", TriageItem.key == str(question.id))).one()
        row.later_until = utcnow() - timedelta(days=1)
        session.add(row)
        session.commit()
        assert session.get(ContentQuestion, question.id).status == "new"
    assert "Is it halal?" in [item["title"] for item in agent(client.get("/api/week").json(), "content")["items"]]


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
    assert [item["title"] for item in content["items"]] == ["Roth or 401k?"]
    assert content["expired"] == 1


def test_one_agent_shows_its_whole_queue_for_quick_review():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        session.add_all([ContentQuestion(key=f"q{n}", question=f"Question {n}?", audience="New investors", topic="us", url=f"https://reddit.com/{n}") for n in range(8)])
        session.commit()
    assert len(agent(client.get("/api/week").json(), "content")["items"]) == 5
    whole = client.get("/api/week?agent=content").json()
    assert [one["id"] for one in whole["agents"]] == ["content"]
    assert len(whole["agents"][0]["items"]) == 10
    assert whole["agents"][0]["left"] == 10


def test_results_follow_each_agent_from_found_to_won():
    app, client = make()
    seed(app)
    msa = agent(client.get("/api/week").json(), "msa")["results"]
    assert msa == [{"label": "Found", "count": 3}, {"label": "Interested", "count": 1}, {"label": "Contacted", "count": 1},
                   {"label": "Talking", "count": 1}, {"label": "Partner", "count": 1}]


def test_hibernated_agents_are_left_out_and_unknown_actions_refused():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        session.add(Setting(key="hibernated", value="linkedin,screen"))
        session.commit()
    assert "linkedin" not in [one["id"] for one in client.get("/api/week").json()["agents"]]
    assert client.post("/api/week/content/1", json={"action": "exclude"}).status_code == 422
    assert client.post("/api/week/content/999", json={"action": "act"}).status_code == 404
    assert client.post("/api/week/linkedin/1", json={"action": "act"}).status_code == 409
