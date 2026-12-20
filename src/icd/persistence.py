"""Single-owner SQLite journal. Transactions preserve state/event agreement."""

from __future__ import annotations

import json
import math
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .contracts import JobDefinition
from .contracts import JobStatus as S
from .records import JobEvent
from .scheduler import transition


class Store:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._savepoint_sequence = 0
        self._owner = (root / "owner.lock").open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                self._owner.seek(0)
                # Lock one byte, even when the file is empty.
                msvcrt.locking(self._owner.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._owner.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self._owner.close()
            raise RuntimeError("WORKSPACE_IN_USE") from error
        try:
            self.connection = sqlite3.connect(
                root / "state.db", timeout=5, check_same_thread=False
            )
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute("PRAGMA synchronous=FULL")
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3, 4, 5, 6):
                raise ValueError("unsupported database schema version")
            self.connection.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, spec TEXT NOT NULL, status TEXT NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL,
                    output_hash TEXT, provenance TEXT, retry_not_before REAL);
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
                    timestamp REAL NOT NULL, reason TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    job_id TEXT NOT NULL, number INTEGER NOT NULL,
                    started REAL NOT NULL, ended REAL, status TEXT NOT NULL,
                    duration REAL, error TEXT, PRIMARY KEY(job_id, number));
                CREATE TABLE IF NOT EXISTS decisions (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL, timestamp REAL NOT NULL, policy TEXT NOT NULL, reason TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS metric_samples (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL,
                    queue_depth INTEGER NOT NULL, active_slots INTEGER NOT NULL,
                    reserved_cpu INTEGER NOT NULL, reserved_memory_mb INTEGER NOT NULL,
                    cpu_percent REAL, host_memory_mb REAL);
                CREATE TABLE IF NOT EXISTS attempt_provenance (
                    job_id TEXT NOT NULL, number INTEGER NOT NULL, record TEXT NOT NULL,
                    PRIMARY KEY(job_id, number));
                CREATE TABLE IF NOT EXISTS attempt_observations (
                    job_id TEXT NOT NULL, number INTEGER NOT NULL, record TEXT NOT NULL,
                    PRIMARY KEY(job_id, number));
                CREATE TABLE IF NOT EXISTS workers (
                    id TEXT PRIMARY KEY, record TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS artifacts (
                    sha256 TEXT PRIMARY KEY, record TEXT NOT NULL, pinned INTEGER NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, record TEXT NOT NULL);
            """)
            with self.transaction():
                columns = {
                    row[1] for row in self.connection.execute("PRAGMA table_info(jobs)")
                }
                if "retry_not_before" not in columns:
                    self.connection.execute(
                        "ALTER TABLE jobs ADD COLUMN retry_not_before REAL"
                    )
                self.connection.execute("PRAGMA user_version=6")
            # Validate all durable specs before making any recovery changes.
            for row in self.connection.execute(
                "SELECT spec, status, retry_not_before FROM jobs"
            ):
                JobDefinition.from_dict(json.loads(row["spec"]))
                S(row["status"])
                ready = row["retry_not_before"]
                if ready is not None and (
                    type(ready) not in (int, float)
                    or not math.isfinite(ready)
                    or ready < 0
                ):
                    raise ValueError("invalid durable retry timestamp")
        except BaseException:
            if hasattr(self, "connection"):
                self.connection.close()
            self._owner.close()
            raise

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Serialize writers; nested operations release savepoints, not commits."""
        with self._lock:
            nested = self.connection.in_transaction
            self._savepoint_sequence += 1
            savepoint = f"icd_{self._savepoint_sequence}"
            self.connection.execute(
                f"SAVEPOINT {savepoint}" if nested else "BEGIN IMMEDIATE"
            )
            try:
                yield
                self.connection.execute(
                    f"RELEASE SAVEPOINT {savepoint}" if nested else "COMMIT"
                )
            except BaseException:
                if self.connection.in_transaction:
                    if nested:
                        self.connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                        self.connection.execute(f"RELEASE SAVEPOINT {savepoint}")
                    else:
                        self.connection.rollback()
                raise

    def add(self, job: JobDefinition) -> None:
        with self.transaction():
            now = time.time()
            self.connection.execute(
                "INSERT INTO jobs (id,spec,status,created,updated) VALUES (?,?,?,?,?)",
                (job.id, job.to_json(), S.CREATED.value, now, now),
            )

    def transition(self, job_id: str, target: S, reason: str) -> None:
        with self.transaction():
            row = self.connection.execute(
                "SELECT status FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            source = S(row[0])
            transition(source, target)
            now = time.time()
            self.connection.execute(
                "UPDATE jobs SET status=?,updated=? WHERE id=?",
                (target.value, now, job_id),
            )
            self.connection.execute(
                "INSERT INTO events (job_id,source,target,timestamp,reason) VALUES (?,?,?,?,?)",
                (job_id, source.value, target.value, now, reason),
            )

    def jobs(self, limit: int | None = None, offset: int = 0) -> list[dict[str, Any]]:
        if offset < 0 or (limit is not None and not 1 <= limit <= 1000):
            raise ValueError("invalid pagination")
        with self._lock:
            return [
                dict(row)
                for row in self.connection.execute(
                    "SELECT * FROM jobs ORDER BY created,id LIMIT ? OFFSET ?",
                    (-1 if limit is None else limit, offset),
                )
            ]

    def events(
        self, job_id: str, after: int = 0, limit: int | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            return [
                JobEvent.model_validate_json(json.dumps(dict(row))).model_dump(
                    mode="json"
                )
                for row in self.connection.execute(
                    "SELECT * FROM events WHERE job_id=? AND sequence>? ORDER BY sequence LIMIT ?",
                    (job_id, after, -1 if limit is None else limit),
                )
            ]

    def close(self) -> None:
        try:
            self.connection.close()
        finally:
            self._owner.close()
