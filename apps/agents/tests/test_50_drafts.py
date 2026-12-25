"""Every item an agent finds can become a draft: a blog post, video script or LinkedIn post from a content idea, a brief
from an issue, an email to a Starter Pack organization, a plan for an event. One AI call writes it; you edit it after."""

import json
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.agents.fake import FakeAgent
from issue_radar.main import create_app
from issue_radar.models import Complaint, Conference, ContentQuestion, InterviewNote, Issue, OutreachOrg, TrackedApp

VIDEO = {
    "title": "Can an AI agent do my invoicing?",
    "summary": "What an agent can take off a finance team's plate.",
    "rows": [
        {"seconds": 5, "voiceover": "Can an AI agent do your invoicing?", "on_screen": "Invoices on autopilot?", "animation": "A stack of invoices shuffles"},
        {"seconds": 55.4, "voiceover": "It depends on the steps you teach it.", "on_screen": "Teach the steps", "animation": "A checklist fills in"},
        {"voiceover": "", "animation": ""},
    ],
}


@pytest.fixture()
def agent() -> FakeAgent:
    return FakeAgent({})


@pytest.fixture()
def client(agent):
    app = create_app(database_url="sqlite://", agent_factory=lambda _session: agent)
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        test_client.app_state = app.state
        yield test_client


def add(client, *rows):
    with Session(client.app_state.engine) as session:
        session.add_all(rows)
        session.commit()
        for row in rows:
            session.refresh(row)
        return [row.id for row in rows]


def question() -> ContentQuestion:
    return ContentQuestion(key="k", question="Can an AI agent do my invoicing?", angle="Explain what to teach it.", audience="Department leaders", topic="automation", url="https://reddit.com/r/x")


def test_a_content_idea_becomes_a_timed_video_script(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = "Here it is:\n" + json.dumps(VIDEO)
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video", "length": 60}).json()
    assert draft["title"] == "Can an AI agent do my invoicing?" and draft["length"] == 60
    assert [row["seconds"] for row in draft["rows"]] == [5, 55]  # whole seconds; the empty scene is dropped
    assert draft["rows"][0]["animation"] == "A stack of invoices shuffles"
    assert "60 seconds" in agent.prompts[-1] and "Can an AI agent do my invoicing?" in agent.prompts[-1]
    assert client.get("/api/content/questions").json()["questions"][0]["status"] == "saved"  # written up: no longer new


def test_a_blog_post_has_a_visual_next_to_each_section(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps({"title": "Invoices without the busywork", "rows": [{"heading": "Start", "text": "List the steps.", "visual": "A chart of steps"}]})
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "blog", "length": 50}).json()
    assert draft["rows"] == [{"heading": "Start", "text": "List the steps.", "visual": "A chart of steps"}]
    assert draft["length"] == 300  # the shortest post
    assert "About 300 words" in agent.prompts[-1]


def test_a_reply_that_is_not_a_table_is_refused_not_saved(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = "Sorry, I can't."
    response = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video"})
    assert response.status_code == 502
    assert client.get("/api/drafts").json() == []


def test_an_issue_brief_never_sends_who_wrote_or_said_anything(client, agent):
    app_id, issue_id = add(client, TrackedApp(name="Zapier", name_key="zapier"), Issue(title="Runs fail silently"))
    add(
        client,
        Complaint(app_id=app_id, source="reddit", author_handle="u/secret_handle", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), text="My zap failed for 9 days and nobody told me", content_hash="a", issue_id=issue_id),
        InterviewNote(issue_id=issue_id, who="Claire Martin", date="2026-12-02", said="I found out from a customer", pain=5),
    )
    agent.digest_reply = "## The problem\nRuns fail silently."
    draft = client.post("/api/drafts", json={"kind": "issue", "item_id": issue_id, "format": "brief"}).json()
    assert draft["text"].startswith("## The problem") and draft["title"] == "Brief: Runs fail silently"
    prompt = agent.prompts[-1]
    assert "My zap failed for 9 days" in prompt and "I found out from a customer" in prompt and "reddit (1)" in prompt
    assert "Hyko's product team" in prompt and "Smallest Hyko feature to try" in prompt
    assert "secret_handle" not in prompt and "Claire" not in prompt


def test_emails_and_event_plans_and_editing(client, agent):
    org_id, event_id = add(
        client,
        OutreachOrg(kind="starter", key="s", name="Paris Freelance Collective", school="freelance network", city="Paris", state="FR", url="https://freelance.example"),
        Conference(key="c", name="AI Agents Summit", start_date=date(2027, 3, 4), country="France", url="https://x.com"),
    )
    agent.digest_reply = "```markdown\nSubject: A free workshop on AI agents\n\nHello Paris Freelance Collective team\n```"
    email = client.post("/api/drafts", json={"kind": "outreach", "item_id": org_id, "format": "email"}).json()
    assert email["text"].startswith("Subject:") and email["title"] == "Email to Paris Freelance Collective"
    prompt = agent.prompts[-1]
    assert "Paris, FR" in prompt and "an organization that gathers independent experts" in prompt
    assert "hyko.ai/starter-pack" in prompt and '"[Your name], Hyko"' in prompt
    assert client.get(f"/api/drafts/{email['id']}").json()["item"]["section"] == "Starter Pack"
    agent.digest_reply = "## Why go\nMeet partners."
    plan = client.post("/api/drafts", json={"kind": "conference", "item_id": event_id, "format": "plan"}).json()
    assert plan["title"] == "Plan for AI Agents Summit" and "2027-03-04" in agent.prompts[-1]

    edited = client.patch(f"/api/drafts/{email['id']}", json={"text": "Subject: Hi\n\nShorter."}).json()
    assert edited["text"] == "Subject: Hi\n\nShorter."
    assert [draft["id"] for draft in client.get("/api/drafts", params={"kind": "outreach", "item_id": org_id}).json()] == [email["id"]]
    assert client.delete(f"/api/drafts/{plan['id']}").status_code == 204
    assert client.get("/api/drafts", params={"kind": "conference"}).json() == []


def test_a_video_scene_edit_keeps_whole_seconds(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps(VIDEO)
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video"}).json()
    rows = [{**draft["rows"][0], "seconds": "8"}, draft["rows"][1]]
    edited = client.patch(f"/api/drafts/{draft['id']}", json={"rows": rows, "length": 90}).json()
    assert [row["seconds"] for row in edited["rows"]] == [8, 55] and edited["length"] == 90


def test_wrong_items_and_formats_are_refused(client):
    assert client.post("/api/drafts", json={"kind": "issue", "item_id": 99, "format": "brief"}).status_code == 404
    assert client.post("/api/drafts", json={"kind": "issue", "item_id": 1, "format": "video"}).status_code == 422
    assert client.post("/api/drafts", json={"kind": "issue", "item_id": 1, "format": "post"}).status_code == 422
    assert client.post("/api/drafts", json={"kind": "content", "item_id": 1, "format": "tweet"}).status_code == 422


def test_one_scene_is_rewritten_with_its_neighbours_in_view(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps(VIDEO)
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video"}).json()
    agent.digest_reply = json.dumps({"seconds": 5, "voiceover": "Invoices by hand? Not anymore.", "on_screen": "By hand?", "animation": "A question mark pops"})
    rows = [{**draft["rows"][0], "voiceover": "An edit not saved yet"}, draft["rows"][1]]
    rewritten = client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 0, "instruction": "Punchier hook", "rows": rows}).json()
    assert rewritten["row"]["voiceover"] == "Invoices by hand? Not anymore."
    prompt = agent.prompts[-1]
    assert "Punchier hook" in prompt and "An edit not saved yet" in prompt and "It depends on the steps you teach it." in prompt
    assert "about 12 words" in prompt  # 5 seconds of calm voiceover
    assert client.get(f"/api/drafts/{draft['id']}").json()["rows"][0]["voiceover"] == "Can an AI agent do your invoicing?"  # nothing saved
    assert client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 9, "rows": rows}).status_code == 422


def test_a_draft_moves_through_stages_and_says_where_it_came_from(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps(VIDEO)
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video"}).json()
    assert draft["stage"] == "draft"
    assert client.patch(f"/api/drafts/{draft['id']}", json={"stage": "ready"}).json()["stage"] == "ready"
    assert client.patch(f"/api/drafts/{draft['id']}", json={"stage": "lost"}).status_code == 422
    item = client.get(f"/api/drafts/{draft['id']}").json()["item"]
    assert item["label"] == "Can an AI agent do my invoicing?" and item["detail"] == "Department leaders · Automating work by department"


def test_a_rewrite_reads_the_part_the_editor_pointed_at_even_with_blank_ones_before_it(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps(VIDEO)
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video"}).json()
    agent.digest_reply = json.dumps({"seconds": 5, "voiceover": "New", "on_screen": "", "animation": "x"})
    blank = {"seconds": 5, "voiceover": "", "on_screen": "", "animation": ""}
    rows = [draft["rows"][0], blank, draft["rows"][1]]
    assert client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 2, "instruction": "Shorter", "rows": rows}).status_code == 200
    to_rewrite = next(line for line in agent.prompts[-1].splitlines() if line.startswith("The scene to rewrite:"))
    assert draft["rows"][1]["voiceover"] in to_rewrite
    assert client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 1, "instruction": "Shorter", "rows": rows}).status_code == 422  # a blank scene has nothing to rewrite


def test_a_section_with_only_a_heading_is_kept(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps({"title": "Invoices without the busywork", "rows": [{"heading": "Start", "text": "List the steps.", "visual": "A chart"}]})
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "blog"}).json()
    rows = [*draft["rows"], {"heading": "Next: approvals", "text": "", "visual": ""}]
    edited = client.patch(f"/api/drafts/{draft['id']}", json={"rows": rows}).json()
    assert edited["rows"][-1]["heading"] == "Next: approvals"


def test_a_section_with_only_a_visual_is_kept_and_reopens(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps({"title": "Invoices without the busywork", "rows": [{"heading": "Start", "text": "List the steps.", "visual": "A chart"}]})
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "blog"}).json()
    rows = [*draft["rows"], {"heading": "", "text": "", "visual": "A map of the workflow"}]
    client.patch(f"/api/drafts/{draft['id']}", json={"rows": rows})
    assert client.get(f"/api/drafts/{draft['id']}").json()["rows"][-1]["visual"] == "A map of the workflow"


def test_a_rewrite_past_a_heading_only_section_reads_the_one_pointed_at(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps({"title": "Invoices without the busywork", "rows": [{"heading": "Start", "text": "List the steps.", "visual": "A chart"}]})
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "blog"}).json()
    agent.digest_reply = json.dumps({"heading": "Checks", "text": "Checks add up.", "visual": "A bar chart"})
    rows = [draft["rows"][0], {"heading": "Next: risks", "text": "", "visual": ""}, {"heading": "Checks", "text": "Then the checks.", "visual": ""}]
    assert client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 2, "instruction": "Shorter", "rows": rows}).status_code == 200
    to_rewrite = next(line for line in agent.prompts[-1].splitlines() if line.startswith("The section to rewrite:"))
    assert "Then the checks." in to_rewrite


def test_an_unannounced_date_is_never_shown_as_exact():
    from datetime import date

    from issue_radar.drafts import event_when
    from issue_radar.models import Conference

    assert event_when(Conference(name="Expo", start_date=date(2027, 1, 1), date_known="year")) == "2027 (dates not announced)"
    assert event_when(Conference(name="Expo", start_date=date(2027, 3, 1), date_known="month")) == "March 2027 (exact days not announced)"
    assert event_when(Conference(name="Expo", start_date=date(2027, 3, 4), end_date=date(2027, 3, 5))) == "2027-03-04 to 2027-03-05"


def test_a_content_idea_becomes_a_plain_text_linkedin_post(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = "```\nStill matching invoices by hand?\n\nHere is what one finance team taught an agent.\n```"
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "post"}).json()
    assert draft["format"] == "post" and draft["length"] == 200  # the default
    assert draft["title"] == "Can an AI agent do my invoicing?"
    assert draft["text"] == "Still matching invoices by hand?\n\nHere is what one finance team taught an agent."  # plain text, no fence
    assert draft["rows"] == []
    prompt = agent.prompts[-1]
    assert "LinkedIn post" in prompt and "About 200 words" in prompt and "plain text" in prompt
    assert "Can an AI agent do my invoicing?" in prompt and "Department leaders" in prompt
    assert "Automating work by department" in prompt and "Hyko.ai" in prompt
    assert client.get("/api/content/questions").json()["questions"][0]["status"] == "saved"


@pytest.mark.parametrize(("asked", "kept"), [(20, 60), (60, 60), (350, 350), (500, 500), (900, 500)])
def test_a_linkedin_posts_length_stays_between_60_and_500_words(client, agent, asked, kept):
    (question_id,) = add(client, question())
    agent.digest_reply = "A short post."
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "post", "length": asked}).json()
    assert draft["length"] == kept and f"About {kept} words" in agent.prompts[-1]
    assert client.patch(f"/api/drafts/{draft['id']}", json={"length": 5000}).json()["length"] == 500


def test_an_empty_post_is_refused_not_saved(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = "  "
    assert client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "post"}).status_code == 502
    assert client.get("/api/drafts").json() == []


def test_a_post_has_no_parts_to_rewrite(client, agent):
    (question_id,) = add(client, question())
    agent.digest_reply = "A short post."
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "post"}).json()
    rows = [{"heading": "x", "text": "y", "visual": ""}]
    assert client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 0, "rows": rows}).status_code == 422
