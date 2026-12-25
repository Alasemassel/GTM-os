"""The search job: what every agent's search does from start to end, whatever it searches for. Tested with a fake step
reader, so each agent's own tests only check what it finds."""

import pytest
from fastapi import HTTPException
from sqlmodel import select

from issue_radar import search_job
from issue_radar.agents.retry import DailyLimitReached, StopRequested
from issue_radar.models import ContentSearch, OutreachSearch
from issue_radar.search_job import Noun, Plan, Step, begin, in_background, request_stop, run

COUNTRIES = [Step("FR", "France"), Step("BE", "Belgium"), Step("ES", "Spain")]


class Finder:
    def __init__(self, notes=(), spend=""):
        self.notes = list(notes)
        self.spend = spend

    def spend_note(self):
        return self.spend


def plan(read, *, rule=None, steps=COUNTRIES, finder=None, noun=Noun("country", "countries"), **more):
    return Plan(steps=steps, read=read, noun=noun, keyword_rule=rule, finder=finder or Finder(), **more)


def new_search(session):
    search = OutreachSearch(kind="starter", states="FR,BE,ES")
    session.add(search)
    session.commit()
    session.refresh(search)
    return search


def test_a_search_reads_every_step_and_completes(session):
    read = []
    search = run(session, new_search(session), plan(lambda item, ai: read.append((item, ai)) or "read"))
    assert read == [("FR", True), ("BE", True), ("ES", True)]
    assert (search.status, search.total, search.done, search.note) == ("completed", 3, 3, "")
    assert search.finished_at is not None


def test_stopping_keeps_what_was_found_and_says_so(session):
    asked = iter([False, True])
    search = run(session, new_search(session), plan(lambda item, ai: "read"), should_stop=lambda: next(asked))
    assert (search.status, search.done) == ("stopped", 1)
    assert search.note == "You stopped this search. What it found before that is kept."


def test_a_stop_from_inside_a_step_stops_the_search(session):
    def read(item, ai):
        raise StopRequested()

    search = run(session, new_search(session), plan(read))
    assert (search.status, search.done) == ("stopped", 0)


def test_one_step_failing_never_stops_the_search(session):
    failed = []

    def read(item, ai):
        if item == "BE":
            raise RuntimeError("timeout")
        return "read"

    search = run(session, new_search(session), plan(read, failed=lambda item, error: failed.append((item, error))))
    assert (search.status, search.done) == ("completed", 3)
    assert search.note == "Couldn't search Belgium."
    assert failed == [("BE", "timeout")]


def test_without_keyword_rules_the_ai_running_out_leaves_the_rest_for_later(session):
    def read(item, ai):
        if item == "BE":
            raise DailyLimitReached("cap")
        return "read"

    search = run(session, new_search(session), plan(read))
    assert (search.status, search.done) == ("completed", 1)
    assert search.note == (
        "The AI's daily limits ran out, so the search stopped before Belgium and Spain. "
        "Search those countries again once the limits reset, or with another AI provider."
    )


def test_with_keyword_rules_the_rest_is_read_without_the_ai_and_the_note_says_so(session):
    calls = []

    def read(item, ai):
        calls.append((item, ai))
        if ai and item == "BE":
            raise DailyLimitReached("cap")
        return "read" if ai else "keywords"

    search = run(session, new_search(session), plan(read, rule="only results that name a network of independent experts are kept."))
    assert calls == [("FR", True), ("BE", True), ("BE", False), ("ES", False)]
    assert (search.status, search.done) == ("completed", 3)
    assert search.note == (
        "The AI's daily limits ran out, so Belgium and Spain were read with keyword rules instead: "
        "only results that name a network of independent experts are kept. Search again later to have the AI read them."
    )


def test_a_step_with_nothing_to_read_is_not_counted_as_read_by_keywords(session):
    def read(item, ai):
        if ai:
            raise DailyLimitReached("cap")
        return "read"

    search = run(session, new_search(session), plan(read, rule="only questions are kept."))
    assert search.note == ""


def test_long_lists_become_a_count(session):
    steps = [Step(str(n), f"Company {n}") for n in range(5)]

    def read(item, ai):
        raise RuntimeError("down")

    search = run(session, new_search(session), plan(read, steps=steps, noun=Noun("company", "companies")))
    assert search.note == "Couldn't search 5 companies."


def test_steps_the_deep_agent_could_not_run_are_named(session):
    search = run(session, new_search(session), plan(lambda item, ai: "fixed" if item == "FR" else "read"))
    assert search.note == "The deep agent couldn't run for France, so the fixed searches covered it."


def test_notes_come_in_order_the_agents_first_then_what_happened_then_the_spend(session):
    finder = Finder(notes=["Switched to Groq.", "Switched to Groq."], spend="2 AI calls, about $0.01.")

    def read(item, ai):
        if item == "ES":
            raise RuntimeError("down")
        return "read"

    search = run(session, new_search(session), plan(read, finder=finder, notes=["Couldn't read the list."]))
    assert search.note == "Switched to Groq. Couldn't read the list. Couldn't search Spain. 2 AI calls, about $0.01."


def test_steps_already_done_count_toward_the_progress(session):
    search = run(session, new_search(session), plan(lambda item, ai: "read", already_done=2, word="run"))
    assert (search.total, search.done) == (5, 5)


def test_progress_is_reported_after_every_step(session):
    seen = []
    run(session, new_search(session), plan(lambda item, ai: "read", after_step=lambda search: seen.append(search.done)))
    assert seen == [1, 2, 3]


def test_a_search_that_crashes_in_the_background_is_marked_failed_never_left_running(app, session):
    search = new_search(session)
    finished = []

    def work(db, row, should_stop):
        raise RuntimeError("database locked")

    in_background(app, OutreachSearch, search.id, work, finished=lambda: finished.append(True))
    session.refresh(search)
    assert (search.status, search.error) == ("failed", "database locked")
    assert search.finished_at is not None and finished == [True]


def test_a_stop_request_reaches_the_running_search_and_no_other(app, session):
    search, other = new_search(session), ContentSearch(audiences="1", topics="ai_agents")
    session.add(other)
    session.commit()
    request_stop(app, search)
    flags = []
    in_background(app, OutreachSearch, search.id, lambda db, row, should_stop: flags.append(should_stop()))
    in_background(app, ContentSearch, other.id, lambda db, row, should_stop: flags.append(should_stop()))
    assert flags == [True, False]


def test_stopping_needs_a_running_search(app, session):
    with pytest.raises(HTTPException) as missing:
        request_stop(app, None, "run")
    assert (missing.value.status_code, missing.value.detail) == (404, "No such run.")
    search = new_search(session)
    search.status = "completed"
    with pytest.raises(HTTPException) as done:
        request_stop(app, search)
    assert (done.value.status_code, done.value.detail) == (409, "This search is not running.")


def test_only_one_search_runs_at_a_time(session):
    starter = begin(session, OutreachSearch(kind="starter", states="FR"), "Busy.", OutreachSearch.kind == "starter")
    assert starter.id is not None and starter.status == "running"
    begin(session, ContentSearch(audiences="1", topics="ai_agents"), "Busy.")  # another agent may run alongside
    with pytest.raises(HTTPException) as busy:
        begin(session, OutreachSearch(kind="starter", states="BE"), "Busy.", OutreachSearch.kind == "starter")
    assert (busy.value.status_code, busy.value.detail) == (409, "Busy.")


def test_two_starts_at_once_cannot_both_pass_the_check(tmp_path):
    """Two requests, each with its own session, start the same agent at the same moment. Saving is slowed down so the
    second check would run before the first save lands, if the check and the save weren't done together."""
    import threading
    import time

    from sqlmodel import Session as BaseSession, create_engine

    engine = create_engine(f"sqlite:///{tmp_path / 'race.db'}", connect_args={"check_same_thread": False})
    OutreachSearch.metadata.create_all(engine)

    class SlowSession(BaseSession):
        def add(self, instance, **options):  # the window between the check and the save
            time.sleep(0.2)
            super().add(instance, **options)

    gate, answers = threading.Barrier(2), []

    def start() -> None:
        with SlowSession(engine) as session:
            gate.wait()
            try:
                begin(session, OutreachSearch(kind="starter", states="FR"), "Busy.", OutreachSearch.kind == "starter")
                answers.append(200)
            except HTTPException as refused:
                answers.append(refused.status_code)

    workers = [threading.Thread(target=start) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(5)
    assert sorted(answers) == [200, 409]
    with BaseSession(engine) as session:
        assert len(session.exec(select(OutreachSearch).where(OutreachSearch.status == "running")).all()) == 1
