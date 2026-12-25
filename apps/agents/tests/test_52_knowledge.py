"""About Wasat: the launch stage and the team's facts reach every writer, so a script never claims what Wasat doesn't do."""

import json

from issue_radar.knowledge import app_rules, facts
from issue_radar.settings import Settings
from test_50_drafts import VIDEO, add, agent, client, question  # noqa: F401  (fixtures)


def test_with_nothing_written_no_feature_may_be_named():
    rules = app_rules(Settings())
    assert "never name a Wasat feature" in rules
    assert "has not launched yet" in rules and "join the waitlist." in rules


def test_facts_are_one_per_line_without_bullets():
    assert facts("- Shariah-screened stocks\n\n• Zakat calculator\n  * Halal ETFs  ") == ["Shariah-screened stocks", "Zakat calculator", "Halal ETFs"]


def test_launched_app_speaks_in_the_present_with_only_its_listed_features():
    rules = app_rules(
        Settings(app_stage="launched", app_does="Shariah-screened stocks\nZakat calculator", app_doesnt="Crypto\nLoans", app_link="https://wasat.com/app")
    )
    assert "is live in the US" in rules and "download Wasat at https://wasat.com/app" in rules
    assert "- Zakat calculator" in rules and "claim nothing beyond it" in rules
    assert "- Crypto" in rules and "Never say or suggest that it does" in rules
    assert "never name a Wasat feature" not in rules and "not launched" not in rules


def test_scripts_and_rewrites_are_written_from_about_wasat(client, agent):  # noqa: F811
    saved = client.put("/api/settings", json={"app_stage": "pre_launch", "app_does": "Zakat calculator", "app_doesnt": "Crypto", "app_link": "https://wasat.com/waitlist"})
    assert saved.status_code == 200 and saved.json()["app_does"] == "Zakat calculator"
    (question_id,) = add(client, question())
    agent.digest_reply = json.dumps(VIDEO)
    draft = client.post("/api/drafts", json={"kind": "content", "item_id": question_id, "format": "video"}).json()
    prompt = agent.prompts[-1]
    assert "- Zakat calculator" in prompt and "- Crypto" in prompt and "join the waitlist at https://wasat.com/waitlist" in prompt
    client.put("/api/settings", json={"app_stage": "launched"})
    agent.digest_reply = json.dumps(VIDEO["rows"][0])
    client.post(f"/api/drafts/{draft['id']}/rewrite", json={"index": 0, "instruction": "Shorter", "rows": draft["rows"]})
    assert "is live in the US" in agent.prompts[-1]


def test_a_bad_link_or_stage_is_refused(client):  # noqa: F811
    assert client.put("/api/settings", json={"app_link": "wasat.com"}).status_code == 422
    assert client.put("/api/settings", json={"app_stage": "someday"}).status_code == 422
