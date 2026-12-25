"""The search job: what every agent's search does from start to end, whatever it searches for.

An agent hands over a Plan: its steps (states, countries, companies, audience and topic pairs) and how to read one
step. The job owns the rest: progress, stopping, one step failing, the AI's daily limits running out (read the rest
with keyword rules, or leave it for a later search), the note the user reads afterwards, and never leaving a search
stuck as "running", even when it crashes in the background.
"""

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Generic, Literal, Optional, Protocol, TypeVar

from fastapi import HTTPException
from sqlmodel import Session, select

from .agents.claude import spend_notes
from .agents.retry import DailyLimitReached, StopRequested
from . import gtmos
from .models import utcnow

Outcome = Literal["read", "keywords", "fixed"]  # read as planned, read with keyword rules, read by the fixed searches
Item = TypeVar("Item")
LISTED = 3  # more steps than this are counted, not named


class Search(Protocol):
    """The fields every agent's search table shares."""

    __tablename__: Any
    id: Optional[int]
    status: str
    total: int
    done: int
    note: str
    error: str
    finished_at: Any


Row = TypeVar("Row", bound=Search)


@dataclass(frozen=True)
class Noun:
    one: str
    many: str


@dataclass(frozen=True)
class Step(Generic[Item]):
    item: Item
    label: str  # how the note names it: "Texas", "Saudi Arabia", "Apple"


@dataclass
class Plan(Generic[Item]):
    steps: list[Step[Item]]
    read: Callable[[Item, bool], Outcome]  # reads one step, with the AI or (False) with keyword rules, and saves what it found
    noun: Noun  # what a step is: state, country, company
    finder: object  # the agent's finder: its notes and what its AI calls cost go in the note
    keyword_rule: Optional[str] = None  # what keyword rules keep; None: this agent can't read without the AI
    again: str = "Search again later to have the AI read them."
    word: str = "search"  # what the user calls it: search, screen
    notes: list[str] = field(default_factory=list)  # the agent's own notes, after its finder's
    already_done: int = 0  # steps an earlier search finished, counted in the progress
    failed: Callable[[Item, str], None] = lambda _item, _error: None
    after_step: Callable[[Any], None] = lambda _search: None


def listed(labels: list[str], noun: Noun) -> str:
    if len(labels) > LISTED:
        return f"{len(labels)} {noun.many}"
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} and {labels[-1]}"


def note_for(plan: Plan[Any], stopped: bool, by_keywords: list[str], left: list[str], failed: list[str], fixed: list[str]) -> str:
    notes = [*getattr(plan.finder, "notes", []), *plan.notes]
    if stopped:
        notes.append(f"You stopped this {plan.word}. What it found before that is kept.")
    if by_keywords:
        verb = "was" if len(by_keywords) == 1 else "were"
        notes.append(
            f"The AI's daily limits ran out, so {listed(by_keywords, plan.noun)} {verb} read with keyword rules instead: "
            f"{plan.keyword_rule} {plan.again}"
        )
    if left:
        notes.append(
            f"The AI's daily limits ran out, so the {plan.word} stopped before {listed(left, plan.noun)}. "
            f"{plan.word.capitalize()} those {plan.noun.many} again once the limits reset, or with another AI provider."
        )
    if failed:
        notes.append(f"Couldn't search {listed(failed, plan.noun)}.")
    if fixed:
        it = "it" if len(fixed) == 1 else "them"
        notes.append(f"The deep agent couldn't run for {listed(fixed, plan.noun)}, so the fixed searches covered {it}.")
    return " ".join([*dict.fromkeys(notes), *spend_notes(plan.finder)])


def save(session: Session, search: Search) -> None:
    session.add(search)
    session.commit()


def run(session: Session, search: Row, plan: Plan[Any], should_stop: Callable[[], bool] = lambda: False) -> Row:
    """Works through the plan's steps and finishes the search: completed or stopped, with its note."""
    search.total, search.done = plan.already_done + len(plan.steps), plan.already_done
    save(session, search)
    ai, stopped = True, False
    by_keywords: list[str] = []
    left: list[str] = []
    failed: list[str] = []
    fixed: list[str] = []
    for n, step in enumerate(plan.steps):
        if should_stop():
            stopped = True
            break
        outcome: Optional[Outcome] = None
        try:
            try:
                outcome = plan.read(step.item, ai)
            except DailyLimitReached:  # no AI left today
                ai = False
                if plan.keyword_rule is None:  # the steps left wait for a later search
                    left = [later.label for later in plan.steps[n:]]
                    break
                outcome = plan.read(step.item, False)
        except StopRequested:
            stopped = True
            break
        except Exception as error:  # one step failing never stops the search
            failed.append(step.label)
            plan.failed(step.item, str(error)[:300])
        if outcome == "keywords":
            by_keywords.append(step.label)
        elif outcome == "fixed":
            fixed.append(step.label)
        search.done += 1
        save(session, search)
        plan.after_step(search)
    search.status = "stopped" if stopped else "completed"
    search.note = note_for(plan, stopped, by_keywords, left, failed, fixed)
    search.finished_at = utcnow()
    save(session, search)
    session.refresh(search)
    return search


def stop_key(table: Any, search_id: Optional[int]) -> str:
    return f"{table}:{search_id}"


def in_background(
    app: Any,
    model: type[Row],
    search_id: int,
    work: Callable[[Session, Row, Callable[[], bool]], object],
    finished: Callable[[], None] = lambda: None,
) -> None:
    """Runs a search outside the request. A crash marks it failed: a search is never left "running"."""
    key = stop_key(model.__tablename__, search_id)
    with Session(app.state.engine) as session:
        search = session.get(model, search_id)
        try:
            work(session, search, lambda: key in app.state.stops)
        except Exception as error:
            session.rollback()
            search = session.get(model, search_id)
            search.status, search.error, search.finished_at = "failed", str(error)[:300], utcnow()
            save(session, search)
        gtmos.finished(gtmos.agent_of(search))  # GTM OS copies the finds into its workbooks now
    finished()


def request_stop(app: Any, search: Optional[Row], word: str = "search") -> Row:
    """Asks a running search to stop after the step it is on."""
    if search is None:
        raise HTTPException(404, f"No such {word}.")
    if search.status != "running":
        raise HTTPException(409, f"This {word} is not running.")
    app.state.stops.add(stop_key(search.__tablename__, search.id))
    return search


STARTING = threading.Lock()  # the check and the save below happen as one, so two starts can't both pass the check
Started = TypeVar("Started", bound=Row)


def begin(session: Session, search: Started, message: str, *where: Any) -> Started:
    """Saves a new running search, refused while one already runs for the same agent: one search at a time per agent."""
    model = type(search)
    with STARTING:
        if session.exec(select(model).where(model.status == "running", *where)).first():
            raise HTTPException(409, message)
        session.add(search)
        session.commit()
    session.refresh(search)
    return search
