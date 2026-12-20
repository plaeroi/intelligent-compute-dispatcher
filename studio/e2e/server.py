"""Isolated real server for browser tests; ephemeral workspace and test token."""

import tempfile
from pathlib import Path

import uvicorn

from icd.api import create_app

token_file = Path(__file__).resolve().parents[2] / ".verification" / "e2e-session.token"
token_file.parent.mkdir(exist_ok=True)
token_file.write_text("browser-test-token-at-least-32-characters", encoding="utf-8")
with tempfile.TemporaryDirectory(prefix="icd-e2e-") as workspace:
    uvicorn.run(
        create_app(
            workspace,
            token="browser-test-token-at-least-32-characters",
            token_file=token_file,
        ),
        host="127.0.0.1",
        port=18765,
        access_log=False,
    )
