"""The Decisions page: the agents' findings grouped by the decision they feed."""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.decisions import channel
from issue_radar.main import create_app
from issue_radar.models import Audience, Complaint, Conference, ContentQuestion, Issue, OutreachOrg, TrackedApp, utcnow


def make():
    app = create_app("sqlite://")
    return app, TestClient(app, base_url="http://127.0.0.1")


def seed(app):
    now = utcnow()
    with Session(app.state.engine) as session:
        n8n, zapier = TrackedApp(name="n8n", name_key="n8n"), TrackedApp(name="Zapier", name_key="zapier")
        failing, credits = Issue(title="Runs fail without an error"), Issue(title="Credits run out mid-month")
        session.add_all([n8n, zapier, failing, credits])
        session.commit()
        rows = [(failing, zapier, 200)] * 4 + [(failing, n8n, 200)] + [(credits, n8n, 5)] * 2
        for n, (issue, app_row, days) in enumerate(rows):
            session.add(Complaint(app_id=app_row.id, source="app_store", posted_at=now - timedelta(days=days), text="x", issue_id=issue.id, content_hash=f"h{n}"))
        session.add_all([
            Complaint(app_id=n8n.id, source="google_play", posted_at=now - timedelta(days=3), text="y", content_hash="u1"),
            Complaint(app_id=n8n.id, source="google_play", posted_at=now - timedelta(days=900), text="z", issue_id=failing.id, content_hash="old"),
            Audience(name="Operations leads", position=0), Audience(name="Independent experts", position=1),
            ContentQuestion(key="a", question="Can I self-host my agents?", audience="Independent experts", topic="sovereignty", url="https://community.n8n.io/t/1"),
            ContentQuestion(key="b", question="Zapier or Make for invoicing?", audience="Operations leads", topic="automation", url="https://www.reddit.com/r/x/1"),
            ContentQuestion(key="c", question="Old?", audience="Operations leads", topic="automation", url="/go/v1/broken"),
            OutreachOrg(kind="starter", key="s1", name="Collectif des Consultants Indépendants", city="Paris", state="FR", fit=5, url="https://cci.example"),
            OutreachOrg(kind="starter", key="s2", name="Founders Club Lyon", city="Lyon", state="FR", fit=4, url="https://f.example", status="contacted"),
            OutreachOrg(kind="starter", key="s3", name="Weak Network", city="Brussels", state="BE", fit=2, url="https://w.example"),
            Conference(key="e1", name="AI Agents Summit Paris", start_date=date.today() + timedelta(days=30), country="France", city="Paris", url="https://e.example"),
        ])
        session.commit()
        return failing.id, credits.id


def test_product_shows_pain_by_app_and_what_is_rising():
    app, client = make()
    failing, credits = seed(app)
    product = client.get("/api/decisions").json()["product"]
    assert product["apps"] == ["Zapier", "n8n"]
    assert product["issues"][0] == {"id": failing, "title": "Runs fail without an error", "column": "inbox", "total": 5, "by_app": [4, 1]}
    assert [issue["id"] for issue in product["rising"]] == [credits]


def test_messaging_follows_the_audience_order_and_counts_channels_without_broken_links():
    app, client = make()
    seed(app)
    audiences = client.get("/api/decisions").json()["messaging"]["audiences"]
    assert [audience["name"] for audience in audiences] == ["Operations leads", "Independent experts"]
    assert audiences[0]["topics"]["automation"] == 1 and audiences[0]["channels"]["reddit.com"] == 1
    assert audiences[1]["topics"]["sovereignty"] == 1 and audiences[1]["channels"]["community.n8n.io"] == 1
    assert channel("https://news.ycombinator.com/item?id=1") == "ycombinator.com" and channel("https://notreddit.com/") == "other"


def test_field_ranks_countries_by_strong_orgs_with_the_pipeline_and_next_events():
    app, client = make()
    seed(app)
    field = client.get("/api/decisions").json()["field"]
    assert field["countries"] == [{"country": "FR", "name": "France", "orgs": 2, "cities": ["Paris", "Lyon"], "events": ["AI Agents Summit Paris"]}]
    assert field["pipeline"] == {"found": 3, "strong": 2, "contacted": 1, "partners": 0}
    assert [event["name"] for event in field["events"]] == ["AI Agents Summit Paris"]


def test_an_empty_app_still_answers():
    app, client = make()
    data = client.get("/api/decisions").json()
    assert data["product"]["issues"] == [] and data["field"]["countries"] == [] and data["messaging"]["next"] == []
    assert "compliance" not in data


def test_the_period_counts_the_last_twelve_months_by_default_and_says_what_is_grouped():
    app, client = make()
    seed(app)
    product = client.get("/api/decisions").json()["product"]
    assert product["issues"][0]["total"] == 5  # the review from 900 days ago is left out
    assert {row["app"]: (row["grouped"], row["total"]) for row in product["grouping"]} == {"Zapier": (4, 4), "n8n": (3, 4)}
    assert client.get("/api/decisions?period=all").json()["product"]["issues"][0]["total"] == 6
    week = client.get("/api/decisions?period=week").json()
    assert week["period"] == "week" and week["product"]["issues"][0]["total"] == 6  # all found today
    assert client.get("/api/decisions?period=month").status_code == 422


def test_cities_count_strong_orgs_and_countries_count_the_events_held_there():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        session.add_all([
            OutreachOrg(kind="starter", key="s4", name="Bright Agents Guild", city="London", state="GB", fit=5, url="https://b.example"),
            Conference(key="e2", name="Automation Expo London", start_date=date.today() + timedelta(days=60), country="United Kingdom",
                       city="London", url="https://e.example/2"),
            Conference(key="e3", name="AI Week Berlin", start_date=date.today() + timedelta(days=20), country="Germany", city="Berlin", url="https://e.example/3"),
        ])
        session.commit()
    field = client.get("/api/decisions").json()["field"]
    assert [(row["country"], row["orgs"], row["events"]) for row in field["countries"]] == [
        ("FR", 2, ["AI Agents Summit Paris"]), ("GB", 1, ["Automation Expo London"]),  # no organizations searched in Germany
    ]
    assert field["cities"] == [{"city": "London", "country": "GB", "orgs": 1}, {"city": "Lyon", "country": "FR", "orgs": 1},
                               {"city": "Paris", "country": "FR", "orgs": 1}]


def test_hibernated_agents_are_listed_with_the_page():
    app, client = make()
    client.put("/api/agents/content/hibernate")
    assert client.get("/api/decisions").json()["hibernated"] == ["content"]


def test_trend_compares_shares_and_leaves_out_undated_complaints():
    """Every issue gains recent complaints when the sources favour recent posts; only a growing share is rising."""
    from issue_radar.decisions import problems, product

    app, _client = make()
    now = utcnow()
    with Session(app.state.engine) as session:
        zapier = TrackedApp(name="Zapier", name_key="zapier")
        steady, growing = Issue(title="Credits are expensive", theme="Pricing"), Issue(title="Runs time out", theme="Reliability")
        session.add_all([zapier, steady, growing])
        session.commit()
        n = 0
        for issue, days, count in [(steady, 10, 20), (steady, 60, 10), (growing, 10, 9), (growing, 60, 3)]:
            for _ in range(count):
                n += 1
                session.add(Complaint(app_id=zapier.id, source="app_store", posted_at=now - timedelta(days=days), found_at=now, text="x", issue_id=issue.id, content_hash=f"t{n}"))
        for k in range(30):  # web pages with no date: posted is when they were read
            session.add(Complaint(app_id=zapier.id, source="web", posted_at=now, found_at=now, text="y", issue_id=steady.id, content_hash=f"w{k}"))
        session.commit()
        aim = {row["title"]: row for row in problems(session, now, "all")["aim"]}
        rising = [row["title"] for row in product(session, now, "all")["rising"]]
    assert aim["Credits are expensive"]["last_90_days"] == 30  # the 30 undated ones are left out
    assert aim["Credits are expensive"]["all_last_90_days"] == 42
    # Both doubled in count this month, but only "Runs time out" grew as a share (9/29 against 3/13).
    assert rising == ["Runs time out"]
