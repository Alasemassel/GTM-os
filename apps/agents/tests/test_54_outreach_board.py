"""The outreach board: every organization in a stage from Found to Partner, what kind of organization it is, and why it
is worth reaching out to."""

import pytest

from issue_radar.models import OutreachOrg
from issue_radar.outreach import REASONS, STATUSES, field_of, reason_for


def add(session, **values):
    org = OutreachOrg(**{"kind": "starter", "key": values["name"], "state": "FR", "url": "https://x.org", "fit": 4, **values})
    session.add(org)
    session.commit()
    session.refresh(org)
    return org


def test_the_stages_run_from_found_to_partner():
    assert STATUSES == ("new", "interested", "contacted", "talking", "partner", "not_for_us")


@pytest.mark.parametrize(
    "school, field",
    [
        ("freelance network", "freelance"),
        ("collectif d'indépendants", "freelance"),
        ("independent consultants", "freelance"),
        ("professional association", "association"),
        ("ordre des experts-comptables", "association"),
        ("chamber of commerce", "association"),
        ("founder community", "community"),
        ("coworking space", "community"),
        ("consulting boutique", "boutique"),
        ("cabinet de conseil", "boutique"),
        ("software vendor", "other"),
    ],
)
def test_an_organization_is_sorted_into_its_kind(school, field):
    assert field_of("starter", school) == field


def test_an_organization_with_no_type_is_other():
    assert field_of("starter", "") == "other"


def test_every_kind_of_organization_says_why_it_is_worth_reaching_out():
    for school in ["freelance network", "professional association", "founder community", "consulting boutique", ""]:
        assert reason_for("starter", school) == REASONS[field_of("starter", school)]
    assert len(set(REASONS.values())) == len(REASONS)  # each kind has a reason of its own
    assert "Starter Pack" in reason_for("starter", "freelance network")


def test_the_board_gets_every_stage_with_the_kind_and_the_reason(client, session):
    add(session, name="Collectif des Consultants Indépendants", school="freelance network", status="talking")
    add(session, name="Ordre des Experts-Comptables Paris", school="professional association", status="not_for_us")
    listed = client.get("/api/outreach/starter/orgs").json()
    by_name = {org["name"]: org for org in listed["orgs"]}
    assert set(by_name) == {"Collectif des Consultants Indépendants", "Ordre des Experts-Comptables Paris"}
    collectif = by_name["Collectif des Consultants Indépendants"]
    assert (collectif["status"], collectif["field"]) == ("talking", "freelance") and "Starter Pack" in collectif["reason"]
    assert listed["counts"] == {"new": 0, "interested": 0, "contacted": 0, "talking": 1, "partner": 0, "not_for_us": 1}


def test_moving_an_organization_along_the_board(client, session):
    org = add(session, name="Founders Club Lyon", school="founder community")
    for stage in ["interested", "contacted", "talking", "partner"]:
        assert client.patch(f"/api/outreach/starter/orgs/{org.id}", json={"status": stage}).json()["status"] == stage
    assert client.patch(f"/api/outreach/starter/orgs/{org.id}", json={"status": "signed"}).status_code == 422
    assert client.patch("/api/outreach/starter/orgs/999", json={"status": "talking"}).status_code == 404


def test_the_export_still_leaves_out_what_is_not_for_us(client, session):
    add(session, name="Kept", school="freelance network")
    add(session, name="Ruled out", school="freelance network", status="not_for_us")
    rows = client.get("/api/outreach/starter/orgs.csv").text
    assert "Kept" in rows and "Ruled out" not in rows
