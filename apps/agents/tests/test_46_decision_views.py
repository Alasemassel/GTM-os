"""The Decisions page's answers: specific issues ranked with the noise left out, problem areas as each app's share,
who to contact first, the next questions to write about, and the events still to decide on."""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.decisions import NO_AREA, area_of, score
from issue_radar.main import create_app
from issue_radar.models import Complaint, Conference, ContentQuestion, Issue, OutreachOrg, StoreReview, TrackedApp, utcnow


def make():
    app = create_app("sqlite://")
    return app, TestClient(app, base_url="http://127.0.0.1")


def seed(app) -> dict[str, int]:
    now = utcnow()
    with Session(app.state.engine) as session:
        wahed = TrackedApp(name="Wahed", name_key="wahed", starred=True)
        vanguard = TrackedApp(name="Vanguard", name_key="vanguard")
        crash = Issue(title="App crashes on login", theme="Reliability")
        fees = Issue(title="Fees and charges", theme="Fees")
        noise = Issue(title="General dissatisfaction, no detail", theme="Other")
        rare = Issue(title="Tax form missing", theme="Tax")
        session.add_all([wahed, vanguard, crash, fees, noise, rare])
        session.commit()
        rows = (
            [(crash, wahed, 10, 3)] * 3 + [(crash, vanguard, 10, 3)] * 2  # 5, both apps, recent, severe
            + [(fees, vanguard, 120, 2)] * 6  # 6, one app, older
            + [(noise, wahed, 5, 1)] * 9  # names no problem: never ranked
            + [(rare, wahed, 5, 2)] * 2  # too few to rank
        )
        for n, (issue, owner, days, severity) in enumerate(rows):
            text = "the app is bad" if issue is noise else "it broke"
            session.add(Complaint(app_id=owner.id, source="app_store", posted_at=now - timedelta(days=days), text=text, severity=severity, issue_id=issue.id, content_hash=f"c{n}"))
        session.add(Complaint(app_id=wahed.id, source="google_play", posted_at=now - timedelta(days=3), text="cannot withdraw my money", issue_id=noise.id, content_hash="w"))
        for n, rating in enumerate((1, 2, 5, 5)):
            session.add(StoreReview(store="app_store", review_id=f"r{n}", app_id=wahed.id, rating=rating, review_date=now - timedelta(days=4)))
        session.add_all([
            OutreachOrg(kind="mosque", key="a", name="Strong with contact", state="VA", fit=5, seen=2, contact="info@a.org", url="https://a.org"),
            OutreachOrg(kind="msa", key="b", name="Strong, no contact", state="VA", fit=5, url="https://b.org"),
            OutreachOrg(kind="msa", key="c", name="Already contacted", state="TX", fit=5, contact="https://c.org/contact", url="https://c.org", status="contacted"),
            OutreachOrg(kind="msa", key="d", name="Weak", state="TX", fit=2, contact="x@d.org", url="https://d.org"),
            ContentQuestion(key="q1", question="Asked once", audience="New investors", topic="us", url="https://reddit.com/1"),
            ContentQuestion(key="q2", question="Asked three times", audience="New investors", topic="us", url="https://reddit.com/2", seen=3),
            ContentQuestion(key="q3", question="Saved", audience="New investors", topic="islamic", url="https://reddit.com/3", status="saved"),
            ContentQuestion(key="q4", question="Used", audience="New investors", topic="islamic", url="https://reddit.com/4", status="used"),
            Conference(key="e1", name="Next month", start_date=date.today() + timedelta(days=30), country="Qatar", url="https://e.example/1"),
            Conference(key="e2", name="Ruled out", start_date=date.today() + timedelta(days=40), country="Qatar", url="https://e.example/2", stage="not_for_us"),
            Conference(key="e3", name="Last year", start_date=date.today() - timedelta(days=40), country="Qatar", url="https://e.example/3"),
            Conference(key="e4", name="Date not out", start_date=date(date.today().year, 1, 1), date_known="year", country="United States", url="https://e.example/4"),
        ])
        session.commit()
        return {"crash": crash.id, "fees": fees.id}


def test_specific_issues_are_ranked_and_noise_is_counted_apart():
    app, client = make()
    ids = seed(app)
    product = client.get("/api/decisions").json()["product"]
    assert [issue["id"] for issue in product["aim"]] == [ids["crash"], ids["fees"]]
    crash = product["aim"][0]
    assert crash["complaints"] == 5 and crash["apps"] == 2 and crash["direct"] == 3 and crash["severity"] == 3.0
    assert crash["last_90_days"] == 5 and crash["area"] == "Reliability"
    assert product["noise"] == 9  # "the app is bad" names nothing
    assert product["specific"] == 5 + 6 + 2 + 1  # the noise bucket's withdrawal complaint still counts under Funding


def test_problem_areas_are_each_apps_share_with_direct_competitors_first():
    app, client = make()
    seed(app)
    product = client.get("/api/decisions").json()["product"]
    assert product["area_apps"] == ["Wahed", "Vanguard"] and product["starred"] == ["Wahed"]
    shares = {row["area"]: row["share"] for row in product["areas"]}
    assert shares["Reliability"] == [50, 25]  # Wahed: 3 of 6 specific; Vanguard: 2 of 8
    assert shares["Fees"] == [0, 75]
    assert shares["Funding"] == [17, 0]
    assert product["ratings"] == [{"app": "Wahed", "starred": True, "reviews": 4, "average": 3.25, "low": 50}]


def test_area_of_falls_back_to_the_words():
    assert area_of(Issue(title="Other complaints", theme="Other"), "my withdrawal is stuck") == "Funding"
    assert area_of(None, "love it") == NO_AREA
    assert score(10, 3, 1.0, True) > score(10, 3, 1.0, False) > score(10, 3, 0.25, False)


def test_contact_first_lists_strong_reachable_new_ones():
    app, client = make()
    seed(app)
    field = client.get("/api/decisions").json()["field"]
    assert [org["name"] for org in field["contact"]] == ["Strong with contact"]
    assert field["reachable"] == 1
    assert field["all_states"] == [{"state": "TX", "msas": 1, "mosques": 0, "networks": 0}, {"state": "VA", "msas": 1, "mosques": 1, "networks": 0}]


def test_next_questions_put_saved_then_most_asked_first():
    app, client = make()
    seed(app)
    nxt = client.get("/api/decisions").json()["messaging"]["next"]
    assert [question["question"] for question in nxt] == ["Saved", "Asked three times", "Asked once"]


def test_events_left_to_decide_are_ahead_and_not_ruled_out():
    app, client = make()
    seed(app)
    events = client.get("/api/decisions").json()["events"]
    assert [event["name"] for event in events["events"]] == ["Date not out", "Next month"]
    assert events["undecided"] == 2
