"""The LinkedIn finder's people searches: found by their profile (a new job, their work, a recent degree) instead of a
post, through three more Apify actors, and kept on the same boards."""

from datetime import datetime, timezone

import httpx

from issue_radar.linkedin import TOPICS, apify_fetch, run_linkedin_search
from issue_radar.models import LinkedInSearch
from issue_radar.settings import update


def harvest_profile(ident, headline, first="Sam", last="Lee", country="US"):
    """HarvestAPI's LinkedIn Profile Search, short mode."""
    return {
        "publicIdentifier": ident, "linkedinUrl": f"https://www.linkedin.com/in/{ident}", "firstName": first, "lastName": last,
        "headline": headline, "location": {"linkedinText": "Austin, Texas, United States", "countryCode": country},
    }


def fake_apify(app, session, answer):
    """Every input sent to Apify, in order; answer(actor_input) is what the actor returns."""
    asked = []

    def fetch(actor_input):
        asked.append(actor_input)
        return answer(actor_input)

    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: fetch
    return asked


def board(client):
    """Both boards, leads and partners, by profile."""
    boards = [client.get("/api/linkedin/leads", params={"kind": kind}).json()["leads"] for kind in ("lead", "partner")]
    return {lead["profile_url"]: lead for found in boards for lead in found}


def test_people_who_changed_jobs_in_the_us_are_kept_as_rollover_leads(app, client, session):
    asked = fake_apify(app, session, lambda _input: [
        harvest_profile("samlee", "Product Manager at Acme"),
        harvest_profile("wahedrep", "Growth at Wahed Invest"),  # works at a competitor
    ])
    assert client.post("/api/linkedin/searches", json={"topics": ["changed_jobs"]}).status_code == 202

    [sent] = asked
    assert sent["recentlyChangedJobs"] is True and sent["locations"] == ["United States"]
    assert sent["profileScraperMode"] == "Short" and sent["maxItems"] == 100
    leads = board(client)
    assert list(leads) == ["https://www.linkedin.com/in/samlee"]
    lead = leads["https://www.linkedin.com/in/samlee"]
    assert lead["name"] == "Sam Lee" and lead["kind"] == "lead" and lead["topic"] == "changed_jobs"
    assert "new job" in lead["reason"].lower() and "401(k)" in lead["pitch"]
    assert lead["post_url"] == "" and lead["post_text"] == "Product Manager at Acme"
    note = client.get("/api/linkedin/searches").json()[0]["note"]
    assert "Apify found 2 people, about $0.01: 1 lead and 0 possible partners kept." in note


def slayer_profile(slug, title, company, summary=""):
    """Data Slayer's LinkedIn People Search (ICP)."""
    return {"full_name": slug.title(), "title": title, "company": company, "location": "Chicago, Illinois, United States",
            "profile_url": f"https://www.linkedin.com/in/{slug}", "summary": summary}


def test_finance_people_whose_profile_says_islamic_finance_are_kept_as_partners(app, client, session):
    people = {
        "islamic finance": [slayer_profile("amira", "Financial Advisor", "Edward Jones", "Shariah-compliant planning"),
                            slayer_profile("coach", "Business Coach", "Self-employed", "Islamic finance coaching")],
        "halal investing": [slayer_profile("amira", "Financial Advisor", "Edward Jones"),  # found twice, kept once
                            slayer_profile("zoyarep", "Head of Growth", "Zoya")],  # a competitor
    }
    asked = fake_apify(app, session, lambda sent: people.get(sent["keywords"], []))
    client.post("/api/linkedin/searches", json={"topics": ["islamic_finance_pros"]})

    assert {sent["keywords"] for sent in asked} == {"islamic finance", "halal investing", "shariah compliant"}
    assert all(sent["location"] == ["United States"] and sent["max_results"] == 100 for sent in asked)
    found = board(client)
    assert set(found) == {"https://www.linkedin.com/in/amira", "https://www.linkedin.com/in/coach"}
    amira = found["https://www.linkedin.com/in/amira"]
    assert amira["kind"] == "partner" and amira["post_text"] == "Financial Advisor at Edward Jones"
    assert found["https://www.linkedin.com/in/coach"]["kind"] == "partner"  # works in the field: a partner, never a lead
    assert amira["reason"] == TOPICS["islamic_finance_pros"].reason  # found by profile, not for talking about it at work


def alumnus(slug, field, school="Georgetown University", year=2025, headline="Analyst at Acme"):
    """Baldiga's LinkedIn Alumni Finder."""
    return {"school": school, "firstName": slug.title(), "lastName": "Khan", "headline": headline, "fieldOfStudy": field,
            "profileUrl": f"https://www.linkedin.com/in/{slug}", "endYear": year, "country": "United States"}


def test_recent_graduates_in_the_fields_chosen_from_the_chosen_schools_are_kept(app, client, session):
    answers = {
        ("Georgetown University", "Islamic studies"): [alumnus("noor", "Islamic Studies"), alumnus("eli", "Computer Science")],
        ("Georgetown University", "Shariah"): [alumnus("noor", "Islamic Studies")],  # found twice, kept once
        ("Harvard University", "Islamic finance"): [alumnus("yusuf", "Islamic Finance", "Harvard University", 2026, "Wealth Advisor at Morgan Stanley")],
    }
    asked = fake_apify(app, session, lambda sent: answers.get((sent["school"], sent.get("fieldOfStudy")), []))
    update(session, {"linkedin_schools": "Georgetown University; Harvard University", "linkedin_fields": "Islamic studies, Islamic finance, Shariah"})
    client.post("/api/linkedin/searches", json={"topics": ["graduates"]})

    year = datetime.now(timezone.utc).year
    assert len(asked) == 6  # each school, for each field ticked
    assert {sent["fieldOfStudy"] for sent in asked} == {"Islamic studies", "Islamic finance", "Shariah"}
    assert all(sent["graduatedFromYear"] == year - 2 and sent["countryCode"] == "US" and sent["maxResults"] == 50 for sent in asked)
    found = board(client)
    assert set(found) == {"https://www.linkedin.com/in/noor", "https://www.linkedin.com/in/yusuf"}  # not the computer scientist
    noor = found["https://www.linkedin.com/in/noor"]
    assert noor["kind"] == "lead" and noor["post_text"] == "Studied Islamic Studies at Georgetown University, 2025."
    assert found["https://www.linkedin.com/in/yusuf"]["kind"] == "partner"  # works in finance
    assert "religio" not in noor["pitch"].lower() and "faith" not in noor["pitch"].lower()


def test_with_no_field_ticked_every_recent_graduate_of_the_chosen_schools_is_kept(app, client, session):
    asked = fake_apify(app, session, lambda sent: [
        alumnus("eli", "Computer Science"), alumnus("noor", "Islamic Studies"), alumnus("sana", ""),
    ])
    update(session, {"linkedin_schools": "Georgetown University"})
    client.post("/api/linkedin/searches", json={"topics": ["graduates"]})

    year = datetime.now(timezone.utc).year
    assert asked == [{"school": "Georgetown University", "graduatedFromYear": year - 2, "countryCode": "US", "maxResults": 50}]
    found = board(client)
    assert set(found) == {f"https://www.linkedin.com/in/{slug}" for slug in ("eli", "noor", "sana")}
    assert found["https://www.linkedin.com/in/eli"]["post_text"] == "Studied Computer Science at Georgetown University, 2025."
    assert found["https://www.linkedin.com/in/sana"]["post_text"] == "Graduated from Georgetown University, 2025."


def test_with_no_field_ticked_a_graduate_is_kept_whatever_their_job_but_not_before_graduating(app, client, session):
    year = datetime.now(timezone.utc).year
    fake_apify(app, session, lambda sent: [
        alumnus("dana", "Economics", headline="Consultant at Deloitte"),  # a job title that rules a post's author out
        alumnus("omar", "Finance", headline="Financial Advisor at Edward Jones"),  # works in finance: a partner
        alumnus("zara", "Business", headline="Growth at Zoya"),  # at a competitor
        alumnus("lina", "Islamic Studies", year=year + 1),  # still studying
    ])
    update(session, {"linkedin_schools": "Georgetown University"})
    client.post("/api/linkedin/searches", json={"topics": ["graduates"]})

    found = board(client)
    assert set(found) == {"https://www.linkedin.com/in/dana", "https://www.linkedin.com/in/omar"}
    assert found["https://www.linkedin.com/in/dana"]["kind"] == "lead"
    assert found["https://www.linkedin.com/in/omar"]["kind"] == "partner"


def test_a_field_ticked_keeps_its_own_graduates_and_not_those_of_a_field_it_only_looks_like(app, client, session):
    fake_apify(app, session, lambda sent: [
        alumnus("hana", "Arabic and Islamic Studies"), alumnus("sami", "Arabic Language and Literature"),
        alumnus("ali", "Middle Eastern Studies"), alumnus("aisha", "Syariah"), alumnus("musa", "Kalamazoo Studies"),
    ])
    update(session, {"linkedin_schools": "Georgetown University",
                     "linkedin_fields": "Arabic and Islamic studies, Middle Eastern and Islamic studies, Shariah, Islamic theology"})
    client.post("/api/linkedin/searches", json={"topics": ["graduates"]})

    assert set(board(client)) == {"https://www.linkedin.com/in/hana", "https://www.linkedin.com/in/aisha"}


def test_schools_are_separated_by_semicolons_so_a_school_named_with_a_comma_stays_whole(app, client, session):
    asked = fake_apify(app, session, lambda _sent: [])
    update(session, {"linkedin_schools": "University of California, Berkeley; Georgetown University"})
    client.post("/api/linkedin/searches", json={"topics": ["graduates"]})

    assert [sent["school"] for sent in asked] == ["University of California, Berkeley", "Georgetown University"]


def test_a_graduates_search_with_more_schools_than_it_takes_says_so_and_asks_nothing(app, client, session):
    asked = fake_apify(app, session, lambda _sent: [])
    update(session, {"linkedin_schools": "; ".join(f"School {n}" for n in range(11))})
    client.post("/api/linkedin/searches", json={"topics": ["graduates"]})

    assert asked == []
    assert "at most 10 schools" in client.get("/api/linkedin/searches").json()[0]["note"]


def test_apify_is_told_the_most_people_and_dollars_a_people_run_may_bill_for():
    sent = []

    def handler(request):
        sent.append(request)
        if request.url.path.endswith("/runs"):
            return httpx.Response(201, json={"data": {"id": "run1", "status": "SUCCEEDED", "defaultDatasetId": "ds1"}})
        return httpx.Response(200, json=[{"name": n} for n in range(3)])

    fetch = apify_fetch("apify_api_test", httpx.Client(transport=httpx.MockTransport(handler)), pause=lambda _s: None)
    fetch({"school": "Georgetown University", "maxResults": 50})
    fetch({"keywords": "islamic finance", "location": ["United States"], "max_results": 100})
    fetch({"searchQueries": ["halal investing"], "maxPosts": 2})  # a post search bills comments too: no cap from here

    started = [request for request in sent if request.url.path.endswith("/runs")]
    assert started[0].url.params.get("maxItems") == "50"
    # These actors bill per event, which maxItems doesn't limit: the run also gets a dollar cap, its people at their price
    assert started[0].url.params.get("maxTotalChargeUsd") == "0.03"  # 50 graduates at $0.0006
    assert started[1].url.params.get("maxTotalChargeUsd") == "0.4"  # 100 profiles at $0.004
    assert "maxItems" not in started[2].url.params and "maxTotalChargeUsd" not in started[2].url.params
    assert all("apify_api_test" not in str(request.url) for request in sent)


def test_a_graduates_search_with_no_schools_says_what_to_fill_in(app, client, session):
    fake_apify(app, session, lambda _sent: [])
    client.post("/api/linkedin/searches", json={"topics": ["graduates"]})
    assert "Type the schools to look in on the LinkedIn page first." in client.get("/api/linkedin/searches").json()[0]["note"]


def test_the_page_sees_each_people_topic_with_its_most_cost_the_boxes_it_needs_and_the_fields_to_pick(client, session):
    update(session, {"linkedin_schools": "Georgetown University", "linkedin_fields": "Shariah"})
    listed = client.get("/api/linkedin/topics").json()
    people = {topic["key"]: topic for topic in listed["topics"] if topic["people"]}
    assert set(people) == {"changed_jobs", "islamic_finance_pros", "graduates"}  # no roles search
    assert people["graduates"]["label"] == "Recent graduates" and people["graduates"]["needs"] == ["schools"]
    fields = people["graduates"]["fields"]
    assert {"Islamic studies", "Islamic finance", "Islamic banking", "Islamic economics", "Shariah", "Quranic studies"} <= set(fields)
    assert listed["filters"] == {"schools": "Georgetown University", "fields": "Shariah"}
    assert {key: listed["cost"][key] for key in ("changed_jobs", "islamic_finance_pros")} == {"changed_jobs": 0.4, "islamic_finance_pros": 1.2}
    assert listed["cost"]["graduates"] == round(10 * len(fields) * 50 * 0.0006, 2)  # every school, every field ticked


def test_a_first_search_from_the_agents_page_leaves_the_people_searches_out(app, client, session):
    """They are billed per person and some need boxes filled in: they run only when ticked on the LinkedIn page."""
    fake_apify(app, session, lambda _input: [])
    update(session, {"linkedin_budget": 500})
    assert client.post("/api/agents/linkedin/run").status_code == 202
    chosen = client.get("/api/linkedin/searches").json()[0]["topics"]
    assert chosen and not any(TOPICS[key].people for key in chosen)


def test_stopping_a_graduates_search_starts_no_more_paid_runs(session):
    """A graduates search is one paid run per school and field: Stop takes effect before the next one, not at the end."""
    update(session, {"linkedin_schools": "Georgetown University; Howard University; Rice University"})
    search = LinkedInSearch(topics="graduates")
    session.add(search)
    session.commit()
    asked = []

    def fetch(actor_input):
        asked.append(actor_input)
        return []

    run_linkedin_search(session, fetch, search, should_stop=lambda: bool(asked))
    assert [one["school"] for one in asked] == ["Georgetown University"]
    assert search.status == "stopped"


def test_the_agents_page_never_repeats_a_people_search(app, client, session):
    """Run LinkedIn and Run all reuse the last search's topics, but a people search runs only when ticked on the LinkedIn page."""
    fake_apify(app, session, lambda _input: [])
    update(session, {"linkedin_budget": 500, "linkedin_schools": "Georgetown University"})
    posts = next(key for key, topic in TOPICS.items() if not topic.people)
    session.add(LinkedInSearch(topics=f"graduates,changed_jobs,{posts}", status="completed"))
    session.commit()
    assert client.post("/api/agents/linkedin/run").status_code == 202
    assert client.get("/api/linkedin/searches").json()[0]["topics"] == [posts]
