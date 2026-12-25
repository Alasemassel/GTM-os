"""Exports open in spreadsheets: text from the web that starts like a formula is kept as text, never run."""

import csv
import io

from fastapi.testclient import TestClient
from sqlmodel import Session

from issue_radar.main import create_app
from issue_radar.models import LinkedInLead, OutreachOrg


def rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def test_a_headline_that_looks_like_a_formula_is_exported_as_text():
    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        session.add(LinkedInLead(key="x", name="@Sam", headline='=HYPERLINK("https://evil.example","Click")',
                                 profile_url="https://linkedin.com/in/x", topic="halal"))
        session.commit()
    body = rows(TestClient(app, base_url="http://127.0.0.1").get("/api/linkedin/leads.csv").text)
    assert body[1][0] == "'@Sam"
    assert body[1][1] == '\'=HYPERLINK("https://evil.example","Click")'


def test_organization_exports_keep_formula_text_as_text_and_numbers_as_numbers():
    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        session.add(OutreachOrg(kind="msa", key="m", name="+1 MSA", state="TX", fit=4, why="-Big chapter", url="https://m.example"))
        session.commit()
    body = rows(TestClient(app, base_url="http://127.0.0.1").get("/api/outreach/msa/orgs.csv").text.lstrip("\ufeff"))
    row = dict(zip(body[0], body[1]))
    assert (row["name"], row["why"], row["fit"]) == ("'+1 MSA", "'-Big chapter", "4")
