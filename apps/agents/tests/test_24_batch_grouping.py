"""Complaints are grouped 20 to a model call, not one call each, and anything that is not a complaint is dropped."""

import json
from datetime import datetime, timezone

from sqlmodel import select

from issue_radar.agents import Assignment, IssueRef, RawComplaint
from issue_radar.agents.fake import FakeAgent
from issue_radar.agents.real import RealAgent
from issue_radar.models import Complaint, Issue
from issue_radar.pipeline import GROUP_BATCH, run_collection


def item(n: int, summary: str = "Slow withdrawals") -> RawComplaint:
    return RawComplaint(url=f"https://reddit.com/{n}", author="u", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text=f"text {n}", summary=summary)


class Reply:
    def __init__(self, content: str):
        self.content = content


class BatchModel:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return Reply(self.reply(prompt) if callable(self.reply) else self.reply)


def test_one_model_call_groups_a_whole_batch():
    reply = json.dumps([
        {"n": 1, "keep": True, "issue_id": 4, "title": "Slow withdrawals"},
        {"n": 2, "keep": True, "issue_id": None, "title": "Hidden fees", "theme": "Fees"},
        {"n": 3, "keep": False},
    ])
    model = BatchModel(reply)
    agent = RealAgent(model=model, search=None, http=None, sleep=lambda _s: None)
    got = agent.assign_many([item(1), item(2), item(3, "Love this app")], [IssueRef(id=4, title="Slow withdrawals")])
    assert len(model.prompts) == 1
    assert got[0] == Assignment(issue_id=4, title="Slow withdrawals")
    assert got[1] == Assignment(issue_id=None, title="Hidden fees", theme="Fees")
    assert got[2].keep is False


def test_an_unreadable_batch_reply_leaves_the_complaints_ungrouped_for_the_next_run():
    # Not one card per review headline ("Terrible"): no title means "not grouped yet".
    agent = RealAgent(model=BatchModel("sorry, no"), search=None, http=None, sleep=lambda _s: None)
    got = agent.assign_many([item(1, "Slow withdrawals"), item(2, "Hidden fees")], [])
    assert [(a.issue_id, a.title, a.keep) for a in got] == [(None, "", True), (None, "", True)]


def test_an_item_the_reply_leaves_out_is_saved_ungrouped(client, session):
    client.post("/api/apps", json={"name": "Betterment"})

    class Partial(FakeAgent):
        def assign_many(self, complaints, issues):
            return [Assignment(issue_id=None, title="Slow withdrawals"), Assignment(issue_id=None, title="")]

    run_collection(session, Partial({("Betterment", "reddit"): [item(1), item(2, "Terrible")]}))
    stored = session.exec(select(Complaint).order_by(Complaint.id)).all()
    assert [row.issue_id is None for row in stored] == [False, True]
    assert [issue.title for issue in session.exec(select(Issue))] == ["Slow withdrawals"]


def test_the_model_sees_the_biggest_issues_first_with_their_counts():
    model = BatchModel("[]")
    agent = RealAgent(model=model, search=None, http=None, sleep=lambda _s: None)
    agent.assign_many([item(1)], [IssueRef(id=7, title="Withdrawals take too long", theme="Funding", mentions=43)])
    assert "7 | Withdrawals take too long | Funding | 43" in model.prompts[0]
    assert "General dissatisfaction, no detail" in model.prompts[0]


class CountingAgent(FakeAgent):
    def __init__(self, canned, drop: set[str]):
        super().__init__(canned)
        self.batches: list[int] = []
        self.drop = drop

    def assign_many(self, complaints, issues):
        self.batches.append(len(complaints))
        return [
            Assignment(issue_id=None, title="", keep=False) if c.summary in self.drop else self.assign(c, issues)
            for c in complaints
        ]


def test_the_run_groups_in_batches_and_drops_what_is_not_a_complaint(client, session):
    client.post("/api/apps", json={"name": "Betterment"})
    items = [item(n, "Slow withdrawals" if n % 2 else "Hidden fees") for n in range(1, 45)] + [item(99, "Not a complaint")]
    agent = CountingAgent({("Betterment", "reddit"): items}, drop={"Not a complaint"})
    run_collection(session, agent)
    assert agent.batches == [GROUP_BATCH, GROUP_BATCH, 5]
    stored = session.exec(select(Complaint)).all()
    assert len(stored) == 44
    titles = sorted(issue.title for issue in session.exec(select(Issue)))
    assert titles == ["Hidden fees", "Slow withdrawals"]  # the same new title in one batch makes one issue
