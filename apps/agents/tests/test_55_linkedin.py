"""Agent 8, the LinkedIn finder: people who post in public about halal or ethical investing or a 401(k) rollover, found
import pytest
through Apify, kept with the post that shows their interest, and moved along a board. Never a guess at anyone's
religion: a lead is what they said, not who they are."""

from sqlmodel import select

from issue_radar.linkedin import STATUSES, TOPICS, actor_input, estimated_cost, leads_from
from issue_radar.models import LinkedInLead
from issue_radar.settings import update


def post(text, name="Sam Lee", ident="samlee", headline="Engineer at Acme", kind="profile", when="2026-12-01T10:00:00.000Z", post_id="1"):
    return {
        "type": "post",
        "id": post_id,
        "linkedinUrl": f"https://www.linkedin.com/posts/{ident}_activity-{post_id}",
        "content": text,
        "author": {
            "type": kind,
            "name": name,
            "publicIdentifier": ident,
            "linkedinUrl": f"https://www.linkedin.com/in/{ident}?miniProfileUrn=abc",
            "info": headline,
        },
        "postedAt": {"date": when},
    }


def test_a_post_about_halal_investing_makes_a_lead_with_the_post_that_shows_it():
    [lead] = leads_from([post("Is my 401(k) halal? Looking for Shariah compliant funds.")], TOPICS["halal"])
    assert lead["profile_url"] == "https://www.linkedin.com/in/samlee"
    assert lead["name"] == "Sam Lee"
    assert lead["headline"] == "Engineer at Acme"
    assert lead["post_url"] == "https://www.linkedin.com/posts/samlee_activity-1"
    assert "Shariah compliant" in lead["post_text"]
    assert lead["posted_at"].year == 2026


def test_a_post_that_never_says_the_topic_is_dropped():
    """LinkedIn's search is loose: a post must say the topic's words itself."""
    assert leads_from([post("Great team offsite this week!")], TOPICS["halal"]) == []


def test_company_pages_and_people_at_halal_investing_firms_are_not_leads():
    records = [
        post("Our halal ETF just turned five.", kind="company", ident="spfunds"),
        post("Proud of our new halal portfolio.", headline="Marketing at Wahed Invest", ident="wahedstaff"),
    ]
    assert leads_from(records, TOPICS["halal"]) == []


def test_avoiding_tobacco_counts_only_when_the_post_is_about_investing():
    assert leads_from([post("Quit tobacco this year, feeling great.")], TOPICS["avoid"]) == []
    assert len(leads_from([post("I want a portfolio with no tobacco or weapons stocks.")], TOPICS["avoid"])) == 1


def test_one_person_with_two_posts_is_one_lead_with_the_newer_post():
    records = [
        post("Halal investing question one", when="2026-11-01T10:00:00.000Z", post_id="1"),
        post("Halal investing question two", when="2026-12-01T10:00:00.000Z", post_id="2"),
    ]
    [lead] = leads_from(records, TOPICS["halal"])
    assert lead["post_text"] == "Halal investing question two"


def test_the_actor_reads_three_months_of_posts_newest_first():
    asked = actor_input(TOPICS["halal"])
    assert asked["searchQueries"] == list(TOPICS["halal"].queries)
    assert asked["postedLimit"] == "3months"
    assert asked["sortBy"] == "date"
    assert asked["maxPosts"] == 100
    assert "scrapeComments" not in asked


def test_comments_are_read_under_the_most_relevant_posts_and_cost_more():
    asked = actor_input(TOPICS["comments"])
    assert asked["sortBy"] == "relevance" and asked["scrapeComments"] is True and asked["maxComments"] > 0
    assert estimated_cost([TOPICS["comments"]]) > estimated_cost([TOPICS["avoid"]])


def test_a_lead_keeps_no_religion_or_ethnicity():
    columns = set(LinkedInLead.model_fields)
    assert not columns & {"religion", "ethnicity", "muslim", "faith"}


def test_the_stages_run_from_found_to_client():
    assert STATUSES == ("new", "interested", "contacted", "talking", "client", "not_for_us")


def found_by(app, records_by_query):
    asked = []

    def fetch(actor_input):
        asked.append(actor_input)
        asked_for = actor_input.get("searchQueries") or actor_input.get("targetUrls") or []
        return [record for query in asked_for for record in records_by_query.get(query, [])]

    app.state.linkedin_fetch = lambda _session: fetch
    return asked


def test_without_an_apify_token_a_search_is_refused(client):
    response = client.post("/api/linkedin/searches", json={"topics": ["halal"]})
    assert response.status_code == 409
    assert "Apify token" in response.json()["detail"]


def test_a_search_saves_leads_and_a_second_one_counts_them_again(app, client, session):
    found_by(app, {"halal investing": [post("Where do I find halal investing for my 401k?")]})
    assert client.post("/api/linkedin/searches", json={"topics": ["halal"]}).status_code == 202
    searches = client.get("/api/linkedin/searches").json()
    assert searches[0]["status"] == "completed" and searches[0]["total"] == 1
    assert "Apify read 1 post, about $0.00: 1 lead and 0 possible partners kept." in searches[0]["note"]
    board = client.get("/api/linkedin/leads").json()
    [lead] = board["leads"]
    assert lead["topic"] == "halal" and lead["seen"] == 1 and lead["status"] == "new"
    assert "401(k)" in lead["reason"] or "halal" in lead["reason"].lower()

    client.patch(f"/api/linkedin/leads/{lead['id']}", json={"status": "contacted"})
    client.post("/api/linkedin/searches", json={"topics": ["halal"]})
    [again] = client.get("/api/linkedin/leads").json()["leads"]
    assert again["seen"] == 2 and again["status"] == "contacted"


def test_the_board_counts_every_stage_and_refuses_an_unknown_one(app, client):
    found_by(app, {"halal investing": [post("Halal investing tips please")]})
    client.post("/api/linkedin/searches", json={"topics": ["halal"]})
    board = client.get("/api/linkedin/leads").json()
    assert set(board["counts"]) == set(STATUSES)
    lead_id = board["leads"][0]["id"]
    assert client.patch(f"/api/linkedin/leads/{lead_id}", json={"status": "signed"}).status_code == 422
    assert client.patch(f"/api/linkedin/leads/{lead_id}", json={"status": "not_for_us"}).json()["status"] == "not_for_us"
    assert "Sam Lee" not in client.get("/api/linkedin/leads.csv").text  # set aside, left out of the export


def test_a_refused_token_is_explained_in_the_note(app, client, session):
    from issue_radar.agents.apify_reddit import ApifyError

    def fetch(_input):
        raise ApifyError("Apify refused the token. Check the Apify token in Settings.")

    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: fetch
    client.post("/api/linkedin/searches", json={"topics": ["halal", "esg"]})
    note = client.get("/api/linkedin/searches").json()[0]["note"]
    assert "Apify refused the token" in note


def test_the_linkedin_finder_is_an_agent_that_can_hibernate(client):
    names = [agent["agent"] for agent in client.get("/api/agents/status").json()["agents"]]
    assert "linkedin" in names
    assert "linkedin" in client.put("/api/agents/linkedin/hibernate").json()


def test_running_the_linkedin_finder_alone_needs_the_apify_token(client):
    response = client.post("/api/agents/linkedin/run")
    assert response.status_code == 409
    assert "Apify token" in response.json()["detail"]


def test_advisors_are_kept_as_partners_where_that_helps_and_never_as_leads():
    """They post about these topics for work: a possible referral partner, not someone looking to invest."""
    records = [
        post("Changed jobs? Your old 401k rollover options, explained, halal ones too.", headline="Financial Advisor | Retirement Planning", ident="a"),
        post("We explain annuities, 401k rollovers and IRA rollovers, with the Shariah-compliant choices you have.", headline="Insurance Agent at World Financial Group", ident="c"),
    ]
    assert {lead["kind"] for lead in leads_from(records, TOPICS["rollover"])} == {"partner"}
    assert len(leads_from(records, TOPICS["rollover"])) == 2
    generic = post("Changed jobs? Your old 401k rollover options, explained.", headline="Financial Advisor", ident="g")
    assert leads_from([generic], TOPICS["rollover"]) == []  # a rollover post with no halal side is every advisor's
    esg = post("Why ESG investing matters for my portfolio this year.", headline="ESG Senior Specialist", ident="b")
    assert leads_from([esg], TOPICS["esg"]) == []  # no partners from ESG


def test_only_posts_in_english_are_kept():
    french = post("Ton plan pour investir en bourse en tant que musulman: une intention halal, des actions conformes à la sharia.")
    assert leads_from([french], TOPICS["halal"]) == []


def test_a_fund_alone_is_not_enough_to_be_about_avoiding_tobacco():
    """A face-spray ad that mentions alcohol and a fund is not about a portfolio."""
    assert leads_from([post("Choose an alcohol-free face spray. Part of every sale goes to our community fund.")], TOPICS["avoid"]) == []


def test_recheck_sets_aside_or_moves_to_partners_only_leads_still_in_found(session):
    from issue_radar.linkedin import recheck

    def add(name, headline, text, status="new", topic="halal"):
        session.add(LinkedInLead(key=name, name=name, headline=headline, profile_url=f"https://x/{name}", topic=topic, post_text=text, status=status))

    add("keep", "Teacher", "Is my 401(k) halal? I want Shariah compliant funds.")
    add("advisor", "Wealth Advisor", "Halal investing for your 401k, book a call.")
    add("marketer", "SEO Specialist", "Halal investing for your 401k, read our blog.")
    add("moved", "Wealth Advisor", "Halal investing for your 401k, book a call.", status="interested")
    add("aside", "Wealth Advisor", "Halal investing for your 401k, book a call.", status="not_for_us")
    session.commit()
    assert recheck(session) == {"set_aside": 1, "partners": 1, "back": 0}
    rows = {lead.name: (lead.kind, lead.status) for lead in session.exec(__import__("sqlmodel").select(LinkedInLead)).all()}
    assert rows == {
        "keep": ("lead", "new"), "advisor": ("partner", "new"), "marketer": ("lead", "not_for_us"),
        "moved": ("lead", "interested"), "aside": ("lead", "not_for_us"),
    }
    assert recheck(session, include_set_aside=True)["partners"] == 1  # the advisor set aside before partners existed



def test_esg_counts_only_when_it_is_about_their_own_money():
    chatter = post("Two excellent pieces on the state of sustainability and ESG in 2027 for the property sector.")
    own = post("I want my retirement savings in ESG funds, any advice on where to start?")
    assert leads_from([chatter], TOPICS["esg"]) == []
    assert len(leads_from([own], TOPICS["esg"])) == 1


def test_posts_in_other_scripts_are_not_english():
    arabic = post("عاد أحمد حلمي إلى السينما، فعاد الجمهور معه إلى الصالات وكان واحد Wahed من الأفلام")
    assert leads_from([arabic], TOPICS["apps"]) == []


def test_marketers_writing_about_investing_are_not_leads():
    seo = post("Ramadan is close, and zakat on a 401(k) is one of the harder sums to work out for your family.", headline="SEO Specialist | Content Marketing")
    assert leads_from([seo], TOPICS["halal"]) == []


def comment(text, post_id, name="Rana Ali", ident="ranaali", position="Teacher", author=False):
    return {
        "type": "comment", "id": f"c{ident}", "commentary": text, "createdAt": "2026-12-02T10:00:00.000Z", "postId": post_id,
        "actor": {"name": name, "linkedinUrl": f"https://www.linkedin.com/in/{ident}?x=1", "position": position, "author": author},
    }


def test_people_commenting_under_a_halal_investing_post_are_leads_with_their_comment():
    parent = post("Five questions to ask before picking a halal ETF.", ident="creator", post_id="p1")
    records = [
        parent,
        comment("Does this work inside an employer 401k plan too?", "p1"),
        comment("Thanks!", "p1", ident="short"),
        comment("Good question, I will answer in my next post.", "p1", ident="creator", author=True),
        comment("We help clients build halal portfolios, happy to chat about it.", "p1", ident="adv", position="Wealth Advisor"),
    ]
    people = {person["profile_url"]: person for person in leads_from(records, TOPICS["comments"])}
    assert set(people) == {"https://www.linkedin.com/in/ranaali", "https://www.linkedin.com/in/adv"}
    lead = people["https://www.linkedin.com/in/ranaali"]
    assert lead["kind"] == "lead" and lead["post_text"].startswith("Does this work")
    assert lead["post_url"] == parent["linkedinUrl"]  # the conversation it was part of
    assert people["https://www.linkedin.com/in/adv"]["kind"] == "partner"


def test_comments_under_a_post_off_the_topic_are_not_kept():
    records = [post("Our team offsite was great.", post_id="p2"), comment("Looks like a great time with the whole team!", "p2")]
    assert leads_from(records, TOPICS["comments"]) == []


def test_partners_have_a_board_of_their_own(app, client):
    found_by(app, {"401k rollover": [
        post("Old 401k rollover: three mistakes to avoid when you want it halal.", headline="Financial Advisor", ident="adv"),
        post("Rolled over my old 401k after leaving my job, what halal fund should I pick?", headline="Nurse", ident="nurse"),
    ]})
    client.post("/api/linkedin/searches", json={"topics": ["rollover"]})
    leads = client.get("/api/linkedin/leads").json()
    partners = client.get("/api/linkedin/leads?kind=partner").json()
    assert [lead["headline"] for lead in leads["leads"]] == ["Nurse"]
    assert [lead["headline"] for lead in partners["leads"]] == ["Financial Advisor"]
    assert "partner" in partners["leads"][0]["reason"].lower()
    assert leads["kinds"] == {"lead": 1, "partner": 1}
    assert "Financial Advisor" in client.get("/api/linkedin/leads.csv?kind=partner").text


def test_a_run_is_started_checked_on_then_read_with_the_token_in_a_header():
    import httpx

    from issue_radar.linkedin import apify_fetch

    seen = []

    def answer(request):
        seen.append((request.method, request.url.path, request.headers.get("authorization")))
        assert "token" not in str(request.url)
        if request.url.path.endswith("/runs"):
            return httpx.Response(201, json={"data": {"id": "r1", "status": "RUNNING", "defaultDatasetId": "d1"}})
        if request.url.path.endswith("/actor-runs/r1"):
            return httpx.Response(200, json={"data": {"id": "r1", "status": "SUCCEEDED", "defaultDatasetId": "d1"}})
        return httpx.Response(200, json=[post("Halal investing question")])

    fetch = apify_fetch("apify_api_test", httpx.Client(transport=httpx.MockTransport(answer)), pause=lambda _s: None)
    assert len(fetch(actor_input(TOPICS["halal"]))) == 1
    assert [path for _, path, _ in seen] == ["/v2/acts/harvestapi~linkedin-post-search/runs", "/v2/actor-runs/r1", "/v2/datasets/d1/items"]
    assert {auth for _, _, auth in seen} == {"Bearer apify_api_test"}


def test_a_refused_run_says_the_monthly_credit_is_likely_used_up():
    import httpx
    import pytest

    from issue_radar.agents.apify_reddit import ApifyError
    from issue_radar.linkedin import apify_fetch

    fetch = apify_fetch("apify_api_test", httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(403, json={}))))
    with pytest.raises(ApifyError, match="monthly credit"):
        fetch(actor_input(TOPICS["halal"]))



def liker(post_id, name="Rana Ali", ident="ACoAArana", position="Product manager at Acme"):
    return {"id": f"r{ident}", "reactionType": "LIKE", "postId": post_id,
            "actor": {"id": ident, "name": name, "linkedinUrl": f"https://www.linkedin.com/in/{ident}", "position": position}}


def page_post(text, post_id, likers, page="wahedinvest"):
    record = post(text, name="Wahed", ident=page, kind="company", post_id=post_id)
    record["reactions"] = likers
    return record


def test_the_likes_topic_reads_halal_finance_pages_with_their_likes():
    from issue_radar.linkedin import COMPANY_ACTOR, actor_name

    asked = actor_input(TOPICS["likes"])
    assert "https://www.linkedin.com/company/wahedinvest" in asked["targetUrls"]
    assert asked["scrapeReactions"] is True and asked["maxReactions"] > 0 and asked["maxPosts"] > 0
    assert actor_name(asked) == COMPANY_ACTOR and actor_name(actor_input(TOPICS["halal"])) != COMPANY_ACTOR


def test_people_who_liked_a_halal_investing_post_from_a_page_are_leads():
    records = [
        page_post("Can you hold a 401(k) and an IRA the halal way? Yes.", "p1", [
            liker("p1"),
            liker("p1", name="Ana Adviser", ident="ACoAAadv", position="Financial Advisor"),
            liker("p1", name="Wahed Staff", ident="ACoAAstaff", position="AI & Automations at Wahed UK"),
        ]),
        page_post("We're hiring a designer in London!", "p2", [liker("p2", name="Job Seeker", ident="ACoAAjob")]),
    ]
    people = {person["name"]: person for person in leads_from(records, TOPICS["likes"])}
    assert set(people) == {"Rana Ali", "Ana Adviser"}  # not the hiring post, not the competitor's staff
    assert people["Rana Ali"]["kind"] == "lead" and people["Ana Adviser"]["kind"] == "partner"
    assert people["Rana Ali"]["post_text"].startswith("Can you hold a 401(k)")  # the post they liked
    assert people["Rana Ali"]["profile_url"] == "https://www.linkedin.com/in/ACoAArana"


def test_likes_pushed_as_records_of_their_own_count_too():
    parent = page_post("Halal investing for your retirement, explained.", "p3", [])
    del parent["reactions"]
    rows = leads_from([parent, {**liker("p3"), "type": "reaction"}], TOPICS["likes"])
    assert [row["name"] for row in rows] == ["Rana Ali"]


def test_a_search_over_the_spend_limit_is_refused_before_apify_is_called(client):
    every = list(TOPICS)
    refused = client.post("/api/linkedin/searches", json={"topics": every})
    assert refused.status_code == 422
    assert "over your $5.00 limit per search" in refused.json()["detail"]
    assert client.get("/api/linkedin/topics").json()["budget"] == 5.0
    assert client.put("/api/settings", json={"linkedin_budget": 0.1}).status_code == 422
    assert client.put("/api/settings", json={"linkedin_budget": 50}).status_code == 200
    assert client.get("/api/linkedin/topics").json()["budget"] == 50.0


def test_the_agents_page_keeps_to_the_spend_limit_too(app, client, session):
    from issue_radar.agent_runs import AGENTS
    from issue_radar.models import LinkedInSearch

    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: (lambda *args, **kwargs: [])
    session.add(LinkedInSearch(topics=",".join(TOPICS), status="completed"))  # the last search covered every topic
    session.commit()
    refused = client.post("/api/agents/linkedin/run")
    assert refused.status_code == 409 and "over your $5.00 limit per search" in refused.json()["detail"]
    for agent in AGENTS:
        if agent != "linkedin":
            client.put(f"/api/agents/{agent}/hibernate")  # only the LinkedIn finder is up for run-all here
    client.post("/api/agents/run-all")
    assert len(client.get("/api/linkedin/searches").json()) == 1  # run-all skipped it rather than overspend

    session.add(LinkedInSearch(topics="halal", status="completed"))
    session.commit()
    assert client.post("/api/agents/linkedin/run").status_code == 202  # within the limit: it starts


def test_with_no_search_before_the_agents_page_picks_the_topics_that_fit(app, client, session):
    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: (lambda *args, **kwargs: [])
    assert client.post("/api/agents/linkedin/run").status_code == 202
    chosen = client.get("/api/linkedin/searches").json()[0]["topics"]
    assert chosen and estimated_cost([TOPICS[key] for key in chosen]) <= 5.0


def test_a_restart_stops_a_linkedin_search_it_cut_off_so_the_next_one_can_start(app, client, session):
    from issue_radar.db import close_interrupted_runs
    from issue_radar.models import LinkedInSearch

    session.add(LinkedInSearch(topics="halal", status="running"))
    session.commit()
    close_interrupted_runs(app.state.engine)
    session.expire_all()
    cut = session.exec(select(LinkedInSearch)).one()
    assert cut.status == "stopped" and "restarted" in cut.error and cut.finished_at is not None
    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: (lambda *args, **kwargs: [])
    assert client.post("/api/linkedin/searches", json={"topics": ["halal"]}).status_code == 202


def test_a_limit_below_every_topic_starts_nothing_from_the_agents_page(app, client, session):
    update(session, {"apify_api_token": "apify_api_test", "linkedin_budget": 0.5})
    app.state.linkedin_fetch = lambda _session: (lambda *args, **kwargs: [])
    cheapest = min(estimated_cost([topic]) for topic in TOPICS.values() if not topic.people)  # the agents page leaves those out
    if cheapest <= 0.5:
        pytest.skip("a topic fits under the lowest limit")
    refused = client.post("/api/agents/linkedin/run")
    assert refused.status_code == 409 and "limit" in refused.json()["detail"]
    assert client.get("/api/linkedin/searches").json() == []
