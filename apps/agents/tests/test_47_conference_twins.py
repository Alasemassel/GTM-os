"""One event found twice under different names is kept once; different events on the same day stay apart."""

from datetime import date

from sqlmodel import Session, select

from issue_radar.conferences import merge_duplicates, same_event
from issue_radar.main import create_app
from issue_radar.models import Conference


def event(name: str, day: date, city: str, url: str, known: str = "day", stage: str = "found") -> Conference:
    return Conference(key=name.lower().replace(" ", ""), name=name, start_date=day, date_known=known, city=city, country="France", url=url, stage=stage)


def test_same_event_rules():
    expo = event("AI Expo", date(2027, 3, 29), "Paris", "https://10times.com/e1")
    assert same_event(expo, event("AI Expo & Conference", date(2027, 3, 29), "Paris", "https://atndr.com/e/2"))
    assert same_event(event("AI Expo USA", date(2027, 1, 1), "", "https://aiexpousa.com/", "year"),
                      event("AI Expo & Summit USA", date(2027, 1, 1), "Various", "https://aiexpousa.com/exhibit/", "year"))
    banking = event("International Conference on AI in Banking, Finance and Commerce", date(2026, 12, 30), "Paris", "https://conferenceindex.org/a")
    accounting = event("International Conference on AI in Accounting and Finance", date(2026, 12, 30), "Paris", "https://conferenceindex.org/b")
    assert not same_event(banking, accounting)
    assert not same_event(expo, event("AI Expo", date(2027, 3, 29), "Paris", "https://10times.com/e1").model_copy(update={"country": "Germany"}))


def test_merge_keeps_the_event_already_on_the_board():
    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        session.add_all([
            event("AI Expo", date(2027, 3, 29), "Paris", "https://10times.com/e1"),
            event("AI Expo & Conference", date(2027, 3, 29), "Paris", "https://atndr.com/e/2", stage="interested"),
        ])
        session.commit()
        assert merge_duplicates(session) == [("AI Expo & Conference", "AI Expo")]
        assert len(session.exec(select(Conference)).all()) == 2
        merge_duplicates(session, apply=True)
        assert [one.name for one in session.exec(select(Conference)).all()] == ["AI Expo & Conference"]


def test_one_name_in_two_cities_is_two_events():
    from issue_radar.conferences import save_event
    from issue_radar.models import ConferenceSearch

    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        search = ConferenceSearch(date_from=date(2027, 1, 1), date_to=date(2027, 12, 31), countries="France")
        session.add(search)
        session.commit()
        common = {"name": "AI Agents Summit", "end_date": None, "date_known": "day", "date_exact": True, "country": "France", "topic": "", "summary": ""}
        save_event(session, search, {**common, "start_date": date(2027, 3, 10), "city": "Paris", "url": "https://a.example/summit"}, set())
        save_event(session, search, {**common, "start_date": date(2027, 5, 20), "city": "Lyon", "url": "https://b.example/summit"}, set())
        save_event(session, search, {**common, "start_date": date(2027, 3, 10), "city": "Paris", "url": "https://c.example/paris"}, set())  # found again
        assert sorted(event.city for event in session.exec(select(Conference)).all()) == ["Lyon", "Paris"]


def test_one_name_in_two_countries_with_no_city_is_two_events():
    from issue_radar.conferences import save_event
    from issue_radar.models import ConferenceSearch

    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        search = ConferenceSearch(date_from=date(2027, 1, 1), date_to=date(2027, 12, 31), countries="France,Germany")
        session.add(search)
        session.commit()
        seen: set[int] = set()
        for country in ("Germany", "France", "France"):
            save_event(session, search, {"name": "AI Expo", "start_date": date(2027, 1, 1), "end_date": None, "date_known": "year",
                                         "date_exact": False, "city": "", "country": country, "topic": "", "summary": "", "url": "https://x.com"}, seen)
        assert sorted(one.country for one in session.exec(select(Conference)).all()) == ["France", "Germany"]
        assert len(seen) == 2


def test_a_merged_events_finds_move_to_the_event_kept():
    from issue_radar.models import ConferenceFind, ConferenceSearch

    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        kept = event("AI Expo & Conference", date(2027, 3, 29), "Paris", "https://atndr.com/e/2", stage="interested")
        dropped = event("AI Expo", date(2027, 3, 29), "Paris", "https://10times.com/e1")
        search = ConferenceSearch(date_from=date(2027, 1, 1), date_to=date(2027, 12, 31), countries="France")
        session.add_all([kept, dropped, search])
        session.commit()
        session.add(ConferenceFind(search_id=search.id, conference_id=dropped.id))
        session.commit()
        merge_duplicates(session, apply=True)
        assert [find.conference_id for find in session.exec(select(ConferenceFind)).all()] == [kept.id]
