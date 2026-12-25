from datetime import datetime, timedelta, timezone

from issue_radar.dashboard import is_rising
from issue_radar.models import Complaint, Issue, TrackedApp

TODAY = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def test_rising_rule():
    assert is_rising(recent=3, previous=0)
    assert is_rising(recent=6, previous=3)
    assert not is_rising(recent=2, previous=0)  # too few mentions to call it a trend
    assert not is_rising(recent=3, previous=3)  # not growing
    assert not is_rising(recent=4, previous=3)  # growth under 1.5x


def seed(session):
    app = TrackedApp(name="Robinhood", name_key="robinhood")
    session.add(app)
    slow = Issue(title="Withdrawals are slow", theme="Funding")
    fees = Issue(title="Fees are unclear", theme="Fees")
    session.add(slow)
    session.add(fees)
    session.commit()
    rows = []
    for days_ago, source in [(0, "reddit"), (0, "web"), (1, "reddit"), (2, "app_store"), (8, "reddit")]:
        rows.append((slow.id, days_ago, source))
    rows.append((fees.id, 1, "web"))
    for index, (issue_id, days_ago, source) in enumerate(rows):
        session.add(Complaint(app_id=app.id, source=source, url=f"https://x.com/{index}", author_handle="u", posted_at=TODAY - timedelta(days=days_ago),
                              text=f"text {index}", summary="s", severity=2, run_id=0, issue_id=issue_id, content_hash=f"h{index}"))
    session.commit()
    return slow, fees


def test_dashboard_counts(client, session):
    slow, fees = seed(session)
    data = client.get("/api/dashboard", params={"now": TODAY.isoformat()}).json()
    top = data["top_issues"]
    assert [item["title"] for item in top] == ["Withdrawals are slow", "Fees are unclear"]
    assert top[0]["total"] == 5
    assert len(top[0]["daily"]) == 14
    assert top[0]["daily"][-1] == 2  # today
    assert top[0]["rising"] is True  # 4 mentions in the last 3 days vs 0 before
    assert top[1]["rising"] is False
    assert data["by_source"] == {"reddit": 3, "web": 2, "app_store": 1}
    assert data["by_app"] == {"Robinhood": 6}
    assert len(data["recent"]) == 6
    assert data["recent"][0]["issue_title"] in {"Withdrawals are slow", "Fees are unclear"}


def test_dashboard_empty_state(client):
    data = client.get("/api/dashboard").json()
    assert data["top_issues"] == [] and data["recent"] == []
    assert data["by_source"] == {} and data["by_app"] == {}
