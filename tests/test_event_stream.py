from fastapi.testclient import TestClient

from icd.api import create_app


def test_completion_during_event_read(tmp_path, monkeypatch):
    token = "stream-session-token-at-least-32-characters"
    app = create_app(tmp_path, token=token)
    with TestClient(app) as client:
        dispatcher = app.state.dispatcher
        completed = False

        def status(job_id):
            return {"status": "SUCCEEDED" if completed else "RUNNING"}

        def events(job_id, cursor, limit):
            nonlocal completed
            if not completed:
                # Completion commits immediately after this query's snapshot.
                completed = True
                return [{"sequence": 1, "target": "RUNNING"}]
            assert cursor == 1 and limit == 1
            return [{"sequence": 2, "target": "SUCCEEDED"}]

        monkeypatch.setattr(dispatcher, "status", status)
        monkeypatch.setattr(dispatcher.store, "events", events)
        response = client.get(
            "/api/jobs/example/events/stream?max_events=2&max_duration_seconds=2",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.text.count("SUCCEEDED") == 1
        assert response.text.count("data:") == 2


def test_authenticated_bounded_event_stream(tmp_path):
    with TestClient(
        create_app(tmp_path, token="stream-session-token-at-least-32-characters")
    ) as client:
        client.headers["Authorization"] = (
            "Bearer stream-session-token-at-least-32-characters"
        )
        job = client.post(
            "/api/jobs", json={"workload": "primes", "backend": "thread"}
        ).json()["id"]
        with client.stream(
            "GET",
            f"/api/jobs/{job}/events/stream?max_duration_seconds=2&max_events=100",
        ) as response:
            text = response.read().decode()
            assert response.headers["content-type"].startswith("text/event-stream")
            assert "SUCCEEDED" in text
            assert text.count("data:") <= 100
