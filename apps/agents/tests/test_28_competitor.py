"""One competitor's page: its finds grouped by issue, at /{slug}."""

from datetime import datetime, timedelta, timezone

from issue_radar.dashboard import slug
from issue_radar.models import Complaint, Issue, TrackedApp

TODAY = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def add(session, app, issue, n, source="app_store", days_ago=0):
    session.add(Complaint(app_id=app.id, source=source, url=f"https://x.com/{app.id}/{n}", posted_at=TODAY - timedelta(days=days_ago),
                          text=f"{app.name} complaint {n}", issue_id=issue.id if issue else None, content_hash=f"{app.id}-{n}"))


def seed(session):
    relevance, gumloop = TrackedApp(name="Relevance AI", name_key="relevance ai"), TrackedApp(name="Gumloop", name_key="gumloop")
    slow, fees, dismissed = Issue(title="Runs fail silently"), Issue(title="Fees are high", theme="Pricing"), Issue(title="Spam", column="dismissed")
    session.add_all([relevance, gumloop, slow, fees, dismissed])
    session.commit()
    for n in range(3):
        add(session, relevance, slow, n, source="reddit" if n == 0 else "app_store", days_ago=n)
    add(session, relevance, fees, 10)
    add(session, relevance, None, 11)
    add(session, relevance, dismissed, 12)
    for n in range(20, 25):
        add(session, gumloop, fees, n)  # Gumloop's complaints must not count on Relevance AI's page
    session.commit()
    return slow, fees


def test_slugs_are_readable():
    assert slug("Relevance AI") == "relevance-ai"
    assert slug("  Gumloop!! ") == "gumloop"
    assert slug("Sim AI 2") == "sim-ai-2"


def test_a_competitor_page_groups_its_finds_by_issue(client, session):
    slow, fees = seed(session)
    data = client.get("/api/competitors/relevance-ai", params={"now": TODAY.isoformat()}).json()
    assert data["name"] == "Relevance AI" and data["slug"] == "relevance-ai"
    assert data["total"] == 5  # the dismissed one is left out
    assert data["by_source"] == {"reddit": 1, "app_store": 4}
    assert [(item["title"], item["total"]) for item in data["issues"]] == [("Runs fail silently", 3), ("Fees are high", 1)]
    first = data["issues"][0]
    assert first["id"] == slow.id and len(first["daily"]) == 14
    assert [row["text"] for row in first["examples"]][0] == "Relevance AI complaint 0"  # newest first
    assert all("Relevance AI" in row["text"] for issue in data["issues"] for row in issue["examples"])
    assert [row["text"] for row in data["ungrouped"]] == ["Relevance AI complaint 11"]


def test_an_unknown_competitor_is_not_found(client, session):
    seed(session)
    assert client.get("/api/competitors/zapier").status_code == 404


def test_the_dashboard_gives_each_app_its_slug(client, session):
    seed(session)
    data = client.get("/api/dashboard").json()
    assert {"name": "Relevance AI", "slug": "relevance-ai", "total": 5} in data["apps"]
