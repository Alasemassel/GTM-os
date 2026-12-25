"""The live feed shows what the bot found most recently, and when, not only when people posted it."""

import sqlite3
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from issue_radar.db import make_engine
from issue_radar.models import Complaint, TrackedApp

NOW = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)


def add(session, app_id, index, posted_days_ago, found_minutes_ago):
    session.add(
        Complaint(app_id=app_id, source="reddit", url=f"https://x.com/{index}", posted_at=NOW - timedelta(days=posted_days_ago),
                  found_at=NOW - timedelta(minutes=found_minutes_ago), text=f"text {index}", content_hash=f"h{index}")
    )


def test_the_feed_lists_the_latest_finds_first_with_their_time(client, session):
    app = TrackedApp(name="Betterment", name_key="betterment")
    session.add(app)
    session.commit()
    add(session, app.id, 1, posted_days_ago=0, found_minutes_ago=120)  # posted today, found two hours ago
    add(session, app.id, 2, posted_days_ago=200, found_minutes_ago=1)  # an old post, found a minute ago
    session.commit()
    recent = client.get("/api/dashboard", params={"now": NOW.isoformat()}).json()["recent"]
    assert [row["text"] for row in recent] == ["text 2", "text 1"]
    assert datetime.fromisoformat(recent[0]["found_at"]).replace(tzinfo=timezone.utc) == NOW - timedelta(minutes=1)


def test_new_complaints_are_stamped_when_found(session):
    complaint = Complaint(app_id=1, source="web", posted_at=NOW, text="t", content_hash="x")
    session.add(complaint)
    session.commit()
    assert complaint.found_at is not None


def test_an_older_database_takes_the_found_time_from_its_run(tmp_path):
    path = tmp_path / "old.db"
    engine = make_engine(f"sqlite:///{path}")
    engine.dispose()
    with sqlite3.connect(path) as raw:
        raw.execute("DROP INDEX ix_complaint_found_at")
        raw.execute("ALTER TABLE complaint DROP COLUMN found_at")
        raw.execute("INSERT INTO run (id, started_at, trigger, status, error) VALUES (7, '2026-12-08 17:34:00', 'manual', 'completed', '')")
        raw.execute(
            "INSERT INTO complaint (app_id, source, url, author_handle, posted_at, text, summary, severity, run_id, content_hash)"
            " VALUES (1, 'web', '', '', '2025-01-01 00:00:00', 'from run 7', '', 2, 7, 'a'),"
            " (1, 'web', '', '', '2025-02-01 00:00:00', 'no run', '', 2, 0, 'b')"
        )
    engine = make_engine(f"sqlite:///{path}")
    with Session(engine) as session:
        found = {row.text: row.found_at for row in session.exec(select(Complaint))}
    assert found["from run 7"] == datetime(2026, 12, 8, 17, 34, tzinfo=timezone.utc)
    assert found["no run"] == datetime(2025, 2, 1, tzinfo=timezone.utc)


def seed_two(session):
    app = TrackedApp(name="Betterment", name_key="betterment")
    session.add(app)
    session.commit()
    add(session, app.id, 1, posted_days_ago=0, found_minutes_ago=120)
    add(session, app.id, 2, posted_days_ago=200, found_minutes_ago=1)
    session.commit()
    return app


def test_the_feed_can_be_sorted_by_when_people_posted(client, session):
    seed_two(session)
    recent = client.get("/api/dashboard", params={"now": NOW.isoformat(), "feed": "posted"}).json()["recent"]
    assert [row["text"] for row in recent] == ["text 1", "text 2"]


def test_an_unknown_feed_order_is_rejected(client):
    assert client.get("/api/dashboard", params={"feed": "random"}).status_code == 422


def test_evidence_carries_its_found_time(client, session):
    from issue_radar.models import Issue

    seed_two(session)
    issue = Issue(title="Slow withdrawals")
    session.add(issue)
    session.commit()
    for complaint in session.exec(select(Complaint)):
        complaint.issue_id = issue.id
        session.add(complaint)
    session.commit()
    evidence = client.get(f"/api/issues/{issue.id}").json()["complaints"]
    assert all("found_at" in row for row in evidence)
