"""Daily copies of the SQLite database, made with SQLite's online backup API so they are safe while the app writes.

Hosted (or with ISSUE_RADAR_BACKUPS=1) a thread next to the API checks every hour and makes a copy when the newest
one is a day old or there is none, so a day missed while the server was down is caught up at start. The newest
BACKUP_KEEP copies are kept. POST /api/backups makes one now; `python -m issue_radar.backup` does the same from a shell.
"""

import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.engine import Engine

PREFIX = "issue-radar-"
SUFFIX = ".db"
KEEP = 14
CHECK_EVERY = 3600  # seconds
EVERY = 24 * 3600  # seconds between copies


def database_file(engine: Engine) -> Optional[Path]:
    """The file behind a SQLite engine; None for an in-memory database."""
    name = engine.url.database
    if engine.url.get_backend_name() != "sqlite" or not name or name == ":memory:":
        return None
    return Path(name)


def backups(folder: Path) -> list[Path]:
    """Every copy in the folder, oldest first (the names sort by time)."""
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if path.name.startswith(PREFIX) and path.name.endswith(SUFFIX))


def rotate(folder: Path, keep: int) -> list[Path]:
    """Deletes all but the newest `keep` copies. Returns the ones it deleted."""
    old = backups(folder)[: -keep] if keep > 0 else []
    for path in old:
        path.unlink(missing_ok=True)
    return old


def backup_now(source: Path, folder: Path, keep: int = KEEP, now: Optional[datetime] = None) -> Path:
    """Copies the database into the folder as issue-radar-<UTC time>.db, then drops copies beyond `keep`."""
    if not source.exists():
        raise FileNotFoundError(f"No database at {source}")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    target = folder / f"{PREFIX}{stamp}{SUFFIX}"
    partial = target.with_name(target.name + ".part")
    reader, writer = sqlite3.connect(source), sqlite3.connect(partial)
    try:
        reader.backup(writer)
    finally:
        writer.close()
        reader.close()
    partial.replace(target)  # a copy cut short never looks like a finished one
    rotate(folder, keep)
    return target


def due(folder: Path, now: Optional[float] = None) -> bool:
    newest = backups(folder)
    if not newest:
        return True
    return (time.time() if now is None else now) - newest[-1].stat().st_mtime >= EVERY


def settings_from_env() -> tuple[Path, int]:
    folder = Path(os.environ.get("ISSUE_RADAR_BACKUP_DIR", "backups"))
    try:
        keep = max(1, int(os.environ.get("ISSUE_RADAR_BACKUP_KEEP", str(KEEP))))
    except ValueError:
        keep = KEEP
    return folder, keep


class BackupScheduler:
    """Checks every hour whether a day has passed since the last copy. Runs in a daemon thread next to the API."""

    def __init__(self, app):
        self.app = app
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.loop, name="backup-schedule", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stopped.set()

    def check(self) -> Optional[Path]:
        source = database_file(self.app.state.engine)
        folder = self.app.state.backup_dir
        if source is None or not due(folder):
            return None
        return backup_now(source, folder, self.app.state.backup_keep)

    def loop(self) -> None:
        while not self.stopped.is_set():
            try:
                made = self.check()
                if made:
                    print(f"[backup] saved {made.name}")
            except Exception as error:  # a failed copy must never stop the schedule
                print(f"[backup] {error}")
            self.stopped.wait(CHECK_EVERY)


router = APIRouter(prefix="/api")


def view(path: Path) -> dict:
    stat = path.stat()
    return {"name": path.name, "bytes": stat.st_size, "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()}


@router.get("/backups")
def list_backups(request: Request) -> list[dict]:
    return [view(path) for path in reversed(backups(request.app.state.backup_dir))]


@router.post("/backups")
def make_backup(request: Request) -> dict:
    source = database_file(request.app.state.engine)
    if source is None:
        raise HTTPException(400, "This database lives in memory; there is no file to back up.")
    return view(backup_now(source, request.app.state.backup_dir, request.app.state.backup_keep))


if __name__ == "__main__":
    folder, keep = settings_from_env()
    url = os.environ.get("ISSUE_RADAR_DB", "sqlite:///data/issue-radar.db")
    print(f"[backup] saved {backup_now(Path(url.removeprefix('sqlite:///')), folder, keep)}")
