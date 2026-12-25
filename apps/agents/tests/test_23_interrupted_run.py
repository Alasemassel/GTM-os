"""A run cut off by a restart must not stay "running": that would block every later run, the daily one included."""

from sqlmodel import Session

from issue_radar.main import create_app
from issue_radar.models import Run


def test_a_run_left_running_by_a_restart_is_marked_interrupted(tmp_path):
    url = f"sqlite:///{tmp_path / 'radar.db'}"
    first = create_app(database_url=url)
    with Session(first.state.engine) as session:
        session.add(Run(status="running"))
        session.commit()
    first.state.engine.dispose()

    again = create_app(database_url=url)
    with Session(again.state.engine) as session:
        run = session.get(Run, 1)
        assert run.status == "failed"
        assert "restarted" in run.error
        assert run.finished_at is not None
