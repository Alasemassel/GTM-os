"""One event found twice under different names is kept once; different events on the same day stay apart."""

from datetime import date

from sqlmodel import Session, select

from issue_radar.conferences import merge_duplicates, same_event
from issue_radar.main import create_app
from issue_radar.models import Conference


def event(name: str, day: date, city: str, url: str, known: str = "day", stage: str = "found") -> Conference:
    return Conference(key=name.lower().replace(" ", ""), name=name, start_date=day, date_known=known, city=city, country="Qatar", url=url, stage=stage)


def test_same_event_rules():
    expo = event("Halal Expo", date(2027, 3, 29), "Doha", "https://10times.com/e1")
    assert same_event(expo, event("Halal Expo & Conference", date(2027, 3, 29), "Doha", "https://atndr.com/e/2"))
    assert same_event(event("Halal Expo USA", date(2027, 1, 1), "", "https://halalexpousa.com/", "year"),
                      event("Halal Expo & Summit USA", date(2027, 1, 1), "Various", "https://halalexpousa.com/exhibit/", "year"))
    banking = event("International Conference on Islamic Banking, Finance and Commerce", date(2026, 12, 30), "Doha", "https://conferenceindex.org/a")
    accounting = event("International Conference on Islamic Accounting and Finance", date(2026, 12, 30), "Doha", "https://conferenceindex.org/b")
    assert not same_event(banking, accounting)
    assert not same_event(expo, event("Halal Expo", date(2027, 3, 29), "Doha", "https://10times.com/e1").model_copy(update={"country": "Saudi Arabia"}))


def test_merge_keeps_the_event_already_on_the_board():
    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        session.add_all([
            event("Halal Expo", date(2027, 3, 29), "Doha", "https://10times.com/e1"),
            event("Halal Expo & Conference", date(2027, 3, 29), "Doha", "https://atndr.com/e/2", stage="interested"),
        ])
        session.commit()
        assert merge_duplicates(session) == [("Halal Expo & Conference", "Halal Expo")]
        assert len(session.exec(select(Conference)).all()) == 2
        merge_duplicates(session, apply=True)
        assert [one.name for one in session.exec(select(Conference)).all()] == ["Halal Expo & Conference"]


def test_one_name_in_two_cities_is_two_events():
    from issue_radar.conferences import save_event
    from issue_radar.models import ConferenceSearch

    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        search = ConferenceSearch(date_from=date(2027, 1, 1), date_to=date(2027, 12, 31), countries="Saudi Arabia")
        session.add(search)
        session.commit()
        common = {"name": "Islamic Finance Summit", "end_date": None, "date_known": "day", "date_exact": True, "country": "Saudi Arabia", "topic": "", "summary": ""}
        save_event(session, search, {**common, "start_date": date(2027, 3, 10), "city": "Riyadh", "url": "https://a.example/summit"}, set())
        save_event(session, search, {**common, "start_date": date(2027, 5, 20), "city": "Jeddah", "url": "https://b.example/summit"}, set())
        save_event(session, search, {**common, "start_date": date(2027, 3, 10), "city": "Riyadh", "url": "https://c.example/riyadh"}, set())  # found again
        assert sorted(event.city for event in session.exec(select(Conference)).all()) == ["Jeddah", "Riyadh"]


def test_a_merged_events_odoo_lead_moves_to_the_event_kept_and_its_identity_goes():
    from issue_radar.models import OdooExport, OdooLink

    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        kept = event("Halal Expo & Conference", date(2027, 3, 29), "Doha", "https://atndr.com/e/2", stage="interested")
        dropped = event("Halal Expo", date(2027, 3, 29), "Doha", "https://10times.com/e1")
        session.add_all([kept, dropped])
        session.commit()
        session.add_all([OdooExport(kind="conferences", item_id=dropped.id, fingerprint="abc"), OdooLink(kind="conferences", item_id=dropped.id, odoo_id=7)])
        session.commit()
        merge_duplicates(session, apply=True)
        assert session.exec(select(OdooExport)).all() == []
        [link] = session.exec(select(OdooLink)).all()
        assert (link.item_id, link.odoo_id) == (kept.id, 7)  # the kept event counts as sent, not sent again


def test_a_deleted_finds_odoo_records_go_with_it():
    from issue_radar.models import OdooExport, OdooLink
    from issue_radar.odoo_links import retire

    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        session.add_all([OdooExport(kind="organizations", item_id=3, fingerprint="abc"), OdooLink(kind="organizations", item_id=3, odoo_id=9),
                         OdooLink(kind="organizations", item_id=4, odoo_id=10)])
        session.commit()
        retire(session, "organizations", 3, kept_id=4)  # both were sent: the dropped one's record goes
        retire(session, "organizations", 5)
        session.commit()
        assert session.exec(select(OdooExport)).all() == []
        assert [(link.item_id, link.odoo_id) for link in session.exec(select(OdooLink)).all()] == [(4, 10)]


def test_one_name_in_two_countries_with_no_city_is_two_events():
    from issue_radar.conferences import save_event
    from issue_radar.models import ConferenceSearch

    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        search = ConferenceSearch(date_from=date(2027, 1, 1), date_to=date(2027, 12, 31), countries="Qatar,United Arab Emirates")
        session.add(search)
        session.commit()
        seen: set[int] = set()
        for country in ("United Arab Emirates", "Qatar", "Qatar"):
            save_event(session, search, {"name": "Halal Expo", "start_date": date(2027, 1, 1), "end_date": None, "date_known": "year",
                                         "date_exact": False, "city": "", "country": country, "topic": "", "summary": "", "url": "https://x.com"}, seen)
        assert sorted(one.country for one in session.exec(select(Conference)).all()) == ["Qatar", "United Arab Emirates"]
        assert len(seen) == 2
