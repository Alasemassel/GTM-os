"""The Starter Pack finder keeps usable organizations: one row each, their own contact, clean text and a fit the reasons
back up."""

import json

from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.agents.search import SearchHit
from issue_radar.main import create_app
from issue_radar.models import OutreachSearch
from issue_radar.outreach import run_outreach_search
from issue_radar.outreach_quality import checked_fit, city_from, fix_text, general_contact, is_source_only, org_key, usable_contact

DIRECTORY = SearchHit(url="https://www.pagesjaunes.fr/annuaire/reseaux-freelances", title="Réseaux de freelances en France",
                      text="Collectif des Consultants Indépendants, Réseau Freelance Lyon...")
OWN = SearchHit(url="https://consultants-independants.fr/about", title="Collectif des Consultants Indépendants", text="Over 900 members in France.")
REEL = SearchHit(url="https://www.instagram.com/reel/DU_rW6lCcKo/", title="Afterwork du collectif", text="Collectif freelance afterwork in Lyon, France.")


class FakeFinder:
    def __init__(self, replies):
        self.replies = replies
        self.notes: list[str] = []

    def search(self, query, include_domains=None, max_results=8, when=None):
        return [DIRECTORY, OWN, REEL]

    def ask(self, prompt):
        return self.replies.pop(0) if self.replies else "[]"


def run(app, finder, kind="starter"):
    with Session(app.state.engine) as session:
        search = OutreachSearch(kind=kind, states="FR")
        session.add(search)
        session.commit()
        run_outreach_search(session, finder, search)


def make(finder):
    app = create_app("sqlite://", finder_factory=lambda _session: finder)
    return app, TestClient(app, base_url="http://127.0.0.1")


def test_two_chapters_stay_apart_and_the_same_one_found_twice_is_one():
    assert org_key("starter", "FR", "Freelance Club Lyon") != org_key("starter", "FR", "Freelance Club Paris")
    assert org_key("starter", "FR", "Collectif des Consultants Indépendants") == org_key("starter", "FR", "Collectif des Consultants Indépendants (CCI)")
    assert org_key("starter", "FR", "Le Collectif des Consultants Indépendants") == org_key("starter", "FR", "Collectif des consultants indépendants")
    assert org_key("starter", "FR", "CJD – Centre des Jeunes Dirigeants") == org_key("starter", "FR", "Centre des Jeunes Dirigeants")
    assert org_key("starter", "FR", "Consultants Indépendants � Réseau") == org_key("starter", "FR", "Consultants Indépendants – Réseau")


def test_an_organization_with_no_name_words_and_no_website_of_its_own_is_too_vague():
    assert org_key("starter", "FR", "Réseau Freelance Lyon") is not None
    assert org_key("starter", "FR", "(CJD)") is None
    assert org_key("starter", "FR", "(CJD)", "", "https://www.pagesjaunes.fr/cjd") is None  # a directory is no website of its own
    assert org_key("starter", "FR", "(CJD)", "", "https://cjd.example.fr/") == "starter:FR:site:cjd.example.fr"


def test_directories_news_and_posts_are_sources_not_contacts():
    for url in (
        "https://www.pagesjaunes.fr/annuaire/x", "https://www.malt.fr/profile/x", "https://www.societe.com/societe/x", "https://www.yelp.com/biz/x",
        "https://www.instagram.com/reel/abc/", "https://www.instagram.com/p/abc/", "https://www.facebook.com/CollectifFreelance/posts/123",
        "https://www.yahoo.com/news/x", "https://www.dailylyon.com/x", "https://collectif.example.fr/2025/09/afterwork-recap/",
        "https://www.linkedin.com/in/someone", "https://www.meetup.com/freelances-lyon/",
    ):
        assert is_source_only(url) and not usable_contact(url), url
    for contact in ("https://consultants-independants.fr/", "https://www.instagram.com/collectiffreelance/", "https://www.facebook.com/p/Freelance-Club-1000/",
                    "https://freelanceclub.wordpress.com/", "contact@consultants-independants.fr", "bonjour@collectif.fr"):
        assert usable_contact(contact), contact
    assert general_contact("sarah.martin@collectif.fr") == "" and general_contact("call 01 23 45 67 89") == ""


def test_the_finder_keeps_the_own_page_as_contact_and_skips_vague_organizations():
    reply = json.dumps([
        {"n": 1, "name": "(CJD)", "school": "", "state": "FR", "fit": 5, "why": "Large network.", "contact": "https://www.pagesjaunes.fr/annuaire/reseaux-freelances"},
        {"n": 2, "name": "Collectif des Consultants Indépendants", "school": "freelance network", "city": "Paris", "state": "FR", "fit": 5,
         "why": "Over 900 members and monthly events.", "contact": "https://www.instagram.com/p/xyz/"},
        {"n": 3, "name": "Réseau Freelance Lyon", "school": "freelance network", "state": "FR", "fit": 5, "why": "A freelance network.", "contact": ""},
    ])
    app, client = make(FakeFinder([reply]))
    run(app, FakeFinder([reply]))
    orgs = {org["name"]: org for org in client.get("/api/outreach/starter/orgs").json()["orgs"]}
    assert set(orgs) == {"Collectif des Consultants Indépendants", "Réseau Freelance Lyon"}  # no name, found only in a directory: not kept
    own = orgs["Collectif des Consultants Indépendants"]
    assert own["contact"] == OWN.url and own["fit"] == 5
    lyon = orgs["Réseau Freelance Lyon"]
    assert lyon["contact"] == ""  # an instagram reel is where it was found, not its contact
    assert lyon["fit"] == 3  # nothing in the reasons backs a 5


def test_fit_needs_evidence():
    assert checked_fit("starter", 5, "Monthly meetups for independent consultants.", "", "") == 5
    assert checked_fit("starter", 5, "", "1,200 freelancers", "") == 5
    assert checked_fit("starter", 5, "An association with 400 members.", "", "professional association") == 4
    assert checked_fit("starter", 5, "A beautiful website.", "", "") == 3
    assert checked_fit("starter", 4, "A network.", "", "freelance network") == 3
    assert checked_fit("starter", 2, "", "", "") == 2


def test_text_is_cleaned():
    assert fix_text("CJD � Centre des Jeunes Dirigeants") == "CJD – Centre des Jeunes Dirigeants"
    assert fix_text("Consultants� Network") == "Consultants' Network"
    assert fix_text("Women�s Network") == "Women's Network"
    assert fix_text("CJD â€“ Centre des Jeunes Dirigeants") == "CJD – Centre des Jeunes Dirigeants"
    assert fix_text("  Freelance   Club® ") == "Freelance Club"
    assert city_from("FR", "Freelance Club — Lyon, FR") == "Lyon"


def test_a_persons_email_that_happens_to_contain_a_short_word_is_not_a_general_one():
    for personal in ("jean.dupont@example.fr", "nicolas.grasso@example.it", "marco.tassone@example.it", "anna.boardman@example.co.uk",
                     "jean.steamer@example.fr", "paul.clubley@example.com", "infosys.jean@example.com"):
        assert general_contact(personal) == "", personal
    for own in ("info@example.org", "infos@example.fr", "contact.paris@example.fr", "asso.freelances@example.fr", "team-lyon@example.fr",
                "club@example.fr", "board2@example.org", "bonjour@example.fr", "partenariats@example.fr"):
        assert general_contact(own) == own, own


def test_a_refind_without_a_usable_contact_keeps_the_stored_one():
    from issue_radar.outreach_quality import better_contact

    assert better_contact("contact@collectif.fr", "") == "contact@collectif.fr"
    assert better_contact("contact@collectif.fr", "contact@collectif.fr") == "contact@collectif.fr"
    assert better_contact("", "info@freelanceclub.fr") == "info@freelanceclub.fr"
    assert better_contact("https://www.instagram.com/collectif/", "https://collectif.fr/") == "https://collectif.fr/"  # own site beats a profile


def test_member_counts_count_in_english_and_french():
    from issue_radar.outreach_quality import ACTIVE

    for said in ("500 members", "1 200 membres", "300+ freelancers", "2k+ independent consultants", "850 adhérents", "monthly meetups"):
        assert ACTIVE.search(said), said
    assert not ACTIVE.search("founded 20 years ago")
    assert not ACTIVE.search("founded in 2000 in Lyon")
    assert not ACTIVE.search("serves 12 countries")
