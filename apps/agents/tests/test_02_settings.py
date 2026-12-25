def test_defaults(client):
    data = client.get("/api/settings").json()
    assert data["interview_threshold"] == 5
    assert data["schedule_time"] == "09:00"
    assert data["openrouter_api_key"] == {"set": False, "last4": None}
    assert data["tavily_api_key"] == {"set": False, "last4": None}


def test_saved_key_is_never_returned_in_full(client):
    client.put("/api/settings", json={"openrouter_api_key": "sk-or-secret-1234"})
    data = client.get("/api/settings").json()
    assert data["openrouter_api_key"] == {"set": True, "last4": "1234"}
    assert "or-secret" not in client.get("/api/settings").text  # no part of the saved key comes back


def test_threshold_and_time_round_trip(client):
    client.put("/api/settings", json={"interview_threshold": 3, "schedule_time": "07:30"})
    data = client.get("/api/settings").json()
    assert data["interview_threshold"] == 3
    assert data["schedule_time"] == "07:30"


def test_bad_values_are_rejected(client):
    assert client.put("/api/settings", json={"interview_threshold": 0}).status_code == 422
    assert client.put("/api/settings", json={"schedule_time": "25:99"}).status_code == 422


def test_clearing_a_key(client):
    client.put("/api/settings", json={"tavily_api_key": "tvly-abcd"})
    client.put("/api/settings", json={"tavily_api_key": ""})
    assert client.get("/api/settings").json()["tavily_api_key"] == {"set": False, "last4": None}
