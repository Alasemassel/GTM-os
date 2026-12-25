from datetime import datetime, timedelta, timezone

from . import Assignment, IssueRef, RawComplaint

# (title, theme, text, day offsets back from today at which it is reported). Canned demo data, not real complaints.
PROBLEMS = [
    ("Workflows fail without an error", "Reliability", "My workflow stopped running and showed no error at all.", [0, 0, 0, 1, 1, 2, 2, 5, 8]),
    ("Credits run out mid-month", "Pricing", "I ran out of credits halfway through the month without warning.", [1, 3, 4, 6, 9, 11]),
    ("Support never answers", "Support", "I opened a ticket and got no reply.", [0, 2, 3, 3, 4, 7, 10, 12]),
    ("Agent loses its login in the browser step", "Reliability", "The agent keeps getting logged out halfway through the task.", [0, 0, 1]),
]
SOURCE_BIAS = {"reddit": 0, "app_store": 1, "review_sites": 2, "web": 3}


class DemoAgent:
    """Deterministic fake data so the dashboard and board can be tried without a model or network."""

    def collect(self, app_name: str, source: str, kind: str = "agent_builder") -> list[RawComplaint]:
        now = datetime.now(timezone.utc)
        items = []
        for index, (title, _theme, text, offsets) in enumerate(PROBLEMS):
            for position, days_ago in enumerate(offsets):
                if (position + index + SOURCE_BIAS[source]) % 4 != 0:
                    continue
                day = (now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
                items.append(
                    RawComplaint(
                        url=f"https://demo.invalid/{source}/{app_name}/{index}/{position}",
                        author=f"demo_user_{position}",
                        posted_at=day,
                        text=f"[demo] {app_name}: {text} ({day.date()})",
                        summary=title,
                        severity=2,
                    )
                )
        return items

    def assign(self, complaint: RawComplaint, issues: list[IssueRef]) -> Assignment:
        for issue in issues:
            if issue.title == complaint.summary:
                return Assignment(issue_id=issue.id, title=issue.title)
        theme = next((t for title, t, _x, _o in PROBLEMS if title == complaint.summary), "")
        return Assignment(issue_id=None, title=complaint.summary, theme=theme)

    def assign_many(self, complaints: list[RawComplaint], issues: list[IssueRef]) -> list[Assignment]:
        return [self.assign(complaint, issues) for complaint in complaints]
