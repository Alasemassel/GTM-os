"""One competitor's page: its finds grouped by issue, at /{slug}."""

from datetime import datetime, timedelta, timezone

from issue_radar.dashboard import slug
from issue_radar.models import Complaint, Issue, TrackedApp

TODAY = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def add(session, app, issue, n, source="app_store", days_ago=0):
    session.add(Complaint(app_id=app.id, source=source, url=f"https://x.com/{app.id}/{n}", posted_at=TODAY - timedelta(days=days_ago),
                          text=f"{app.name} complaint {n}", issue_id=issue.id if issue else None, content_hash=f"{app.id}-{n}"))


def seed(session):
    wahed, sarwa = TrackedApp(name="Wahed Invest", name_key="wahed invest"), TrackedApp(name="Sarwa", name_key="sarwa")
    slow, fees, dismissed = Issue(title="Withdrawals are slow"), Issue(title="Fees are high", theme="Fees"), Issue(title="Spam", column="dismissed")
    session.add_all([wahed, sarwa, slow, fees, dismissed])
    session.commit()
    for n in range(3):
        add(session, wahed, slow, n, source="reddit" if n == 0 else "app_store", days_ago=n)
    add(session, wahed, fees, 10)
    add(session, wahed, None, 11)
    add(session, wahed, dismissed, 12)
    for n in range(20, 25):
        add(session, sarwa, fees, n)  # Sarwa's complaints must not count on Wahed's page
    session.commit()
    return slow, fees


def test_slugs_are_readable():
    assert slug("Wahed Invest") == "wahed-invest"
    assert slug("  Sarwa!! ") == "sarwa"
    assert slug("M1 Finance") == "m1-finance"


def test_a_competitor_page_groups_its_finds_by_issue(client, session):
    slow, fees = seed(session)
    data = client.get("/api/competitors/wahed-invest", params={"now": TODAY.isoformat()}).json()
    assert data["name"] == "Wahed Invest" and data["slug"] == "wahed-invest"
    assert data["total"] == 5  # the dismissed one is left out
    assert data["by_source"] == {"reddit": 1, "app_store": 4}
    assert [(item["title"], item["total"]) for item in data["issues"]] == [("Withdrawals are slow", 3), ("Fees are high", 1)]
    first = data["issues"][0]
    assert first["id"] == slow.id and len(first["daily"]) == 14
    assert [row["text"] for row in first["examples"]][0] == "Wahed Invest complaint 0"  # newest first
    assert all("Wahed Invest" in row["text"] for issue in data["issues"] for row in issue["examples"])
    assert [row["text"] for row in data["ungrouped"]] == ["Wahed Invest complaint 11"]


def test_an_unknown_competitor_is_not_found(client, session):
    seed(session)
    assert client.get("/api/competitors/robinhood").status_code == 404


def test_the_dashboard_gives_each_app_its_slug(client, session):
    seed(session)
    data = client.get("/api/dashboard").json()
    assert {"name": "Wahed Invest", "slug": "wahed-invest", "total": 5} in data["apps"]
