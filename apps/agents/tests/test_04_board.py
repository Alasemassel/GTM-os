from issue_radar.models import InterviewNote, Issue


def make_issue(session, **fields):
    issue = Issue(title="Runs fail after 5+ steps", theme="Reliability", **fields)
    session.add(issue)
    session.commit()
    session.refresh(issue)
    return issue


def add_notes(session, issue_id, count):
    for index in range(count):
        session.add(InterviewNote(issue_id=issue_id, who=f"Person {index}", date="2026-12-01", said="It hurt.", pain=3))
    session.commit()


def test_new_issues_start_in_inbox(client, session):
    issue = make_issue(session)
    assert client.get("/api/issues").json()[0]["column"] == "inbox"
    assert issue.column == "inbox"


def test_focus_needs_nothing_written(client, session):
    issue = make_issue(session)
    moved = client.patch(f"/api/issues/{issue.id}", json={"column": "focus"})
    assert moved.status_code == 200
    assert moved.json()["column"] == "focus"
    assert "hypothesis" not in moved.json()


def test_validated_needs_five_notes_by_default(client, session):
    issue = make_issue(session, column="focus")
    add_notes(session, issue.id, 4)
    refused = client.patch(f"/api/issues/{issue.id}", json={"column": "validated"})
    assert refused.status_code == 422
    assert "4 of 5" in refused.json()["detail"]
    add_notes(session, issue.id, 1)
    assert client.patch(f"/api/issues/{issue.id}", json={"column": "validated"}).status_code == 200


def test_validated_follows_the_saved_threshold(client, session):
    client.put("/api/settings", json={"interview_threshold": 2})
    issue = make_issue(session, column="focus")
    add_notes(session, issue.id, 2)
    assert client.patch(f"/api/issues/{issue.id}", json={"column": "validated"}).status_code == 200


def test_side_lanes_and_later_columns_need_no_gate(client, session):
    issue = make_issue(session)
    assert client.patch(f"/api/issues/{issue.id}", json={"column": "dismissed"}).status_code == 200
    assert client.patch(f"/api/issues/{issue.id}", json={"column": "competitor_solved"}).status_code == 200


def test_unknown_column_is_rejected(client, session):
    issue = make_issue(session)
    assert client.patch(f"/api/issues/{issue.id}", json={"column": "doing"}).status_code == 422


def test_moved_card_goes_to_the_end_of_its_column(client, session):
    first = make_issue(session)
    second = make_issue(session)
    client.patch(f"/api/issues/{first.id}", json={"column": "dismissed"})
    client.patch(f"/api/issues/{second.id}", json={"column": "dismissed"})
    dismissed = client.get("/api/issues", params={"column": "dismissed"}).json()
    assert [item["id"] for item in dismissed] == [first.id, second.id]


def test_the_agent_helper_only_creates_inbox_cards(session):
    from issue_radar.board import create_inbox_issue

    issue = create_inbox_issue(session, title="Fees are unclear", theme="Pricing")
    assert issue.column == "inbox"
    import inspect
    assert "column" not in inspect.signature(create_inbox_issue).parameters


def test_missing_issue_is_404(client):
    assert client.patch("/api/issues/999", json={"column": "dismissed"}).status_code == 404
