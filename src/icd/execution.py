"""Trusted execution with a fresh interpreter per process attempt.

Process count is bounded by the dispatcher reservations. No Python objects or
pickle cross the worker boundary. Built-in workers never spawn descendants.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contracts import JobDefinition, known_version
from .contracts import JobStatus as S
from .process_family import ProcessFamily
from .workloads import CooperativeCancellation, Registry, registry


@dataclass(frozen=True)
class ExecutionResult:
    status: S
    output: dict[str, Any] | None
    duration_seconds: float
    error: str | None = None
    termination_confirmed: bool = True
    schema_version: int = 1
    startup_seconds: float | None = None
    computation_seconds: float | None = None
    cleanup_seconds: float | None = None
    process_id: int | None = None
    peak_memory_mb: float | None = None

    def __post_init__(self) -> None:
        known_version(self.schema_version)


class WorkerSignal(threading.Event):
    """Driver-observed identity and readiness, shared only inside the owner."""

    def __init__(self) -> None:
        super().__init__()
        self.process_id: int | None = None
        self.ready_monotonic: float | None = None
        self.observed_monotonic: float | None = None
        self.memory_mb: float | None = None


def _ready(started: threading.Event | None, pid: int, ready_at: float) -> None:
    if isinstance(started, WorkerSignal):
        started.process_id = pid
        started.ready_monotonic = ready_at
        started.observed_monotonic = time.monotonic()
    if started:
        started.set()


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _read_worker_file(path: Path, cancel: threading.Event, deadline: float) -> str:
    """Retry private protocol reads briefly when Windows reports sharing as EACCES."""
    for delay in (0.01, 0.02, 0.04, 0.08):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError as exc:
            if sys.platform != "win32" or getattr(exc, "winerror", None) not in (
                None,
                32,
                33,
            ):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0 or cancel.wait(min(delay, remaining)):
                raise
    return path.read_text(encoding="utf-8")


def execute(
    job: JobDefinition,
    cancel: threading.Event | None = None,
    started: threading.Event | None = None,
    *,
    artifact_root: Path | None = None,
    trusted_plugins: tuple[str, ...] = (),
) -> ExecutionResult:
    cancel = cancel or threading.Event()
    begin = time.monotonic()
    if cancel.is_set():
        return ExecutionResult(S.CANCELLED, None, 0)
    budget = job.timeout_seconds
    if job.deadline_unix is not None:
        budget = min(budget, job.deadline_unix - time.time())
    if budget <= 0:
        return ExecutionResult(S.TIMED_OUT, None, 0)
    parameters = job.parameters
    if job.input_artifacts:
        from .artifacts import ArtifactStore

        if artifact_root is None:
            raise ValueError("ARTIFACT_WORKSPACE_REQUIRED")
        parameters = ArtifactStore(artifact_root).parameters(job)
    workloads = registry
    if trusted_plugins:
        workloads = Registry()
        workloads.load_trusted(trusted_plugins)
    workloads.validate(job.workload, parameters)
    if job.backend != "process":
        # Trusted calls run in the caller (which is a bounded dispatcher thread
        # for thread jobs). Cancellation is acknowledged only AFTER return.
        _ready(started, os.getpid(), time.monotonic())
        try:

            def check() -> None:
                if cancel.is_set():
                    raise CooperativeCancellation()
                if time.monotonic() - begin >= budget:
                    raise TimeoutError()

            output = workloads.run(job.workload, parameters, check)
        except CooperativeCancellation:
            return ExecutionResult(S.CANCELLED, None, time.monotonic() - begin)
        except TimeoutError:
            return ExecutionResult(S.TIMED_OUT, None, time.monotonic() - begin)
        except Exception as error:
            return ExecutionResult(
                S.FAILED, None, time.monotonic() - begin, type(error).__name__
            )
        duration = time.monotonic() - begin
        status = (
            S.CANCELLED
            if cancel.is_set()
            else S.TIMED_OUT
            if duration > job.timeout_seconds
            else S.SUCCEEDED
        )
        return ExecutionResult(
            status,
            output if status == S.SUCCEEDED else None,
            duration,
            startup_seconds=0.0,
            computation_seconds=duration,
            cleanup_seconds=0.0,
            process_id=os.getpid(),
        )
    with tempfile.TemporaryDirectory(prefix="icd-attempt-") as directory:
        request = Path(directory) / "request.json"
        response = Path(directory) / "response.json"
        request.write_text(job.to_json(), encoding="utf-8")
        env = dict(os.environ)
        env["ICD_WORKER_RELEASE_PROTOCOL"] = "1"
        env["ICD_TRUSTED_PLUGINS"] = json.dumps(trusted_plugins)
        # Explicitly bound native math thread pools; reservations remain advisory.
        for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            env[key] = str(job.resources.cpu_cores)
        package_root = str(Path(__file__).resolve().parent.parent)
        env["PYTHONPATH"] = package_root
        process: subprocess.Popen[bytes] | None = None
        family: ProcessFamily | None = None
        try:
            process = subprocess.Popen(
                [sys.executable, "-m", "icd.worker", str(request), str(response)]
                + ([str(artifact_root)] if artifact_root is not None else []),
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                start_new_session=os.name != "nt",
            )
            if process.poll() is not None:
                return ExecutionResult(
                    S.FAILED, None, time.monotonic() - begin, "WORKER_CRASH"
                )
            family = ProcessFamily(process)
            if process.stdin:
                process.stdin.write(b"R")
                process.stdin.flush()
            if isinstance(started, WorkerSignal):
                started.process_id = process.pid
            ready_at: float | None = None

            def read_ready() -> None:
                nonlocal ready_at
                ready_file = Path(directory) / "ready"
                if ready_at is None and ready_file.exists():
                    try:
                        ready_at = float(
                            json.loads(
                                _read_worker_file(ready_file, cancel, begin + budget)
                            )["monotonic"]
                        )
                    except (ValueError, KeyError):
                        return
                    _ready(started, process.pid, ready_at)

            status = S.SUCCEEDED
            while process.poll() is None:
                read_ready()
                if isinstance(started, WorkerSignal):
                    started.observed_monotonic = time.monotonic()
                if cancel.is_set():
                    status = S.CANCELLED
                    break
                if time.monotonic() - begin >= budget:
                    status = S.TIMED_OUT
                    break
                cancel.wait(0.01)
            read_ready()
            if status == S.SUCCEEDED and cancel.is_set():
                status = S.CANCELLED
            elif status == S.SUCCEEDED and time.monotonic() - begin >= budget:
                status = S.TIMED_OUT
            if status != S.SUCCEEDED:
                (Path(directory) / "cancel").touch()
                try:
                    process.wait(timeout=job.grace_seconds)
                except subprocess.TimeoutExpired:
                    pass
                _stop(process)
                return ExecutionResult(status, None, time.monotonic() - begin)
            if process.returncode != 0 or not response.exists():
                return ExecutionResult(
                    S.FAILED, None, time.monotonic() - begin, "WORKER_CRASH"
                )
            if response.stat().st_size > 16 * 1024 * 1024:
                return ExecutionResult(
                    S.FAILED, None, time.monotonic() - begin, "OUTPUT_TOO_LARGE"
                )
            payload = json.loads(_read_worker_file(response, cancel, begin + budget))
            if cancel.is_set() or time.monotonic() - begin >= budget:
                status = S.CANCELLED if cancel.is_set() else S.TIMED_OUT
                return ExecutionResult(status, None, time.monotonic() - begin)
            if payload.get("schema_version") != 1:
                raise ValueError("invalid worker response version")
            if "error" in payload:
                return ExecutionResult(
                    S.FAILED, None, time.monotonic() - begin, payload["error"]
                )
            return ExecutionResult(
                S.SUCCEEDED,
                payload["output"],
                time.monotonic() - begin,
                startup_seconds=max(0, ready_at - begin)
                if ready_at is not None
                else None,
                computation_seconds=payload.get("metrics", {}).get(
                    "computation_seconds"
                ),
                cleanup_seconds=max(
                    0,
                    time.monotonic()
                    - payload.get("metrics", {}).get(
                        "finished_monotonic", time.monotonic()
                    ),
                ),
                process_id=process.pid,
                peak_memory_mb=payload.get("metrics", {}).get("peak_memory_mb"),
            )
        except (OSError, ValueError, KeyError) as error:
            if cancel.is_set() or time.monotonic() - begin >= budget:
                status = S.CANCELLED if cancel.is_set() else S.TIMED_OUT
                return ExecutionResult(status, None, time.monotonic() - begin)
            return ExecutionResult(
                S.FAILED, None, time.monotonic() - begin, type(error).__name__
            )
        finally:
            if process is not None:
                _stop(process)
                if process.stdin:
                    process.stdin.close()
            if family is not None:
                family.close()
