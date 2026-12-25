"""The outreach lists keep usable organizations: one row each, their own contact, clean text and a fit the reasons back up.
And the one-off repair of rows saved before these rules only reports until it is told to apply."""

import json

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar.agents.search import SearchHit
from issue_radar.main import create_app
from issue_radar.models import OutreachOrg, OutreachSearch
from issue_radar.outreach import run_outreach_search
from issue_radar.outreach_quality import (
    apply_repair, checked_fit, city_from, fix_text, general_contact, is_source_only, org_key, plan_repair, usable_contact,
)

DIRECTORY = SearchHit(url="https://www.wheree.com/us/ca/msa-list", title="MSAs in California", text="Muslim Student Association, Muslim Student Association (MSA)...")
OWN = SearchHit(url="https://msa.ucla.edu/about", title="Muslim Student Association at UCLA", text="Over 900 members.")
REEL = SearchHit(url="https://www.instagram.com/reel/DU_rW6lCcKo/", title="MSA iftar", text="Muslim Student Association iftar night.")


class FakeFinder:
    def __init__(self, replies):
        self.replies = replies
        self.notes: list[str] = []

    def search(self, query, include_domains=None, max_results=8, when=None):
        return [DIRECTORY, OWN, REEL]

    def ask(self, prompt):
        return self.replies.pop(0) if self.replies else "[]"


def run(app, finder, kind="msa"):
    with Session(app.state.engine) as session:
        search = OutreachSearch(kind=kind, states="CA")
        session.add(search)
        session.commit()
        run_outreach_search(session, finder, search)


def make(finder):
    app = create_app("sqlite://", finder_factory=lambda _session: finder)
    return app, TestClient(app, base_url="http://127.0.0.1")


def test_two_universities_msas_stay_apart_and_the_same_one_found_twice_is_one():
    assert org_key("msa", "CA", "Muslim Students Association", "Caltech") != org_key("msa", "CA", "Muslim Students Association", "CSU Long Beach")
    assert org_key("msa", "CA", "Muslim Students Association", "UCLA") == org_key("msa", "CA", "Muslim Student Association (MSA)", "UCLA")
    assert org_key("msa", "CA", "The Muslim Students' Association", "The UCLA") == org_key("msa", "CA", "MSA", "UCLA")
    assert org_key("msa", "CA", "UCLA MSA", "") == org_key("msa", "CA", "MSA at UCLA", "UCLA")
    assert org_key("mosque", "VA", "Islamic Center of Virginia (ICVA)", "") == org_key("mosque", "VA", "Islamic Center of Virginia", "")
    assert org_key("mosque", "TN", "ICWC – Islamic Center Of Williamson County", "") == org_key("mosque", "TN", "Islamic Center of Williamson County", "")


def test_a_generic_msa_with_no_school_and_no_website_of_its_own_is_too_vague():
    assert org_key("msa", "CA", "UCLA MSA", "") is not None
    assert org_key("msa", "CA", "Muslim Student Association", "") is None
    assert org_key("msa", "CA", "Muslim Student Association", "", "https://www.wheree.com/msa") is None  # a directory is no website of its own
    assert org_key("msa", "CA", "Muslim Student Association", "", "https://berkeleymsa.org/") is not None


def test_directories_news_and_posts_are_sources_not_contacts():
    for url in (
        "https://www.wheree.com/us/ca/x", "https://nextsalah.com/m/1", "https://usmosques.com/mosque/x", "https://www.yelp.com/biz/x",
        "https://www.instagram.com/reel/abc/", "https://www.instagram.com/p/abc/", "https://www.facebook.com/PennState/posts/123",
        "https://www.yahoo.com/news/x", "https://www.wyomingnews.com/x", "https://example-masjid.org/2025/09/eid-recap/",
        "https://www.linkedin.com/in/someone",
    ):
        assert is_source_only(url) and not usable_contact(url), url
    for contact in ("https://berkeleymsa.org/", "https://www.instagram.com/msaucr/", "https://www.facebook.com/p/Drew-University-MSA-1000/",
                    "https://missoulaislamicsociety.wordpress.com/", "msa@ucla.edu", "info@masjid.org"):
        assert usable_contact(contact), contact
    assert general_contact("sarah.ali@ucla.edu") == "" and general_contact("call 555-0100") == ""


def test_the_finder_keeps_the_own_page_as_contact_and_skips_vague_msas():
    reply = json.dumps([
        {"n": 1, "name": "Muslim Student Association", "school": "", "state": "CA", "fit": 5, "why": "Large chapter.", "contact": "https://www.wheree.com/us/ca/msa-list"},
        {"n": 2, "name": "Muslim Student Association (MSA)", "school": "UCLA", "city": "Los Angeles", "state": "CA", "fit": 5,
         "why": "Over 900 members and weekly events.", "contact": "https://www.instagram.com/p/xyz/"},
        {"n": 3, "name": "Muslim Students Association", "school": "Cal State Fullerton", "state": "CA", "fit": 5, "why": "A university chapter.", "contact": ""},
    ])
    app, client = make(FakeFinder([reply]))
    run(app, FakeFinder([reply]))
    orgs = {org["school"]: org for org in client.get("/api/outreach/msa/orgs").json()["orgs"]}
    assert set(orgs) == {"UCLA", "Cal State Fullerton"}  # the MSA with no school, found only in a directory, is not kept
    assert orgs["UCLA"]["contact"] == OWN.url and orgs["UCLA"]["fit"] == 5
    assert orgs["Cal State Fullerton"]["contact"] == ""  # an instagram reel is where it was found, not its contact
    assert orgs["Cal State Fullerton"]["fit"] == 3  # nothing in the reasons backs a 5


def test_fit_needs_evidence():
    assert checked_fit("mosque", 5, "Weekly young professionals night.", "", "") == 5
    assert checked_fit("mosque", 5, "Near UC Irvine.", "", "UC Irvine") == 5
    assert checked_fit("mosque", 5, "Youth halaqa for teens.", "", "") == 4
    assert checked_fit("mosque", 5, "A beautiful mosque.", "", "") == 3
    assert checked_fit("msa", 5, "Over 900 members, weekly halaqas.", "", "UCLA") == 5
    assert checked_fit("msa", 4, "A chapter at a university.", "", "UCLA") == 3
    assert checked_fit("msa", 2, "", "", "") == 2


def test_text_is_cleaned():
    assert fix_text("ICWC � Islamic Center") == "ICWC – Islamic Center"
    assert fix_text("Muslim Students� Association") == "Muslim Students' Association"
    assert fix_text("Women�s Halaqa") == "Women's Halaqa"
    assert fix_text("ICWC â€“ Islamic Center") == "ICWC – Islamic Center"
    assert fix_text("  MSA   at ASU® ") == "MSA at ASU"
    assert city_from("TX", "Islamic Complex and Youth Center — Richardson, TX") == "Richardson"


def seed(session, **fields):
    org = OutreachOrg(**{"kind": "msa", "state": "CA", "url": "https://example.org/", "school": "", **fields})
    session.add(org)
    session.commit()
    return org.id


def test_the_repair_only_reports_until_applied_then_merges_cleans_and_drops_the_vague():
    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        first = seed(session, key="msa:CA:ucla", name="Muslim Student Association", school="UCLA", fit=5, why="Over 900 members, weekly events.",
                     contact="https://www.wheree.com/msa", url="https://msa.ucla.edu/", seen=2)
        second = seed(session, key="msa:CA:theucla", name="Muslim Students Association (MSA)", school="The UCLA", city="Los Angeles",
                      contact="msa@ucla.edu", url="https://www.instagram.com/reel/x/", status="contacted")
        vague = seed(session, key="msa:CA:muslimstudentassociation", name="Muslim Student Association", url="https://nextsalah.com/x")
        marked = seed(session, key="msa:CA:msa", name="MSA", url="https://nextsalah.com/y", status="partner")
        mosque = seed(session, kind="mosque", key="mosque:TN:icwc", state="TN", name="ICWC � Islamic Center Of Williamson County", fit=5,
                      why="A beautiful mosque.", url="https://www.usmosques.com/x", contact="https://www.facebook.com/icwc/posts/1")

        plan = plan_repair(session)
        summary = plan.summary()
        assert summary["duplicate_groups"] == 1 and summary["vague_deleted"] == 1 and summary["vague_kept_marked"] == 1
        assert len(session.exec(select(OutreachOrg)).all()) == 5  # a dry run changes nothing
        assert session.get(OutreachOrg, mosque).contact.startswith("https://www.facebook.com")

        apply_repair(session, plan)
        session.expire_all()
        ids = {org.id for org in session.exec(select(OutreachOrg)).all()}
        assert ids == {second, marked, mosque}  # the contacted row is the one kept; the vague one you marked stays
        kept = session.get(OutreachOrg, second)
        assert (kept.seen, kept.status, kept.contact, kept.city, kept.fit) == (3, "contacted", "msa@ucla.edu", "Los Angeles", 5)
        assert first not in ids and vague not in ids
        fixed = session.get(OutreachOrg, mosque)
        assert (fixed.name, fixed.contact, fixed.fit) == ("ICWC – Islamic Center Of Williamson County", "", 3)
        assert plan_repair(session).summary()["rows_changed"] == 0  # running it again finds nothing left to do


def test_a_persons_email_that_happens_to_contain_a_short_word_is_not_a_general_one():
    from issue_radar.outreach_quality import general_contact as general

    for personal in ("thomas@example.com", "james.icculus@example.com", "emailme.john@example.com"):
        assert general(personal) == "", personal
    for own in ("mas.houston@example.org", "utmsa@example.edu", "mail@masjid.example", "icc-board@example.org", "info@example.org"):
        assert general(own) == own, own


def test_a_refind_without_a_usable_contact_keeps_the_stored_one():
    from issue_radar.outreach_quality import better_contact

    assert better_contact("iccnyc@example.org", "") == "iccnyc@example.org"
    assert better_contact("iccnyc@example.org", "iccnyc@example.org") == "iccnyc@example.org"
    assert better_contact("", "info@icc.org") == "info@icc.org"


def test_member_counts_count_for_any_profession():
    from issue_radar.outreach_quality import NETWORK_ACTIVE

    for said in ("500 dentists", "500 Muslim dentists", "1,200 pharmacists", "1,200 medical professionals", "300+ engineers",
                 "300+ software engineers", "500 doctors"):
        assert NETWORK_ACTIVE.search(said), said
    assert not NETWORK_ACTIVE.search("founded 20 years ago")
    assert not NETWORK_ACTIVE.search("founded 20 years ago in Texas")
    assert not NETWORK_ACTIVE.search("founded in 2000 in Texas")
    assert not NETWORK_ACTIVE.search("serves 12 states")
