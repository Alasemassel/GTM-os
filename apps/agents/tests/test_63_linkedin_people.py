"""The LinkedIn finder's people searches: found by the words on their profile instead of a post, in the United States
only, through Data Slayer's people search, and kept on the same boards (leads, partners, Starter Pack prospects)."""

import httpx

from issue_radar.linkedin import PARTNER_PITCH, TOPICS, apify_fetch, run_linkedin_search
from issue_radar.models import LinkedInSearch
from issue_radar.settings import update


def slayer_profile(slug, title, company, summary=""):
    """Data Slayer's LinkedIn People Search (ICP)."""
    return {"full_name": slug.title(), "title": title, "company": company, "location": "Chicago, Illinois, United States",
            "profile_url": f"https://www.linkedin.com/in/{slug}", "summary": summary}


def fake_apify(app, session, answer):
    """Every input sent to Apify, in order; answer(actor_input) is what the actor returns."""
    asked = []

    def fetch(actor_input):
        asked.append(actor_input)
        return answer(actor_input)

    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: fetch
    return asked


def board(client, kinds=("lead", "partner", "starter")):
    """The boards, by profile."""
    boards = [client.get("/api/linkedin/leads", params={"kind": kind}).json()["leads"] for kind in kinds]
    return {lead["profile_url"]: lead for found in boards for lead in found}


def test_operations_leaders_found_by_their_profile_are_kept_as_leads_once(app, client, session):
    asked = fake_apify(app, session, lambda _input: [
        slayer_profile("dana", "Head of Operations", "Acme"),
        slayer_profile("zaprep", "Head of Growth", "Zapier"),  # works at a competitor
        slayer_profile("coach", "Career Coach", "Self-employed"),  # writes to be noticed
        slayer_profile("builder", "Automation Consultant", "Solo"),  # a builder: not on this topic's boards
    ])
    assert client.post("/api/linkedin/searches", json={"topics": ["ops_leaders"]}).status_code == 202

    assert [sent["keywords"] for sent in asked] == list(TOPICS["ops_leaders"].queries)
    assert all(sent["location"] == ["United States"] and sent["max_results"] == 100 for sent in asked)
    found = board(client)
    assert list(found) == ["https://www.linkedin.com/in/dana"]  # found by every query, kept once
    lead = found["https://www.linkedin.com/in/dana"]
    assert lead["name"] == "Dana" and lead["kind"] == "lead" and lead["topic"] == "ops_leaders" and lead["seen"] == 1
    assert lead["reason"] == TOPICS["ops_leaders"].reason and lead["pitch"] == TOPICS["ops_leaders"].pitch
    assert lead["post_url"] == "" and lead["post_text"] == "Head of Operations at Acme"
    note = client.get("/api/linkedin/searches").json()[0]["note"]
    assert "Apify found 16 people, about $0.06: 1 lead and 0 possible partners kept." in note


def test_automation_builders_found_by_their_profile_are_partners_never_leads(app, client, session):
    people = {
        "AI automation agency": [slayer_profile("amira", "Founder", "Bright AI Agency"),
                                 slayer_profile("ops", "Head of Operations", "Acme")],  # not a builder: not kept here
        "no-code automation consultant": [slayer_profile("amira", "Founder", "Bright AI Agency"),  # found twice, kept once
                                          slayer_profile("paul", "Automation Consultant", "", "n8n and Make"),
                                          slayer_profile("n8nrep", "Solutions Engineer", "n8n")],  # a competitor
    }
    asked = fake_apify(app, session, lambda sent: people.get(sent["keywords"], []))
    client.post("/api/linkedin/searches", json={"topics": ["builders"]})

    assert {sent["keywords"] for sent in asked} == set(TOPICS["builders"].queries)
    found = board(client)
    assert set(found) == {"https://www.linkedin.com/in/amira", "https://www.linkedin.com/in/paul"}
    amira = found["https://www.linkedin.com/in/amira"]
    assert amira["kind"] == "partner" and amira["post_text"] == "Founder at Bright AI Agency"
    assert found["https://www.linkedin.com/in/paul"]["kind"] == "partner"
    assert amira["reason"] == TOPICS["builders"].reason  # found by profile, not for talking about it at work
    assert amira["pitch"] == PARTNER_PITCH


def test_independent_experts_found_by_their_profile_are_starter_pack_prospects(app, client, session):
    fake_apify(app, session, lambda sent: [
        slayer_profile("ines", "Independent consultant", "Self-employed"),
        slayer_profile("omar", "Fractional CFO", ""),
        slayer_profile("lea", "Finance Director", "Acme"),  # found for the words on their profile, if not its headline
        slayer_profile("agency", "Founder", "Workflow Automation Agency"),  # builds for others: no Starter Pack member
        slayer_profile("lindyrep", "Growth", "Lindy"),  # a competitor
    ] if sent["keywords"] == "independent consultant" else [])
    client.post("/api/linkedin/searches", json={"topics": ["starter_people"]})

    found = board(client)
    assert set(found) == {f"https://www.linkedin.com/in/{slug}" for slug in ("ines", "omar", "lea")}
    assert {lead["kind"] for lead in found.values()} == {"starter"}
    assert board(client, ("lead", "partner")) == {}
    ines = found["https://www.linkedin.com/in/ines"]
    assert ines["reason"] == TOPICS["starter_people"].reason and "Starter Pack" in ines["pitch"]
    note = client.get("/api/linkedin/searches").json()[0]["note"]
    assert "0 leads, 0 possible partners and 3 Starter Pack prospects kept." in note


def test_apify_is_told_the_most_people_and_dollars_a_people_run_may_bill_for():
    sent = []

    def handler(request):
        sent.append(request)
        if request.url.path.endswith("/runs"):
            return httpx.Response(201, json={"data": {"id": "run1", "status": "SUCCEEDED", "defaultDatasetId": "ds1"}})
        return httpx.Response(200, json=[{"name": n} for n in range(3)])

    fetch = apify_fetch("apify_api_test", httpx.Client(transport=httpx.MockTransport(handler)), pause=lambda _s: None)
    fetch({"keywords": "independent consultant", "location": ["United States"], "max_results": 100})
    fetch({"searchQueries": ["AI agents"], "maxPosts": 2})  # a post search bills comments too: no cap from here

    started = [request for request in sent if request.url.path.endswith("/runs")]
    assert started[0].url.path.endswith("/acts/data-slayer~linkedin-people-search/runs")
    # The actor bills per event, which maxItems doesn't limit: the run also gets a dollar cap, its people at their price
    assert started[0].url.params.get("maxItems") == "100"
    assert started[0].url.params.get("maxTotalChargeUsd") == "0.4"  # 100 profiles at $0.004
    assert "maxItems" not in started[1].url.params and "maxTotalChargeUsd" not in started[1].url.params
    assert all("apify_api_test" not in str(request.url) for request in sent)


def test_the_page_sees_each_people_topic_with_its_most_cost(client):
    listed = client.get("/api/linkedin/topics").json()
    people = {topic["key"]: topic for topic in listed["topics"] if topic["people"]}
    assert set(people) == {"ops_leaders", "builders", "starter_people"}
    starters = {topic["key"] for topic in listed["topics"] if topic["starter"]}
    assert starters == {"starter_posts", "starter_people"}
    assert {key: listed["cost"][key] for key in people} == {"ops_leaders": 1.6, "builders": 1.2, "starter_people": 2.0}
    assert listed["items"]["ops_leaders"] == 4 * 100


def test_a_first_search_from_the_agents_page_leaves_the_people_searches_out(app, client, session):
    """They are billed per person: they run only when ticked on the LinkedIn page."""
    fake_apify(app, session, lambda _input: [])
    update(session, {"linkedin_budget": 500})
    assert client.post("/api/agents/linkedin/run").status_code == 202
    chosen = client.get("/api/linkedin/searches").json()[0]["topics"]
    assert chosen and not any(TOPICS[key].people or TOPICS[key].starter for key in chosen)


def test_stopping_a_people_search_starts_no_more_paid_runs(session):
    """A people search is one paid run per query: Stop takes effect before the next one, not at the end."""
    search = LinkedInSearch(topics="ops_leaders")
    session.add(search)
    session.commit()
    asked = []

    def fetch(actor_input):
        asked.append(actor_input)
        return []

    run_linkedin_search(session, fetch, search, should_stop=lambda: bool(asked))
    assert [one["keywords"] for one in asked] == [TOPICS["ops_leaders"].queries[0]]
    assert search.status == "stopped"


def test_the_agents_page_never_repeats_a_people_search(app, client, session):
    """Run LinkedIn and Run all reuse the last search's topics, but a people search runs only when ticked on the LinkedIn
    page, and the Starter Pack topics only with the Starter Pack finder."""
    fake_apify(app, session, lambda _input: [])
    update(session, {"linkedin_budget": 500})
    posts = next(key for key, topic in TOPICS.items() if not topic.people and not topic.starter)
    session.add(LinkedInSearch(topics=f"ops_leaders,builders,starter_people,starter_posts,{posts}", status="completed"))
    session.commit()
    assert client.post("/api/agents/linkedin/run").status_code == 202
    assert client.get("/api/linkedin/searches").json()[0]["topics"] == [posts]
