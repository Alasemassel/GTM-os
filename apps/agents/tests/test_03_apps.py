def test_add_and_list(client):
    created = client.post("/api/apps", json={"name": "Gumloop", "aliases": ["Gumloop AI"]})
    assert created.status_code == 201
    listed = client.get("/api/apps").json()
    assert [item["name"] for item in listed] == ["Gumloop"]
    assert listed[0]["status"] == "tracked"
    assert listed[0]["aliases"] == ["Gumloop AI"]


def test_duplicate_name_is_rejected_ignoring_case(client):
    client.post("/api/apps", json={"name": "Zapier"})
    assert client.post("/api/apps", json={"name": "  zapier "}).status_code == 409


def test_blank_name_is_rejected(client):
    assert client.post("/api/apps", json={"name": "   "}).status_code == 422


def test_status_and_rename(client):
    app_id = client.post("/api/apps", json={"name": "eToro"}).json()["id"]
    changed = client.patch(f"/api/apps/{app_id}", json={"status": "ignored", "name": "eToro US"})
    assert changed.json()["status"] == "ignored"
    assert changed.json()["name"] == "eToro US"
    assert client.get("/api/apps", params={"status": "tracked"}).json() == []


def test_remove(client):
    app_id = client.post("/api/apps", json={"name": "Lindy"}).json()["id"]
    assert client.delete(f"/api/apps/{app_id}").status_code == 204
    assert client.get("/api/apps").json() == []
    assert client.delete(f"/api/apps/{app_id}").status_code == 404
