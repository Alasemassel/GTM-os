"""Agents 2 and 3 on a deep agent: the agent's answer cites urls, code keeps only urls its tools returned."""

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
from issue_radar.models import Conference, ConferenceSearch, ScreenFinding, ScreenRun
from issue_radar.screen import Holding, run_screen

SCREEN_WINDOW = (date(2024, 1, 1), date(2024, 12, 31))
EVENT_WINDOW = (date(2027, 1, 1), date(2027, 12, 31))


def hit(url, title="T", text="Some news about Israel", published=""):
    return SearchHit(url=url, title=title, text=text, published=published)


class DeepFake:
    """A screener and finder whose research() stands in for the deep agent."""

    def __init__(self, reply="[]", hits=(), error=None, fixed_hits=(), fixed_reply="[]"):
        self.reply, self.hits, self.error = reply, list(hits), error
        self.fixed_hits, self.fixed_reply = list(fixed_hits), fixed_reply
        self.notes: list[str] = []
        self.tasks: list[tuple[str, object, dict]] = []
        self.asked: list[str] = []

    def holdings(self):
        return [Holding("NVDA", "NVIDIA Corp", 8.88)]

    def public_list(self):
        return {}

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


def screen(session, screener):
    run = ScreenRun(date_from=SCREEN_WINDOW[0], date_to=SCREEN_WINDOW[1])
    session.add(run)
    session.commit()
    return run_screen(session, screener, run)


def test_the_screen_keeps_deals_the_agent_cites_by_a_url_it_saw(session):
    reply = json.dumps([
        {"url": "https://news.example/runai", "kind": "israeli_company", "date": "2024-04-24", "summary": "Bought Run:ai."},
        {"url": "https://made-up.example/deal", "kind": "operations", "date": "2024-05-01", "summary": "Invented."},
    ])
    screener = DeepFake(reply=reply, hits=[hit("https://news.example/runai")])
    run = screen(session, screener)
    findings = session.exec(select(ScreenFinding)).all()
    assert [(f.url, f.kind, f.deal_date) for f in findings] == [("https://news.example/runai", "israeli_company", date(2024, 4, 24))]
    task, when, _ = screener.tasks[0]
    assert "NVIDIA" in task and "NVDA" in task and when == SCREEN_WINDOW
    assert screener.asked == [] and run.status == "completed" and "deep agent" not in run.note


def test_the_screen_falls_back_to_the_fixed_steps_when_the_agent_cannot_run(session):
    fixed = json.dumps([{"n": 1, "kind": "operations", "date": "2024-06-01", "summary": "Opened an R&D centre."}])
    screener = DeepFake(error=RuntimeError("tool calling not supported"), fixed_hits=[hit("https://n.example/rd")], fixed_reply=fixed)
    run = screen(session, screener)
    assert [f.url for f in session.exec(select(ScreenFinding)).all()] == ["https://n.example/rd"]
    assert run.status == "completed" and "deep agent couldn't run for NVIDIA Corp" in run.note


def test_an_unreadable_answer_also_falls_back(session):
    screener = DeepFake(reply="I could not find anything useful.")
    screen(session, screener)
    assert len(screener.asked) == 0  # no fixed hits, so no AI call either
    assert len(screener.tasks) == 1


def test_stop_inside_the_agent_stops_the_screen(session):
    run = screen(session, DeepFake(error=StopRequested()))
    assert run.status == "stopped"


def test_the_event_agent_may_open_pages_and_cites_them(session):
    reply = json.dumps([
        {"url": "https://niya.example", "name": "Niya Summit", "start": "2027-04-17", "end": "", "city": "Dubai",
         "country": "United Arab Emirates", "topic": "Muslim startups", "summary": "Founders meet investors."},
        {"url": "https://elsewhere.example", "name": "Ghost Summit", "start": "2027-05-01", "end": "", "city": "Dubai",
         "country": "United Arab Emirates", "topic": "x", "summary": "x"},
    ])
    finder = DeepFake(reply=reply, hits=[hit("https://niya.example")])
    search = ConferenceSearch(date_from=EVENT_WINDOW[0], date_to=EVENT_WINDOW[1], countries="United Arab Emirates")
    session.add(search)
    session.commit()
    run_search(session, finder, search)
    assert [(e.name, e.start_date) for e in session.exec(select(Conference)).all()] == [("Niya Summit", date(2027, 4, 17))]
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
        return Page("<html><script>x()</script><h1>Niya Summit</h1><p>17&ndash;18 April 2027, Dubai</p></html>")


def test_the_tools_cap_searches_and_open_only_pages_the_searches_returned():
    research, http = Research(reply=""), Http()
    searcher = Searcher([hit("https://niya.example"), hit("https://conferenceindex.org/event/x")])
    search_web, read_page = make_tools(research, searcher, http, lambda: False, EVENT_WINDOW, 2, 1, ("conferenceindex.org",))
    assert "https://niya.example" in search_web("Muslim founders summit UAE 2027")
    search_web("again")
    assert "used all 2 searches" in search_web("a third")
    assert [h.url for h in research.hits] == ["https://niya.example"]  # the skipped site never reaches the agent
    assert searcher.queries[0][1] == EVENT_WINDOW
    assert "only open a url" in read_page("https://not-searched.example")
    assert read_page("https://niya.example") == "Niya Summit 17–18 April 2027, Dubai"
    assert "opened all 1 pages" in read_page("https://niya.example")
    assert http.opened == ["https://niya.example"]


def test_the_tools_check_stop_before_each_call():
    search_web, *_ = make_tools(Research(reply=""), Searcher([]), None, lambda: True, None, 4, 0, ())
    try:
        search_web("anything")
    except StopRequested:
        return
    raise AssertionError("Stop was not checked")


def test_page_text_drops_markup_and_scripts():
    assert page_to_text("<style>a{}</style><p>Doha &amp; Riyadh</p>") == "Doha & Riyadh"


# Agent 1: the web step runs the deep agent, then the fixed sweep.


def complaint(url, text):
    return RawComplaint(url=url, author="", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text=text, summary=text[:40])


def radar(monkeypatch, deep, backups=None):
    hits = [hit("https://www.reddit.com/r/x/1", title="Wealthsimple withdrawal stuck", text="Wealthsimple froze my withdrawal for two weeks.")]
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
            complaint("https://www.reddit.com/r/x/1", "Wealthsimple froze my withdrawal for two weeks."),
            complaint("https://invented.example/post", "Made up."),
        ]

    agent = radar(monkeypatch, deep)
    found = agent.collect("Wealthsimple", "web")
    assert [(c.url, c.source) for c in found] == [("https://www.reddit.com/r/x/1", "reddit")]  # the sweep's copy is a duplicate
    assert models == ["primary"] and agent.notes == []


def test_when_the_agent_cannot_run_the_sweep_covers_the_web_and_one_note_says_so(monkeypatch):
    def deep(*args, **kwargs):
        raise RuntimeError("tool calling not supported")

    agent = radar(monkeypatch, deep)
    assert [c.url for c in agent.collect("Wealthsimple", "web")] == ["https://www.reddit.com/r/x/1"]
    agent.collect("Betterment", "web")
    assert agent.notes == ["The deep agent couldn't run for Wealthsimple, Betterment, so the fixed sweep covered the web alone."]


def test_a_used_up_daily_limit_moves_the_agent_to_the_next_provider(monkeypatch):
    models = []

    def deep(model, search, source, app_name, **kwargs):
        models.append(model)
        if model == "primary":
            raise DailyLimitReached("per-day limit")
        return []

    agent = radar(monkeypatch, deep, backups=[("Groq", "backup")])
    agent.collect("Wealthsimple", "web")
    assert models == ["primary", "backup"] and "switched to Groq" in agent.notes[0]


def test_the_agents_searches_are_capped():
    searcher = Searcher([hit("https://a.example")])
    capped = CappedSearch(searcher, 2)
    assert [len(capped.search(q)) for q in ("a", "b", "c")] == [1, 1, 0]
    assert capped.urls == {"https://a.example"} and len(searcher.queries) == 2


def test_no_model_never_reaches_deepagents_default(monkeypatch):
    monkeypatch.setattr(real, "collect_with_deep_agent", lambda *a, **k: (_ for _ in ()).throw(AssertionError("deepagents was called")))
    agent = RealAgent(model=None, search=Searcher([]), http=None, sleep=lambda _s: None)
    assert agent.collect("Wealthsimple", "web") == []


def test_a_daily_screen_asks_the_ai_only_about_companies_with_news(session):
    """A screen of a week or less searches first: no deep agent, and no AI call for a company with no results."""
    day = (date(2024, 6, 1), date(2024, 6, 2))
    quiet = DeepFake()
    run = ScreenRun(date_from=day[0], date_to=day[1])
    session.add(run)
    session.commit()
    run_screen(session, quiet, run)
    assert quiet.tasks == [] and quiet.asked == []

    found = json.dumps([{"n": 1, "kind": "operations", "date": "2024-06-02", "summary": "Opened an R&D centre."}])
    busy = DeepFake(fixed_hits=[hit("https://n.example/rd", published="2024-06-02")], fixed_reply=found)
    later = ScreenRun(date_from=date(2024, 6, 2), date_to=date(2024, 6, 3))
    session.add(later)
    session.commit()
    later = run_screen(session, busy, later)
    assert busy.tasks == [] and len(busy.asked) == 1
    assert "deep agent couldn't run" not in (later.note or "")
