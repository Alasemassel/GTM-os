"""One-time copy of the engine's old SQLite database into Postgres (the agents schema), table by table, keeping every
row and id. Run inside the engine image with both databases reachable:

    python scripts/sqlite_to_postgres.py sqlite:////data/issue-radar.db "$ISSUE_RADAR_DB"

It refuses when the Postgres tables already hold rows, so it never mixes two copies."""

import sys

from sqlalchemy import create_engine, func, select, text
from sqlmodel import SQLModel

from issue_radar import models  # noqa: F401  (registers every table on SQLModel.metadata)
from issue_radar.db import make_engine


def copy(source_url: str, target_url: str) -> dict[str, int]:
    source = create_engine(source_url)
    target = make_engine(target_url)  # creates the tables in the agents schema, as the app would
    tables = SQLModel.metadata.sorted_tables  # parents before children (foreign keys)
    with target.connect() as connection:
        filled = [t.name for t in tables if connection.execute(select(func.count()).select_from(t)).scalar()]
    if filled:
        raise SystemExit(f"Postgres already has rows in {', '.join(filled)}: nothing copied.")
    copied = {}
    with source.connect() as src, target.begin() as dst:
        present = {row[0] for row in src.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
        for table in tables:
            if table.name not in present:
                continue
            columns = {row[1] for row in src.execute(text(f'PRAGMA table_info("{table.name}")'))}
            wanted = [c for c in table.columns if c.name in columns]
            rows = [dict(row._mapping) for row in src.execute(select(*wanted))]
            if rows:
                dst.execute(table.insert(), rows)
            copied[table.name] = len(rows)
            for column in table.primary_key.columns:  # new rows continue after the copied ids
                if column.autoincrement is not False and column.type.python_type is int:
                    dst.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}', '{column.name}'), "
                        f"COALESCE((SELECT MAX({column.name}) FROM {table.name}), 0) + 1, false)"
                    ))
    return copied


if __name__ == "__main__":
    for name, count in copy(sys.argv[1], sys.argv[2]).items():
        print(f"{name}: {count}")
