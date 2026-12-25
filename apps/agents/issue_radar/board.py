from sqlmodel import Session, func, select

from .models import COLUMNS, Complaint, InterviewNote, Issue, utcnow
from .settings import read


class MoveRefused(Exception):
    pass


def next_position(session: Session, column: str) -> int:
    top = session.exec(select(func.max(Issue.position)).where(Issue.column == column)).one()
    return (top if top is not None else -1) + 1


def create_inbox_issue(session: Session, title: str, theme: str = "") -> Issue:
    """The only way the agents create cards: always Inbox, never any other column."""
    issue = Issue(title=title, theme=theme, column="inbox", position=next_position(session, "inbox"))
    session.add(issue)
    session.commit()
    session.refresh(issue)
    return issue


def note_count(session: Session, issue_id: int) -> int:
    return session.exec(
        select(func.count()).select_from(InterviewNote).where(InterviewNote.issue_id == issue_id)
    ).one()


def move_issue(session: Session, issue: Issue, column: str) -> Issue:
    if column not in COLUMNS:
        raise MoveRefused(f"Unknown column: {column}.")
    if column == "validated":
        needed = read(session).interview_threshold
        have = note_count(session, issue.id)
        if have < needed:
            raise MoveRefused(
                f"Validated needs {needed} interview notes. This issue has {have} of {needed}."
            )
    if column != issue.column:
        issue.column = column
        issue.moved_at = utcnow()
        issue.position = next_position(session, column)
    session.add(issue)
    session.commit()
    session.refresh(issue)
    return issue


class EditRefused(Exception):
    pass


def merge_issues(session: Session, survivor: Issue, merged: list[Issue]) -> Issue:
    """Moves every complaint and interview note to the survivor, then removes the merged cards.

    The survivor keeps its column, and a hypothesis saved before that step was retired: its own, else the first one the
    merged cards had, so a merge never deletes saved text.
    """
    if not merged:
        raise EditRefused("Choose at least one issue to merge.")
    if any(issue.id == survivor.id for issue in merged):
        raise EditRefused("An issue can't be merged into itself.")
    for issue in merged:
        for complaint in session.exec(select(Complaint).where(Complaint.issue_id == issue.id)):
            complaint.issue_id = survivor.id
            session.add(complaint)
        for note in session.exec(select(InterviewNote).where(InterviewNote.issue_id == issue.id)):
            note.issue_id = survivor.id
            session.add(note)
        if not survivor.hypothesis and issue.hypothesis:
            survivor.hypothesis = issue.hypothesis
        session.delete(issue)
    session.add(survivor)
    session.commit()
    session.refresh(survivor)
    return survivor


def split_issue(session: Session, issue: Issue, complaint_ids: list[int], title: str) -> Issue:
    """Moves the chosen complaints to a new Inbox issue. Every one of them must belong to this issue."""
    title = title.strip()
    if not title:
        raise EditRefused("Give the new issue a title.")
    wanted = set(complaint_ids)
    if not wanted:
        raise EditRefused("Choose at least one complaint to move.")
    chosen = session.exec(select(Complaint).where(Complaint.id.in_(wanted), Complaint.issue_id == issue.id)).all()
    if len(chosen) != len(wanted):
        raise EditRefused("Some of those complaints aren't part of this issue.")
    created = create_inbox_issue(session, title, issue.theme)
    for complaint in chosen:
        complaint.issue_id = created.id
        session.add(complaint)
    session.commit()
    session.refresh(created)
    return created
