"""The LinkedIn finder: people who post in public about putting AI agents to work, repetitive work, automation tools or
running AI in their own house, found through Apify, kept with the post that shows their interest, and moved along a
board. A lead is what they said, not who they are."""

import pytest
from sqlmodel import select

from issue_radar.linkedin import STATUSES, TOPICS, actor_input, estimated_cost, leads_from
from issue_radar.models import LinkedInLead
from issue_radar.settings import update

ASKS = "How do I use AI agents to automate my weekly reports? My team spends hours every week on them."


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


def test_a_post_about_putting_ai_agents_to_work_makes_a_lead_with_the_post_that_shows_it():
    [lead] = leads_from([post(ASKS)], TOPICS["agents"])
    assert lead["profile_url"] == "https://www.linkedin.com/in/samlee"
    assert lead["name"] == "Sam Lee"
    assert lead["headline"] == "Engineer at Acme"
    assert lead["post_url"] == "https://www.linkedin.com/posts/samlee_activity-1"
    assert "weekly reports" in lead["post_text"]
    assert lead["posted_at"].year == 2026


def test_a_post_that_never_says_the_topic_is_dropped():
    """LinkedIn's search is loose: a post must say the topic's words itself."""
    assert leads_from([post("Great team offsite this week!")], TOPICS["agents"]) == []
    assert leads_from([post("AI agents are the future of enterprise software.")], TOPICS["agents"]) == []  # not their own work


def test_company_pages_and_people_at_competitors_are_not_leads():
    records = [
        post("Our new AI agent templates help your team automate every week.", kind="company", ident="zapier"),
        post(ASKS, headline="Marketing at Zapier", ident="zapierstaff"),
        post(ASKS, headline="Growth | n8n", ident="n8nstaff"),
    ]
    assert leads_from(records, TOPICS["agents"]) == []


def test_self_hosting_counts_only_when_the_post_is_about_ai():
    assert leads_from([post("We moved our servers to self-hosted Kubernetes this quarter.")], TOPICS["sovereignty"]) == []
    assert leads_from([post("Two excellent pieces on data sovereignty in 2027 for the property sector.")], TOPICS["sovereignty"]) == []
    assert len(leads_from([post("We want a self-hosted LLM so our client files stay on our own servers.")], TOPICS["sovereignty"])) == 1


def test_one_person_with_two_posts_is_one_lead_with_the_newer_post():
    records = [
        post("Anyone using AI agents for invoicing? question one", when="2026-11-01T10:00:00.000Z", post_id="1"),
        post("Anyone using AI agents for invoicing? question two", when="2026-12-01T10:00:00.000Z", post_id="2"),
    ]
    [lead] = leads_from(records, TOPICS["agents"])
    assert lead["post_text"] == "Anyone using AI agents for invoicing? question two"


def test_the_actor_reads_three_months_of_posts_newest_first():
    asked = actor_input(TOPICS["agents"])
    assert asked["searchQueries"] == list(TOPICS["agents"].queries)
    assert asked["postedLimit"] == "3months"
    assert asked["sortBy"] == "date"
    assert asked["maxPosts"] == 100
    assert "scrapeComments" not in asked


def test_comments_are_read_under_the_most_relevant_posts_and_cost_more():
    asked = actor_input(TOPICS["comments"])
    assert asked["sortBy"] == "relevance" and asked["scrapeComments"] is True and asked["maxComments"] > 0
    assert estimated_cost([TOPICS["comments"]]) > estimated_cost([TOPICS["sovereignty"]])


def test_a_lead_keeps_nothing_about_who_they_are():
    columns = set(LinkedInLead.model_fields)
    assert not columns & {"religion", "ethnicity", "gender", "age"}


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
    response = client.post("/api/linkedin/searches", json={"topics": ["agents"]})
    assert response.status_code == 409
    assert "Apify token" in response.json()["detail"]


def test_a_search_saves_leads_and_a_second_one_counts_them_again(app, client, session):
    found_by(app, {"AI agents for my business": [post(ASKS)]})
    assert client.post("/api/linkedin/searches", json={"topics": ["agents"]}).status_code == 202
    searches = client.get("/api/linkedin/searches").json()
    assert searches[0]["status"] == "completed" and searches[0]["total"] == 1
    assert "Apify read 1 post, about $0.00: 1 lead and 0 possible partners kept." in searches[0]["note"]
    board = client.get("/api/linkedin/leads").json()
    [lead] = board["leads"]
    assert lead["topic"] == "agents" and lead["seen"] == 1 and lead["status"] == "new"
    assert lead["reason"] == TOPICS["agents"].reason and lead["pitch"] == TOPICS["agents"].pitch

    client.patch(f"/api/linkedin/leads/{lead['id']}", json={"status": "contacted"})
    client.post("/api/linkedin/searches", json={"topics": ["agents"]})
    [again] = client.get("/api/linkedin/leads").json()["leads"]
    assert again["seen"] == 2 and again["status"] == "contacted"


def test_one_person_found_by_two_queries_is_kept_and_counted_once(app, client):
    found_by(app, {"AI agents for my business": [post(ASKS)], "automate my work with AI": [post(ASKS)]})
    client.post("/api/linkedin/searches", json={"topics": ["agents"]})
    note = client.get("/api/linkedin/searches").json()[0]["note"]
    assert "Apify read 2 posts, about $0.00: 1 lead and 0 possible partners kept." in note
    [lead] = client.get("/api/linkedin/leads").json()["leads"]
    assert lead["seen"] == 1


def test_the_board_counts_every_stage_and_refuses_an_unknown_one(app, client):
    found_by(app, {"AI agents for my business": [post(ASKS)]})
    client.post("/api/linkedin/searches", json={"topics": ["agents"]})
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
    client.post("/api/linkedin/searches", json={"topics": ["agents", "tools"]})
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


def test_automation_builders_are_kept_as_partners_where_that_helps_and_never_as_leads():
    """They post about these tools for work: a possible partner, not someone to sell an agent to."""
    records = [
        post("Zapier pricing got too expensive for my clients, so we are switching them to n8n.", headline="Automation Consultant | n8n expert", ident="a"),
        post("Make.com keeps failing on big scenarios, any alternative you recommend?", headline="Founder, AI Agency", ident="c"),
    ]
    assert {lead["kind"] for lead in leads_from(records, TOPICS["tools"])} == {"partner"}
    assert len(leads_from(records, TOPICS["tools"])) == 2
    shipped = post("Just shipped a new Zapier workflow for a client today.", headline="Automation Consultant", ident="g")
    assert leads_from([shipped], TOPICS["tools"]) == []  # a tools post with no trouble in it is every builder's
    sovereign = post("We want a self-hosted LLM so our client files stay on our own servers.", headline="AI Automation Agency", ident="b")
    assert leads_from([sovereign], TOPICS["sovereignty"]) == []  # no partners from sovereignty


def test_only_posts_in_english_are_kept():
    french = post("Comment utiliser des agents IA pour automatiser mon travail? Je cherche une solution sans code pour mon équipe, merci.")
    assert leads_from([french], TOPICS["agents"]) == []


def test_a_manual_chore_alone_is_not_enough_to_be_repetitive_work_to_automate():
    """A coffee grinder ad that says manual is not about work to hand to an agent."""
    assert leads_from([post("Manual coffee grinders make the best espresso, a gift for your whole team.")], TOPICS["repetitive"]) == []
    assert len(leads_from([post("I spend hours on manual data entry every week, is there an AI tool for this?")], TOPICS["repetitive"])) == 1


def test_recheck_sets_aside_or_moves_to_partners_only_leads_still_in_found(session):
    from issue_radar.linkedin import recheck

    def add(name, headline, text=ASKS, status="new", topic="agents"):
        session.add(LinkedInLead(key=name, name=name, headline=headline, profile_url=f"https://x/{name}", topic=topic, post_text=text, status=status))

    add("keep", "Teacher")
    add("builder", "Automation Consultant")
    add("marketer", "SEO Specialist")
    add("moved", "Automation Consultant", status="interested")
    add("aside", "Automation Consultant", status="not_for_us")
    session.commit()
    assert recheck(session) == {"set_aside": 1, "partners": 1, "back": 0}
    rows = {lead.name: (lead.kind, lead.status) for lead in session.exec(select(LinkedInLead)).all()}
    assert rows == {
        "keep": ("lead", "new"), "builder": ("partner", "new"), "marketer": ("lead", "not_for_us"),
        "moved": ("lead", "interested"), "aside": ("lead", "not_for_us"),
    }
    assert recheck(session, include_set_aside=True)["partners"] == 1  # the builder set aside before partners existed


def test_posts_in_other_scripts_are_not_english():
    arabic = post(
        "أريد أن أستخدم وكلاء الذكاء الاصطناعي في عملي اليومي لأن التقارير الأسبوعية تأخذ وقتا طويلا جدا من فريقي "
        "وأبحث عن طريقة سهلة بدون برمجة لكي أنجز هذه المهام بسرعة أكبر هذا الشهر AI agent my team"
    )
    assert leads_from([arabic], TOPICS["agents"]) == []


def test_marketers_writing_about_ai_agents_are_not_leads():
    seo = post("Want AI agents to automate your content every week? My team ranks you on Google.", headline="SEO Specialist | Content Marketing")
    assert leads_from([seo], TOPICS["agents"]) == []


def comment(text, post_id, name="Rana Ali", ident="ranaali", position="Teacher", author=False):
    return {
        "type": "comment", "id": f"c{ident}", "commentary": text, "createdAt": "2026-12-02T10:00:00.000Z", "postId": post_id,
        "actor": {"name": name, "linkedinUrl": f"https://www.linkedin.com/in/{ident}?x=1", "position": position, "author": author},
    }


def test_people_commenting_under_an_ai_agents_post_are_leads_with_their_comment():
    parent = post("Five ways AI agents change how small teams work.", ident="creator", post_id="p1")
    records = [
        parent,
        comment("Does this work with our CRM and shared inbox too?", "p1"),
        comment("Thanks!", "p1", ident="short"),
        comment("Good question, I will answer in my next post.", "p1", ident="creator", author=True),
        comment("We build AI agents for clients, happy to chat about it.", "p1", ident="adv", position="AI Automation Agency"),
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
    found_by(app, {"n8n": [
        post("n8n pricing went up again: three alternatives for your clients.", headline="n8n expert | Workflow automation", ident="builder"),
        post("Zapier got too expensive for my small practice, any alternative?", headline="Nurse", ident="nurse"),
    ]})
    client.post("/api/linkedin/searches", json={"topics": ["tools"]})
    leads = client.get("/api/linkedin/leads").json()
    partners = client.get("/api/linkedin/leads?kind=partner").json()
    assert [lead["headline"] for lead in leads["leads"]] == ["Nurse"]
    assert [lead["headline"] for lead in partners["leads"]] == ["n8n expert | Workflow automation"]
    assert "partner" in partners["leads"][0]["reason"].lower() and "agencies" in partners["leads"][0]["pitch"]
    assert leads["kinds"] == {"lead": 1, "partner": 1, "starter": 0}
    assert "n8n expert" in client.get("/api/linkedin/leads.csv?kind=partner").text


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
        return httpx.Response(200, json=[post(ASKS)])

    fetch = apify_fetch("apify_api_test", httpx.Client(transport=httpx.MockTransport(answer)), pause=lambda _s: None)
    assert len(fetch(actor_input(TOPICS["agents"]))) == 1
    assert [path for _, path, _ in seen] == ["/v2/acts/harvestapi~linkedin-post-search/runs", "/v2/actor-runs/r1", "/v2/datasets/d1/items"]
    assert {auth for _, _, auth in seen} == {"Bearer apify_api_test"}


def test_a_refused_run_says_the_monthly_credit_is_likely_used_up():
    import httpx

    from issue_radar.agents.apify_reddit import ApifyError
    from issue_radar.linkedin import apify_fetch

    fetch = apify_fetch("apify_api_test", httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(403, json={}))))
    with pytest.raises(ApifyError, match="monthly credit"):
        fetch(actor_input(TOPICS["agents"]))


def liker(post_id, name="Rana Ali", ident="ACoAArana", position="Product manager at Acme"):
    return {"id": f"r{ident}", "reactionType": "LIKE", "postId": post_id,
            "actor": {"id": ident, "name": name, "linkedinUrl": f"https://www.linkedin.com/in/{ident}", "position": position}}


def page_post(text, post_id, likers, page="zapier"):
    record = post(text, name="Zapier", ident=page, kind="company", post_id=post_id)
    record["reactions"] = likers
    return record


def test_the_likes_topic_reads_automation_platform_pages_with_their_likes():
    from issue_radar.linkedin import COMPANY_ACTOR, actor_name

    asked = actor_input(TOPICS["likes"])
    assert "https://www.linkedin.com/company/n8n" in asked["targetUrls"] and "https://www.linkedin.com/company/zapier" in asked["targetUrls"]
    assert asked["scrapeReactions"] is True and asked["maxReactions"] > 0 and asked["maxPosts"] > 0
    assert actor_name(asked) == COMPANY_ACTOR and actor_name(actor_input(TOPICS["agents"])) != COMPANY_ACTOR


def test_people_who_liked_an_ai_agents_post_from_a_page_are_leads():
    records = [
        page_post("How teams automate their weekly reports with AI agents.", "p1", [
            liker("p1"),
            liker("p1", name="Ana Builder", ident="ACoAAadv", position="Automation Consultant"),
            liker("p1", name="Zapier Staff", ident="ACoAAstaff", position="Solutions Engineer at Zapier"),
        ]),
        page_post("We're hiring a designer in London!", "p2", [liker("p2", name="Job Seeker", ident="ACoAAjob")]),
    ]
    people = {person["name"]: person for person in leads_from(records, TOPICS["likes"])}
    assert set(people) == {"Rana Ali", "Ana Builder"}  # not the hiring post, not the competitor's staff
    assert people["Rana Ali"]["kind"] == "lead" and people["Ana Builder"]["kind"] == "partner"
    assert people["Rana Ali"]["post_text"].startswith("How teams automate")  # the post they liked
    assert people["Rana Ali"]["profile_url"] == "https://www.linkedin.com/in/ACoAArana"


def test_likes_pushed_as_records_of_their_own_count_too():
    parent = page_post("AI agents for your weekly reports, explained.", "p3", [])
    del parent["reactions"]
    rows = leads_from([parent, {**liker("p3"), "type": "reaction"}], TOPICS["likes"])
    assert [row["name"] for row in rows] == ["Rana Ali"]


def test_the_starter_pack_posts_keep_independent_experts_as_starter_prospects():
    records = [
        post("As a freelance consultant I want AI to draft my client reports.", headline="Independent consultant | Strategy", ident="ind"),
        post("Fractional CFO here: which AI agent do you use for my clients' month-end close?", headline="Fractional CFO", ident="cfo"),
        post("As a freelance consultant I want AI to draft my client reports.", headline="Finance Director at Acme", ident="emp"),
        post("As a freelance consultant I want AI to draft my client reports.", headline="AI Automation Agency", ident="agency"),
        post("As a freelance consultant I spend my evenings on spreadsheets.", headline="Independent consultant", ident="noai"),
    ]
    people = {person["profile_url"].rsplit("/", 1)[1]: person for person in leads_from(records, TOPICS["starter_posts"])}
    assert set(people) == {"ind", "cfo"}  # an employee is no independent expert, an agency is no Starter Pack member
    assert {person["kind"] for person in people.values()} == {"starter"}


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

    session.add(LinkedInSearch(topics="agents", status="completed"))
    session.commit()
    assert client.post("/api/agents/linkedin/run").status_code == 202  # within the limit: it starts


def test_with_no_search_before_the_agents_page_picks_the_topics_that_fit(app, client, session):
    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: (lambda *args, **kwargs: [])
    assert client.post("/api/agents/linkedin/run").status_code == 202
    chosen = client.get("/api/linkedin/searches").json()[0]["topics"]
    assert chosen and estimated_cost([TOPICS[key] for key in chosen]) <= 5.0
    assert not any(TOPICS[key].starter for key in chosen)  # the Starter Pack finder runs its own


def test_a_restart_stops_a_linkedin_search_it_cut_off_so_the_next_one_can_start(app, client, session):
    from issue_radar.db import close_interrupted_runs
    from issue_radar.models import LinkedInSearch

    session.add(LinkedInSearch(topics="agents", status="running"))
    session.commit()
    close_interrupted_runs(app.state.engine)
    session.expire_all()
    cut = session.exec(select(LinkedInSearch)).one()
    assert cut.status == "stopped" and "restarted" in cut.error and cut.finished_at is not None
    update(session, {"apify_api_token": "apify_api_test"})
    app.state.linkedin_fetch = lambda _session: (lambda *args, **kwargs: [])
    assert client.post("/api/linkedin/searches", json={"topics": ["agents"]}).status_code == 202


def test_a_limit_below_every_topic_starts_nothing_from_the_agents_page(app, client, session):
    update(session, {"apify_api_token": "apify_api_test", "linkedin_budget": 0.5})
    app.state.linkedin_fetch = lambda _session: (lambda *args, **kwargs: [])
    cheapest = min(estimated_cost([topic]) for topic in TOPICS.values() if not topic.people)  # the agents page leaves those out
    if cheapest <= 0.5:
        pytest.skip("a topic fits under the lowest limit")
    refused = client.post("/api/agents/linkedin/run")
    assert refused.status_code == 409 and "limit" in refused.json()["detail"]
    assert client.get("/api/linkedin/searches").json() == []
