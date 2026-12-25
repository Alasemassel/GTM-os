from fastapi.testclient import TestClient


def test_health_ok(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_non_local_host_is_refused(app):
    with TestClient(app, base_url="http://evil.example.com") as remote:
        assert remote.get("/api/health").status_code == 403


def test_localhost_name_is_allowed(app):
    with TestClient(app, base_url="http://localhost:8000") as local:
        assert local.get("/api/health").status_code == 200
