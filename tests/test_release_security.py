import io
import sqlite3

import numpy as np
import pytest
from fastapi.testclient import TestClient

from icd.api import create_app
from icd.dispatcher import Dispatcher

TOKEN = "release-security-token-at-least-32-characters"


def test_raw_upload_and_malformed_mutations_fail_safely(tmp_path):
    with TestClient(create_app(tmp_path, token=TOKEN)) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        for path in (
            "artifacts",
            "artifacts/collect",
            "artifacts/" + "0" * 64 + "/pin",
            "settings",
        ):
            response = (
                client.patch("/api/" + path, json=[])
                if path == "settings"
                else client.post("/api/" + path, json=[])
            )
            assert response.status_code == 422
        stream = io.BytesIO()
        np.save(stream, np.arange(4), allow_pickle=False)
        response = client.post(
            "/api/artifacts/upload?format=npy", content=stream.getvalue()
        )
        assert response.status_code == 201
        digest = response.json()["sha256"]
        assert client.get(f"/api/artifacts/{digest}/preview").json()["preview"] == [
            0,
            1,
            2,
            3,
        ]
        bad = io.BytesIO()
        np.save(bad, np.array([object()], dtype=object), allow_pickle=True)
        assert (
            client.post(
                "/api/artifacts/upload?format=npy", content=bad.getvalue()
            ).status_code
            == 422
        )


def test_failed_configuration_load_releases_workspace_lock(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        with dispatcher.store.transaction():
            dispatcher.store.connection.execute("UPDATE settings SET record='{}'")
    with pytest.raises(ValueError) as failure:
        Dispatcher(tmp_path)
    assert failure.value
    with sqlite3.connect(tmp_path / "state.db") as connection:
        connection.execute("DELETE FROM settings")
    with Dispatcher(tmp_path) as reopened:
        assert reopened.settings()["policy"] == "fifo"


def test_unreferenced_gc_never_follows_symlinks(tmp_path):
    with Dispatcher(tmp_path / "workspace") as dispatcher:
        outside = tmp_path / "outside"
        outside.write_text("keep", encoding="utf-8")
        directory = dispatcher.artifacts.root / "ab"
        directory.mkdir(exist_ok=True)
        try:
            (directory / ("ab" + "0" * 62)).symlink_to(outside)
        except OSError:
            pytest.skip("symlinks unavailable to this user")
        dispatcher.collect_artifacts(dry_run=False, min_age_seconds=0)
        assert outside.read_text(encoding="utf-8") == "keep"
