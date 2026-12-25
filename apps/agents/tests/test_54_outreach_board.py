"""The outreach board: every organization in a stage from Found to Partner, what field it is in, and why it is worth
reaching out to."""

import pytest

from issue_radar.models import OutreachOrg
from issue_radar.outreach import STATUSES, field_of, reason_for


def add(session, **values):
    org = OutreachOrg(**{"kind": "network", "key": values["name"], "state": "IL", "url": "https://x.org", "fit": 4, **values})
    session.add(org)
    session.commit()
    session.refresh(org)
    return org


def test_the_stages_run_from_found_to_partner():
    assert STATUSES == ("new", "interested", "contacted", "talking", "partner", "not_for_us")


@pytest.mark.parametrize(
    "school, field",
    [
        ("law", "law"),
        ("medicine", "health"),
        ("medicine and health care", "health"),
        ("nursing", "health"),
        ("business owners", "business"),
        ("business, finance, law, engineering", "several"),
        ("multiple professions", "several"),
        ("engineering", "tech"),
        ("accounting and finance", "finance"),
        ("architecture", "other"),
    ],
)
def test_a_network_is_sorted_into_its_field(school, field):
    assert field_of("network", school) == field


def test_only_networks_have_a_field():
    assert field_of("msa", "UCLA") == "" and field_of("mosque", "Rice University") == ""


def test_every_network_field_and_every_kind_says_why_it_is_worth_reaching_out():
    for school in ["law", "medicine", "business owners", "multiple professions", "engineering", "finance"]:
        assert "401(k)" in reason_for("network", school)
    assert "401(k)" in reason_for("msa", "UCLA") and "401(k)" in reason_for("mosque", "")


def test_the_board_gets_every_stage_with_the_field_and_the_reason(client, session):
    add(session, name="Muslim Bar Association of Chicago", school="law", status="talking")
    add(session, name="Chicago Muslim Medical Alliance", school="medicine", status="not_for_us")
    listed = client.get("/api/outreach/network/orgs").json()
    by_name = {org["name"]: org for org in listed["orgs"]}
    assert set(by_name) == {"Muslim Bar Association of Chicago", "Chicago Muslim Medical Alliance"}
    bar = by_name["Muslim Bar Association of Chicago"]
    assert (bar["status"], bar["field"]) == ("talking", "law") and "401(k)" in bar["reason"]
    assert listed["counts"] == {"new": 0, "interested": 0, "contacted": 0, "talking": 1, "partner": 0, "not_for_us": 1}


def test_moving_a_network_along_the_board(client, session):
    org = add(session, name="Illinois Muslim Chamber of Commerce", school="business owners")
    for stage in ["interested", "contacted", "talking", "partner"]:
        assert client.patch(f"/api/outreach/network/orgs/{org.id}", json={"status": stage}).json()["status"] == stage
    assert client.patch(f"/api/outreach/network/orgs/{org.id}", json={"status": "signed"}).status_code == 422


def test_the_export_still_leaves_out_what_is_not_for_us(client, session):
    add(session, name="Kept", school="law")
    add(session, name="Ruled out", school="law", status="not_for_us")
    rows = client.get("/api/outreach/network/orgs.csv").text
    assert "Kept" in rows and "Ruled out" not in rows
