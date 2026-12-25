"""Clean up data saved before the quality rules: web pages that are not complaints and garbled characters
(issue_radar/repair.py), and conferences saved twice under different names (conferences.merge_duplicates).

Run from the api folder:  .venv/Scripts/python scripts/repair.py          (report only)
                          .venv/Scripts/python scripts/repair.py --apply  (changes the database)
--apply first copies the database to data/issue-radar-before-repair-<time>.db.
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run as a script from the api folder

from sqlmodel import Session, create_engine

from issue_radar.conferences import merge_duplicates
from issue_radar.db import make_engine
from issue_radar.repair import fix_reddit_links, repair_complaints

DATABASE = Path("data/issue-radar.db")


def backup() -> Path:
    target = DATABASE.with_name(f"issue-radar-before-repair-{datetime.now():%Y%m%d-%H%M%S}.db")
    with sqlite3.connect(DATABASE) as source, sqlite3.connect(target) as copy:
        source.backup(copy)
    return target


def main(apply: bool) -> None:
    if apply:
        print(f"Backed up to {backup()}")
    # A report opens the database read-only, so it can't change anything even by accident.
    engine = make_engine(f"sqlite:///{DATABASE.as_posix()}") if apply else create_engine(f"sqlite:///file:{DATABASE.as_posix()}?mode=ro&uri=true")
    with Session(engine) as session:
        report = repair_complaints(session, apply=apply)
        merged = merge_duplicates(session, apply=apply)
        links = fix_reddit_links(session, apply=apply)
    print(f"Checked {report['checked']} complaints.")
    print(f"Web pages that are not complaints: {report['not_complaints']}{' (removed)' if apply else ' (would be removed)'}")
    print(f"Complaints with garbled characters: {report['garbled']}{' (fixed)' if apply else ' (would be fixed)'}")
    for text in report["examples"]:
        print(f"  - {text}")
    print(f"Broken Reddit links: {links['broken']}: {links['fixed']} {'mended' if apply else 'would be mended'}, "
          f"{links['twins']} {'removed' if apply else 'would be removed'} as copies of a post already saved")
    print(f"Conferences saved twice: {len(merged)}{' (merged)' if apply else ' (would be merged)'}")
    for kept, gone in merged:
        print(f"  - {gone} -> {kept}")
    if not apply:
        print("Nothing was changed. Run again with --apply to make these changes.")


if __name__ == "__main__":
    main("--apply" in sys.argv[1:])
