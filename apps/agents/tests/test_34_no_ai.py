"""When every AI provider's daily limit is used up, the agents keep searching and keyword rules read the results."""

from datetime import date, datetime, timezone

from sqlmodel import select

import issue_radar.agents.real as real
from issue_radar.agents import IssueRef, RawComplaint
from issue_radar.agents.real import RealAgent
from issue_radar.agents.retry import DailyLimitReached
from issue_radar.agents.search import SearchHit
from issue_radar.conferences import run_search
from issue_radar.models import Conference, ConferenceSearch
from issue_radar.no_ai import MARK, dates_in, event_name, group_by_rules, keyword_deals, keyword_events

WHEN = datetime(2026, 12, 1, tzinfo=timezone.utc)
YEAR = (date(2027, 1, 1), date(2027, 12, 31))


def complaint(text: str, summary: str = "") -> RawComplaint:
    return RawComplaint(url="https://example.com/1", author="", posted_at=WHEN, text=text, summary=summary)


class Searcher:
    def __init__(self, hits):
        self.hits, self.queries = hits, []

    def search(self, query, include_domains=None, max_results=8, when=None):
        self.queries.append(query)
        return self.hits


class OutOfRequests:
    def __init__(self):
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        raise DailyLimitReached("per-day limit")


def test_rules_file_complaints_under_broad_issues_and_drop_what_is_not_a_problem():
    found = group_by_rules(
        [complaint("They froze my account and won't say why"), complaint("My withdrawal has been stuck for nine days"), complaint("Love this app")],
        [],
    )
    assert [(a.title, a.theme, a.keep) for a in found] == [
        ("Account locked, frozen or closed", "Trust", True),
        ("Withdrawals and transfers", "Funding", True),
        ("", "", False),  # no rule names a problem and it doesn't sound like one: dropped
    ]


def test_a_complaint_no_rule_can_place_waits_for_the_ai_instead_of_a_catch_all():
    store = RawComplaint(url="u", author="", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text="Worst experience, never again", summary="", source="app_store")
    [found] = group_by_rules([store], [])
    assert (found.issue_id, found.title, found.keep) == (None, "", True)  # saved "not grouped yet"


def test_rules_reuse_an_existing_issue_whose_title_words_are_all_there():
    [found] = group_by_rules([complaint("Support never replied about the slow withdrawals, still waiting")], [IssueRef(id=7, title="Slow withdrawals")])
    assert found.issue_id == 7


def test_when_the_ai_runs_out_the_web_sweep_goes_on_and_grouping_uses_rules(monkeypatch):
    hits = [SearchHit(url="https://www.reddit.com/r/x/1", title="Wealthsimple withdrawal stuck", text="Wealthsimple froze my withdrawal for two weeks.")]
    model = OutOfRequests()
    agent = RealAgent(model=model, search=Searcher(hits), http=None, sleep=lambda _s: None)
    monkeypatch.setattr(real, "chat_model", lambda m: m)
    monkeypatch.setattr(real, "collect_with_deep_agent", lambda *a, **k: (_ for _ in ()).throw(DailyLimitReached("per-day limit")))
    found = agent.collect("Wealthsimple", "web")
    assert [c.url for c in found] == ["https://www.reddit.com/r/x/1"]
    assert agent.notes == [real.NO_AI_NOTE]
    [grouped] = agent.assign_many(found, [])
    assert grouped.keep and grouped.title == "Account locked, frozen or closed"
    assert model.prompts == []  # the AI is not asked again once it is out
    agent.collect("Betterment", "web")
    assert agent.notes == [real.NO_AI_NOTE]  # one note per run


def test_the_screen_keywords_need_the_company_israel_a_deal_word_and_a_date_inside():
    window = (date(2024, 1, 1), date(2024, 12, 31))
    hits = [
        SearchHit(url="https://a.example", title="Intel to buy Israeli startup", text="Intel agreed to acquire a Tel Aviv firm.", published="2024-03-01"),
        SearchHit(url="https://b.example", title="Intel wins IDF contract", text="The Israel Defense Forces signed with Intel.", published="2023-03-01"),
        SearchHit(url="https://c.example", title="Intel earnings", text="Intel reported results; Israel was mentioned.", published="2024-03-01"),
        SearchHit(url="https://d.example", title="Intel in Israel", text="Intel opened an office in Haifa.", published=""),
    ]
    [deal] = keyword_deals("Intel", hits, window)
    assert deal["kind"] == "israeli_company" and deal["deal_date"] == date(2024, 3, 1) and deal["summary"].startswith(MARK)


def test_dates_are_read_in_the_usual_ways():
    assert dates_in("3-4 February 2027 in Sharjah") == [(date(2027, 2, 3), date(2027, 2, 4), "day")]
    assert dates_in("Join us on Sept 5th, 2027") == [(date(2027, 9, 5), None, "day")]
    assert dates_in("June 3–5, 2027") == [(date(2027, 6, 3), date(2027, 6, 5), "day")]
    assert dates_in("Coming in May 2027") == [(date(2027, 5, 1), None, "month")]
    assert dates_in("no date here") == []
    assert event_name("Islamic Fintech Summit 2027 | Dubai Events") == "Islamic Fintech Summit"


def test_event_keywords_need_an_event_a_topic_the_country_and_a_date_inside():
    hits = [
        SearchHit(url="https://a.example", title="Islamic Fintech Summit 2027 - Doha", text="Doha, 10-11 March 2027."),
        SearchHit(url="https://b.example", title="Halal Expo Dubai", text="Dubai, 10 March 2027."),  # the wrong country
        SearchHit(url="https://c.example", title="Islamic Finance News", text="Doha, 10 March 2027."),  # not an event
        SearchHit(url="https://d.example", title="Muslim Founders Summit Qatar", text="Edition to be announced."),  # no date
        SearchHit(url="https://e.example", title="Islamic Finance Forum Qatar", text="Held 4 May 2025 in Doha."),  # already past
    ]
    [event] = keyword_events("Qatar", hits, YEAR)
    assert event["name"] == "Islamic Fintech Summit" and event["start_date"] == date(2027, 3, 10)
    assert event["end_date"] == date(2027, 3, 11) and event["summary"].startswith(MARK)


class LimitedFinder:
    def __init__(self, hits):
        self.hits, self.notes, self.asked = hits, [], 0

    def search(self, query, include_domains=None, max_results=8, when=None):
        return [hit for country, found in self.hits.items() if country in query for hit in found]

    def ask(self, prompt):
        self.asked += 1
        raise DailyLimitReached("per-day limit")


def test_conferences_go_on_with_keywords_once_the_ai_is_out(session):
    finder = LimitedFinder({
        "Saudi Arabia": [SearchHit(url="https://s.example", title="Halal Investing Forum Riyadh", text="Riyadh, 2 February 2027.")],
        "Qatar": [SearchHit(url="https://q.example", title="Islamic Fintech Summit Doha", text="Doha, 10 March 2027.")],
    })
    search = ConferenceSearch(date_from=YEAR[0], date_to=YEAR[1], countries="Saudi Arabia,Qatar")
    session.add(search)
    session.commit()
    run_search(session, finder, search)
    assert finder.asked == 1  # the second country never asks the AI
    assert search.status == "completed" and search.done == 2
    assert "Saudi Arabia and Qatar were read with keyword rules" in search.note
    assert sorted(e.name for e in session.exec(select(Conference)).all()) == ["Halal Investing Forum Riyadh", "Islamic Fintech Summit Doha"]


def test_a_snippets_own_publish_date_is_not_taken_for_the_events():
    window = (date(2026, 12, 9), date(2027, 12, 9))
    hits = [
        SearchHit(url="https://a.example", title="Islamic Finance Forum Doha", text="Dec 20, 2026 · Join the Doha forum; dates to follow."),
        SearchHit(url="https://b.example", title="Doha Islamic Finance Conference 2027 | QFC", text="The 13th edition comes to Doha."),
        SearchHit(url="https://c.example", title="Islamic Finance Conference 2026 | Doha", text="Held in Doha."),  # past edition
    ]
    [event] = keyword_events("Qatar", hits, window)
    assert event["name"] == "Doha Islamic Finance Conference" and event["date_known"] == "year" and event["start_date"] == date(2027, 1, 1)


def test_a_keyword_event_drops_the_place_from_its_name_and_keeps_the_city():
    window = (date(2026, 12, 9), date(2027, 12, 9))
    hits = [
        SearchHit(url="https://a.example", title="Saudi International Halal Expo , Riyadh, Saudi Arabia", text="26-29 December 2026."),
        SearchHit(url="https://b.example", title="IFN KSA Dialogues 2027", text="Riyadh, 3 March 2027. Sukuk and Islamic banks."),
    ]
    expo, dialogues = keyword_events("Saudi Arabia", hits, window)
    assert (expo["name"], expo["city"], expo["start_date"]) == ("Saudi International Halal Expo", "Riyadh", date(2026, 12, 26))
    assert (dialogues["name"], dialogues["city"]) == ("IFN KSA Dialogues", "Riyadh")


class PageFinder:
    """A search that gives no page text, like DuckDuckGo, and a web the finder can open."""

    def __init__(self, hits, pages):
        self.hits, self.notes, self.http, self.opened = hits, [], self, []
        self.pages = pages

    def search(self, query, include_domains=None, max_results=8, when=None):
        return self.hits

    def ask(self, prompt):
        raise DailyLimitReached("per-day limit")

    def get(self, url, timeout=0):
        self.opened.append(url)
        page = self.pages[url]

        class Response:
            text = page

            def raise_for_status(self):
                pass

        return Response()


def test_without_page_text_the_pages_of_promising_results_are_opened_for_their_dates(session):
    finder = PageFinder(
        [
            SearchHit(url="https://f.example", title="Islamic Fintech Forum | Doha", text="Join founders and banks."),
            SearchHit(url="https://n.example", title="Weather in Doha", text="Sunny."),  # not an event: never opened
        ],
        {"https://f.example": "<h1>Islamic Fintech Forum</h1><p>Doha, 14-15 April 2027</p>"},
    )
    search = ConferenceSearch(date_from=YEAR[0], date_to=YEAR[1], countries="Qatar")
    session.add(search)
    session.commit()
    run_search(session, finder, search)
    assert finder.opened == ["https://f.example"]
    [event] = session.exec(select(Conference)).all()
    assert (event.name, event.start_date, event.city) == ("Islamic Fintech Forum", date(2027, 4, 14), "Doha")


def test_keyword_rules_skip_posts_recaps_listicles_and_other_countries_events():
    window = (date(2026, 12, 9), date(2027, 12, 9))
    text = "Dubai, 3 March 2027. Islamic finance."
    hits = [
        SearchHit(url="https://www.facebook.com/p/1", title="Dubai News on Facebook: Islamic Finance Summit", text=text),
        SearchHit(url="https://a.example", title="Dubai Islamic Finance Week concludes", text=text),
        SearchHit(url="https://b.example", title="Top 10 Islamic finance conferences in Dubai", text=text),
        SearchHit(url="https://c.example", title="Islamic Fintech Forum in Madinah", text=text),  # Saudi Arabia's
        SearchHit(url="https://d.example", title="Dubai Islamic Fintech Summit", text=text),
    ]
    assert [event["url"] for event in keyword_events("United Arab Emirates", hits, window)] == ["https://d.example"]


def test_one_failed_search_does_not_fail_the_country():
    from issue_radar.conferences import search_country

    class Flaky:
        calls = 0

        def search(self, query, include_domains=None, max_results=8, when=None):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("No results found.")
            return [SearchHit(url=f"https://e.example/{self.calls}", title="Halal Expo Doha", text="")]

    assert len(search_country(Flaky(), "Qatar", YEAR)) == 7


def test_an_events_name_is_the_part_of_the_title_that_names_it():
    assert event_name("About | Islamic Fintech Forum") == "Islamic Fintech Forum"
    assert event_name("Qatar to host World Halal Summit and Halal Expo in 2027") == "Qatar to host World Halal Summit and Halal Expo"
