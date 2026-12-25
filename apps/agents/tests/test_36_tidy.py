"""The model tidies the board: issues about the same problem are merged, vague titles are replaced, and cards the user
moved off Inbox are never renamed or merged away."""

import json
from datetime import datetime, timezone

from sqlmodel import select

from issue_radar.agents import Assignment, RawComplaint
from issue_radar.agents.fake import FakeAgent
from issue_radar.models import Complaint, InterviewNote, Issue, Run, TrackedApp, utcnow
from issue_radar.pipeline import run_collection
from issue_radar.tidy import TIDY_BATCH, parse_groups, tidy_issues


def issue(session, title: str, mentions: int, column: str = "inbox", theme: str = "") -> Issue:
    card = Issue(title=title, theme=theme, column=column)
    session.add(card)
    session.commit()
    session.refresh(card)
    for n in range(mentions):
        session.add(Complaint(
            app_id=1, source="reddit", url=f"https://reddit.com/{card.id}/{n}", text=f"{title} {n}", summary=title,
            posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), issue_id=card.id, content_hash=f"{card.id}-{n}",
        ))
    session.commit()
    return card


def test_duplicates_are_merged_into_the_biggest_and_vague_titles_replaced(session):
    slow = issue(session, "Withdrawals take 5+ days", 40, theme="Funding")
    late = issue(session, "Transfer out took two weeks", 3)
    vague = issue(session, "Terrible", 5)
    session.add(InterviewNote(issue_id=late.id, who="A", date="2026-12-01", said="Slow", pain=4))
    session.commit()
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return json.dumps([
            {"title": "Withdrawals take too long", "theme": "Funding", "ids": [slow.id, late.id]},
            {"title": "General dissatisfaction, no detail", "theme": "Other", "ids": [vague.id]},
        ])

    done = tidy_issues(session, ask)
    assert (done.merged, done.renamed) == (1, 2)
    assert len(prompts) == 1 and f"{slow.id} | Withdrawals take 5+ days | Funding | 40 |" in prompts[0]
    titles = sorted(card.title for card in session.exec(select(Issue)))
    assert titles == ["General dissatisfaction, no detail", "Withdrawals take too long"]
    assert len(session.exec(select(Complaint).where(Complaint.issue_id == slow.id)).all()) == 43
    assert session.exec(select(InterviewNote)).one().issue_id == slow.id  # notes move with the complaints


def test_a_card_the_user_moved_keeps_its_title_and_takes_in_its_inbox_duplicates(session):
    focus = issue(session, "Support never answers", 2, column="focus")
    inbox = issue(session, "Support is unreachable", 30)
    done = tidy_issues(session, lambda _p: json.dumps([{"title": "Support doesn't reply", "ids": [focus.id, inbox.id]}]))
    assert done.merged == 1 and done.renamed == 0
    survivor = session.exec(select(Issue)).one()
    assert (survivor.id, survivor.title, survivor.column) == (focus.id, "Support never answers", "focus")


def test_two_moved_cards_are_never_merged_together(session):
    a = issue(session, "Fees too high", 4, column="focus")
    b = issue(session, "High management fees", 3, column="validated")
    tidy_issues(session, lambda _p: json.dumps([{"title": "Fees too high", "ids": [a.id, b.id]}]))
    assert len(session.exec(select(Issue)).all()) == 2


def test_an_unreadable_reply_changes_nothing(session):
    issue(session, "Fees too high", 4)
    issue(session, "High fees", 3)
    done = tidy_issues(session, lambda _p: "I can't help with that")
    assert (done.merged, done.renamed) == (0, 0)
    assert sorted(card.title for card in session.exec(select(Issue))) == ["Fees too high", "High fees"]


def test_unknown_and_repeated_ids_are_ignored():
    reply = json.dumps([{"title": "A", "ids": [1, "2", 99]}, {"title": "B", "ids": [2, 3]}, {"title": "", "ids": [4]}])
    groups = parse_groups(reply, {1, 2, 3, 4})
    assert [(group.title, group.ids) for group in groups] == [("A", [1, 2]), ("B", [3])]


def test_many_issues_are_read_in_batches_then_the_groups_merged_once_more(session):
    cards = [issue(session, f"Problem {n}", 1) for n in range(TIDY_BATCH + 5)]
    calls: list[str] = []

    def ask(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) <= 2:  # the first pass, two batches: every card stays a group of its own
            return "[]"
        # Later passes read group numbers; each call groups every number it was shown.
        return json.dumps([{"title": "One problem", "ids": list(range(len(cards)))}])

    done = tidy_issues(session, ask)
    assert len(calls) > 2
    assert done.merged == len(cards) - 1
    assert session.exec(select(Issue)).one().title == "One problem"


def test_groups_titled_the_same_in_different_calls_become_one(session):
    cards = [issue(session, f"Problem {n}", 1) for n in range(TIDY_BATCH + 5)]

    def ask(prompt: str) -> str:  # every call puts what it sees into one group with the same title
        ids = [int(line.split(" | ")[0]) for line in prompt.splitlines() if " | " in line and line.split(" | ")[0].isdigit()]
        return json.dumps([{"title": "Same problem", "ids": ids}])

    tidy_issues(session, ask)
    assert [card.title for card in session.exec(select(Issue))] == ["Same problem"]
    assert len(cards) == TIDY_BATCH + 5


class Tidier(FakeAgent):
    tidies = True

    def __init__(self, canned, reply: str):
        super().__init__(canned)
        self.digest_reply = reply


def test_a_regroup_run_searches_nothing_and_tidies(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    a, b = issue(session, "Fees too high", 2), issue(session, "High fees", 1)
    agent = Tidier({}, json.dumps([{"title": "Fees too high", "ids": [a.id, b.id]}]))
    run = Run(trigger="tidy")
    session.add(run)
    session.commit()
    run = run_collection(session, agent, run=run, collect=False)
    assert agent.calls == []  # no source was searched
    assert run.status == "completed"
    assert "merged 1 duplicate" in run.note
    assert len(session.exec(select(Issue)).all()) == 1


def test_the_regroup_button_starts_a_run_that_the_schedule_ignores(client, session, app):
    app.state.agent_factory = lambda _s: Tidier({}, "[]")
    started = client.post("/api/runs?regroup=true")
    assert started.status_code == 202 and started.json()["trigger"] == "tidy"
    from issue_radar.cadence import history

    assert history(session, "radar") == []


def test_dashboard_top_issues_carry_their_newest_complaints(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    issue(session, "Fees too high", 12)
    top = client.get("/api/dashboard").json()["top_issues"][0]
    assert top["total"] == 12 and len(top["examples"]) == 8
    assert {"app", "url", "text", "source"} <= set(top["examples"][0])


def test_dashboard_top_issues_count_only_complaints_posted_in_the_chosen_days(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    old = issue(session, "Fees too high", 5)  # posted Dec 1
    fresh = issue(session, "App crashes on login", 2)
    for row in session.exec(select(Complaint).where(Complaint.issue_id == fresh.id)).all():
        row.posted_at = datetime(2026, 12, 9, tzinfo=timezone.utc)
        session.add(row)
    session.commit()
    now = "2026-12-10T12:00:00+00:00"
    every = client.get("/api/dashboard", params={"now": now}).json()["top_issues"]
    assert [item["title"] for item in every] == [old.title, fresh.title]
    week = client.get("/api/dashboard", params={"now": now, "posted": 7}).json()["top_issues"]
    assert [(item["title"], item["total"]) for item in week] == [(fresh.title, 2)]
    assert client.get("/api/dashboard", params={"posted": 0}).status_code == 422


def test_an_issue_page_lists_its_complaints_newest_first_with_their_app(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    card = issue(session, "Fees too high", 3)
    newest = session.exec(select(Complaint).where(Complaint.issue_id == card.id)).first()
    newest.posted_at = datetime(2026, 12, 9, tzinfo=timezone.utc)
    session.add(newest)
    session.commit()
    detail = client.get(f"/api/issues/{card.id}").json()
    assert detail["title"] == "Fees too high" and len(detail["complaints"]) == 3
    assert detail["complaints"][0]["id"] == newest.id and detail["complaints"][0]["app"] == "Betterment"


class Judge(FakeAgent):
    """Says every item is no complaint, as the model does for thanks or advice. `ai_out` plays the AI being used up."""

    def __init__(self, ai_out: str = ""):
        super().__init__({})
        self.ai_out = ai_out

    def assign_many(self, complaints, issues):
        return [Assignment(issue_id=None, title="", keep=False) for _complaint in complaints]


def test_regrouping_drops_forum_text_the_ai_calls_no_complaint_but_keeps_store_reviews(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    app_id = session.exec(select(TrackedApp)).one().id
    for n, source in enumerate(("youtube", "google_play")):
        session.add(Complaint(app_id=app_id, source=source, posted_at=utcnow(), text=f"text {n}", content_hash=f"r{n}"))
    session.commit()
    # With the AI out, keyword rules decide nothing is removed.
    def regroup_run() -> Run:
        run = Run(trigger="tidy")
        session.add(run)
        session.commit()
        return run

    run_collection(session, Judge(ai_out="out"), run=regroup_run(), collect=False)
    assert len(session.exec(select(Complaint)).all()) == 2
    run_collection(session, Judge(), run=regroup_run(), collect=False)
    [kept] = session.exec(select(Complaint)).all()
    assert kept.source == "google_play" and kept.issue_id is not None  # a vague low rating: the general issue
