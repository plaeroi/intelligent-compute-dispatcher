import pytest
from fastapi.testclient import TestClient

from icd.api import create_app

TOKEN = "test-session-token-with-at-least-32-characters"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path, token=TOKEN)) as session:
        yield session


def test_auth_and_host(client):
    assert client.get("/api/health").status_code == 401
    assert (
        client.get("/api/health", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    assert client.get(
        "/api/health", headers={"Authorization": f"Bearer {TOKEN}"}
    ).json()["ok"]
    assert (
        client.get(
            "/api/health",
            headers={"Authorization": f"Bearer {TOKEN}", "Host": "evil.example"},
        ).status_code
        == 400
    )


def test_submission_validation_and_pagination(client):
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    invalid = client.post("/api/jobs", json={"workload": "arbitrary_python"})
    assert invalid.status_code == 422
    assert "code" in invalid.json()["error"]
    valid = client.post(
        "/api/jobs", json={"workload": "primes", "parameters": {"limit": 10}}
    )
    assert valid.status_code == 201
    job_id = valid.json()["id"]
    assert client.get(f"/api/jobs/{job_id}").status_code == 200
    assert client.get("/api/jobs?limit=100000").status_code == 422
    assert client.get("/api/jobs/no-such-job").status_code == 404


def test_origin_and_body_limits(client):
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    assert (
        client.post(
            "/api/jobs",
            json={"workload": "primes"},
            headers={"Origin": "https://evil.example"},
        ).status_code
        == 403
    )
    assert client.post("/api/jobs", content=b"x" * 65537).status_code == 413
    assert client.post("/api/jobs", content=b"not-json").status_code == 422
    assert "access-control-allow-origin" not in client.get("/api/health").headers


def test_no_secret_in_info(client):
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    assert TOKEN not in client.get("/api/info").text


def test_deep_untrusted_json_fails_safely(client):
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    nested = b"[" * 2000 + b"0" + b"]" * 2000
    assert client.post("/api/jobs", content=nested).status_code == 422


def test_faulted_dispatcher_refuses_new_work_with_recovery_reason(client):
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    client.app.state.dispatcher._faulted = True
    response = client.post("/api/jobs", json={"workload": "primes"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DISPATCHER_RECOVERY_REQUIRED"
