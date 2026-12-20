"""Reproducible equivalent-work comparison; never claims a speedup in advance."""

from __future__ import annotations

import os
import platform
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from .contracts import JobDefinition, ResourceRequest, positive_integer
from .dispatcher import Dispatcher
from .workloads import registry


def benchmark(
    *, trials: int = 3, jobs: int = 4, workers: int = 2, iterations: int = 100000
) -> dict[str, Any]:
    for name, value, maximum in [
        ("trials", trials, 100),
        ("jobs", jobs, 1000),
        ("workers", workers, 32),
    ]:
        positive_integer(value, name, maximum)
    parameters = registry.validate("cpu", {"iterations": iterations})
    reference = registry.run("cpu", parameters)
    measurements: dict[str, Any] = {}
    for mode in ("sequential", "parallel"):
        samples = []
        execution_samples: list[float] = []
        for trial in range(trials):
            slots = 1 if mode == "sequential" else workers
            with tempfile.TemporaryDirectory(prefix="icd-benchmark-") as directory:
                with Dispatcher(
                    Path(directory), capacity=ResourceRequest(slots, 128 * slots, slots)
                ) as dispatcher:
                    ids = [
                        dispatcher.submit(
                            JobDefinition(workload="cpu", parameters=parameters)
                        )
                        for _ in range(jobs)
                    ]
                    start = time.monotonic()
                    dispatcher.run_until_idle()
                    elapsed = time.monotonic() - start
                    for job_id in ids:
                        if dispatcher.result(job_id) != reference:
                            raise RuntimeError("BENCHMARK_OUTPUT_MISMATCH")
                    samples.append(elapsed)
                    execution_samples.extend(
                        a["duration"] for a in dispatcher.metrics()["attempts"]
                    )
        median = statistics.median(samples)
        measurements[mode] = {
            "samples_seconds": samples,
            "median_seconds": median,
            "population_stdev_seconds": statistics.pstdev(samples),
            "throughput_jobs_per_second": jobs / median,
            "attempt_duration_median_seconds": statistics.median(execution_samples),
        }
    return {
        "schema_version": 1,
        "hardware": {
            "os": platform.platform(),
            "processor": platform.processor(),
            "logical_cpus": os.cpu_count(),
            "python": platform.python_version(),
        },
        "workload": "cpu",
        "parameters": parameters,
        "worker_count": workers,
        "job_count": jobs,
        "trials": trials,
        "validated_outputs": True,
        "time_basis": "monotonic; includes process startup and orchestration; excludes submission",
        **measurements,
    }
