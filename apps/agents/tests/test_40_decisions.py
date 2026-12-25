"""The Decisions page: the agents' findings grouped by the decision they feed."""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.decisions import channel
from issue_radar.main import create_app
from issue_radar.models import (
    Audience, Complaint, Conference, ContentQuestion, Issue, OutreachOrg, ScreenCheck, ScreenFinding, ScreenRun, TrackedApp, utcnow,
)


def make():
    app = create_app("sqlite://")
    return app, TestClient(app, base_url="http://127.0.0.1")


def seed(app):
    now = utcnow()
    with Session(app.state.engine) as session:
        wahed, betterment = TrackedApp(name="Wahed", name_key="wahed"), TrackedApp(name="Betterment", name_key="betterment")
        slow, hidden = Issue(title="Withdrawals take 5+ days"), Issue(title="Undisclosed transfer limits")
        session.add_all([wahed, betterment, slow, hidden])
        session.commit()
        rows = [(slow, betterment, 200)] * 4 + [(slow, wahed, 200)] + [(hidden, wahed, 5)] * 2
        for n, (issue, app_row, days) in enumerate(rows):
            session.add(Complaint(app_id=app_row.id, source="app_store", posted_at=now - timedelta(days=days), text="x", issue_id=issue.id, content_hash=f"h{n}"))
        run = ScreenRun(date_from=date(2026, 1, 1), date_to=date(2026, 12, 1), status="completed", finished_at=now)
        session.add(run)
        session.commit()
        session.add_all([
            Complaint(app_id=wahed.id, source="google_play", posted_at=now - timedelta(days=3), text="y", content_hash="u1"),
            Complaint(app_id=wahed.id, source="google_play", posted_at=now - timedelta(days=900), text="z", issue_id=slow.id, content_hash="old"),
            ScreenCheck(run_id=run.id, ticker="NVDA", name="NVIDIA", weight=9.08), ScreenCheck(run_id=run.id, ticker="TGT", name="Target", weight=0.22),
            ScreenFinding(run_id=run.id, ticker="TGT", company="Target", kind="settlements", deal_date=date(2026, 3, 1), summary="s", url="https://a.example/1"),
            ScreenFinding(run_id=run.id, ticker="NVDA", company="NVIDIA", kind="operations", deal_date=date(2026, 3, 1), summary="s", url="https://a.example/2"),
            Audience(name="New investors", position=0), Audience(name="Finance professionals", position=1),
            ContentQuestion(key="a", question="Is it halal?", audience="Finance professionals", topic="islamic", url="https://islamqa.info/1"),
            ContentQuestion(key="b", question="Roth or 401k?", audience="New investors", topic="us", url="https://www.reddit.com/r/x/1"),
            ContentQuestion(key="c", question="Old?", audience="New investors", topic="us", url="/go/v1/broken"),
            OutreachOrg(kind="msa", key="m1", name="MSA at UT", city="Austin", state="TX", fit=5, url="https://ut.example"),
            OutreachOrg(kind="mosque", key="q1", name="Masjid", city="Houston", state="TX", fit=4, url="https://m.example", status="contacted"),
            OutreachOrg(kind="msa", key="m2", name="Weak MSA", city="Reno", state="NV", fit=2, url="https://w.example"),
            Conference(key="e1", name="Halal Expo USA", start_date=date.today() + timedelta(days=30), country="United States", city="Chicago", url="https://e.example"),
        ])
        session.commit()
        return slow.id, hidden.id


def test_product_shows_pain_by_app_and_what_is_rising():
    app, client = make()
    slow, hidden = seed(app)
    product = client.get("/api/decisions").json()["product"]
    assert product["apps"] == ["Betterment", "Wahed"]
    assert product["issues"][0] == {"id": slow, "title": "Withdrawals take 5+ days", "column": "inbox", "total": 5, "by_app": [4, 1]}
    assert [issue["id"] for issue in product["rising"]] == [hidden]


def test_compliance_ranks_holdings_by_weight_and_keeps_rulings():
    app, client = make()
    seed(app)
    holdings = client.get("/api/decisions").json()["compliance"]["holdings"]
    assert [holding["ticker"] for holding in holdings] == ["NVDA", "TGT"]
    assert client.put("/api/decisions/rulings/nvda", json={"ruling": "watch"}).json() == {"ticker": "NVDA", "ruling": "watch"}
    compliance = client.get("/api/decisions").json()["compliance"]
    assert compliance["holdings"][0]["ruling"] == "watch" and compliance["unruled"] == 1
    client.put("/api/decisions/rulings/NVDA", json={"ruling": None})
    assert client.get("/api/decisions").json()["compliance"]["unruled"] == 2
    assert client.put("/api/decisions/rulings/NVDA", json={"ruling": "maybe"}).status_code == 422


def test_messaging_follows_the_audience_order_and_counts_channels_without_broken_links():
    app, client = make()
    seed(app)
    audiences = client.get("/api/decisions").json()["messaging"]["audiences"]
    assert [audience["name"] for audience in audiences] == ["New investors", "Finance professionals"]
    assert audiences[0]["us"] == 1 and audiences[0]["channels"]["reddit.com"] == 1
    assert audiences[1]["channels"]["islamqa.info"] == 1
    assert channel("https://archive-1446.islamqa.info/x") == "islamqa.info" and channel("https://notreddit.com/") == "other"


def test_field_ranks_states_by_strong_orgs_with_the_pipeline_and_next_events():
    app, client = make()
    seed(app)
    field = client.get("/api/decisions").json()["field"]
    assert field["states"] == [{"state": "TX", "msas": 1, "mosques": 1, "networks": 0, "cities": ["Austin", "Houston"]}]
    assert field["pipeline"] == {"found": 3, "strong": 2, "contacted": 1, "partners": 0}
    assert [event["name"] for event in field["events"]] == ["Halal Expo USA"]


def test_an_empty_app_still_answers():
    app, client = make()
    data = client.get("/api/decisions").json()
    assert data["product"]["issues"] == [] and data["compliance"]["holdings"] == [] and data["field"]["states"] == []


def test_the_period_counts_the_last_twelve_months_by_default_and_says_what_is_grouped():
    app, client = make()
    slow, _hidden = seed(app)
    product = client.get("/api/decisions").json()["product"]
    assert product["issues"][0]["total"] == 5  # the review from 900 days ago is left out
    assert {row["app"]: (row["grouped"], row["total"]) for row in product["grouping"]} == {"Betterment": (4, 4), "Wahed": (3, 4)}
    assert client.get("/api/decisions?period=all").json()["product"]["issues"][0]["total"] == 6
    week = client.get("/api/decisions?period=week").json()
    assert week["period"] == "week" and week["product"]["issues"][0]["total"] == 6  # all found today
    assert client.get("/api/decisions?period=month").status_code == 422


def test_holdings_rank_by_weight_times_evidence_and_new_ones_are_marked():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        run = ScreenRun(date_from=date(2026, 1, 1), date_to=date(2026, 12, 1), status="completed", finished_at=utcnow())
        session.add(run)
        session.commit()
        session.add_all([
            ScreenCheck(run_id=run.id, ticker="NVDA", name="NVIDIA", weight=9.08), ScreenCheck(run_id=run.id, ticker="MSFT", name="Microsoft", weight=4.0),
            ScreenFinding(run_id=run.id, ticker="NVDA", company="NVIDIA", kind="operations", deal_date=date(2026, 3, 1), summary="s", url="https://a.example/3"),
            *[ScreenFinding(run_id=run.id, ticker="MSFT", company="Microsoft", kind="operations", deal_date=date(2026, 3, 1), summary="s", url=f"https://a.example/m{n}") for n in range(3)],
        ])
        session.commit()
    compliance = client.get("/api/decisions").json()["compliance"]
    assert [(holding["ticker"], holding["new"]) for holding in compliance["holdings"]] == [("MSFT", True), ("NVDA", False)]
    assert [holding["ticker"] for holding in client.get("/api/decisions?period=week").json()["compliance"]["holdings"]] == ["MSFT"]


def test_metros_count_strong_orgs_and_the_events_in_their_city():
    app, client = make()
    seed(app)
    with Session(app.state.engine) as session:
        session.add(OutreachOrg(kind="mosque", key="q2", name="Masjid 2", city="Chicago", state="IL", fit=5, url="https://c.example"))
        session.commit()
    metros = client.get("/api/decisions").json()["field"]["metros"]
    assert metros[0] == {"city": "Chicago", "state": "IL", "msas": 0, "mosques": 1, "networks": 0, "events": ["Halal Expo USA"]}
    assert {(metro["city"], metro["state"]) for metro in metros} == {("Chicago", "IL"), ("Austin", "TX"), ("Houston", "TX")}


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
        wahed = TrackedApp(name="Wahed", name_key="wahed")
        steady, growing = Issue(title="Fees are high", theme="Fees"), Issue(title="Accounts locked", theme="Trust")
        session.add_all([wahed, steady, growing])
        session.commit()
        n = 0
        for issue, days, count in [(steady, 10, 20), (steady, 60, 10), (growing, 10, 9), (growing, 60, 3)]:
            for _ in range(count):
                n += 1
                session.add(Complaint(app_id=wahed.id, source="app_store", posted_at=now - timedelta(days=days), found_at=now, text="x", issue_id=issue.id, content_hash=f"t{n}"))
        for k in range(30):  # web pages with no date: posted is when they were read
            session.add(Complaint(app_id=wahed.id, source="web", posted_at=now, found_at=now, text="y", issue_id=steady.id, content_hash=f"w{k}"))
        session.commit()
        aim = {row["title"]: row for row in problems(session, now, "all")["aim"]}
        rising = [row["title"] for row in product(session, now, "all")["rising"]]
    assert aim["Fees are high"]["last_90_days"] == 30  # the 30 undated ones are left out
    assert aim["Fees are high"]["all_last_90_days"] == 42
    # Both doubled in count this month, but only "Accounts locked" grew as a share (9/29 against 3/13).
    assert rising == ["Accounts locked"]
