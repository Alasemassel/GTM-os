"""The board card and the issue panel show how big an issue is: complaints, apps, sources, first and last seen."""

from datetime import datetime, timezone

from issue_radar.models import Complaint, Issue, TrackedApp


def at(day: int) -> datetime:
    return datetime(2026, 12, day, 12, tzinfo=timezone.utc)


def seed(session) -> Issue:
    n8n, lindy = TrackedApp(name="n8n", name_key="n8n"), TrackedApp(name="Lindy", name_key="lindy")
    issue, quiet = Issue(title="Runs fail silently"), Issue(title="Nothing yet")
    session.add_all([n8n, lindy, issue, quiet])
    session.commit()
    rows = [(n8n, "reddit", 1), (n8n, "reddit", 3), (n8n, "app_store", 5), (lindy, "web", 7)]
    for index, (app, source, day) in enumerate(rows):
        session.add(Complaint(app_id=app.id, source=source, posted_at=at(day), found_at=at(day), text=f"c{index}", content_hash=f"h{index}", issue_id=issue.id))
    session.commit()
    return issue


def test_the_issue_list_counts_complaints_and_names_the_apps(client, session):
    issue = seed(session)
    listed = {row["title"]: row for row in client.get("/api/issues").json()}
    row = listed["Runs fail silently"]
    assert row["complaint_count"] == 4
    assert row["apps"] == ["n8n", "Lindy"]  # most complaints first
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
    assert stats["apps"] == {"n8n": 3, "Lindy": 1}
    assert stats["first_found_at"].startswith("2026-12-01")
    assert stats["last_found_at"].startswith("2026-12-07")
