"""The Starter Pack finder: organizations that gather independent experts, by country."""

import json

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar.agents.retry import DailyLimitReached
from issue_radar.agents.search import SearchHit
from issue_radar.main import create_app
from issue_radar.models import OutreachOrg, OutreachSearch
from issue_radar.outreach import KINDS, queries_for, run_outreach_search
from issue_radar.outreach_quality import general_contact, org_key

COLLECTIF = SearchHit(url="https://consultants-independants.fr/about", title="Collectif des Consultants Indépendants - France", text="Over 900 members, monthly meetups in Paris.")
FOUNDERS = SearchHit(url="https://example-founders.be/community", title="Founders Community | Brussels - Belgique", text="Monthly founder evenings.")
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
        return [COLLECTIF, FOUNDERS, NEWS]

    def ask(self, prompt):
        if self.limit:
            raise DailyLimitReached("per-day limit reached")
        self.asked.append(prompt)
        return self.replies.pop(0) if self.replies else "[]"


def make(finder=None):
    app = create_app("sqlite://", finder_factory=lambda _session: finder or FakeFinder())
    return app, TestClient(app, base_url="http://127.0.0.1")


def run(app, finder, kind="starter", states="FR"):
    with Session(app.state.engine) as session:
        search = OutreachSearch(kind=kind, states=states)
        session.add(search)
        session.commit()
        run_outreach_search(session, finder, search)
        return search.id


def test_each_country_gets_its_own_searches_with_the_country_named():
    kind = KINDS["starter"]
    assert all("United Kingdom" in query for query in queries_for(kind, "GB"))
    assert all("Belgium" in query or "Belgique" in query for query in queries_for(kind, "BE"))
    assert len(queries_for(kind, "GB")) == len(queries_for(kind, "US")) == len(kind.queries) == 8


def test_french_speaking_countries_are_searched_in_french_too():
    kind = KINDS["starter"]
    french = queries_for(kind, "FR")
    assert len(french) == len(kind.queries) + len(kind.french_queries)
    assert "réseau de consultants indépendants France" in french and "freelance consultants network France" in french
    assert "association de freelances Belgique" in queries_for(kind, "BE")
    assert not any("réseau" in query for query in queries_for(kind, "GB"))


def test_keeps_the_organizations_the_ai_ties_to_a_result_with_their_fit_and_drops_personal_details():
    reply = json.dumps([
        {"n": 1, "name": "Collectif des Consultants Indépendants", "school": "freelance network", "city": "Paris", "state": "France",
         "size": "Over 900 members", "fit": 5, "why": "A large, active network.", "contact": "jean.dupont@gmail.com"},
        {"n": 9, "name": "Made-up Network", "state": "France", "fit": 5},
        {"n": 2, "name": "Founders Community Brussels", "state": "Belgium", "fit": 4},
    ])
    finder = FakeFinder(replies=[reply])
    app, client = make(finder)
    run(app, finder)
    orgs = client.get("/api/outreach/starter/orgs").json()["orgs"]
    assert [org["name"] for org in orgs] == ["Collectif des Consultants Indépendants"]
    assert orgs[0]["fit"] == 5 and orgs[0]["state"] == "FR" and orgs[0]["url"] == COLLECTIF.url
    assert orgs[0]["contact"] == COLLECTIF.url  # a personal email is never kept: the organization's own page is its contact instead
    assert "Never give a person's name" in finder.asked[0]
    assert client.get("/api/outreach/starter/orgs", params={"state": "BE"}).json()["orgs"] == []  # another country's is dropped


def test_only_general_emails_and_page_links_count_as_contacts():
    assert general_contact("contact@consultants-independants.fr") == "contact@consultants-independants.fr"
    assert general_contact("mailto:bonjour@collectif.fr") == "bonjour@collectif.fr"
    assert general_contact("https://consultants-independants.fr/contact") == "https://consultants-independants.fr/contact"
    assert general_contact("sarah.martin@collectif.fr") == ""
    assert general_contact("call 01 23 45 67 89") == ""


def test_found_again_it_counts_once_more_and_keeps_its_status():
    reply = json.dumps([{"n": 1, "name": "Collectif des Consultants Indépendants", "school": "freelance network", "state": "FR", "fit": 4}])
    again = json.dumps([{"n": 1, "name": "Le Collectif des Consultants Indépendants (CCI)", "school": "freelance network", "state": "FR", "fit": 5,
                         "why": "Over 900 members.", "contact": "contact@consultants-independants.fr"}])
    finder = FakeFinder(replies=[reply, again])
    app, client = make(finder)
    run(app, finder)
    org = client.get("/api/outreach/starter/orgs").json()["orgs"][0]
    assert client.patch(f"/api/outreach/starter/orgs/{org['id']}", json={"status": "contacted"}).json()["status"] == "contacted"
    run(app, finder)
    orgs = client.get("/api/outreach/starter/orgs").json()["orgs"]
    assert len(orgs) == 1
    org = orgs[0]
    assert (org["seen"], org["status"], org["fit"], org["contact"]) == (2, "contacted", 5, "contact@consultants-independants.fr")


def test_without_the_ai_the_search_stops_and_names_the_countries_left_instead_of_guessing():
    finder = FakeFinder(limit=True)
    app, client = make(finder)
    search_id = run(app, finder, states="FR,GB")
    with Session(app.state.engine) as session:
        search = session.get(OutreachSearch, search_id)
        assert search.status == "completed" and search.done == 0
        assert "stopped before France and United Kingdom" in search.note
        assert session.exec(select(OutreachOrg)).all() == []
    assert len(finder.searched) == len(queries_for(KINDS["starter"], "FR"))  # no searching on once the AI is out


def test_the_same_organization_under_two_names_is_one():
    assert org_key("starter", "FR", "CJD – Centre des Jeunes Dirigeants") == org_key("starter", "FR", "Centre des Jeunes Dirigeants")
    assert org_key("starter", "FR", "Le Collectif des Indépendants (CDI)") == org_key("starter", "FR", "Collectif des Indépendants")
    assert org_key("starter", "GB", "Freelance Network GB") == org_key("starter", "GB", "The Freelance Network")
    assert org_key("starter", "FR", "Freelance Network") != org_key("starter", "BE", "Freelance Network")


def test_routes_check_the_countries_and_one_search_at_a_time():
    app, client = make()
    assert client.post("/api/outreach/starter/searches", json={"states": ["XX"]}).status_code == 422
    assert client.post("/api/outreach/starter/searches", json={"states": ["DE"]}).status_code == 422  # consent needed there
    assert client.post("/api/outreach/network/searches", json={"states": ["FR"]}).status_code == 422  # the Starter Pack finder is the only kind
    listed = client.get("/api/outreach/starter/states").json()
    assert {state["code"] for state in listed["states"]} == {"FR", "BE", "CH", "LU", "GB", "IE", "NL", "ES", "IT", "PT", "US", "CA"}
    assert "FR" in listed["default"]
    started = client.post("/api/outreach/starter/searches", json={"states": ["GB", "FR"]})
    assert started.status_code == 202 and started.json()["states"] == ["FR", "GB"]
    searches = client.get("/api/outreach/starter/searches").json()
    assert searches[0]["status"] == "completed"
    assert client.get("/api/outreach/starter/orgs.csv").text.lstrip("﻿").startswith("name,type,city,country")


def test_fit_needs_members_or_activity_and_five_needs_independent_experts():
    from issue_radar.outreach_quality import checked_fit

    assert checked_fit("starter", 5, "A network of 400 independent consultants with monthly meetups.", "", "") == 5
    assert checked_fit("starter", 5, "An association with 400 members.", "", "professional association") == 4
    assert checked_fit("starter", 5, "A group of consultants.", "", "") == 3


def test_the_countrys_own_results_reach_the_ai_first():
    from issue_radar.outreach import in_state, read_orgs

    other = [SearchHit(title=f"Freelance network meetup {n}", url=f"https://news.example/{n}", text="In Berlin, Germany.") for n in range(45)]
    local = SearchHit(title="Réseau des Freelances de Lyon", url="https://freelances-lyon.fr/reseau", text="Afterworks mensuels.")
    named = SearchHit(title="Freelance networks in France", url="https://fr.example", text="")
    assert in_state(local, "FR") and in_state(named, "FR") and not in_state(other[0], "FR")

    seen = {}

    class Finder:
        def ask(self, prompt):
            seen["prompt"] = prompt
            return "[]"

    read_orgs(Finder(), KINDS["starter"], "FR", [*other, local, named])
    assert "freelances-lyon.fr/reseau" in seen["prompt"] and "fr.example" in seen["prompt"]  # within the first AI_HITS, past 45 others


def test_finders_search_all_time_not_only_last_year():
    from issue_radar.outreach import search_state

    class Chain:
        lookback = 365

        def set_lookback(self, days):
            self.lookback = days

    class Finder:
        agent = type("A", (), {"search": Chain()})()

        def search(self, query, domains, n):
            assert self.agent.search.lookback is None  # an organization's homepage is not last year's news
            return []

    search_state(Finder(), KINDS["starter"], "FR")
