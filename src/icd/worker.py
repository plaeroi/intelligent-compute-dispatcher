"""Importable Windows-compatible worker entry point; internal protocol only."""

import json
import os
import sys
import threading
import time
from pathlib import Path

from .contracts import JobDefinition
from .workloads import CooperativeCancellation, registry


def main() -> int:
    if os.environ.get("ICD_WORKER_RELEASE_PROTOCOL") == "1" and os.read(0, 1) != b"R":
        return 75

    def parent_watchdog() -> None:
        # EOF means the owning dispatcher died or closed its lifetime pipe.
        # The built-in worker has no child processes or external side effects.
        os.read(0, 1)
        if sys.platform != "win32" and os.getpgrp() == os.getpid():
            import signal

            os.killpg(os.getpgrp(), signal.SIGKILL)
        os._exit(75)

    threading.Thread(target=parent_watchdog, daemon=True).start()
    request, response = map(Path, sys.argv[1:3])
    if request.stat().st_size > 65536:
        return 2
    job = JobDefinition.from_dict(json.loads(request.read_text(encoding="utf-8")))
    plugins = json.loads(os.environ.get("ICD_TRUSTED_PLUGINS", "[]"))
    if plugins:
        registry.load_trusted(tuple(plugins))
    parameters = job.parameters
    if job.input_artifacts:
        from .artifacts import ArtifactStore

        if len(sys.argv) != 4:
            return 2
        parameters = ArtifactStore(Path(sys.argv[3])).parameters(job)
    registry.validate(job.workload, parameters)
    ready_file = request.with_name("ready.tmp")
    ready_file.write_text(
        json.dumps(
            {"schema_version": 1, "monotonic": time.monotonic(), "pid": os.getpid()}
        )
    )
    os.replace(ready_file, request.with_name("ready"))
    compute_begin = time.monotonic()
    try:

        def check() -> None:
            if request.with_name("cancel").exists():
                raise CooperativeCancellation()

        payload = {
            "schema_version": 1,
            "output": registry.run(job.workload, parameters, check),
        }
    except Exception as error:
        payload = {"schema_version": 1, "error": type(error).__name__}
    finished = time.monotonic()
    peak_memory: float | None = None
    if sys.platform != "win32":
        import resource

        peak_memory = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
            1024**2 if sys.platform == "darwin" else 1024
        )
    else:
        try:
            import importlib

            process = importlib.import_module("psutil").Process()
            peak_memory = process.memory_info().peak_wset / 1024**2
        except (ImportError, OSError, AttributeError):
            pass
    payload["metrics"] = {
        "computation_seconds": finished - compute_begin,
        "finished_monotonic": finished,
        "peak_memory_mb": peak_memory,
    }
    temporary = response.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
    os.replace(temporary, response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
