import pytest
from fastapi.testclient import TestClient

from icd.api import create_app
from icd.contracts import JobDefinition
from icd.dispatcher import Dispatcher
from icd.security import SessionManager

TOKEN = "settings-session-token-with-at-least-32-characters"


def test_session_expiry_and_rotation():
    now = [0.0]
    session = SessionManager(TOKEN, ttl_seconds=10, clock=lambda: now[0])
    assert session.verify(TOKEN)
    new = session.rotate()
    assert not session.verify(TOKEN)
    assert session.verify(new)
    now[0] = 11
    assert not session.verify(new)


def test_settings_persist_and_enforce_per_job_limits(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        result = dispatcher.configure({"policy": "priority", "max_job_cpu_cores": 1})
        assert result["policy"] == "priority"
        from icd.contracts import ResourceRequest

        with pytest.raises(ValueError, match="PER_JOB_LIMIT"):
            dispatcher.submit(
                JobDefinition(workload="primes", resources=ResourceRequest(2))
            )
    with Dispatcher(tmp_path) as reopened:
        assert reopened.settings()["policy"] == "priority"


def test_api_settings_rotation_artifacts_and_pagination(tmp_path):
    with TestClient(create_app(tmp_path, token=TOKEN)) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        assert (
            client.patch("/api/settings", json={"policy": "fair_share"}).json()[
                "policy"
            ]
            == "fair_share"
        )
        created = client.post(
            "/api/artifacts", json={"format": "npy", "values": [1, 2, 3]}
        ).json()
        digest = created["sha256"]
        assert client.get(f"/api/artifacts/{digest}/preview").json()["preview"] == [
            1,
            2,
            3,
        ]
        assert client.get(f"/api/artifacts/{digest}/download").content.startswith(
            b"\x93NUMPY"
        )
        assert client.get("/api/artifacts").json()["total"] == 1
        rotated = client.post("/api/session/rotate").json()["token"]
        assert client.get("/api/health").status_code == 401
        client.headers["Authorization"] = f"Bearer {rotated}"
        assert client.get("/api/health").json()["ok"]
