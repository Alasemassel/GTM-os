from issue_radar.board import create_inbox_issue

NOTE = {"who": "Sara, ops manager", "date": "2026-12-01", "said": "My zap sat failing for six days.", "pain": 4}


def test_issue_detail_includes_notes_and_counter(client, session):
    issue = create_inbox_issue(session, "Runs fail after 5+ steps", "Reliability")
    client.post(f"/api/issues/{issue.id}/notes", json=NOTE)
    detail = client.get(f"/api/issues/{issue.id}").json()
    assert detail["note_count"] == 1
    assert detail["notes_needed"] == 5
    assert detail["notes"][0]["who"] == "Sara, ops manager"


def test_add_note_validates_fields(client, session):
    issue = create_inbox_issue(session, "Pricing", "Pricing")
    assert client.post(f"/api/issues/{issue.id}/notes", json={**NOTE, "who": "  "}).status_code == 422
    assert client.post(f"/api/issues/{issue.id}/notes", json={**NOTE, "said": ""}).status_code == 422
    assert client.post(f"/api/issues/{issue.id}/notes", json={**NOTE, "pain": 9}).status_code == 422
    assert client.post("/api/issues/999/notes", json=NOTE).status_code == 404


def test_delete_note_lowers_the_counter(client, session):
    issue = create_inbox_issue(session, "Pricing", "Pricing")
    note_id = client.post(f"/api/issues/{issue.id}/notes", json=NOTE).json()["id"]
    assert client.delete(f"/api/notes/{note_id}").status_code == 204
    assert client.get(f"/api/issues/{issue.id}").json()["note_count"] == 0
    assert client.delete(f"/api/notes/{note_id}").status_code == 404


def test_validated_opens_only_at_the_threshold(client, session):
    issue = create_inbox_issue(session, "Pricing", "Pricing")
    client.patch(f"/api/issues/{issue.id}", json={"column": "focus"})
    for _ in range(4):
        client.post(f"/api/issues/{issue.id}/notes", json=NOTE)
    assert client.patch(f"/api/issues/{issue.id}", json={"column": "validated"}).status_code == 422
    client.post(f"/api/issues/{issue.id}/notes", json=NOTE)
    assert client.patch(f"/api/issues/{issue.id}", json={"column": "validated"}).status_code == 200
