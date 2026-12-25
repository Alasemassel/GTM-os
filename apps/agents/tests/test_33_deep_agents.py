"""The events finder and Issues Radar on a deep agent: the agent's answer cites urls, code keeps only urls its tools returned."""

import json
from datetime import date, datetime, timezone

from sqlmodel import select

import issue_radar.agents.real as real
from issue_radar.agents import RawComplaint
from issue_radar.agents.deep import Research, make_tools, page_to_text
from issue_radar.agents.real import CappedSearch, RealAgent
from issue_radar.agents.retry import DailyLimitReached, StopRequested
from issue_radar.agents.search import SearchHit
from issue_radar.conferences import run_search
from issue_radar.models import Conference, ConferenceSearch

EVENT_WINDOW = (date(2027, 1, 1), date(2027, 12, 31))


def hit(url, title="T", text="Some news about AI agents", published=""):
    return SearchHit(url=url, title=title, text=text, published=published)


class DeepFake:
    """A finder whose research() stands in for the deep agent."""

    def __init__(self, reply="[]", hits=(), error=None, fixed_hits=(), fixed_reply="[]"):
        self.reply, self.hits, self.error = reply, list(hits), error
        self.fixed_hits, self.fixed_reply = list(fixed_hits), fixed_reply
        self.notes: list[str] = []
        self.tasks: list[tuple[str, object, dict]] = []
        self.asked: list[str] = []

    def research(self, system_prompt, task, when, should_stop, **limits):
        self.tasks.append((task, when, limits))
        if self.error:
            raise self.error
        return Research(reply=self.reply, hits=self.hits)

    def search(self, query, include_domains=None, max_results=8, when=None):
        return self.fixed_hits

    def ask(self, prompt):
        self.asked.append(prompt)
        return self.fixed_reply


def events(session, finder, countries="France"):
    search = ConferenceSearch(date_from=EVENT_WINDOW[0], date_to=EVENT_WINDOW[1], countries=countries)
    session.add(search)
    session.commit()
    return run_search(session, finder, search)


def test_the_events_finder_falls_back_to_the_fixed_steps_when_the_agent_cannot_run(session):
    fixed = json.dumps([{"n": 1, "name": "AI Agents Summit", "start": "2027-03-12", "end": "2027-03-13", "city": "Paris",
                         "country": "France", "topic": "AI agents", "summary": "Agents for business teams."}])
    finder = DeepFake(error=RuntimeError("tool calling not supported"), fixed_hits=[hit("https://summit.example")], fixed_reply=fixed)
    search = events(session, finder)
    assert [(e.name, e.url) for e in session.exec(select(Conference)).all()] == [("AI Agents Summit", "https://summit.example")]
    assert len(finder.asked) == 1 and search.status == "completed"
    assert "deep agent couldn't run for France" in search.note


def test_an_unreadable_answer_also_falls_back(session):
    finder = DeepFake(reply="I could not find anything useful.")
    events(session, finder)
    assert len(finder.asked) == 0  # no fixed hits, so no AI call either
    assert len(finder.tasks) == 1


def test_stop_inside_the_agent_stops_the_search(session):
    assert events(session, DeepFake(error=StopRequested())).status == "stopped"


def test_the_event_agent_may_open_pages_and_cites_them(session):
    reply = json.dumps([
        {"url": "https://agents.example", "name": "AI Agents Summit", "start": "2027-04-17", "end": "", "city": "Paris",
         "country": "France", "topic": "AI agents", "summary": "Teams building agents meet vendors."},
        {"url": "https://elsewhere.example", "name": "Ghost Summit", "start": "2027-05-01", "end": "", "city": "Paris",
         "country": "France", "topic": "x", "summary": "x"},
    ])
    finder = DeepFake(reply=reply, hits=[hit("https://agents.example")])
    search = events(session, finder)
    assert [(e.name, e.start_date) for e in session.exec(select(Conference)).all()] == [("AI Agents Summit", date(2027, 4, 17))]
    assert finder.asked == [] and "deep agent" not in (search.note or "")
    _, when, limits = finder.tasks[0]
    assert when is None and limits["max_reads"] > 0 and "conferenceindex.org" in limits["skip"]


class Searcher:
    def __init__(self, hits):
        self.hits, self.queries = hits, []

    def search(self, query, include_domains=None, max_results=8, when=None):
        self.queries.append((query, when))
        return self.hits


class Page:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class Http:
    def __init__(self):
        self.opened: list[str] = []

    def get(self, url, timeout=30):
        self.opened.append(url)
        return Page("<html><script>x()</script><h1>AI Agents Summit</h1><p>17&ndash;18 April 2027, Paris</p></html>")


def test_the_tools_cap_searches_and_open_only_pages_the_searches_returned():
    research, http = Research(reply=""), Http()
    searcher = Searcher([hit("https://agents.example"), hit("https://conferenceindex.org/event/x")])
    search_web, read_page = make_tools(research, searcher, http, lambda: False, EVENT_WINDOW, 2, 1, ("conferenceindex.org",))
    assert "https://agents.example" in search_web("AI agents summit Paris 2027")
    search_web("again")
    assert "used all 2 searches" in search_web("a third")
    assert [h.url for h in research.hits] == ["https://agents.example"]  # the skipped site never reaches the agent
    assert searcher.queries[0][1] == EVENT_WINDOW
    assert "only open a url" in read_page("https://not-searched.example")
    assert read_page("https://agents.example") == "AI Agents Summit 17–18 April 2027, Paris"
    assert "opened all 1 pages" in read_page("https://agents.example")
    assert http.opened == ["https://agents.example"]


def test_the_tools_check_stop_before_each_call():
    search_web, *_ = make_tools(Research(reply=""), Searcher([]), None, lambda: True, None, 4, 0, ())
    try:
        search_web("anything")
    except StopRequested:
        return
    raise AssertionError("Stop was not checked")


def test_page_text_drops_markup_and_scripts():
    assert page_to_text("<style>a{}</style><p>Paris &amp; Lyon</p>") == "Paris & Lyon"


# Issues Radar: the web step runs the deep agent, then the fixed sweep.


def complaint(url, text):
    return RawComplaint(url=url, author="", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text=text, summary=text[:40])


def radar(monkeypatch, deep, backups=None):
    hits = [hit("https://www.reddit.com/r/x/1", title="Zapier zaps failing", text="Zapier keeps failing on my zaps, two weeks of errors.")]
    agent = RealAgent(model="primary", search=Searcher(hits), http=None, sleep=lambda _s: None, backups=backups)
    monkeypatch.setattr(real, "chat_model", lambda model: model)
    monkeypatch.setattr(real, "collect_with_deep_agent", deep)
    return agent


def test_the_web_step_keeps_the_agents_finds_with_urls_it_searched_then_adds_the_sweep(monkeypatch):
    models = []

    def deep(model, search, source, app_name, **kwargs):
        models.append(model)
        search.search(f"{app_name} complaints")
        return [
            complaint("https://www.reddit.com/r/x/1", "Zapier keeps failing on my zaps, two weeks of errors."),
            complaint("https://invented.example/post", "Made up."),
        ]

    agent = radar(monkeypatch, deep)
    found = agent.collect("Zapier", "web")
    assert [(c.url, c.source) for c in found] == [("https://www.reddit.com/r/x/1", "reddit")]  # the sweep's copy is a duplicate
    assert models == ["primary"] and agent.notes == []


def test_when_the_agent_cannot_run_the_sweep_covers_the_web_and_one_note_says_so(monkeypatch):
    def deep(*args, **kwargs):
        raise RuntimeError("tool calling not supported")

    agent = radar(monkeypatch, deep)
    assert [c.url for c in agent.collect("Zapier", "web")] == ["https://www.reddit.com/r/x/1"]
    agent.collect("Make", "web")
    assert agent.notes == ["The deep agent couldn't run for Zapier, Make, so the fixed sweep covered the web alone."]


def test_a_used_up_daily_limit_moves_the_agent_to_the_next_provider(monkeypatch):
    models = []

    def deep(model, search, source, app_name, **kwargs):
        models.append(model)
        if model == "primary":
            raise DailyLimitReached("per-day limit")
        return []

    agent = radar(monkeypatch, deep, backups=[("Groq", "backup")])
    agent.collect("Zapier", "web")
    assert models == ["primary", "backup"] and "switched to Groq" in agent.notes[0]


def test_the_agents_searches_are_capped():
    searcher = Searcher([hit("https://a.example")])
    capped = CappedSearch(searcher, 2)
    assert [len(capped.search(q)) for q in ("a", "b", "c")] == [1, 1, 0]
    assert capped.urls == {"https://a.example"} and len(searcher.queries) == 2


def test_no_model_never_reaches_deepagents_default(monkeypatch):
    monkeypatch.setattr(real, "collect_with_deep_agent", lambda *a, **k: (_ for _ in ()).throw(AssertionError("deepagents was called")))
    agent = RealAgent(model=None, search=Searcher([]), http=None, sleep=lambda _s: None)
    assert agent.collect("Zapier", "web") == []
