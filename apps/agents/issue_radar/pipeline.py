import hashlib
from collections import Counter
from typing import Callable, Optional

from sqlmodel import Session, func, select

from . import gtmos
from .agents import SOURCES, Agent, Assignment, IssueRef, RawComplaint
from .agents.retry import DailyLimitReached, StopRequested
from .board import create_inbox_issue
from .events import EventBus
from .focus import reread, terms_for
from .freshness import first_lookback, known_urls, last_read, lookback_since
from .agents.claude import spend_notes
from .models import Complaint, Issue, Run, SourceResult, TrackedApp, utcnow
from .quality import fix_mojibake, page_furniture, plain_markdown
from .settings import read
from .stores import STORES
from .tidy import tidy_issues


def content_hash(app_id: int, source: str, item: RawComplaint) -> str:
    key = f"{app_id}|{source}|{item.url}|{item.text.strip().lower()}"
    return hashlib.sha256(key.encode()).hexdigest()


def issue_refs(session: Session) -> list[IssueRef]:
    """Every issue, biggest first: the model only reads the first ones, and those are the ones new complaints most
    often belong to."""
    counts: dict[int, int] = dict(
        session.exec(
            select(Complaint.issue_id, func.count()).where(Complaint.issue_id != None).group_by(Complaint.issue_id)  # noqa: E711
        ).all()
    )
    refs = [
        IssueRef(id=issue.id, title=issue.title, theme=issue.theme, mentions=counts.get(issue.id, 0))
        for issue in session.exec(select(Issue))
    ]
    return sorted(refs, key=lambda ref: (-ref.mentions, ref.id))


GROUP_BATCH = 20  # complaints grouped in one model call
MARKET = "Market-wide"  # how the run history names the searches with no app name
EARLIER = "Earlier finds"  # how the run history names grouping what an earlier run saved but could not group
ALL_ISSUES = "All issues"  # how the run history names the tidy step


def place(session: Session, assignment: Assignment) -> int:
    """The issue a complaint goes to: the one the model named, else one with the same title, else a new Inbox issue."""
    if assignment.issue_id is not None and session.get(Issue, assignment.issue_id):
        return assignment.issue_id
    wanted = assignment.title.strip().lower()
    for issue in session.exec(select(Issue)):
        if issue.title.strip().lower() == wanted:
            return issue.id
    return create_inbox_issue(session, assignment.title, assignment.theme).id


def unplaced(assignment: Assignment) -> bool:
    """No issue named and no title for a new one: the model didn't say where the complaint goes."""
    return assignment.keep and assignment.issue_id is None and not assignment.title.strip()


# Where a complaint that names no problem goes ("Terrible app"), instead of a card of its own per review.
GENERAL = Assignment(issue_id=None, title="General dissatisfaction, no detail", theme="Other")


SUGGEST_AFTER = 3  # complaints in one run that name an app before it joins the competitors


class MentionTally:
    """Counts the complaints in a run that name each other app, and how people spell it."""

    def __init__(self) -> None:
        self.complaints: Counter[str] = Counter()
        self.spellings: dict[str, Counter[str]] = {}

    def add(self, names: list[str]) -> None:
        for name in names:
            self.spellings.setdefault(name.strip().lower(), Counter())[name.strip()] += 1
        self.complaints.update({name.strip().lower() for name in names if name.strip()})

    def suggest(self, session: Session) -> list[TrackedApp]:
        """Apps named in enough complaints join the competitors list by themselves. One you removed (ignored) stays out."""
        known = {app.name_key for app in session.exec(select(TrackedApp))}
        added = []
        for key, count in self.complaints.items():
            if count < SUGGEST_AFTER or key in known:
                continue
            name = self.spellings[key].most_common(1)[0][0]
            app = TrackedApp(name=name, name_key=key, status="tracked")
            session.add(app)
            added.append(app)
        session.commit()
        return added


def run_collection(
    session: Session,
    agent: Agent,
    trigger: str = "manual",
    bus: Optional[EventBus] = None,
    run: Optional[Run] = None,
    should_stop: Callable[[], bool] = lambda: False,
    collect: bool = True,
) -> Run:
    """`should_stop` is checked before each source and each batch: the Stop button. What was found until then is kept.

    `collect=False` searches nothing: it only groups what earlier runs left ungrouped and tidies the issues (the
    "Regroup with AI" button)."""
    def publish(event: dict) -> None:
        if bus:
            bus.publish(event)

    if run is None:
        run = Run(trigger=trigger)
        session.add(run)
        session.commit()
        session.refresh(run)
    publish({"type": "run_started", "run_id": run.id})

    # Main competitors first, so a run cut short by rate limits still covers them.
    query = select(TrackedApp).where(TrackedApp.status == "tracked").order_by(TrackedApp.starred.desc(), TrackedApp.id)
    if not read(session).search_automation:  # agent builders are the focus; automation platforms unless turned off
        query = query.where(TrackedApp.kind == "agent_builder")
    apps = session.exec(query).all()
    attempts = failures = 0
    stopped = ""  # set when the provider's daily cap is used up: nothing more can succeed today
    mentions = MentionTally()
    halted = False  # the user pressed Stop
    if hasattr(agent, "should_stop"):
        agent.should_stop = should_stop  # so the agents can stop mid-search, not only between sources
    def record(app_name: str, source: str, status: str, count: int = 0, error: str = "") -> None:
        session.add(SourceResult(run_id=run.id, app_name=app_name, source=source, status=status, count=count, error=error[:300]))
        session.commit()
        event = {"type": "source_finished", "run_id": run.id, "app": app_name, "source": source, "status": status}
        publish({**event, "count": count} if status == "ok" else event)

    def complaint_row(owner: TrackedApp, item: RawComplaint, source: str, digest: str, issue_id: Optional[int]) -> Complaint:
        return Complaint(
            app_id=owner.id, source=item.source or source, url=item.url, author_handle=item.author, posted_at=item.posted_at,
            text=plain_markdown(fix_mojibake(item.text)), summary=plain_markdown(fix_mojibake(item.summary)), severity=item.severity, run_id=run.id, issue_id=issue_id, content_hash=digest,
        )

    def group_earlier() -> int:
        """Complaints an earlier run saved but could not group (the model was out), grouped first."""
        waiting = session.exec(select(Complaint).where(Complaint.issue_id == None)).all()  # noqa: E711
        grouped = 0
        for start in range(0, len(waiting), GROUP_BATCH):
            if should_stop():
                raise StopRequested()
            batch = waiting[start : start + GROUP_BATCH]
            raw = [RawComplaint(url=row.url, author="", posted_at=row.posted_at, text=row.text, summary=row.summary, source=row.source) for row in batch]
            for row, assignment in zip(batch, agent.assign_many(raw, issue_refs(session))):
                if unplaced(assignment):
                    continue  # stays ungrouped (and on view under "Not grouped yet"): the next run tries again
                if not assignment.keep and row.source not in STORES:
                    if getattr(agent, "ai_out", False):
                        continue  # keyword rules never remove anything here: it waits, ungrouped, for the AI
                    # Forum, video or web text the model says is no complaint (thanks, advice): new runs never save
                    # these, and one kept while the AI was out goes now.
                    session.delete(row)
                    grouped += 1
                    continue
                row.issue_id = place(session, assignment if assignment.keep else GENERAL)
                session.add(row)
                grouped += 1
            session.commit()
        return grouped

    def store(found: list[tuple[TrackedApp, RawComplaint]], source: str) -> int:
        """Drops what is already stored, groups the rest in batches (one model call each) and saves the complaints kept.
        Raises StopRequested when the user presses Stop; what was saved until then stays."""
        fresh: dict[str, tuple[TrackedApp, RawComplaint]] = {}
        for owner, item in found:
            if (item.source or source) == "web" and page_furniture(item.text):
                continue  # a table, an article or terms the AI collectors passed on: not a user's complaint
            digest = content_hash(owner.id, item.source or source, item)
            if digest not in fresh and not session.exec(select(Complaint).where(Complaint.content_hash == digest)).first():
                fresh[digest] = (owner, item)
        pending = list(fresh.items())
        added = 0
        if stopped and stores is not None and source in STORES:
            # The model is out for the day: store reviews are kept ungrouped, and grouped by the next run.
            for digest, (owner, item) in pending:
                session.add(complaint_row(owner, item, source, digest, None))
            session.commit()
            return len(pending)
        # Issues made by one batch are offered to the next.
        for start in range(0, len(pending), GROUP_BATCH):
            if should_stop():
                raise StopRequested()
            batch = pending[start : start + GROUP_BATCH]
            try:
                assignments = agent.assign_many([item for _digest, (_owner, item) in batch], issue_refs(session))
            except Exception:
                if source in STORES:
                    # A low store rating is a complaint whatever the model says: keep the rest ungrouped, grouped next run.
                    for digest, (owner, item) in pending[start:]:
                        session.add(complaint_row(owner, item, source, digest, None))
                    session.commit()
                raise
            for (digest, (owner, item)), assignment in zip(batch, assignments):
                if not assignment.keep and source not in STORES:
                    continue
                # The model gave no issue (it left the item out): saved ungrouped, grouped by the next run.
                # A low store rating the model calls "not a complaint" is kept, under the general issue.
                issue_id = None if unplaced(assignment) else place(session, assignment if assignment.keep else GENERAL)
                session.add(complaint_row(owner, item, source, digest, issue_id))
                session.commit()
                mentions.add(item.mentions)
                added += 1
                publish({"type": "complaint_added", "run_id": run.id, "app": owner.name, "source": source, "issue_id": issue_id})
        return added

    stores = getattr(agent, "stores", None)  # reads App Store and Google Play reviews and keeps every one

    freshen = getattr(agent, "freshen", None)  # the real agent: look back only past the last read, skip pages already read

    def fresh(app_name: str, source: str, app_id: Optional[int], name_key: str = "") -> None:
        if freshen is not None:
            last = reread(name_key, last_read(session, app_name, source, run.id))  # new focus words: read it all again
            freshen(lookback_since(last, utcnow(), first_lookback(session)), known_urls(session, app_id))

    def collector(app: TrackedApp, source: str) -> Callable[[], list[tuple[TrackedApp, RawComplaint]]]:
        if stores is not None and source in STORES:
            return lambda: [(app, item) for item in stores.sync(session, app, source)]

        def collect() -> list[tuple[TrackedApp, RawComplaint]]:
            fresh(app.name, source, app.id, app.name_key)
            focus_on = getattr(agent, "focus_on", None)
            if focus_on is not None:
                focus_on(app.name, terms_for(app))
            return [(app, item) for item in agent.collect(app.name, source, kind=app.kind)]

        return collect

    steps: list[tuple[str, str, Callable[[], list[tuple[TrackedApp, RawComplaint]]]]] = [
        (app.name, source, collector(app, source))
        for app in (apps if collect else [])
        for source in getattr(agent, "sources", SOURCES)  # the real agent: the stores first, then the web sweep, YouTube
    ]
    if session.exec(select(Complaint).where(Complaint.issue_id == None)).first():  # noqa: E711
        attempts += 1
        try:
            record(EARLIER, "grouping", "ok", count=group_earlier())
        except StopRequested:
            halted = True
        except Exception as error:  # the model is still out: they wait for the next run
            session.rollback()
            if isinstance(error, DailyLimitReached):
                stopped = str(error)
            failures += 1
            record(EARLIER, "grouping", "failed", error=str(error))
    if collect and apps and getattr(agent, "searches_market", False):
        # Searches with no app name, last: each complaint is filed under the watchlist app it names.
        by_name = {app.name: app for app in apps}

        def market() -> list[tuple[TrackedApp, RawComplaint]]:
            fresh(MARKET, "web", None)
            return [(by_name[name], item) for name, item in agent.collect_market(list(by_name)) if name in by_name]

        steps.append((MARKET, "web", market))

    for app_name, source, collect in [] if halted else steps:
        if should_stop():
            halted = True
            break
        attempts += 1
        if stopped and not (stores is not None and source in STORES):  # store reviews need no model to be saved; the rest waits
            failures += 1
            record(app_name, source, "failed", error=stopped)
            continue
        try:
            found = collect()
        except StopRequested:
            halted = True
            break
        except Exception as error:  # one source failing must never stop the run
            if isinstance(error, DailyLimitReached):
                stopped = str(error)
            failures += 1
            record(app_name, source, "failed", error=str(error))
            continue
        try:
            added = store(found, source)
        except StopRequested:
            halted = True
            break
        except Exception as error:  # grouping failed (model down or rate-limited): what is stored stays, the rest next run
            if isinstance(error, DailyLimitReached):
                stopped = str(error)
            session.rollback()
            failures += 1
            record(app_name, source, "failed", error=str(error))
            continue
        record(app_name, source, "ok", count=added)

    tidy_note = ""
    if getattr(agent, "tidies", False) and not halted and not stopped and not getattr(agent, "ai_out", ""):
        # Last: the model reads every issue together and merges the ones that describe the same problem.
        attempts += 1
        try:
            tidied = tidy_issues(session, agent.ask, should_stop)
            record(ALL_ISSUES, "tidy", "ok")
            if tidied.merged or tidied.renamed:
                tidy_note = f"Tidying merged {tidied.merged} duplicate issues and gave {tidied.renamed} a clearer title."
        except StopRequested:
            halted = True
        except Exception as error:  # the board stays as it was: the next run tries again
            session.rollback()
            if isinstance(error, DailyLimitReached):
                stopped = str(error)
            failures += 1
            record(ALL_ISSUES, "tidy", "failed", error=str(error))

    suggested = mentions.suggest(session)
    if suggested:
        publish({"type": "apps_suggested", "run_id": run.id, "apps": [app.name for app in suggested]})

    run.status = "failed" if attempts and failures == attempts else "partial" if failures else "completed"
    if stopped:
        run.error = stopped
    notes = list(dict.fromkeys(getattr(agent, "notes", []))) + ([tidy_note] if tidy_note else [])
    if halted:
        run.status = "stopped"
        notes.append("You stopped this search. What it found before that is kept.")
    if suggested:
        added = ", ".join(app.name for app in suggested)
        notes.append(f"Added to your competitors because complaints keep naming them: {added}. Remove any in Settings.")
    run.note = " ".join([*notes, *spend_notes(agent)])
    run.finished_at = utcnow()
    session.add(run)
    session.commit()
    session.refresh(run)
    publish({"type": "run_finished", "run_id": run.id, "status": run.status})
    gtmos.finished("radar")  # GTM OS copies the issues into its workbook now
    return run
