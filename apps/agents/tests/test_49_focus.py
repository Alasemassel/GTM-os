"""The five focus competitors get more spellings, their own subreddits, extra searches and a deeper Reddit read."""

from datetime import timedelta

from issue_radar.agents import SOURCES
from issue_radar.agents.fake import FakeAgent
from issue_radar.agents.apify_reddit import FOCUS_POSTS, POSTS, actor_input
from issue_radar.agents.sweep import APP_QUERIES, sweep_app
from issue_radar.focus import FOCUS, WORDS_ADDED, Terms, reread, terms_for
from issue_radar.models import Run, SourceResult, TrackedApp
from issue_radar.pipeline import run_collection


def app(name: str, aliases: str = "[]", starred: bool = False) -> TrackedApp:
    return TrackedApp(name=name, name_key=name.lower(), aliases=aliases, starred=starred)


def test_the_five_focus_apps_have_words_of_their_own():
    assert set(FOCUS) == {"wahed", "betterment", "sarwa", "wealthfront", "musaffa"}
    for terms in FOCUS.values():
        assert terms.aliases and terms.subreddits and terms.queries


def test_terms_merge_saved_aliases_with_the_focus_list():
    terms = terms_for(app("Wahed", '["Wahed Invest", "wahed app"]'))
    assert terms.focus
    assert terms.aliases[:2] == ("Wahed Invest", "wahed app")
    assert terms.aliases.count("Wahed Invest") == 1  # the focus list's copy is not repeated
    assert "IslamicFinance" in terms.subreddits


def test_other_apps_get_only_their_saved_aliases_unless_starred():
    plain = terms_for(app("Acorns", '["Acorns Later"]'))
    assert plain == Terms(aliases=("Acorns Later",))
    assert terms_for(app("Acorns", starred=True)).focus


def test_a_focus_app_reads_reddit_deeper_and_inside_its_subreddits():
    usual = actor_input("Acorns")
    assert usual["searchQueries"] == ['"Acorns"'] and usual["maxPostsPerSource"] == POSTS and "urls" not in usual

    terms = terms_for(app("Wahed"))
    deep = actor_input("Wahed", terms.aliases, subreddits=terms.subreddits, focus=terms.focus)
    assert deep["maxPostsPerSource"] == FOCUS_POSTS
    assert '"Wahed Invest"' in deep["searchQueries"] and '"wahed.com"' not in deep["searchQueries"]
    assert any("/r/IslamicFinance/search/" in url and "restrict_sr=1" in url for url in deep["urls"])
    assert "Wahed Invest" in deep["filterKeywords"]


class Searches:
    def __init__(self):
        self.asked: list[str] = []

    def search(self, query, max_results=8):
        self.asked.append(query)
        return []


def test_the_web_sweep_adds_the_focus_searches():
    search = Searches()
    sweep_app(search, "Sarwa", ("Sarwa Trade",), extra=("Sarwa withdrawal problem",))
    assert search.asked == [*(template.format(app="Sarwa") for template in APP_QUERIES), "Sarwa withdrawal problem"]


class Recording(FakeAgent):
    def __init__(self):
        super().__init__({})
        self.terms: dict[str, Terms] = {}

    def focus_on(self, app_name: str, terms: Terms) -> None:
        self.terms[app_name] = terms


def test_the_pipeline_hands_each_app_its_terms(session):
    session.add(app("Wahed", starred=True))
    session.add(app("Acorns"))
    session.commit()
    agent = Recording()
    run_collection(session, agent)
    assert agent.terms["Wahed"].focus and "Wahed Invest" in agent.terms["Wahed"].aliases
    assert agent.terms["Acorns"] == Terms()


def test_a_focus_app_read_before_its_words_were_added_reads_it_all_again():
    before = WORDS_ADDED - timedelta(days=1)
    after = WORDS_ADDED + timedelta(hours=1)
    assert reread("wahed", before) is None  # the whole first-run period, once
    assert reread("wahed", before.replace(tzinfo=None)) is None  # naive times from SQLite count as UTC
    assert reread("wahed", after) == after  # read since: only the new days
    assert reread("acorns", before) == before  # other apps are untouched
    assert reread("wahed", None) is None


def test_the_next_run_rereads_a_focus_app_but_not_the_others(client, session):
    client.post("/api/apps", json={"name": "Wahed"})
    client.post("/api/apps", json={"name": "Acorns"})
    old = Run(started_at=WORDS_ADDED - timedelta(days=1), status="completed")
    session.add(old)
    session.commit()
    for name in ("Wahed", "Acorns"):
        for source in SOURCES:
            session.add(SourceResult(run_id=old.id, app_name=name, source=source, status="ok"))
    session.commit()

    looked: list[tuple[str, object]] = []

    class Each(FakeAgent):
        def freshen(self, lookback, known):
            looked.append(("", lookback))

        def focus_on(self, app_name, terms):
            looked[-1] = (app_name, looked[-1][1])

    run_collection(session, Each({}))
    assert {days for name, days in looked if name == "Wahed"} == {365}  # the full first-run period again
    assert all(days < 365 for name, days in looked if name == "Acorns")  # only the days since its last read
