"""Synchronous SDK: one dispatcher owns a workspace and its worker lifetimes."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import sqlite3
import threading
import time
from collections.abc import Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from .artifacts import ArtifactStore
from .catalog import ArtifactCatalog
from .contracts import TERMINAL, JobDefinition, ResourceRequest, resource_values
from .contracts import JobStatus as S
from .execution import ExecutionResult, WorkerSignal, execute
from .metrics import host_sample
from .persistence import Store
from .records import (
    ExecutionAttempt,
    ExecutionMetrics,
    MetricSample,
    ProvenanceRecord,
    RuntimeSettings,
    WorkerDescriptor,
)
from .scheduler import Scheduler
from .workloads import Registry


class RecoveryRequired(RuntimeError):
    """A failed dispatcher must be closed and reopened before more execution."""


class Dispatcher:
    def __init__(
        self,
        workspace: str | Path = ".icd",
        capacity: ResourceRequest | None = None,
        queue_capacity: int | None = None,
        policy: str | None = None,
    ):
        self.workspace = Path(workspace).resolve()
        self.scheduler = Scheduler(
            capacity or ResourceRequest(2, 1024, 2),
            queue_capacity if queue_capacity is not None else 1000,
            policy=policy or "fifo",
        )
        self.store = Store(self.workspace)
        try:
            saved = self.store.connection.execute(
                "SELECT record FROM settings WHERE key='runtime'"
            ).fetchone()
            initial = (
                json.loads(saved[0])
                if saved
                else {
                    "capacity": asdict(self.scheduler.ledger.capacity),
                    "policy": self.scheduler.policy,
                    "queue_capacity": self.scheduler.queue_capacity,
                }
            )
            if capacity is not None:
                initial["capacity"] = asdict(capacity)
            if policy is not None:
                initial["policy"] = policy
            if queue_capacity is not None:
                initial["queue_capacity"] = queue_capacity
            self._settings = RuntimeSettings.model_validate_json(json.dumps(initial))
            self.registry = Registry()
            self.registry.load_trusted(self._settings.trusted_plugins)
            self.scheduler = Scheduler(
                self._settings.capacity,
                self._settings.queue_capacity,
                self._settings.policy,
                workloads=self.registry,
            )
            with self.store.transaction():
                self.store.connection.execute(
                    "INSERT INTO settings(key,record) VALUES ('runtime',?) ON CONFLICT(key) DO UPDATE SET record=excluded.record",
                    (self._settings.model_dump_json(),),
                )
            self.artifacts = ArtifactStore(self.workspace / "artifacts")
            self.catalog = ArtifactCatalog(self.store, self.artifacts)
            self._lock = threading.RLock()
            self._run_lock = threading.Lock()
            self._cancels: dict[str, threading.Event] = {}
            self._retry_at: dict[str, float] = {}
            self._signals: dict[str, WorkerSignal] = {}
            self._observations: dict[tuple[str, int], dict[str, Any]] = {}
            self._queued_at: dict[str, float] = {}
            self._estimated_wait: set[str] = set()
            self._worker_saved_at: dict[str, float] = {}
            self._changed = threading.Condition(self._lock)
            self._closed = False
            self._faulted = False
            self._recover()
            self._reload()

        except BaseException:
            self.store.close()
            raise

    def __enter__(self) -> Dispatcher:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _recover(self) -> None:
        for row in self.store.jobs():
            with self.store.transaction():
                self._recover_job(row)
        with self.store.transaction():
            for worker in self.store.connection.execute(
                "SELECT id,record FROM workers"
            ).fetchall():
                record = WorkerDescriptor.model_validate_json(worker["record"])
                if record.health in {"STARTING", "READY", "BUSY"}:
                    self.store.connection.execute(
                        "UPDATE workers SET record=? WHERE id=?",
                        (
                            record.model_copy(
                                update={"health": "LOST"}
                            ).model_dump_json(),
                            worker["id"],
                        ),
                    )

    @staticmethod
    def _retry_delay(job: JobDefinition, number: int) -> float:
        jitter = (
            int(hashlib.sha256(f"{job.id}:{number}".encode()).hexdigest()[:4], 16)
            / 65535
            * 0.1
        )
        return float(
            min(3600, job.retry.backoff_seconds * 2 ** (max(1, number) - 1))
            * (1 + jitter)
        )

    def _recover_job(self, row: dict[str, Any]) -> None:
        status = S(row["status"])
        job_id = row["id"]
        job = JobDefinition.from_dict(json.loads(row["spec"]))
        expired = job.deadline_unix is not None and time.time() >= job.deadline_unix
        if status == S.CREATED:
            self.store.transition(job_id, S.VALIDATED, "RECOVER_VALIDATION")
            status = S.VALIDATED
        if status == S.VALIDATED:
            self.store.transition(job_id, S.QUEUED, "RECOVER_QUEUE")
            status = S.QUEUED
        if status in {S.QUEUED, S.RETRY_WAIT}:
            if expired:
                self.store.transition(job_id, S.TIMED_OUT, "GLOBAL_DEADLINE_EXCEEDED")
                self.store.connection.execute(
                    "UPDATE jobs SET retry_not_before=NULL WHERE id=?", (job_id,)
                )
            return
        if status not in {
            S.ADMITTED,
            S.STARTING,
            S.RUNNING,
            S.CANCELLING,
            S.RECOVERING,
        }:
            return
        cancelled = status == S.CANCELLING
        if status == S.RECOVERING:
            last = self.store.connection.execute(
                "SELECT source FROM events WHERE job_id=? AND target='RECOVERING' ORDER BY sequence DESC LIMIT 1",
                (job_id,),
            ).fetchone()
            cancelled = last is not None and last[0] == S.CANCELLING.value
        attempts = self.store.connection.execute(
            "SELECT COUNT(*) FROM attempts WHERE job_id=?", (job_id,)
        ).fetchone()[0]
        if status != S.RECOVERING:
            self.store.transition(job_id, S.RECOVERING, "MISSING_WORKER")
        self.store.connection.execute(
            "UPDATE attempts SET status='FAILED',ended=?,error='ABANDONED_ATTEMPT' WHERE job_id=? AND ended IS NULL",
            (time.time(), job_id),
        )
        if cancelled:
            self.store.transition(job_id, S.CANCELLED, "RECOVER_CANCELLED")
        elif expired:
            self.store.transition(job_id, S.TIMED_OUT, "GLOBAL_DEADLINE_EXCEEDED")
        elif attempts < job.retry.max_attempts and job.retry.max_attempts > 1:
            self.store.transition(job_id, S.RETRY_WAIT, "RECOVER_RETRY_ALLOWED")
            self.store.connection.execute(
                "UPDATE jobs SET retry_not_before=? WHERE id=?",
                (time.time() + self._retry_delay(job, attempts), job_id),
            )
        else:
            self.store.transition(job_id, S.FAILED, "ABANDONED_ATTEMPT")

    def _reload(self) -> None:
        self.scheduler.jobs.clear()
        self.scheduler.states.clear()
        self.scheduler.submitted_at.clear()
        self._retry_at.clear()
        self._queued_at.clear()
        self._estimated_wait.clear()
        for row in self.store.jobs():
            job = JobDefinition.from_dict(json.loads(row["spec"]))
            self.scheduler.jobs[job.id] = job
            self.scheduler.states[job.id] = S(row["status"])
            self._queued_at[job.id] = time.monotonic() - max(
                0, time.time() - row["updated"]
            )
            self._estimated_wait.add(job.id)
            if row["status"] == S.RETRY_WAIT.value:
                self._retry_at[job.id] = time.monotonic() + max(
                    0, (row["retry_not_before"] or 0) - time.time()
                )
            self.scheduler.submitted_at[job.id] = time.monotonic() - max(
                0, time.time() - row["created"]
            )
        self.scheduler.project_service.clear()
        for row in self.store.connection.execute(
            "SELECT job_id, COUNT(*) AS admissions FROM decisions GROUP BY job_id"
        ):
            job = self.scheduler.jobs[row["job_id"]]
            self.scheduler.project_service[job.project] = (
                self.scheduler.project_service.get(job.project, 0)
                + row["admissions"] * job.resources.cpu_cores * job.estimated_seconds
            )

    def _move(self, job_id: str, target: S, reason: str) -> None:
        with self.store.transaction():
            self.store.transition(job_id, target, reason)
            if target != S.RETRY_WAIT:
                self.store.connection.execute(
                    "UPDATE jobs SET retry_not_before=NULL WHERE id=?", (job_id,)
                )
        self.scheduler.states[job_id] = target
        with self._changed:
            self._changed.notify_all()
        if target == S.QUEUED:
            self._queued_at[job_id] = time.monotonic()
            self._estimated_wait.discard(job_id)

    def _expire_waiting(self) -> None:
        with self._lock:
            expired = self.scheduler.expire_waiting()
            if not expired:
                return
            try:
                with self.store.transaction():
                    for job_id in expired:
                        self.store.transition(
                            job_id, S.TIMED_OUT, "GLOBAL_DEADLINE_EXCEEDED"
                        )
                        self.store.connection.execute(
                            "UPDATE jobs SET retry_not_before=NULL WHERE id=?",
                            (job_id,),
                        )
            except BaseException:
                self._reload()
                raise
            for job_id in expired:
                self._retry_at.pop(job_id, None)

    def submit(self, job: JobDefinition) -> str:
        with self._lock:
            if self._faulted:
                raise RecoveryRequired("DISPATCHER_RECOVERY_REQUIRED")
            if self._closed:
                raise RuntimeError("dispatcher closed")
            if (
                self._settings.max_job_cpu_cores is not None
                and job.resources.cpu_cores > self._settings.max_job_cpu_cores
            ) or (
                self._settings.max_job_memory_mb is not None
                and job.resources.memory_mb > self._settings.max_job_memory_mb
            ):
                raise ValueError("PER_JOB_LIMIT_EXCEEDED")
            if job.input_artifacts:
                try:
                    self.registry.validate(job.workload, self.artifacts.parameters(job))
                except FileNotFoundError as error:
                    raise ValueError("INPUT_ARTIFACT_NOT_FOUND") from error
            job_id = self.scheduler.submit(job)
            try:
                with self.store.transaction():
                    self.store.add(self.scheduler.jobs[job_id])
                    self.store.transition(job_id, S.VALIDATED, "INPUT_VALID")
                    self.store.transition(job_id, S.QUEUED, "SUBMITTED")
                    self._record_reservations()
            except BaseException:
                self.scheduler.jobs.pop(job_id, None)
                self.scheduler.states.pop(job_id, None)
                self.scheduler.submitted_at.pop(job_id, None)
                self._reload()
                raise
            self._queued_at[job_id] = self.scheduler.submitted_at[job_id]
            return job_id

    def wait_for_status(
        self, job_id: str, states: set[S], timeout: float = 60
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        with self._changed:
            while True:
                row = self.status(job_id)
                if S(row["status"]) in states:
                    return row
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("job status wait expired")
                self._changed.wait(remaining)

    def _record_reservations(self) -> None:
        resources = self.scheduler.ledger.snapshot()["used"]
        with self.store.transaction():
            self.store.connection.execute(
                "INSERT INTO metric_samples(timestamp,queue_depth,active_slots,reserved_cpu,reserved_memory_mb) VALUES (?,?,?,?,?)",
                (
                    time.time(),
                    sum(
                        s in {S.QUEUED, S.RETRY_WAIT}
                        for s in self.scheduler.states.values()
                    ),
                    resources["slots"],
                    resources["cpu_cores"],
                    resources["memory_mb"],
                ),
            )
            self.store.connection.execute(
                "DELETE FROM metric_samples WHERE sequence NOT IN (SELECT sequence FROM metric_samples ORDER BY sequence DESC LIMIT 1000)"
            )

    def jobs(self, limit: int | None = None, offset: int = 0) -> list[dict[str, Any]]:
        return self.store.jobs(limit, offset)

    def settings(self) -> dict[str, Any]:
        with self._lock:
            return self._settings.model_dump(mode="json")

    def configure(self, changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            values = self.settings()
            values.update(changes)
            if "capacity" in changes and isinstance(changes["capacity"], dict):
                values["capacity"] = {
                    **self.settings()["capacity"],
                    **changes["capacity"],
                }
            config = RuntimeSettings.model_validate_json(json.dumps(values))
            used = self.scheduler.ledger.snapshot()["used"]
            if any(
                value > getattr(config.capacity, key) for key, value in used.items()
            ):
                raise ValueError("CAPACITY_IN_USE")
            workloads = Registry()
            workloads.load_trusted(config.trusted_plugins)
            if any(
                state not in TERMINAL
                and self.scheduler.jobs[job_id].workload not in workloads.entries
                for job_id, state in self.scheduler.states.items()
            ):
                raise ValueError("PLUGIN_IN_USE")
            if any(
                state not in TERMINAL
                and any(
                    v > getattr(config.capacity, k)
                    for k, v in resource_values(
                        self.scheduler.jobs[job_id].resources
                    ).items()
                )
                for job_id, state in self.scheduler.states.items()
            ):
                raise ValueError("CAPACITY_IN_USE")
            if self.scheduler.queue_positions_used() > config.queue_capacity:
                raise ValueError("QUEUE_CAPACITY_IN_USE")
            with self.store.transaction():
                self.store.connection.execute(
                    "UPDATE settings SET record=? WHERE key='runtime'",
                    (config.model_dump_json(),),
                )
            with self.scheduler._lock:
                self.scheduler.policy = config.policy
                self.scheduler.queue_capacity = config.queue_capacity
                self.scheduler.ledger.capacity = config.capacity
                self._settings = config
                self.registry = workloads
                self.scheduler.registry = workloads
            return self.settings()

    def import_artifact(
        self, value: Any, format: str = "json", pin: bool = True
    ) -> dict[str, Any]:
        with self._lock:
            return self.catalog.import_value(value, format, pin)

    def list_artifacts(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        with self._lock:
            with self.store._lock:
                legacy = self.store.connection.execute(
                    "SELECT DISTINCT output_hash FROM jobs WHERE output_hash IS NOT NULL AND output_hash NOT IN (SELECT sha256 FROM artifacts)"
                ).fetchall()
            for row in legacy:
                if row["output_hash"]:
                    try:
                        self.catalog.register(
                            self.artifacts.describe(row["output_hash"])
                        )
                    except (OSError, ValueError):
                        pass
            return self.catalog.list(limit, offset)

    def preview_artifact(self, digest: str, limit: int = 1024) -> dict[str, Any]:
        with self._lock:
            return self.catalog.preview(digest, limit)

    def collect_artifacts(
        self, *, dry_run: bool = True, min_age_seconds: float = 86400
    ) -> dict[str, Any]:
        with self._lock:
            return self.catalog.collect(dry_run, min_age_seconds)

    def _execute(
        self, job: JobDefinition, cancel: threading.Event, started: threading.Event
    ) -> ExecutionResult:
        if job.input_artifacts:
            return execute(
                job,
                cancel,
                started,
                artifact_root=self.artifacts.root,
                trusted_plugins=self._settings.trusted_plugins,
            )
        if self._settings.trusted_plugins:
            return execute(
                job, cancel, started, trusted_plugins=self._settings.trusted_plugins
            )
        return execute(job, cancel, started)

    def status(self, job_id: str) -> dict[str, Any]:
        for row in self.jobs():
            if row["id"] == job_id:
                return row
        raise KeyError(job_id)

    def events(self, job_id: str) -> list[dict[str, Any]]:
        self.status(job_id)
        return self.store.events(job_id)

    def result(self, job_id: str) -> Any:
        row = self.status(job_id)
        if row["status"] != S.SUCCEEDED.value or not row["output_hash"]:
            raise ValueError("RESULT_UNAVAILABLE")
        return self.artifacts.read_json(row["output_hash"])

    def provenance(self, job_id: str) -> dict[str, Any]:
        payload = self.status(job_id)["provenance"]
        latest = (
            ProvenanceRecord.model_validate_json(payload).model_dump(mode="json")
            if payload
            else {}
        )
        with self.store._lock:
            latest["attempt_history"] = [
                ProvenanceRecord.model_validate_json(row[0]).model_dump(mode="json")
                for row in self.store.connection.execute(
                    "SELECT record FROM attempt_provenance WHERE job_id=? ORDER BY number",
                    (job_id,),
                )
            ]
        return latest

    def cancel(self, job_id: str) -> None:
        with self._lock:
            if self._faulted:
                raise RecoveryRequired("DISPATCHER_RECOVERY_REQUIRED")
            state = S(self.status(job_id)["status"])
            if state in TERMINAL:
                return
            if state in {S.QUEUED, S.RETRY_WAIT}:
                self._move(job_id, S.CANCELLED, "CANCELLED_BEFORE_EXECUTION")
            elif state != S.CANCELLING:
                self._move(job_id, S.CANCELLING, "CANCELLATION_REQUESTED")
                self._cancels[job_id].set()

    def _start(
        self, job: JobDefinition, pool: ThreadPoolExecutor
    ) -> tuple[Future[ExecutionResult], int, threading.Event]:
        admitted_begin = time.monotonic()
        signal = WorkerSignal()
        if job.backend != "process":
            signal.process_id = os.getpid()
        try:
            with self.store.transaction():
                self.store.transition(
                    job.id, S.ADMITTED, f"{self.scheduler.policy.upper()}_RESOURCE_FIT"
                )
                self.store.connection.execute(
                    "INSERT INTO decisions (job_id,timestamp,policy,reason) VALUES (?,?,?,'POLICY_ORDER_ELIGIBLE_RESOURCE_FIT')",
                    (job.id, time.time(), self.scheduler.policy),
                )
                number = (
                    self.store.connection.execute(
                        "SELECT COUNT(*) FROM attempts WHERE job_id=?", (job.id,)
                    ).fetchone()[0]
                    + 1
                )
                self.store.connection.execute(
                    "INSERT INTO attempts (job_id,number,started,status) VALUES (?,?,?,'STARTING')",
                    (job.id, number, time.time()),
                )
                self.store.transition(job.id, S.STARTING, "WORKER_STARTING")
                observation = ExecutionMetrics(
                    scheduling_seconds=self.scheduler.last_decision_seconds,
                    queue_wait_seconds=max(
                        0, admitted_begin - self._queued_at.get(job.id, admitted_begin)
                    ),
                    queue_wait_estimated=job.id in self._estimated_wait,
                ).model_dump(mode="json")
                self._observations[(job.id, number)] = observation
                self.store.connection.execute(
                    "INSERT INTO attempt_observations(job_id,number,record) VALUES (?,?,?)",
                    (job.id, number, json.dumps(observation)),
                )
                self._save_worker(job, number, signal, "STARTING")
                self._record_reservations()
        except BaseException:
            self.scheduler.ledger.release(job.id)
            self._reload()
            raise
        self.scheduler.states[job.id] = S.STARTING
        with self._changed:
            self._changed.notify_all()
        self._observations[(job.id, number)]["admission_seconds"] = (
            time.monotonic() - admitted_begin
        )
        cancel = threading.Event()
        self._cancels[job.id] = cancel
        started = signal
        self._signals[job.id] = signal
        if job.backend == "inprocess":
            return Future(), number, started
        try:
            future = pool.submit(self._execute, job, cancel, started)
        except (RuntimeError, OSError, MemoryError):
            future = Future()
            future.set_result(
                ExecutionResult(S.FAILED, None, 0.0, "WORKER_START_FAILED")
            )
        return future, number, started

    def _save_worker(
        self, job: JobDefinition, number: int, signal: WorkerSignal, health: str
    ) -> None:
        worker_id = hashlib.sha256(f"{job.id}:{number}".encode()).hexdigest()[:32]
        record = WorkerDescriptor.model_validate_json(
            json.dumps(
                {
                    "id": worker_id,
                    "job_id": job.id,
                    "attempt": number,
                    "backend": job.backend,
                    "health": health,
                    "process_id": signal.process_id,
                    "last_seen_at": time.time(),
                    "resources": json.loads(job.to_json())["resources"],
                    "capabilities": {
                        "backends": [job.backend],
                        "workloads": list(self.registry.entries),
                    },
                }
            )
        )
        with self.store.transaction():
            self.store.connection.execute(
                "INSERT INTO workers(id,record,updated) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET record=excluded.record,updated=excluded.updated",
                (worker_id, record.model_dump_json(), time.time()),
            )
        self._worker_saved_at[job.id] = time.monotonic()

    def workers(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("invalid worker pagination")
        with self.store._lock:
            rows = self.store.connection.execute(
                "SELECT record FROM workers ORDER BY updated DESC,id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            total = self.store.connection.execute(
                "SELECT COUNT(*) FROM workers"
            ).fetchone()[0]
        return {
            "schema_version": 1,
            "items": [
                WorkerDescriptor.model_validate_json(r[0]).model_dump(mode="json")
                for r in rows
            ],
            "total": total,
        }

    def _complete(
        self, job: JobDefinition, number: int, result: ExecutionResult
    ) -> None:
        try:
            self._publish_completion(job, number, result)
        finally:
            # Execution already returned: accounting must be released even if
            # persistence fails. Durable active state remains for reconciliation.
            self.scheduler.ledger.release(job.id)
            self._cancels.pop(job.id, None)
            self._signals.pop(job.id, None)
            self._observations.pop((job.id, number), None)
            try:
                self._record_reservations()
            except sqlite3.Error:
                # A telemetry failure must not mask the result commit outcome.
                pass

    def _publish_completion(
        self, job: JobDefinition, number: int, result: ExecutionResult
    ) -> None:
        # Write artifact BEFORE the database commit. Unreferenced artifacts are
        # harmless; committed results never point to a partially-written file.
        digest = None
        if (
            result.status == S.SUCCEEDED
            and self.scheduler.states[job.id] != S.CANCELLING
        ):
            try:
                reference = self.artifacts.put_json(result.output)
                digest = reference["sha256"]
            except (OSError, ValueError):
                result = ExecutionResult(
                    S.FAILED,
                    None,
                    result.duration_seconds,
                    "ARTIFACT_PUBLICATION_FAILED",
                )
        provenance = {
            "schema_version": 1,
            "spec_sha256": hashlib.sha256(job.to_json().encode()).hexdigest(),
            "workload": job.workload,
            "workload_version": self.registry.entries[job.workload].version,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "seed": job.parameters.get(
                "seed", self.registry.entries[job.workload].defaults.get("seed")
            ),
            "scheduler": (
                self.store.connection.execute(
                    "SELECT policy FROM decisions WHERE job_id=? ORDER BY sequence DESC LIMIT 1",
                    (job.id,),
                ).fetchone()
                or [self.scheduler.policy]
            )[0],
            "backend": job.backend,
            "attempt": number,
            "resources": json.loads(job.to_json())["resources"],
            "output_sha256": digest,
            "error": result.error,
            "input_artifact_hashes": list(job.input_artifacts.values()),
        }
        # Cancellation wins a race with an already completed worker; the output
        # is deliberately not published when cancellation was requested first.
        status = (
            S.CANCELLED
            if self.scheduler.states[job.id] == S.CANCELLING
            else result.status
        )
        if status != S.SUCCEEDED:
            digest = None
        provenance["output_sha256"] = digest
        ended_at = time.time()
        provenance["started_at"] = self.store.connection.execute(
            "SELECT started FROM attempts WHERE job_id=? AND number=?", (job.id, number)
        ).fetchone()[0]
        provenance["ended_at"] = ended_at
        provenance["duration_seconds"] = result.duration_seconds
        canonical_provenance = ProvenanceRecord.model_validate_json(
            json.dumps(provenance)
        ).model_dump_json()
        retryable = status == S.TIMED_OUT or (
            status == S.FAILED
            and result.error
            in {"WORKER_CRASH", "WORKER_START_FAILED", "OSError", "MemoryError"}
        )
        retry = (
            retryable
            and number < job.retry.max_attempts
            and (job.deadline_unix is None or time.time() < job.deadline_unix)
        )
        logical_status = S.RETRY_WAIT if retry else status
        retry_delay = self._retry_delay(job, number) if retry else 0.0
        retry_not_before = ended_at + retry_delay if retry else None
        with self.store.transaction():
            if digest is not None:
                self.catalog.register(reference)
            if (
                logical_status == S.CANCELLED
                and self.scheduler.states[job.id] != S.CANCELLING
            ):
                self.store.transition(
                    job.id, S.CANCELLING, "CANCEL_CONFIRMED_AFTER_EXECUTION"
                )
            observation = self._observations.get((job.id, number), {})
            observation.update(
                {
                    "duration_seconds": result.duration_seconds,
                    "startup_seconds": result.startup_seconds,
                    "computation_seconds": result.computation_seconds,
                    "cleanup_seconds": result.cleanup_seconds,
                    "peak_memory_mb": result.peak_memory_mb,
                }
            )
            observation = ExecutionMetrics.model_validate_json(
                json.dumps(observation)
            ).model_dump(mode="json")
            self.store.connection.execute(
                "INSERT INTO attempt_observations(job_id,number,record) VALUES (?,?,?) ON CONFLICT(job_id,number) DO UPDATE SET record=excluded.record",
                (job.id, number, json.dumps(observation)),
            )
            signal = self._signals.get(job.id, WorkerSignal())
            signal.process_id = result.process_id or signal.process_id
            self._save_worker(job, number, signal, "EXITED")
            self.store.connection.execute(
                "UPDATE attempts SET ended=?,status=?,duration=?,error=? WHERE job_id=? AND number=?",
                (
                    ended_at,
                    status.value,
                    result.duration_seconds,
                    result.error,
                    job.id,
                    number,
                ),
            )
            self.store.connection.execute(
                "UPDATE jobs SET output_hash=?,provenance=?,retry_not_before=? WHERE id=?",
                (digest, canonical_provenance, retry_not_before, job.id),
            )
            self.store.connection.execute(
                "INSERT INTO attempt_provenance (job_id,number,record) VALUES (?,?,?)",
                (job.id, number, canonical_provenance),
            )
            # transition() participates in this transaction (no intervening IO).
            self.store.transition(
                job.id,
                logical_status,
                "RETRY_SCHEDULED" if retry else result.error or "EXECUTION_FINISHED",
            )
        self.scheduler.states[job.id] = logical_status
        with self._changed:
            self._changed.notify_all()
        if retry:
            self._retry_at[job.id] = time.monotonic() + max(
                0, (retry_not_before or 0) - time.time()
            )

    @contextmanager
    def _pool(self) -> Iterator[ThreadPoolExecutor]:
        try:
            with ThreadPoolExecutor(
                max_workers=self.scheduler.ledger.capacity.slots,
                thread_name_prefix="icd",
            ) as pool:
                try:
                    yield pool
                except BaseException:
                    with self._lock:
                        for job_id, cancel in self._cancels.items():
                            cancel.set()
                            if self.scheduler.states[job_id] != S.CANCELLING:
                                try:
                                    self._move(
                                        job_id, S.CANCELLING, "DISPATCH_INTERRUPTED"
                                    )
                                except sqlite3.Error:
                                    # Cleanup cannot depend on writable storage.
                                    pass
                    raise
        finally:
            # All execution drivers have joined before reservations are released.
            with self._lock:
                for job_id in list(self._cancels):
                    self.scheduler.ledger.release(job_id)
                    del self._cancels[job_id]
                    self._signals.pop(job_id, None)

    def run_until_idle(self) -> None:
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("dispatcher already running")
        try:
            if self._faulted:
                raise RecoveryRequired("DISPATCHER_RECOVERY_REQUIRED")
            if self._closed:
                raise RuntimeError("dispatcher closed")
            active: dict[
                Future[ExecutionResult], tuple[JobDefinition, int, threading.Event]
            ] = {}
            with self._pool() as pool:
                while True:
                    with self._lock:
                        self._expire_waiting()
                        for job_id, ready_at in list(self._retry_at.items()):
                            if self.scheduler.states[job_id] != S.RETRY_WAIT:
                                del self._retry_at[job_id]
                            elif time.monotonic() >= ready_at:
                                self._move(job_id, S.QUEUED, "RETRY_BACKOFF_ELAPSED")
                                del self._retry_at[job_id]
                        before = dict(self.scheduler.states)
                        while (
                            not self._closed
                            and (job := self.scheduler.admit()) is not None
                        ):
                            future, number, started = self._start(job, pool)
                            active[future] = (job, number, started)
                        for job_id, status in self.scheduler.states.items():
                            if (
                                status in {S.FAILED, S.TIMED_OUT}
                                and before[job_id] == S.QUEUED
                            ):
                                self.store.transition(
                                    job_id,
                                    status,
                                    "GLOBAL_DEADLINE_EXCEEDED"
                                    if status == S.TIMED_OUT
                                    else "DEPENDENCY_UNSUCCESSFUL",
                                )
                    if not active:
                        if self._retry_at and not self._closed:
                            threading.Event().wait(0.02)
                            continue
                        break
                    for future, (inline_job, _, inline_started) in active.items():
                        if inline_job.backend == "inprocess" and not future.done():
                            with self._lock:
                                if self.scheduler.states[inline_job.id] != S.CANCELLING:
                                    self._move(
                                        inline_job.id,
                                        S.RUNNING,
                                        "INLINE_EXECUTION_STARTED",
                                    )
                            try:
                                future.set_result(
                                    self._execute(
                                        inline_job,
                                        self._cancels[inline_job.id],
                                        inline_started,
                                    )
                                )
                            except BaseException as error:
                                future.set_exception(error)
                    done, _ = wait(active, timeout=0.02, return_when=FIRST_COMPLETED)
                    with self._lock:
                        for job, number, started in active.values():
                            if (
                                time.monotonic() - self._worker_saved_at.get(job.id, 0)
                                >= 0.25
                            ):
                                self._save_worker(
                                    job,
                                    number,
                                    self._signals[job.id],
                                    "BUSY" if started.is_set() else "STARTING",
                                )
                            if (
                                started.is_set()
                                and self.scheduler.states[job.id] == S.STARTING
                            ):
                                with self.store.transaction():
                                    self.store.transition(
                                        job.id, S.RUNNING, "WORKER_READY"
                                    )
                                    self.store.connection.execute(
                                        "UPDATE attempts SET status='RUNNING' WHERE job_id=? AND number=?",
                                        (job.id, number),
                                    )
                                self.scheduler.states[job.id] = S.RUNNING
                                self._save_worker(
                                    job, number, self._signals[job.id], "BUSY"
                                )
                                with self._changed:
                                    self._changed.notify_all()
                    for future in done:
                        job, number, started = active.pop(future)
                        with self._lock:
                            self._complete(job, number, future.result())
        except BaseException:
            self._faulted = True
            raise
        finally:
            self._run_lock.release()

    def metrics(self) -> dict[str, Any]:
        with self.store._lock:
            counts = {
                row[0]: row[1]
                for row in self.store.connection.execute(
                    "SELECT status,COUNT(*) FROM jobs GROUP BY status"
                )
            }
        resources = self.scheduler.ledger.snapshot()
        sample = host_sample()
        queue_depth = counts.get("QUEUED", 0) + counts.get("RETRY_WAIT", 0)
        with self.store.transaction():
            self.store.connection.execute(
                "INSERT INTO metric_samples (timestamp,queue_depth,active_slots,reserved_cpu,reserved_memory_mb,cpu_percent,host_memory_mb) VALUES (?,?,?,?,?,?,?)",
                (
                    time.time(),
                    queue_depth,
                    resources["used"]["slots"],
                    resources["used"]["cpu_cores"],
                    resources["used"]["memory_mb"],
                    sample["cpu_percent"],
                    sample["host_memory_mb"],
                ),
            )
            self.store.connection.execute(
                "DELETE FROM metric_samples WHERE sequence NOT IN (SELECT sequence FROM metric_samples ORDER BY sequence DESC LIMIT 1000)"
            )
            history = [
                MetricSample.model_validate_json(json.dumps(dict(r))).model_dump(
                    mode="json"
                )
                for r in self.store.connection.execute(
                    "SELECT * FROM metric_samples ORDER BY sequence"
                )
            ]
            attempts = [
                ExecutionAttempt.model_validate_json(json.dumps(dict(r))).model_dump(
                    mode="json"
                )
                for r in self.store.connection.execute(
                    "SELECT * FROM (SELECT * FROM attempts ORDER BY started DESC LIMIT 1000) ORDER BY started"
                )
            ]
            for attempt in attempts:
                observation_row = self.store.connection.execute(
                    "SELECT record FROM attempt_observations WHERE job_id=? AND number=?",
                    (attempt["job_id"], attempt["number"]),
                ).fetchone()
                if observation_row:
                    attempt.update(
                        ExecutionMetrics.model_validate_json(
                            observation_row[0]
                        ).model_dump(mode="json")
                    )
        return {
            "schema_version": 1,
            "jobs": sum(counts.values()),
            "completed": counts.get("SUCCEEDED", 0),
            "failed": counts.get("FAILED", 0) + counts.get("TIMED_OUT", 0),
            "queue_depth": queue_depth,
            "history": history,
            "telemetry_scope": "host",
            "completion_rate": counts.get("SUCCEEDED", 0)
            / sum(counts.get(state.value, 0) for state in TERMINAL)
            if sum(counts.get(state.value, 0) for state in TERMINAL)
            else None,
            "failure_rate": (counts.get("FAILED", 0) + counts.get("TIMED_OUT", 0))
            / sum(counts.get(state.value, 0) for state in TERMINAL)
            if sum(counts.get(state.value, 0) for state in TERMINAL)
            else None,
            "cpu_sample_interval_seconds": sample["cpu_sample_interval_seconds"],
            "attempts": attempts,
            "resources": resources,
        }

    def close(self) -> None:
        journal_error: sqlite3.Error | None = None
        with self._lock:
            if self._closed and self.store._owner.closed:
                return
            self._closed = True
            # Signaling and joining must not depend on a writable database.
            for cancel in self._cancels.values():
                cancel.set()
            for job_id, cancel in self._cancels.items():
                if self.scheduler.states[job_id] != S.CANCELLING:
                    try:
                        self._move(job_id, S.CANCELLING, "DISPATCHER_SHUTDOWN")
                    except sqlite3.Error as error:
                        journal_error = journal_error or error
                        self._faulted = True
        with self._run_lock:
            self.store.close()
            self._closed = True
        if journal_error is not None:
            raise journal_error
