import os
import sys
from collections.abc import Iterator
from datetime import timedelta, timezone

from fastapi import Request
from sqlalchemy import inspect, text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from .models import ConferenceSearch, ContentSearch, LinkedInSearch, OutreachSearch, Run, ScreenRun, SearchConsolePull, utcnow

# Brokers people already had on the watchlist before apps had a kind. Everything else starts as a robo-advisor.
KNOWN_TRADING_APPS = ("robinhood", "webull", "etoro", "public", "moomoo", "trading 212", "interactive brokers", "tastytrade", "revolut")


def add_missing_columns(engine) -> None:
    """create_all never changes an existing table, so columns added later are added here."""
    columns = {column["name"] for column in inspect(engine).get_columns("app")}
    with engine.begin() as connection:
        if "kind" not in columns:
            connection.execute(text("ALTER TABLE app ADD COLUMN kind VARCHAR NOT NULL DEFAULT 'robo'"))
            names = ", ".join(f"'{name}'" for name in KNOWN_TRADING_APPS)
            connection.execute(text(f"UPDATE app SET kind = 'trading' WHERE name_key IN ({names})"))
        if "starred" not in columns:
            connection.execute(text("ALTER TABLE app ADD COLUMN starred BOOLEAN NOT NULL DEFAULT 0"))
        for name in ("ios_id", "android_package"):
            if name not in columns:
                connection.execute(text(f"ALTER TABLE app ADD COLUMN {name} VARCHAR NOT NULL DEFAULT ''"))
        tables = inspect(engine).get_table_names()
        if "conference" in tables and "date_known" not in {column["name"] for column in inspect(engine).get_columns("conference")}:
            connection.execute(text("ALTER TABLE conference ADD COLUMN date_known VARCHAR NOT NULL DEFAULT 'day'"))
            connection.execute(text("UPDATE conference SET date_known = 'month' WHERE date_exact = 0"))
        if "note" not in {column["name"] for column in inspect(engine).get_columns("run")}:
            connection.execute(text("ALTER TABLE run ADD COLUMN note VARCHAR NOT NULL DEFAULT ''"))
        if "search_console_pull" in tables:
            pull_columns = {column["name"] for column in inspect(engine).get_columns("search_console_pull")}
            if "site" not in pull_columns:  # older reads don't say which property they came from: Refresh reads it again
                connection.execute(text("ALTER TABLE search_console_pull ADD COLUMN site VARCHAR NOT NULL DEFAULT ''"))
            if "owner" not in pull_columns:
                connection.execute(text("ALTER TABLE search_console_pull ADD COLUMN owner INTEGER NOT NULL DEFAULT 0"))
        if "linkedin_lead" in tables and "kind" not in {column["name"] for column in inspect(engine).get_columns("linkedin_lead")}:
            connection.execute(text("ALTER TABLE linkedin_lead ADD COLUMN kind VARCHAR NOT NULL DEFAULT 'lead'"))
        if "draft" in tables and "stage" not in {column["name"] for column in inspect(engine).get_columns("draft")}:
            connection.execute(text("ALTER TABLE draft ADD COLUMN stage VARCHAR NOT NULL DEFAULT 'draft'"))


def add_found_at(engine) -> None:
    """Complaints saved before found_at existed take the start of the run that found them, else their posting time."""
    if "found_at" in {column["name"] for column in inspect(engine).get_columns("complaint")}:
        return
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE complaint ADD COLUMN found_at DATETIME"))
        connection.execute(
            text(
                "UPDATE complaint SET found_at = COALESCE("
                "(SELECT started_at FROM run WHERE run.id = complaint.run_id), posted_at)"
            )
        )
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_complaint_found_at ON complaint (found_at)"))


def rename_settings(engine) -> None:
    """Carries saved settings over to names they were given later. Runs on every start; a no-op once done."""
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE setting SET key = 'openrouter_model_id' WHERE key = 'model_id'"
                " AND NOT EXISTS (SELECT 1 FROM setting WHERE key = 'openrouter_model_id')"
            )
        )
        connection.execute(text("DELETE FROM setting WHERE key = 'model_id'"))


def make_engine(database_url: str):
    if database_url in ("sqlite://", "sqlite:///:memory:"):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
    elif database_url.startswith("sqlite"):
        engine = create_engine(database_url, connect_args={"check_same_thread": False})
    else:  # Postgres inside GTM OS: the agents schema, through the engine's own login (search_path set on the role)
        engine = create_engine(database_url, pool_pre_ping=True)
    SQLModel.metadata.create_all(engine)
    add_missing_columns(engine)
    add_found_at(engine)
    rename_settings(engine)
    close_interrupted_runs(engine)
    one_running_pull(engine)
    return engine


def one_running_pull(engine) -> None:
    """At most one Search Console read runs at a time, enforced by the database so two requests can't both start one.
    Runs after close_interrupted_runs, which leaves at most the one running pull a live process still owns."""
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_one_running_pull ON search_console_pull (status) WHERE status = 'running'"
        ))


def close_interrupted_runs(engine) -> None:
    """At start-up nothing can be running yet. A run still marked running was cut off by a restart; left as it is, it would
    block every later run, the daily one included."""
    with Session(engine) as session:
        for run in session.exec(select(Run).where(Run.status == "running")).all():
            run.status = "failed"
            run.error = "The server restarted while this search was running, so it stopped. Press Run now to search again."
            run.finished_at = utcnow()
            session.add(run)
        for screen in session.exec(select(ScreenRun).where(ScreenRun.status == "running")).all():
            screen.status = "stopped"
            screen.error = (
                f"The server restarted while this screen was running, so it stopped after {screen.done} of {screen.total} companies. "
                "Run the same dates again to continue: the companies already checked are kept."
            )
            screen.finished_at = utcnow()
            session.add(screen)
        for search in session.exec(select(ConferenceSearch).where(ConferenceSearch.status == "running")).all():
            search.status = "stopped"
            search.error = "The server restarted while this search was running, so it stopped. Press Find events to search again."
            search.finished_at = utcnow()
            session.add(search)
        for content_search in session.exec(select(ContentSearch).where(ContentSearch.status == "running")).all():
            content_search.status = "stopped"
            content_search.error = "The server restarted while this search was running, so it stopped. Press Find questions to search again."
            content_search.finished_at = utcnow()
            session.add(content_search)
        for pull in session.exec(select(SearchConsolePull).where(SearchConsolePull.status == "running")).all():
            if still_reading(pull):
                continue  # another process (the server, while a script opens the database) is reading it now
            pull.status = "failed"  # the searches from the last read are kept
            pull.error = "The server restarted while Search Console was being read, so it stopped. Press Refresh to read it again."
            pull.finished_at = utcnow()
            session.add(pull)
        for outreach_search in session.exec(select(OutreachSearch).where(OutreachSearch.status == "running")).all():
            outreach_search.status = "stopped"
            outreach_search.error = "The server restarted while this search was running, so it stopped. Press Find to search again."
            outreach_search.finished_at = utcnow()
            session.add(outreach_search)
        for linkedin_search in session.exec(select(LinkedInSearch).where(LinkedInSearch.status == "running")).all():
            linkedin_search.status = "stopped"  # the people it found before the restart are kept
            linkedin_search.error = "The server restarted while this search was running, so it stopped. Press Find people to search again."
            linkedin_search.finished_at = utcnow()
            session.add(linkedin_search)
        session.commit()


READ_TIMEOUT = timedelta(hours=1)  # a read takes minutes: one older than this is stuck, whoever started it


def alive(pid: int) -> bool:
    """Whether a process with this ID is running, without signalling it."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def still_reading(pull: SearchConsolePull) -> bool:
    """A running read whose process is still alive, and not this one (which is only now starting), and that isn't stuck.
    A read left by a crash or a restart has no live owner, so it is closed and Refresh works again."""
    started = pull.started_at.replace(tzinfo=timezone.utc) if pull.started_at.tzinfo is None else pull.started_at
    return pull.owner != os.getpid() and alive(pull.owner) and utcnow() - started < READ_TIMEOUT


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session
