"""The board card and the issue panel show how big an issue is: complaints, apps, sources, first and last seen."""

from datetime import datetime, timezone

from issue_radar.models import Complaint, Issue, TrackedApp


def at(day: int) -> datetime:
    return datetime(2026, 12, day, 12, tzinfo=timezone.utc)


def seed(session) -> Issue:
    betterment, wealthfront = TrackedApp(name="Betterment", name_key="betterment"), TrackedApp(name="Wealthfront", name_key="wealthfront")
    issue, quiet = Issue(title="Withdrawals slow"), Issue(title="Nothing yet")
    session.add_all([betterment, wealthfront, issue, quiet])
    session.commit()
    rows = [(betterment, "reddit", 1), (betterment, "reddit", 3), (betterment, "app_store", 5), (wealthfront, "web", 7)]
    for index, (app, source, day) in enumerate(rows):
        session.add(Complaint(app_id=app.id, source=source, posted_at=at(day), found_at=at(day), text=f"c{index}", content_hash=f"h{index}", issue_id=issue.id))
    session.commit()
    return issue


def test_the_issue_list_counts_complaints_and_names_the_apps(client, session):
    issue = seed(session)
    listed = {row["title"]: row for row in client.get("/api/issues").json()}
    row = listed["Withdrawals slow"]
    assert row["complaint_count"] == 4
    assert row["apps"] == ["Betterment", "Wealthfront"]  # most complaints first
    assert row["sources"] == {"reddit": 2, "app_store": 1, "web": 1}  # for the board's source filter
    assert row["last_found_at"].startswith("2026-12-07")
    empty = listed["Nothing yet"]
    assert (empty["complaint_count"], empty["apps"], empty["sources"], empty["last_found_at"]) == (0, [], {}, None)
    assert issue.id == row["id"]


def test_the_issue_detail_breaks_complaints_down(client, session):
    issue = seed(session)
    stats = client.get(f"/api/issues/{issue.id}").json()["stats"]
    assert stats["complaints"] == 4
    assert stats["sources"] == {"reddit": 2, "app_store": 1, "web": 1}
    assert stats["apps"] == {"Betterment": 3, "Wealthfront": 1}
    assert stats["first_found_at"].startswith("2026-12-01")
    assert stats["last_found_at"].startswith("2026-12-07")
