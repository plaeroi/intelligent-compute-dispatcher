"""PowerShell-compatible JSON command interface."""

import argparse
import json
import os
import platform
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .workloads import registry


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="icd")
    parser.add_argument("--workspace", default=".icd")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in (
        "info",
        "doctor",
        "workloads",
        "jobs",
        "run",
        "workers",
        "metrics",
        "artifacts",
        "settings",
        "schemas",
        "plugins",
    ):
        sub.add_parser(command)
    submit = sub.add_parser("submit")
    submit.add_argument("spec", type=Path)
    submit.add_argument("--wait", action="store_true")
    for command in ("status", "cancel", "result", "provenance", "events"):
        sub.add_parser(command).add_argument("id")
    artifact_import = sub.add_parser("artifact-import")
    artifact_import.add_argument("file", type=Path)
    artifact_import.add_argument("--format", choices=["json", "npy", "csv"])
    sub.add_parser("artifact-preview").add_argument("id")
    download = sub.add_parser("artifact-download")
    download.add_argument("id")
    download.add_argument("file", type=Path)
    gc = sub.add_parser("artifact-gc")
    gc.add_argument("--apply", action="store_true")
    gc.add_argument("--min-age-seconds", type=float, default=86400)
    sub.add_parser("configure").add_argument("file", type=Path)
    bench = sub.add_parser("benchmark")
    bench.add_argument("--trials", type=int, default=3)
    bench.add_argument("--jobs", type=int, default=4)
    bench.add_argument("--workers", type=int, default=2)
    bench.add_argument("--iterations", type=int, default=100000)
    bench.add_argument(
        "--suite", action="store_true", help="Run all ten benchmark scenarios"
    )
    studio = sub.add_parser("studio")
    studio.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    output: Any
    exit_code = 0
    if args.command == "schemas":
        from .schemas import contract_schemas

        output = contract_schemas()
    elif args.command == "plugins":
        import importlib.metadata

        output = {
            "installed": [
                e.name for e in importlib.metadata.entry_points(group="icd.workloads")
            ],
            "note": "Installed plugins are disabled unless explicitly trusted in workspace settings.",
        }
    elif args.command == "workloads":
        output = {
            name: {
                "version": item.version,
                "defaults": item.defaults,
                "limits": item.limits,
            }
            for name, item in registry.entries.items()
        }
    elif args.command in {"info", "doctor"}:
        output = {
            "version": __version__,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "remote_execution": False,
        }
        if args.command == "doctor":
            import sqlite3

            from .contracts import JobDefinition, JobStatus
            from .execution import execute

            result = execute(JobDefinition(workload="primes", parameters={"limit": 10}))
            with sqlite3.connect(":memory:") as connection:
                sqlite_ok = connection.execute("SELECT 1").fetchone()[0] == 1
            checks = {
                "sqlite": sqlite_ok,
                "process_execution": result.status == JobStatus.SUCCEEDED
                and result.output == {"primes": [2, 3, 5, 7]},
            }
            output["checks"] = checks
            exit_code = 0 if all(checks.values()) else 1
    elif args.command == "benchmark":
        from .benchmarks import benchmark

        try:
            if args.suite:
                from .benchmark_suite import benchmark_suite

                output = benchmark_suite(
                    trials=args.trials, jobs=args.jobs, workers=args.workers
                )
            else:
                output = benchmark(
                    trials=args.trials,
                    jobs=args.jobs,
                    workers=args.workers,
                    iterations=args.iterations,
                )
        except ValueError as error:
            print(
                json.dumps(
                    {"error": {"code": "INVALID_BENCHMARK", "message": str(error)}}
                ),
                file=sys.stderr,
            )
            return 2
    elif args.command == "studio":
        token = os.environ.get("ICD_SESSION_TOKEN", "")
        if len(token) < 32:
            print(
                "Set ICD_SESSION_TOKEN to a random token of at least 32 characters.",
                file=sys.stderr,
            )
            return 2
        try:
            import uvicorn

            from .api import create_app
            from .security import local_log_config
        except ImportError:
            print("Install ICD with the [api] extra.", file=sys.stderr)
            return 2
        uvicorn.run(
            create_app(
                args.workspace,
                token=token,
                token_file=Path(args.workspace) / "session.token",
            ),
            host="127.0.0.1",
            port=args.port,
            access_log=False,
            log_config=local_log_config(Path(args.workspace)),
        )
        return 0
    else:
        from .contracts import JobDefinition
        from .dispatcher import Dispatcher

        try:
            with Dispatcher(args.workspace) as dispatcher:
                if args.command == "submit":
                    if args.spec.stat().st_size > 65536:
                        raise ValueError("job exceeds 64 KiB")
                    job = JobDefinition.from_dict(
                        json.loads(args.spec.read_text(encoding="utf-8-sig"))
                    )
                    job_id = dispatcher.submit(job)
                    if args.wait:
                        dispatcher.run_until_idle()
                    output = {
                        "id": job_id,
                        "status": dispatcher.status(job_id)["status"],
                    }
                    if args.wait and output["status"] != "SUCCEEDED":
                        exit_code = 1
                elif args.command == "run":
                    dispatcher.run_until_idle()
                    output = dispatcher.metrics()
                elif args.command == "jobs":
                    output = dispatcher.jobs()
                elif args.command == "metrics":
                    output = dispatcher.metrics()
                elif args.command == "workers":
                    output = dispatcher.workers()
                elif args.command == "artifacts":
                    output = dispatcher.list_artifacts()
                elif args.command == "settings":
                    output = dispatcher.settings()
                elif args.command == "configure":
                    if args.file.stat().st_size > 65536:
                        raise ValueError("settings exceed 64 KiB")
                    output = dispatcher.configure(
                        json.loads(args.file.read_text(encoding="utf-8-sig"))
                    )
                elif args.command == "artifact-import":
                    if args.file.stat().st_size > dispatcher.artifacts.max_bytes:
                        raise ValueError("artifact exceeds 16 MiB")
                    output = dispatcher.catalog.import_bytes(
                        args.file.read_bytes(),
                        args.format or args.file.suffix.lstrip("."),
                    )
                elif args.command == "artifact-preview":
                    output = dispatcher.preview_artifact(args.id)
                elif args.command == "artifact-download":
                    data = dispatcher.artifacts._read_bytes(args.id)
                    args.file.write_bytes(data)
                    output = {
                        "sha256": args.id,
                        "bytes": len(data),
                        "path": str(args.file),
                    }
                elif args.command == "artifact-gc":
                    output = dispatcher.collect_artifacts(
                        dry_run=not args.apply, min_age_seconds=args.min_age_seconds
                    )
                elif args.command == "cancel":
                    dispatcher.cancel(args.id)
                    output = dispatcher.status(args.id)
                else:
                    output = getattr(dispatcher, args.command)(args.id)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            print(
                json.dumps(
                    {"error": {"code": type(error).__name__, "message": str(error)}}
                ),
                file=sys.stderr,
            )
            return 2
    print(json.dumps(output, indent=2))
    return exit_code
