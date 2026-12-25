"""About Hyko: the stage and the team's facts reach every writer, so a script never claims what Hyko doesn't do."""

import json

from issue_radar.knowledge import ABOUT, DOES, DOESNT, app_rules, facts
from issue_radar.settings import Settings
from test_50_drafts import VIDEO, add, agent, client, question  # noqa: F401  (fixtures)

CERTIFICATION = "Hyko holds no certification you may name (no SOC 2, ISO 27001, HDS or similar)"


def test_with_nothing_written_the_published_facts_are_used():
    rules = app_rules(Settings())
    assert rules.startswith(ABOUT)
    assert "Hyko is live" in rules and "start free or book a demo at hyko.ai." in rules  # launched by default
    assert "claim nothing beyond it" in rules
    assert all(f"- {fact}" in rules for fact in DOES)  # the Hyko DOES list stands in for the team's own
    assert all(f"- {fact}" in rules for fact in DOESNT)
    assert f"- {CERTIFICATION}" in rules


def test_facts_are_one_per_line_without_bullets():
    assert facts("- Learning mode\n\n• Hyko Browser\n  * Self-hosting  ") == ["Learning mode", "Hyko Browser", "Self-hosting"]


def test_the_teams_own_list_replaces_the_published_one_but_the_certification_line_stays():
    rules = app_rules(Settings(app_does="Learning mode\nHyko Brain", app_doesnt="Mobile app\nVoice calls", app_link="https://hyko.ai/start"))
    assert "- Learning mode" in rules and "- Hyko Brain" in rules and "claim nothing beyond it" in rules
    assert not any(f"- {fact}" in rules for fact in DOES)  # the team's list wins
    assert "- Mobile app" in rules and "- Voice calls" in rules and "Never say or suggest that it does" in rules
    assert f"- {CERTIFICATION}" in rules  # always there, whatever the team writes
    assert rules.index(CERTIFICATION) < rules.index("- Mobile app")
    assert "start free or book a demo at https://hyko.ai/start" in rules and "not launched" not in rules


def test_before_launch_it_speaks_in_the_future():
    rules = app_rules(Settings(app_stage="pre_launch", app_link="https://hyko.ai/waitlist"))
    assert "has not launched yet" in rules and "join the waitlist at https://hyko.ai/waitlist." in rules
    assert "Hyko is live" not in rules


def test_scripts_and_rewrites_are_written_from_about_hyko(client, agent):  # noqa: F811
    saved = client.put("/api/settings", json={"app_stage": "pre_launch", "app_does": "Learning mode", "app_doesnt": "Mobile app", "app_link": "https://hyko.ai/waitlist"})
    assert saved.status_code == 200 and saved.json()["app_does"] == "Learning mode"
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps(VIDEO)
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video"}).json()
    prompt = agent.prompts[-1]
    assert "- Learning mode" in prompt and "- Mobile app" in prompt and "join the waitlist at https://hyko.ai/waitlist" in prompt
    assert f"- {CERTIFICATION}" in prompt
    client.put("/api/settings", json={"app_stage": "launched"})
    agent.digest_reply = json.dumps(VIDEO["rows"][0])
    client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 0, "instruction": "Shorter", "rows": draft["rows"]})
    assert "Hyko is live" in agent.prompts[-1]


def test_a_bad_link_or_stage_is_refused(client):  # noqa: F811
    assert client.put("/api/settings", json={"app_link": "hyko.ai"}).status_code == 422
    assert client.put("/api/settings", json={"app_stage": "someday"}).status_code == 422
