# Intelligent Compute Dispatcher

Researchers sharing local compute capacity can start with this **release candidate**. Schedule trusted local workloads with resource admission, persistent job state, retries and cancellation.

[Release notes](RELEASE_NOTES.md) · [Wider ecosystem and tested integrations](ECOSYSTEM.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)

## First run and checks

From a clean checkout with Python 3.14 in an activated virtual environment, run the following commands. Use a fresh working directory for examples that write results.

~~~shell
python -m pip install -e ".[dev,api,metrics]"
icd submit examples/primes.json --wait
python -m pytest -q
~~~

Plugins run trusted code. Admission accounting does not enforce OS quotas. Keep the authenticated API local.

ICD runs registered scientific computations in a local, durable workspace. It provides a Python SDK, JSON CLI, optional authenticated loopback API, and React monitoring Studio. Version **0.1.0rc1** is a local preview for trusted workloads. See [Studio notices](THIRD_PARTY_NOTICES.txt). See the [verification report](docs/READINESS.md) for measured evidence and platform limits.

## Install on Windows

Python 3.11–3.14 is supported. Local verification covers Windows 11 with all four Python versions and Linux with Python 3.14. macOS runtime checks are pending external CI. Node is needed only when rebuilding Studio.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev,api,metrics]"
```

The checkout includes a built Studio. To rebuild it:

```powershell
Set-Location studio
npm ci
npm run build
Set-Location ..
```

## Run a job

```powershell
.\.venv\Scripts\icd.exe workloads
.\.venv\Scripts\icd.exe submit examples/primes.json --wait
.\.venv\Scripts\icd.exe jobs
.\.venv\Scripts\icd.exe metrics
```

Use `icd status ID`, `icd result ID`, `icd events ID`, `icd provenance ID`, and `icd cancel ID` to inspect or cancel a job. Commands emit JSON. `submit` without `--wait` persists the job; `icd run` executes pending jobs. `--workspace PATH` precedes the command and defaults to `.icd`. Workspaces have one owner; offline CLI commands cannot open a workspace while its API service owns it. Use Studio/the authenticated API while the server is running.

## Launch Studio

Double-click `START_ICD.cmd` in this checkout, or run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Start-Studio.ps1
```

Open http://127.0.0.1:8765 and paste your session token into the login form. The launcher prints the **full path** of `.icd/session.token` and a command to copy it. A session token is the local API password; keep it private. Tokens expire after 24 hours by default; rotate in Studio Settings. The browser holds it in memory. Stop the foreground server with **Ctrl+C**; queued work stays durable. Process workers are cancelled and joined. Trusted thread/native calls can delay shutdown until a checkpoint or return.

For an installed package outside this checkout, set `ICD_SESSION_TOKEN` to at least 32 cryptographically random characters and run `icd studio`. The CLI binds only to loopback. Never put tokens in URLs.

## Python SDK

```python
from icd.sdk import Dispatcher, JobDefinition, ResourceRequest

with Dispatcher(
    "my-workspace", capacity=ResourceRequest(2, 1024, 2), policy="fair_share"
) as dispatcher:
    job_id = dispatcher.submit(
        JobDefinition(workload="monte_carlo", parameters={"samples": 10000, "seed": 42})
    )
    dispatcher.run_until_idle()
    print(dispatcher.result(job_id))
    print(dispatcher.provenance(job_id))
```

The context manager owns SQLite, reservations, and worker cleanup. `run_until_idle()` blocks until the current eligible queue and retries drain. Another thread may submit or cancel jobs. Call `close()` when not using a context manager. Job IDs must be unique; duplicate submissions fail explicitly. Dependencies must already exist, forming a stable topological submission order; any unsuccessful prerequisite fails its dependents.

## Implemented behavior

- Eight bounded built-ins: primes, matrix multiplication, integration, Monte Carlo, statistics, CPU, memory and generated-file processing.
- Fresh interpreter processes with JSON exchange, bounded thread execution, and trusted same-process calls. Cooperative checkpoints, process timeout escalation, global deadlines and cancellation acknowledgment.
- FIFO, priority, shortest estimate, resource best fit, aging and estimated core-second fair share. Stable insertion-order ties; no claim of optimal scheduling.
- Advisory CPU/MiB/slot reservations, queue bounds, SQLite WAL state/events/attempts/decisions, bounded metric snapshots, retries and idempotent restart reconciliation.
- SHA-256 JSON, numeric NumPy and CSV artifacts, input references, bounded previews/downloads, pins and explicit dry-run-first garbage collection.
- Authenticated management API and nine Studio workspaces with real attempt timelines, throughput, queue wait, retry analysis, worker PIDs/health, artifacts, validated runtime settings, session rotation, exports and themes.

Reservations are **not OS quotas**. Installed Python code is trusted, and ICD is **not a sandbox**. Remote execution is disabled. See [security boundaries](SECURITY.md), [architecture](docs/ARCHITECTURE.md), [workload assumptions](docs/WORKLOADS.md) and [API usage](docs/API.md).

## Verify and package

```powershell
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\mypy.exe src
.\.venv\Scripts\python.exe -m pytest -q
Set-Location studio
npm test -- --run
npm run build
npx playwright test
Set-Location ..
.\.venv\Scripts\python.exe -m build --no-isolation
```

Browser tests use installed Edge on Windows. Elsewhere install Playwright Chromium. Tests use an isolated temporary workspace and a dedicated test token. Benchmark equivalent validated CPU workloads with `icd benchmark --trials 3 --jobs 4 --workers 2 --iterations 1000000`. Results depend on workload size, startup overhead, hardware and system load; no universal speedup is promised.

Run the ten-scenario evidence suite with `icd benchmark --suite --trials 3 --jobs 8 --workers 2`. See [benchmark results](docs/benchmark-suite-windows.json). Timings include real execution and injected failure/recovery boundaries.

## Artifacts and extensions

`icd artifact-import data.csv` imports finite numeric CSV; `.npy` and JSON are supported. Use `input_artifacts={"values": "SHA256"}` on a statistics job, or `a`/`b` on a matrix job. Referenced parameters must be omitted from inline `parameters`. Studio provides import, preview and download controls. `icd artifact-gc` is a dry run; deletion requires `--apply`, retains pinned/referenced content and defaults to a 24-hour grace period.

Installed `icd.workloads` entry-point factories are loaded only by explicit allowlist in Settings or `icd configure`. The working example in `examples/trusted_plugin` is optional, disabled by default and trusted Python code. Remote workers and arbitrary source-file jobs are excluded.

## Public preview

Experimental local release. Release checks used Windows with Python 3.14. Other platforms depend on the tested configurations for each component. Only enable trusted plugins. Resource admission is not OS isolation.

After installing development dependencies, run `python -m pytest` from the repository root. See [license](LICENSE), [contributing](CONTRIBUTING.md) and [security reporting](SECURITY.md).
