"""Tidies the issue board with the model: merges issues that describe the same problem, and gives vague ones a clear
title. Grouping files complaints 20 at a time, so the same problem can end up as several cards ("Workflows fail
without an error", "Zaps stop silently"); this step looks at all the issues together and puts them back together.

Only cards still in Inbox are merged or renamed. A card the user moved (Focus, Validated...) is never renamed, and when
its problem has Inbox duplicates they are merged into it, so the user's work stays where it is."""

import json
from dataclasses import dataclass
from typing import Callable

from sqlmodel import Session, func, select

from .agents.retry import StopRequested
from .board import merge_issues
from .models import Complaint, Issue

TIDY_BATCH = 100  # issues the model reads in one call
MERGE_PASSES = 3  # at most this many passes over the group titles after the first one
EXAMPLE_CHARS = 140
THEMES = {"Pricing", "Reliability", "Learning", "Integrations", "Privacy", "Support", "UX", "Other"}

TIDY_PROMPT = """You tidy a board of issues: recurring problems users report about AI agent builders and
automation platforms. Many issues below describe the same problem in different words, and some have vague titles.

Issues (id | title | theme | mentions | one example complaint):
{issues}

Group the issues that describe the same underlying problem, so a product team sees each problem once. Rules:
- Group by the problem, not by the app or the wording. "Zaps fail silently" and "Workflows stop without an error" are
  one problem; "Workflows fail silently" and "Failed runs still use credits" are two.
- No catch-all groups such as "App problems" or "Bad support and fees": one group is one problem.
- Title each group with the problem in 3 to 8 words: what goes wrong, and where. Never a feeling or a verdict
  ("Terrible", "Misleading", "Worst app"), never an app name. Keep a good existing title when one fits.
- Issues that only say the app is bad and name no problem go in one group titled "General dissatisfaction, no detail".
- Every id goes in exactly one group. An issue unlike the others is a group of its own, with a better title if needed.
- theme: one word (Pricing, Reliability, Learning, Integrations, Privacy, Support, UX, Other).
Reply with ONLY a JSON list:
[{{"title": "<title>", "theme": "<theme>", "ids": [<id>, ...]}}]"""


@dataclass
class Group:
    title: str
    theme: str
    ids: list[int]


@dataclass
class Row:
    id: int
    title: str
    theme: str
    mentions: int
    example: str = ""


@dataclass
class Tidied:
    merged: int = 0  # cards merged into another
    renamed: int = 0  # cards given a clearer title


def as_id(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def parse_groups(reply: str, known: set[int]) -> list[Group]:
    """The model's groups. Unknown ids, and ids already placed in an earlier group, are ignored."""
    try:
        rows = json.loads(reply[reply.find("[") : reply.rfind("]") + 1])
    except json.JSONDecodeError:
        return []
    groups: list[Group] = []
    used: set[int] = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        title = " ".join(str(row.get("title") or "").split())[:120]
        ids: list[int] = []
        for value in row.get("ids") or []:
            issue_id = as_id(value)
            if issue_id is not None and issue_id in known and issue_id not in used:
                ids.append(issue_id)
                used.add(issue_id)
        if title and ids:
            theme = str(row.get("theme") or "").strip()
            groups.append(Group(title=title, theme=theme if theme in THEMES else "", ids=ids))
    return groups


def ask_groups(ask: Callable[[str], str], rows: list[Row], should_stop: Callable[[], bool]) -> list[Group]:
    """The rows grouped, TIDY_BATCH to a call. A row the model leaves out stays a group of its own, unchanged."""
    groups: list[Group] = []
    for start in range(0, len(rows), TIDY_BATCH):
        if should_stop():
            raise StopRequested()
        chunk = rows[start : start + TIDY_BATCH]
        listing = "\n".join(
            f"{row.id} | {row.title} | {row.theme or '-'} | {row.mentions} | {row.example or '-'}" for row in chunk
        )
        found = parse_groups(ask(TIDY_PROMPT.format(issues=listing)), {row.id for row in chunk})
        covered = {issue_id for group in found for issue_id in group.ids}
        groups += found + [Group(title=row.title, theme=row.theme, ids=[row.id]) for row in chunk if row.id not in covered]
    return groups


def example_of(session: Session, issue_id: int) -> str:
    row = session.exec(select(Complaint).where(Complaint.issue_id == issue_id).order_by(Complaint.id)).first()
    if row is None:
        return ""
    return " ".join((row.summary or row.text).split())[:EXAMPLE_CHARS]


def tidy_issues(session: Session, ask: Callable[[str], str], should_stop: Callable[[], bool] = lambda: False) -> Tidied:
    """Merges duplicate issues and retitles vague ones. Dismissed cards and cards with no complaints are left alone."""
    counts: dict[int, int] = dict(
        session.exec(
            select(Complaint.issue_id, func.count()).where(Complaint.issue_id != None).group_by(Complaint.issue_id)  # noqa: E711
        ).all()
    )
    issues = sorted(
        (issue for issue in session.exec(select(Issue)) if issue.column != "dismissed" and counts.get(issue.id)),
        key=lambda issue: (-counts[issue.id], issue.id),
    )
    if len(issues) < 2:
        return Tidied()
    rows = [Row(issue.id, issue.title, issue.theme, counts[issue.id], example_of(session, issue.id)) for issue in issues]
    groups = ask_groups(ask, rows, should_stop)
    level = len(rows)
    for _ in range(MERGE_PASSES):
        if level <= TIDY_BATCH:  # the last pass read everything in one call: nothing left to compare
            break
        # Groups made in different calls can still be the same problem: another pass over the group titles.
        numbered = [
            Row(n, group.title, group.theme, sum(counts[issue_id] for issue_id in group.ids)) for n, group in enumerate(groups)
        ]
        level = len(numbered)
        groups = [
            Group(title=top.title, theme=top.theme, ids=[issue_id for n in top.ids for issue_id in groups[n].ids])
            for top in ask_groups(ask, numbered, should_stop)
        ]
    return apply_groups(session, same_titles_together(groups), {issue.id: issue for issue in issues}, counts)


def same_titles_together(groups: list[Group]) -> list[Group]:
    """Groups the model titled the same, in different calls, are one problem."""
    joined: dict[str, Group] = {}
    for group in groups:
        key = group.title.strip().lower()
        if key in joined:
            joined[key].ids += group.ids
        else:
            joined[key] = Group(title=group.title, theme=group.theme, ids=list(group.ids))
    return list(joined.values())


def apply_groups(session: Session, groups: list[Group], issues: dict[int, Issue], counts: dict[int, int]) -> Tidied:
    done = Tidied()
    for group in groups:
        members = [issues[issue_id] for issue_id in group.ids if issue_id in issues]
        if not members:
            continue
        biggest = lambda issue: (counts.get(issue.id, 0), -issue.id)  # noqa: E731
        placed = [issue for issue in members if issue.column != "inbox"]
        survivor = max(placed or members, key=biggest)
        if survivor.column == "inbox":
            if group.title and group.title != survivor.title:
                survivor.title = group.title
                done.renamed += 1
            if group.theme:
                survivor.theme = group.theme
            session.add(survivor)
        absorbed = [issue for issue in members if issue.id != survivor.id and issue.column == "inbox"]
        if absorbed:
            merge_issues(session, survivor, absorbed)  # commits
            done.merged += len(absorbed)
        else:
            session.commit()
    return done
