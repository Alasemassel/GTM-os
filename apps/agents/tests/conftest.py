import os

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.main import create_app
from issue_radar.settings import FROM_ENV, env_name


def pytest_configure(config):
    config.addinivalue_line("markers", "sqlite_only: checks the SQLite file itself; stays on SQLite under AGENTS_TEST_PG")


@pytest.fixture(autouse=True)
def postgres_when_asked(monkeypatch, request):
    """AGENTS_TEST_PG=<postgres url>: every app a test makes gets a fresh schema of its own in that database instead of
    an in-memory SQLite, so the whole suite runs on Postgres as GTM OS runs it (CI does this)."""
    url = os.environ.get("AGENTS_TEST_PG")
    if not url or request.node.get_closest_marker("sqlite_only"):
        yield
        return
    import uuid

    from sqlalchemy import create_engine, text

    from issue_radar import db, main

    real = db.make_engine
    made = []  # closed when the test ends, so the suite never runs the server out of connections
    schemas: dict[str, str] = {}  # a file database opened twice (a restart) is the same schema both times

    def on_postgres(database_url: str):
        if not database_url.startswith("sqlite"):
            return real(database_url)
        schema = schemas.get(database_url) if database_url != "sqlite://" else None
        if schema is None:
            schema = "t_" + uuid.uuid4().hex[:12]
            schemas[database_url] = schema
            with create_engine(url).begin() as connection:
                connection.execute(text(f"CREATE SCHEMA {schema}"))
        sep = "&" if "?" in url else "?"
        engine = real(f"{url}{sep}options=-csearch_path%3D{schema}")
        made.append(engine)
        return engine

    monkeypatch.setattr(main, "make_engine", on_postgres)
    monkeypatch.setattr(db, "make_engine", on_postgres)
    yield
    for engine in made:
        engine.dispose()


@pytest.fixture(autouse=True)
def no_keys_from_env(monkeypatch):
    """Keys in the developer's own environment must not leak into tests."""
    for key in FROM_ENV:
        monkeypatch.delenv(env_name(key), raising=False)


@pytest.fixture()
def app():
    return create_app(database_url="sqlite://")


@pytest.fixture()
def client(app):
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client


@pytest.fixture()
def session(app):
    with Session(app.state.engine) as db:
        yield db
