"""The events finder: AI, automation and no-code events in France, elsewhere in Europe, the UK and the US."""

import json
from datetime import date

import pytest
from sqlmodel import select

from issue_radar.agents.retry import DailyLimitReached
from issue_radar.agents.search import SearchHit
from issue_radar.conferences import COUNTRIES, queries_for, run_search
from issue_radar.main import create_app
from issue_radar.models import Conference, ConferenceSearch

WINDOW = (date(2027, 1, 1), date(2027, 12, 31))


class FakeFinder:
    def __init__(self, hits=None, replies=None, limit_after=None):
        self.hits = hits or {}  # country -> hits
        self.replies = replies or {}  # country -> AI reply
        self.limit_after = limit_after
        self.asked: list[str] = []
        self.searched: list[str] = []
        self.notes: list[str] = []

    def search(self, query, include_domains=None, max_results=8, when=None):
        self.searched.append(query)
        return [hit for country, found in self.hits.items() if country in query for hit in found]

    def ask(self, prompt):
        if self.limit_after is not None and len(self.asked) >= self.limit_after:
            raise DailyLimitReached("per-day limit reached")
        self.asked.append(prompt)
        for country, reply in self.replies.items():
            if f"Country: {country}" in prompt:
                return reply
        return "[]"


def hit(url, title="T", text="Some text"):
    return SearchHit(url=url, title=title, text=text)


def new_search(session, countries=("France", "Germany"), start=WINDOW[0], end=WINDOW[1]):
    search = ConferenceSearch(date_from=start, date_to=end, countries=",".join(countries))
    session.add(search)
    session.commit()
    session.refresh(search)
    return search


def test_each_country_is_searched_for_each_topic_and_year():
    queries = queries_for("Germany", WINDOW)
    assert len(queries) == 8 and all("Germany" in query and "2027" in query for query in queries)
    assert sum("Berlin" in query for query in queries) == 4  # every other search names the main city
    assert "generative AI summit Berlin Germany 2027" in queries
    two_years = queries_for("Germany", (date(2026, 6, 1), date(2027, 6, 1)))
    assert len(two_years) == 16
    # Searched in December, this year's results are editions already past: only next year is searched.
    december = queries_for("Germany", (date(2026, 12, 10), date(2027, 12, 10)))
    assert len(december) == 8 and not any("2026" in query for query in december)
    # No main city for the US: no search names one.
    assert queries_for("United States", WINDOW)[1] == "generative AI summit United States 2027"
    assert set(COUNTRIES) == {
        "France", "United Kingdom", "Germany", "Netherlands", "Belgium", "Spain", "Switzerland", "United States",
    }


def test_events_in_the_window_and_the_chosen_countries_are_kept(session):
    finder = FakeFinder(
        hits={"France": [hit("https://events.example/aas", "AI Agents Summit Paris 2027"), hit("https://old.example")]},
        replies={"France": json.dumps([
            {"n": 1, "name": "AI Agents Summit", "start": "2027-03-10", "end": "2027-03-11", "city": "Paris",
             "country": "France", "topic": "AI agents", "summary": "Two days on agents and automation in business."},
            {"n": 2, "name": "Old Expo", "start": "2025-05-01", "city": "Paris", "country": "France", "topic": "No-code", "summary": "Past."},
            {"n": 1, "name": "Wrong Country Event", "start": "2027-04-01", "city": "London", "country": "United Kingdom", "topic": "AI", "summary": "x"},
            {"n": 7, "name": "No Such Result", "start": "2027-04-01", "city": "Paris", "country": "France", "topic": "x", "summary": "x"},
        ])},
    )
    search = new_search(session)
    run_search(session, finder, search)
    events = session.exec(select(Conference)).all()
    assert [(e.name, e.start_date, e.end_date, e.city, e.url) for e in events] == [
        ("AI Agents Summit", date(2027, 3, 10), date(2027, 3, 11), "Paris", "https://events.example/aas")
    ]
    assert search.status == "completed" and len(finder.asked) == 1  # Germany had no results: no AI call
    assert not any("Spain" in query for query in finder.searched)


def test_the_same_event_found_twice_is_kept_once(session):
    reply = json.dumps([
        {"n": 1, "name": "No-Code Founders Summit", "start": "2027-05", "city": "Berlin", "country": "Germany", "topic": "No-code", "summary": "Founders meet builders."},
        {"n": 2, "name": "No-Code Founders Summit 2027", "start": "2027-05-20", "city": "Berlin", "country": "Germany", "topic": "No-code", "summary": "Same."},
    ])
    finder = FakeFinder(hits={"Germany": [hit("https://a.example"), hit("https://b.example")]}, replies={"Germany": reply})
    run_search(session, finder, new_search(session, countries=("Germany",)))
    [event] = session.exec(select(Conference)).all()
    assert event.start_date == date(2027, 5, 20) and event.date_known == "day"  # the exact date wins over the month


def test_when_the_ai_runs_out_what_was_found_is_kept(session):
    reply = '[{"n": 1, "name": "Enterprise AI Forum", "start": "2027-02-02", "city": "Barcelona", "country": "Spain", "topic": "Enterprise AI", "summary": "x"}]'
    finder = FakeFinder(
        hits={"Spain": [hit("https://s.example")], "Germany": [hit("https://g.example")]},
        replies={"Spain": reply},
        limit_after=1,
    )
    search = new_search(session, countries=("Spain", "Germany"))
    run_search(session, finder, search)
    assert search.status == "completed" and "AI's daily limits ran out" in search.note
    assert [e.name for e in session.exec(select(Conference)).all()] == ["Enterprise AI Forum"]


@pytest.fixture
def conf_client(tmp_path):
    from fastapi.testclient import TestClient

    finder = FakeFinder(
        hits={"Germany": [hit("https://g.example/agents", "AI Agents Berlin")]},
        replies={"Germany": '[{"n": 1, "name": "AI Agents Berlin", "start": "2027-10-04", "end": "2027-10-05", "city": "Berlin", "country": "Germany", "topic": "AI agents", "summary": "Builders and ops teams."}]'},
    )
    app = create_app(f"sqlite:///{tmp_path / 'conf.db'}", finder_factory=lambda _session: finder)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


def test_the_api_runs_a_search_and_lists_its_events(conf_client):
    started = conf_client.post("/api/conferences/searches", json={"date_from": "2027-01-01", "date_to": "2027-12-31", "countries": ["Germany"]})
    assert started.status_code == 202
    detail = conf_client.get(f"/api/conferences/searches/{started.json()['id']}").json()
    assert detail["status"] == "completed" and detail["countries"] == ["Germany"]
    assert detail["events"] == [{
        "id": detail["events"][0]["id"], "name": "AI Agents Berlin", "start_date": "2027-10-04", "end_date": "2027-10-05", "date_known": "day",
        "city": "Berlin", "country": "Germany", "topic": "AI agents", "summary": "Builders and ops teams.", "url": "https://g.example/agents", "stage": "found",
    }]
    assert conf_client.get("/api/conferences/searches").json()[0]["found"] == 1
    assert "AI Agents Berlin" in conf_client.get(f"/api/conferences/searches/{started.json()['id']}.csv").text
    ics = conf_client.get(f"/api/conferences/events/{detail['events'][0]['id']}.ics")
    assert ics.headers["content-type"].startswith("text/calendar")
    assert "DTSTART;VALUE=DATE:20271004" in ics.text and "DTEND;VALUE=DATE:20271006" in ics.text


def test_the_search_needs_a_known_country_and_sensible_dates(conf_client):
    assert conf_client.post("/api/conferences/searches", json={"date_from": "2027-01-01", "date_to": "2027-12-31", "countries": ["Japan"]}).status_code == 422
    assert conf_client.post("/api/conferences/searches", json={"date_from": "2027-01-01", "date_to": "2027-12-31", "countries": []}).status_code == 422
    assert conf_client.post("/api/conferences/searches", json={"date_from": "2027-12-31", "date_to": "2027-01-01", "countries": ["Germany"]}).status_code == 422


def test_an_event_found_again_keeps_its_place_on_the_board(session):
    reply = '[{"n": 1, "name": "AI Agents Summit", "start": "2027-03-10", "city": "Paris", "country": "France", "topic": "AI agents", "summary": "x"}]'
    finder = FakeFinder(hits={"France": [hit("https://e.example")]}, replies={"France": reply})
    run_search(session, finder, new_search(session, countries=("France",)))
    [event] = session.exec(select(Conference)).all()
    event.stage = "going"
    session.add(event)
    session.commit()
    second = new_search(session, countries=("France",))
    run_search(session, finder, second)
    [again] = session.exec(select(Conference)).all()
    assert again.id == event.id and again.stage == "going"
    from issue_radar.models import ConferenceFind

    assert len(session.exec(select(ConferenceFind).where(ConferenceFind.search_id == second.id)).all()) == 1


def test_the_board_moves_events_between_lanes(conf_client):
    started = conf_client.post("/api/conferences/searches", json={"date_from": "2027-01-01", "date_to": "2027-12-31", "countries": ["Germany"]})
    board = conf_client.get("/api/conferences/board").json()
    assert board["stages"] == ["found", "interested", "going", "went", "not_for_us"]
    [event] = board["events"]
    moved = conf_client.patch(f"/api/conferences/events/{event['id']}", json={"stage": "interested"})
    assert moved.status_code == 200 and moved.json()["stage"] == "interested"
    assert conf_client.get("/api/conferences/board").json()["events"][0]["stage"] == "interested"
    detail = conf_client.get(f"/api/conferences/searches/{started.json()['id']}").json()
    assert detail["events"][0]["stage"] == "interested"
    assert conf_client.patch(f"/api/conferences/events/{event['id']}", json={"stage": "maybe"}).status_code == 422
    assert conf_client.patch("/api/conferences/events/999", json={"stage": "going"}).status_code == 404


def test_paper_mill_listing_sites_are_skipped():
    from issue_radar.conferences import search_country

    finder = FakeFinder(hits={"Germany": [hit("https://conferenceindex.org/event/x"), hit("https://summit.example/berlin")]})
    assert [h.url for h in search_country(finder, "Germany", WINDOW)] == ["https://summit.example/berlin"]


def test_an_upcoming_edition_with_only_its_year_is_kept_as_not_announced(session):
    reply = json.dumps([
        {"n": 1, "name": "No-Code Summit", "start": "2027", "city": "Paris", "country": "France", "topic": "No-code", "summary": "x"},
        {"n": 1, "name": "Old Forum", "start": "2026", "city": "Paris", "country": "France", "topic": "x", "summary": "x"},
    ])
    finder = FakeFinder(hits={"France": [hit("https://nocode.example")]}, replies={"France": reply})
    run_search(session, finder, new_search(session, countries=("France",), start=date(2026, 12, 9), end=date(2027, 12, 9)))
    [event] = session.exec(select(Conference)).all()
    assert (event.name, event.date_known, event.start_date) == ("No-Code Summit", "year", date(2027, 1, 1))


def test_the_api_accepts_exactly_the_countries_searched():
    from typing import get_args

    from issue_radar.routes_conferences import Country

    assert set(get_args(Country)) == set(COUNTRIES)
