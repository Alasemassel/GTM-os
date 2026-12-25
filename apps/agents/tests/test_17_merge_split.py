"""Ticket 10: fix the model's clustering by hand. Merge moves everything to the survivor; split pulls chosen complaints out."""

from datetime import datetime, timezone

from sqlmodel import select

from issue_radar.models import Complaint, InterviewNote, Issue

POSTED = datetime(2026, 12, 1, tzinfo=timezone.utc)


def make_issue(session, title: str, column: str = "inbox", complaints: int = 0) -> Issue:
    issue = Issue(title=title, theme="Reliability", column=column)
    session.add(issue)
    session.commit()
    session.refresh(issue)
    for index in range(complaints):
        session.add(Complaint(app_id=1, source="reddit", posted_at=POSTED, text=f"{title} {index}", content_hash=f"{title}-{index}", issue_id=issue.id))
    session.commit()
    return issue


def complaints_of(session, issue_id: int) -> list[str]:
    session.expire_all()
    return sorted(c.text for c in session.exec(select(Complaint).where(Complaint.issue_id == issue_id)))


def test_merge_moves_every_complaint_and_note_to_the_survivor(client, session):
    survivor = make_issue(session, "Runs fail silently", column="focus", complaints=2)
    other = make_issue(session, "Webhooks take days", complaints=3)
    other_id = other.id
    session.add(InterviewNote(issue_id=other_id, who="Sara", date="2026-12-01", said="A week"))
    session.commit()

    response = client.post("/api/issues/merge", json={"into": survivor.id, "merge": [other_id]})

    assert response.status_code == 200
    assert response.json()["id"] == survivor.id
    assert response.json()["column"] == "focus"  # the survivor keeps its place on the board
    assert len(complaints_of(session, survivor.id)) == 5
    assert [note.who for note in session.exec(select(InterviewNote).where(InterviewNote.issue_id == survivor.id))] == ["Sara"]
    session.expunge_all()
    assert session.get(Issue, other_id) is None
    assert client.get(f"/api/issues/{other_id}").status_code == 404


def test_merge_refuses_bad_requests(client, session):
    issue = make_issue(session, "A")
    assert client.post("/api/issues/merge", json={"into": issue.id, "merge": [issue.id]}).status_code == 422
    assert client.post("/api/issues/merge", json={"into": issue.id, "merge": []}).status_code == 422
    assert client.post("/api/issues/merge", json={"into": issue.id, "merge": [999]}).status_code == 404
    assert client.post("/api/issues/merge", json={"into": 999, "merge": [issue.id]}).status_code == 404


def test_split_creates_an_inbox_issue_with_exactly_the_chosen_complaints(client, session):
    issue = make_issue(session, "Mixed", column="focus", complaints=4)
    chosen = [c.id for c in session.exec(select(Complaint).where(Complaint.issue_id == issue.id).order_by(Complaint.id))][:2]

    response = client.post(f"/api/issues/{issue.id}/split", json={"complaint_ids": chosen, "title": "Card declined"})

    assert response.status_code == 201
    created = response.json()
    assert created["title"] == "Card declined"
    assert created["column"] == "inbox"
    assert created["theme"] == "Reliability"
    session.expire_all()
    moved = session.exec(select(Complaint).where(Complaint.issue_id == created["id"])).all()
    assert sorted(c.id for c in moved) == sorted(chosen)
    assert len(complaints_of(session, issue.id)) == 2


def test_split_refuses_complaints_from_another_issue(client, session):
    issue = make_issue(session, "A", complaints=1)
    other = make_issue(session, "B", complaints=1)
    foreign = session.exec(select(Complaint).where(Complaint.issue_id == other.id)).first()
    response = client.post(f"/api/issues/{issue.id}/split", json={"complaint_ids": [foreign.id], "title": "New"})
    assert response.status_code == 422
    assert complaints_of(session, other.id) == ["B 0"]


def test_split_needs_a_title_and_at_least_one_complaint(client, session):
    issue = make_issue(session, "A", complaints=1)
    own = session.exec(select(Complaint)).first()
    assert client.post(f"/api/issues/{issue.id}/split", json={"complaint_ids": [], "title": "New"}).status_code == 422
    assert client.post(f"/api/issues/{issue.id}/split", json={"complaint_ids": [own.id], "title": "  "}).status_code == 422
    assert client.post("/api/issues/999/split", json={"complaint_ids": [own.id], "title": "New"}).status_code == 404


def test_a_saved_hypothesis_survives_a_merge(client, session):
    survivor = make_issue(session, "Runs fail silently")
    other = make_issue(session, "Webhooks take days")
    other.hypothesis = "Users expect instant webhooks"
    session.add(other)
    session.commit()
    assert client.post("/api/issues/merge", json={"into": survivor.id, "merge": [other.id]}).status_code == 200
    session.expire_all()
    assert session.get(Issue, survivor.id).hypothesis == "Users expect instant webhooks"
