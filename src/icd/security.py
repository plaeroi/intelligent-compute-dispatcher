"""In-memory hashed bearer sessions with monotonic expiry and atomic rotation."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any


class SessionManager:
    def __init__(
        self,
        token: str,
        ttl_seconds: float = 86400,
        clock: Callable[[], float] = time.monotonic,
        token_file: Path | None = None,
    ):
        if (
            not 32 <= len(token) <= 512
            or not token.isascii()
            or any(c.isspace() or ord(c) < 33 for c in token)
        ):
            raise ValueError("invalid session token")
        if not 1 <= ttl_seconds <= 86400:
            raise ValueError("invalid session TTL")
        self.clock = clock
        self.ttl_seconds = ttl_seconds
        self.expires = clock() + ttl_seconds
        self.digest = hashlib.sha256(token.encode()).digest()
        self.lock = threading.RLock()
        self.token_file = token_file

    def verify(self, token: str) -> bool:
        with self.lock:
            return self.clock() < self.expires and hmac.compare_digest(
                self.digest, hashlib.sha256(token.encode()).digest()
            )

    def info(self) -> dict[str, Any]:
        with self.lock:
            return {
                "remaining_seconds": max(0, self.expires - self.clock()),
                "expires_at": time.time() + max(0, self.expires - self.clock()),
                "ttl_seconds": self.ttl_seconds,
            }

    def rotate(self) -> str:
        with self.lock:
            token = secrets.token_hex(32)
            if self.token_file is not None:
                self.token_file.parent.mkdir(parents=True, exist_ok=True)
                descriptor, temporary = tempfile.mkstemp(
                    dir=self.token_file.parent, prefix=".session-"
                )
                try:
                    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                        stream.write(token)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, self.token_file)
                finally:
                    Path(temporary).unlink(missing_ok=True)
            self.digest = hashlib.sha256(token.encode()).digest()
            self.expires = self.clock() + self.ttl_seconds
            return token


def bounded_json_depth(data: bytes, maximum: int = 64) -> None:
    depth = 0
    quoted = False
    escaped = False
    for value in data:
        if quoted:
            if escaped:
                escaped = False
            elif value == 92:
                escaped = True
            elif value == 34:
                quoted = False
        elif value == 34:
            quoted = True
        elif value in (91, 123):
            depth += 1
            if depth > maximum:
                raise ValueError("JSON_NESTING_LIMIT")
        elif value in (93, 125):
            depth -= 1


def local_log_config(
    workspace: Path, max_bytes: int = 2 * 1024 * 1024, backups: int = 3
) -> dict[str, Any]:
    directory = Path(workspace) / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "local": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}
        },
        "handlers": {
            "local": {
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(directory / "server.log"),
                "maxBytes": max_bytes,
                "backupCount": backups,
                "encoding": "utf-8",
                "formatter": "local",
            }
        },
        "loggers": {
            name: {"handlers": ["local"], "level": "INFO", "propagate": False}
            for name in ("uvicorn", "uvicorn.error", "uvicorn.access")
        },
    }
