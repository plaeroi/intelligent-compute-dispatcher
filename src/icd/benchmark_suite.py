"""Ten measured local scenarios, including explicit owned-worker fault injection."""

from __future__ import annotations

import json
import os
import platform
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .contracts import JobDefinition, ResourceRequest, positive_integer
from .contracts import JobStatus as S
from .dispatcher import Dispatcher
from .workloads import registry

SCENARIOS = (
    "single_cpu",
    "many_small",
    "cpu_parallel",
    "mixed_cpu_io",
    "priority",
    "fair_share",
    "resource_saturation",
    "worker_crash",
    "timeout_cancellation",
    "restart_recovery",
)


def _scenario(name: str, root: Path, count: int, workers: int) -> dict[str, Any]:
    policy = name if name in {"priority", "fair_share"} else "fifo"
    slots = 1 if name in {"single_cpu", "priority", "fair_share"} else workers
    with Dispatcher(
        root, capacity=ResourceRequest(slots, slots * 128, slots), policy=policy
    ) as dispatcher:
        definitions: list[JobDefinition] = []

        def submit(
            workload: str = "cpu",
            parameters: dict[str, Any] | None = None,
            **kwargs: Any,
        ) -> str:
            job = JobDefinition(
                id=f"job-{len(definitions)}",
                workload=workload,
                parameters=parameters or {"iterations": 100000},
                **kwargs,
            )
            definitions.append(job)
            return dispatcher.submit(job)

        begin = time.monotonic()
        note = None
        if name == "restart_recovery":
            # A real abrupt owner exit at an active durable-state boundary. No
            # fabricated computation time is assigned to the injected attempt.
            dispatcher.close()
            script = """
import os,sys,time
from icd.dispatcher import Dispatcher
from icd.contracts import JobDefinition,JobStatus as S,RetryPolicy
d=Dispatcher(sys.argv[1])
d.submit(JobDefinition(id="recover",workload="cpu",parameters={"iterations":100000},retry=RetryPolicy(max_attempts=2,backoff_seconds=0)))
for state in (S.ADMITTED,S.STARTING,S.RUNNING):d.store.transition("recover",state,"BENCHMARK_CRASH_BOUNDARY")
with d.store.transaction():d.store.connection.execute("INSERT INTO attempts(job_id,number,started,status) VALUES ('recover',1,?,'RUNNING')",(time.time(),))
os._exit(23)
"""
            child = subprocess.run(
                [sys.executable, "-c", script, str(root)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if child.returncode != 23:
                raise RuntimeError(f"recovery injection failed: {child.stderr[:200]}")
            with Dispatcher(root) as recovered:
                recovered.run_until_idle()
                valid = recovered.result("recover") == registry.run(
                    "cpu", {"iterations": 100000}
                )
                metrics = recovered.metrics()
                rows = recovered.jobs()
                decision_order: list[str] = []
            note = "Actual owner exit with injected active durable attempt; abandoned computation duration is unknown."
            return {
                "elapsed_seconds": time.monotonic() - begin,
                "validated": valid,
                "definitions": [json.loads(r["spec"]) for r in rows],
                "statuses": [r["status"] for r in rows],
                "attempts": metrics["attempts"],
                "decisions": decision_order,
                "note": note,
            }
        if name == "single_cpu":
            submit()
        elif name == "many_small":
            for _ in range(count):
                submit("primes", {"limit": 100})
        elif name in {"cpu_parallel", "resource_saturation"}:
            for _ in range(count):
                submit()
        elif name == "mixed_cpu_io":
            for i in range(count):
                if i % 2:
                    submit("file_processing", {"lines": 10000}, backend="thread")
                else:
                    submit()
        elif name == "priority":
            for priority in (0, 20, 10):
                submit(priority=priority)
        elif name == "fair_share":
            for project in ("alpha", "alpha", "beta", "beta"):
                submit(project=project)
        elif name == "worker_crash":
            job_id = submit(parameters={"iterations": 100000000})
            with ThreadPoolExecutor() as driver:
                future = driver.submit(dispatcher.run_until_idle)
                dispatcher.wait_for_status(job_id, {S.RUNNING}, timeout=15)
                record = next(
                    w for w in dispatcher.workers()["items"] if w["job_id"] == job_id
                )
                if record["backend"] != "process" or not record["process_id"]:
                    raise RuntimeError("owned worker identity unavailable")
                os.kill(record["process_id"], signal.SIGTERM)
                future.result(timeout=15)
            note = "Terminated only the process owned by this temporary benchmark workspace after its ready handshake."
        elif name == "timeout_cancellation":
            queued = submit()
            dispatcher.cancel(queued)
            submit(
                parameters={"iterations": 100000000},
                timeout_seconds=0.001,
                grace_seconds=0,
            )
            running = submit(parameters={"iterations": 100000000})
            with ThreadPoolExecutor() as driver:
                future = driver.submit(dispatcher.run_until_idle)
                dispatcher.wait_for_status(running, {S.RUNNING}, timeout=15)
                dispatcher.cancel(running)
                future.result(timeout=15)
        if name not in {"worker_crash", "timeout_cancellation"}:
            dispatcher.run_until_idle()
        elapsed = time.monotonic() - begin
        rows = dispatcher.jobs()
        valid = True
        for job in definitions:
            row = dispatcher.status(job.id)
            if row["status"] == S.SUCCEEDED.value:
                valid = valid and dispatcher.result(job.id) == registry.run(
                    job.workload, job.parameters
                )
            elif name not in {"worker_crash", "timeout_cancellation"}:
                valid = False
        with dispatcher.store._lock:
            decision_order = [
                r[0]
                for r in dispatcher.store.connection.execute(
                    "SELECT job_id FROM decisions ORDER BY sequence"
                )
            ]
        if name == "priority":
            valid = valid and decision_order == ["job-1", "job-2", "job-0"]
        if name == "fair_share":
            valid = valid and decision_order == ["job-0", "job-2", "job-1", "job-3"]
        if name == "worker_crash":
            valid = valid and rows[0]["status"] == "FAILED"
        if name == "timeout_cancellation":
            valid = valid and [r["status"] for r in rows] == [
                "CANCELLED",
                "TIMED_OUT",
                "CANCELLED",
            ]
        metrics = dispatcher.metrics()
        if name == "resource_saturation":
            valid = valid and all(
                s["active_slots"] <= slots
                and s["reserved_cpu"] <= slots
                and s["reserved_memory_mb"] <= 128 * slots
                for s in metrics["history"]
            )
        return {
            "elapsed_seconds": elapsed,
            "validated": valid,
            "definitions": [json.loads(j.to_json()) for j in definitions],
            "statuses": [r["status"] for r in rows],
            "attempts": metrics["attempts"],
            "decisions": decision_order,
            "peak_reserved_slots": max(
                (s["active_slots"] for s in metrics["history"]), default=0
            ),
            "note": note,
        }


def benchmark_suite(
    *, trials: int = 3, jobs: int = 8, workers: int = 2
) -> dict[str, Any]:
    for name, value, maximum in (
        ("trials", trials, 30),
        ("jobs", jobs, 1000),
        ("workers", workers, 32),
    ):
        positive_integer(value, name, maximum)
    scenarios = []
    for name in SCENARIOS:
        runs = []
        for _ in range(trials):
            with tempfile.TemporaryDirectory(prefix=f"icd-{name}-") as root:
                runs.append(_scenario(name, Path(root), jobs, workers))
        samples = [r["elapsed_seconds"] for r in runs]
        scenarios.append(
            {
                "name": name,
                "validated": all(r["validated"] for r in runs),
                "trials": trials,
                "median_seconds": statistics.median(samples),
                "population_stdev_seconds": statistics.pstdev(samples),
                "throughput_jobs_per_second": statistics.median(
                    len(r["definitions"]) / r["elapsed_seconds"] for r in runs
                ),
                "runs": runs,
            }
        )
    return {
        "schema_version": 1,
        "hardware": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
            "processor": platform.processor(),
        },
        "worker_count": workers,
        "time_basis": "monotonic elapsed; includes submission, startup, execution, persistence and recovery injection where applicable",
        "scenarios": scenarios,
    }
