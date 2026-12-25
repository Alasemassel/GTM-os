"""Agents 5 and 6: MSAs with many members and mosques with young congregations, by US state."""

import json

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar.agents.retry import DailyLimitReached
from issue_radar.agents.search import SearchHit
from issue_radar.main import create_app
from issue_radar.models import OutreachOrg, OutreachSearch
from issue_radar.outreach import KINDS, queries_for, run_outreach_search
from issue_radar.outreach_quality import general_contact, org_key

UCLA = SearchHit(url="https://msa.ucla.edu/about", title="Muslim Student Association at UCLA", text="Over 900 members, weekly halaqas and Jummah on campus.")
MASJID = SearchHit(url="https://example-masjid.org/youth", title="Youth & Young Professionals | Masjid Al-Noor - Irvine", text="Monthly young professionals nights.")
NEWS = SearchHit(url="https://example.com/news", title="Markets rally on Friday", text="Stocks rose.")


class FakeFinder:
    def __init__(self, replies=None, limit=False):
        self.replies = replies or []
        self.limit = limit
        self.searched: list[str] = []
        self.asked: list[str] = []
        self.notes: list[str] = []

    def search(self, query, include_domains=None, max_results=8, when=None):
        self.searched.append(query)
        return [UCLA, MASJID, NEWS]

    def ask(self, prompt):
        if self.limit:
            raise DailyLimitReached("per-day limit reached")
        self.asked.append(prompt)
        return self.replies.pop(0) if self.replies else "[]"


def make(finder=None):
    app = create_app("sqlite://", finder_factory=lambda _session: finder or FakeFinder())
    return app, TestClient(app, base_url="http://127.0.0.1")


def run(app, finder, kind="msa", states="CA"):
    with Session(app.state.engine) as session:
        search = OutreachSearch(kind=kind, states=states)
        session.add(search)
        session.commit()
        run_outreach_search(session, finder, search)
        return search.id


def test_each_state_gets_its_own_searches_with_the_state_named():
    assert all("California" in query for query in queries_for(KINDS["msa"], "CA"))
    assert all("Texas" in query for query in queries_for(KINDS["mosque"], "TX"))
    assert len(queries_for(KINDS["msa"], "CA")) == len(queries_for(KINDS["mosque"], "CA")) == 8


def test_keeps_the_msas_the_ai_ties_to_a_result_with_their_fit_and_drops_personal_details():
    reply = json.dumps([
        {"n": 1, "name": "Muslim Student Association at UCLA", "school": "UCLA", "city": "Los Angeles", "state": "California",
         "size": "Over 900 members", "fit": 5, "why": "A large, active chapter.", "contact": "ahmed.k@gmail.com"},
        {"n": 9, "name": "Made-up MSA", "state": "California", "fit": 5},
        {"n": 2, "name": "MSA in Texas", "state": "Texas", "fit": 4},
    ])
    finder = FakeFinder(replies=[reply])
    app, client = make(finder)
    run(app, finder)
    orgs = client.get("/api/outreach/msa/orgs").json()["orgs"]
    assert [org["name"] for org in orgs] == ["Muslim Student Association at UCLA"]
    assert orgs[0]["fit"] == 5 and orgs[0]["state"] == "CA" and orgs[0]["url"] == UCLA.url
    assert orgs[0]["contact"] == UCLA.url  # a personal email is never kept: the MSA's own page is its contact instead
    assert "Never give a person's name" in finder.asked[0]
    assert client.get("/api/outreach/mosque/orgs").json()["orgs"] == []  # the two agents keep separate lists


def test_only_general_emails_and_page_links_count_as_contacts():
    assert general_contact("msa@ucla.edu") == "msa@ucla.edu"
    assert general_contact("mailto:info@masjid.org") == "info@masjid.org"
    assert general_contact("https://msa.ucla.edu/contact") == "https://msa.ucla.edu/contact"
    assert general_contact("sarah.ali@ucla.edu") == ""
    assert general_contact("call 555-0100") == ""


def test_found_again_it_counts_once_more_and_keeps_its_status():
    reply = json.dumps([{"n": 1, "name": "Muslim Student Association at UCLA", "school": "UCLA", "state": "CA", "fit": 4}])
    again = json.dumps([{"n": 1, "name": "UCLA MSA", "school": "UCLA", "state": "CA", "fit": 5, "why": "Over 900 members.", "contact": "msa@ucla.edu"}])
    finder = FakeFinder(replies=[reply, again])
    app, client = make(finder)
    run(app, finder)
    org = client.get("/api/outreach/msa/orgs").json()["orgs"][0]
    assert client.patch(f"/api/outreach/msa/orgs/{org['id']}", json={"status": "contacted"}).json()["status"] == "contacted"
    run(app, finder)
    org = client.get("/api/outreach/msa/orgs").json()["orgs"][0]
    assert (org["seen"], org["status"], org["fit"], org["contact"]) == (2, "contacted", 5, "msa@ucla.edu")


def test_mosques_search_for_young_congregations():
    reply = json.dumps([{"n": 2, "name": "Masjid Al-Noor", "school": "UC Irvine", "city": "Irvine", "state": "CA", "fit": 4, "why": "Young professionals nights."}])
    finder = FakeFinder(replies=[reply])
    app, client = make(finder)
    run(app, finder, kind="mosque")
    assert "young" in finder.searched[0].lower()
    assert [org["name"] for org in client.get("/api/outreach/mosque/orgs").json()["orgs"]] == ["Masjid Al-Noor"]


def test_without_the_ai_the_search_stops_and_names_the_states_left_instead_of_guessing():
    finder = FakeFinder(limit=True)
    app, client = make(finder)
    search_id = run(app, finder, states="CA,TX")
    with Session(app.state.engine) as session:
        search = session.get(OutreachSearch, search_id)
        assert search.status == "completed" and search.done == 0
        assert "stopped before California and Texas" in search.note
        assert session.exec(select(OutreachOrg)).all() == []
    assert len(finder.searched) == len(queries_for(KINDS["msa"], "CA"))  # no searching on once the AI is out


def test_the_same_msa_under_two_names_is_one():
    assert org_key("msa", "CA", "MSA at UCLA", "UCLA") == org_key("msa", "CA", "UCLA Muslim Student Association", "UCLA")


def test_routes_check_the_states_and_one_search_at_a_time():
    app, client = make()
    assert client.post("/api/outreach/msa/searches", json={"states": ["XX"]}).status_code == 422
    assert client.post("/api/outreach/church/searches", json={"states": ["CA"]}).status_code == 422
    listed = client.get("/api/outreach/mosque/states").json()
    assert len(listed["states"]) == 51 and "CA" in listed["default"]
    started = client.post("/api/outreach/msa/searches", json={"states": ["TX", "CA"]})
    assert started.status_code == 202 and started.json()["states"] == ["CA", "TX"]
    searches = client.get("/api/outreach/msa/searches").json()
    assert searches[0]["status"] == "completed"
    assert client.get("/api/outreach/mosque/searches").json() == []
    assert client.get("/api/outreach/msa/orgs.csv").text.lstrip("\ufeff").startswith("name,school,city,state")


def test_the_network_finder_searches_professional_associations_and_keeps_its_own_list():
    from issue_radar.outreach import KINDS, queries_for
    from issue_radar.outreach_quality import checked_fit

    kind = KINDS["network"]
    queries = queries_for(kind, "TX")
    assert "Muslim bar association Texas" in queries and "Muslim chamber of commerce Texas" in queries
    assert any("doctors" in query for query in queries)
    # a 5 needs members or activity on its page; without them it is capped at 3
    assert checked_fit("network", 5, "A bar association with 400 members and an annual gala.", "", "law") == 5
    assert checked_fit("network", 5, "A Muslim lawyers group.", "", "law") == 3


def test_the_states_own_results_reach_the_ai_first():
    from issue_radar.agents.search import SearchHit
    from issue_radar.outreach import KINDS, in_state, read_orgs

    other = [SearchHit(title=f"Muslim Student Association hosts iftar {n}", url=f"https://news.example/{n}", text="At the University of Nebraska.") for n in range(45)]
    local = SearchHit(title="Muslim Students Association at ASU", url="https://asu.example/msa", text="Tempe, AZ: weekly halaqa and jummah.")
    named = SearchHit(title="MSA chapters in Arizona", url="https://az.example", text="")
    assert in_state(local, "AZ") and in_state(named, "AZ") and not in_state(other[0], "AZ")

    seen = {}

    class Finder:
        def ask(self, prompt):
            seen["prompt"] = prompt
            return "[]"

    read_orgs(Finder(), KINDS["msa"], "AZ", [*other, local, named])
    assert "asu.example/msa" in seen["prompt"] and "az.example" in seen["prompt"]  # within the first AI_HITS, past 45 others


def test_finders_search_all_time_not_only_last_year():
    from issue_radar.outreach import KINDS, search_state

    class Chain:
        lookback = 365

        def set_lookback(self, days):
            self.lookback = days

    class Finder:
        agent = type("A", (), {"search": Chain()})()

        def search(self, query, domains, n):
            assert self.agent.search.lookback is None  # an organization's homepage is not last year's news
            return []

    search_state(Finder(), KINDS["msa"], "AZ")
