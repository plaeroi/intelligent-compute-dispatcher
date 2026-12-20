# ICD delivery and verification — 2026-12-13

Version **0.1.0rc1** is a locally built release candidate. Implementation and available local qualification are complete. macOS runtime qualification remains pending external execution; authored CI has not been pushed or run. No changes were committed, pushed or published. No absence-of-all-defects or hostile-code isolation claim is made.

## Delivered repository and phases

| Path | Delivered responsibility |
| --- | --- |
| src/icd | Versioned contracts, six-policy scheduler, resource ledger, three execution backends, workers, SQLite, artifacts/catalog, telemetry, SDK, CLI, authenticated API |
| src/icd/static | Packaged production React Studio |
| studio | TypeScript source, numerical chart helpers, unit and browser tests |
| tests | Lifecycle, numerical, concurrency, persistence/recovery, artifact, security, API and packaging regressions |
| examples | Scientific JSON jobs and separately installable trusted plugin fixture |
| scripts, START_ICD.cmd | Project-root-safe launch and installed-wheel verification |
| docs | Architecture, API, workload assumptions, benchmark and audit evidence |
| .github/workflows | Proposed Windows/Linux/macOS and Python 3.11–3.14 CI |
| dist (ignored) | Locally generated 0.1.0rc1 wheel and source archive |

The ten implementation phases cover foundations/contracts; deterministic scheduling; process/thread/inline execution; transactional durability/recovery; policies/measurements/benchmarks; API/SDK; Studio; scientific inputs/artifacts/plugins; hardening; packaging/documentation. Modules are grouped by ownership rather than empty planned directories.

## Capabilities

Eight real workloads implement primes, matrix products, integration, seeded Monte Carlo, statistics, CPU, memory and generated-file I/O. `icd workloads` gives defaults and numerical limits; [assumptions](WORKLOADS.md) explain reference results. The synchronous `icd.sdk` API, JSON CLI and authenticated loopback HTTP API share the same dispatcher.

Execution supports fresh-interpreter processes, bounded trusted threads and inline calls on the dispatch caller. Cancellation/deadlines, startup failure, worker crash, retries, backoff and parent loss have regressions. Windows Job Objects and POSIX process groups clean up ordinary descendants. Native calls/threads require return or checkpoints; reservations are advisory accounting, not OS quotas.

Policies are FIFO, priority, shortest estimate, normalized best fit, aging and estimated core-second project fair share. Stable ties, dependency/resource/retry explanations, waiting deadlines and reserved retry queue positions are implemented. Aging/fair-share prevent endless small-job backfill behind selected ready work under finite execution assumptions. Capacity edits validate aggregate live reservations as well as individual requests.

SQLite schema 6 uses one OS owner, WAL/FULL synchronization, explicit transactions and nested savepoints. Completion atomically records status, attempt, provenance and artifact reference. Recovery preserves completed outputs, never guesses success, and reconciles abandoned attempts within retry budgets. Injected disk/journal failures fail closed while cleanup still releases ownership. [Architecture](ARCHITECTURE.md) documents transaction and clock assumptions.

Artifacts support SHA-256 JSON, finite CSV and safe numeric NPY, explicit input references, bounded previews/downloads, pins and conservative dry-run-first collection. No pickle or arbitrary paths. Explicit installed entry-point plugin allowlists propagate to process workers; the optional fixture is disabled by default and remains trusted code.

Studio provides nine workspaces: real submission, status/cancellation/inspection, execution timelines, throughput, queue-wait and retry analytics, worker PID/readiness/history, queue gates, artifact import/preview/download/retention, policy/capacity/plugin settings and session rotation. Data comes from actual measurements; unavailable values stay unavailable. Host telemetry, process peak memory, advisory reservations and restored-time estimates have separate labels. Mobile/keyboard workflows and stale-token handling are covered.

## Verification evidence

| Check | Observed result |
| --- | --- |
| Windows Python 3.14.3 full pytest | 283 passed, 1 skipped; 29.40 seconds |
| Windows Python 3.11.16 | 282 passed, 2 skipped; 39.35 seconds |
| Windows Python 3.12.14 | 282 passed, 2 skipped; 40.76 seconds |
| Windows Python 3.13.15 | 282 passed, 2 skipped; 34.39 seconds |
| Linux/WSL Ubuntu Python 3.14.4 | 282 passed, 2 skipped; 59.08 seconds |
| Ruff lint and format | All checks passed; 65 files formatted |
| Strict mypy | 21 source files; Windows, Linux and Darwin static targets checked |
| Frontend unit tests | 5 passed |
| Production Studio build | TypeScript and Vite passed |
| Edge end-to-end | 5 passed; 10.2 seconds |
| Wheel/source packaging | Wheel and source archive built with Studio; a wheel rebuilt successfully from the source archive |
| Fresh Linux wheel environment | Isolated site-packages import, packaged Studio, real process result, provenance and reopen passed |
| Fresh Windows wheel environment | Imported from site-packages under isolated Python; static assets, actual process computation, numerical result, provenance and restart passed; doctor passed |
| Node dependency audit | 0 vulnerabilities; docs/npm-audit.json |
| Python dependency audit | No known vulnerabilities reported; docs/python-audit.json |

The suite contains 169 parameterized state-edge checks; the total is not a claim of hundreds of independent integration scenarios. Windows skips concern symlink privileges and, in secondary environments, the deliberately absent optional plugin fixture. Linux skips the Windows-specific parent-loss test and absent fixture. Main Windows tests exercise the installed optional fixture. Tests use isolated workspaces and preserve the user's live jobs. An independent read-only code review identified shutdown cleanup after journal failure and aggregate-capacity editing defects; both were reproduced, fixed and covered by regression tests.

Browser cases verify real compute/results/provenance/analytics/theme, invalid credentials, artifact-backed computation and download/settings/workers/queue, mobile and keyboard access, malformed input, and token rotation invalidating old credentials. This is functional accessibility coverage, not a comprehensive WCAG certification.

Dependency and OS tests describe this execution only. macOS static checking does not establish macOS runtime support. Proposed CI spans all three systems and Python versions; remote execution awaits publication authorization.

## Reproducible benchmarks

`benchmark-suite-windows.json` records all ten requested scenarios with three trials each: single CPU, many small jobs, CPU parallelism, mixed CPU/I/O, priority, fair share, resource saturation, worker crash, timeout/cancellation and restart recovery. Raw definitions, attempts, decisions, hardware, elapsed samples, medians, population standard deviations and throughput are retained. The recovery scenario abruptly exits a real owner at a durable active-attempt boundary; it does not claim an abandoned computation completed. Crash injection targets only a verified owned worker PID. Validation checks actual numerical outputs or expected failure/lifecycle outcomes.


| Scenario | Median seconds | Jobs/second | Validated |
| --- | ---: | ---: | --- |
| single_cpu | 0.365 | 2.74 | Yes |
| many_small | 1.954 | 4.09 | Yes |
| cpu_parallel | 1.999 | 4.00 | Yes |
| mixed_cpu_io | 0.944 | 8.47 | Yes |
| priority | 1.337 | 2.24 | Yes |
| fair_share | 1.669 | 2.40 | Yes |
| resource_saturation | 1.889 | 4.24 | Yes |
| worker_crash | 0.422 | 2.37 | Yes |
| timeout_cancellation | 0.465 | 6.45 | Yes |
| restart_recovery | 1.307 | 0.76 | Yes |

`benchmark-windows.json` separately compares four equivalent CPU jobs sequentially and with two process slots over three trials, one million iterations per job. The sequential median was 2.497810 seconds (population standard deviation 0.150304), versus 1.365996 seconds (0.012665) with two slots. Both output sets validated. Results apply to the recorded machine, parameters and system load only; no universal speedup is promised. Re-run with the README commands.

## Security, operations and release limits

Bearer sessions expire after 24 hours by default and rotate through authenticated controls; secrets never belong in URLs. Host/exact-Origin checks, JSON depth/size bounds, immutable artifact validation, bounded streams and explicit plugin trust are implemented. Logs rotate at 2 MiB with three backups; access logging is disabled. This is trusted local computation, not an untrusted-code sandbox, remote service, distributed worker system or exactly-once executor. [SECURITY.md](../SECURITY.md) documents boundaries.

Durable journals and referenced artifacts grow with use. Archive closed workspaces; GC only removes eligible unreferenced content. Keep SQLite on a controlled local filesystem. Atomic file fsync and SQLite tests do not demonstrate every filesystem's physical power-loss behavior. Same-user malicious filesystem races, escaping trusted plugins and arbitrary native-code interruption are outside scope.

The remaining platform release blocker is executing macOS runtime/install/browser qualification. Broader external security review and clean physical-machine qualification are recommended before a public stable release. There are no known unresolved critical findings in the performed local checks, which cannot prove none exist. No remote execution, GPU scheduling, container sandbox or multi-node service is claimed.

## Install, launch and stop

See [README](../README.md) for exact Windows environment/install/test/build commands. Double-click START_ICD.cmd or run scripts/Start-Studio.ps1. Open http://127.0.0.1:8765 and use the launcher-displayed full session.token path. A session token is the local API password. Stop a foreground launcher with Ctrl+C. While Studio owns its workspace, use its API rather than opening the same database from an offline CLI.

The user's workspace was backed up with SQLite's backup API before the final idle restart. The running server reports 0.1.0rc1 with healthy dispatch and final Studio assets. Both existing successful jobs retained their statuses/output hashes and both results were read successfully through the authenticated API. No live-user collection or job deletion is part of release verification.

## Acceptance review

| Directive criteria | Evidence and disposition |
| --- | --- |
| 1–3: validation, deterministic scheduling, accounting | Contract/state/policy tests, aggregate reservation and queue regressions pass |
| 4–6: Windows workers, cancellation/timeouts, retries | Fresh-process, process-family, bounded retry and deadline tests pass |
| 7–9: recovery, artifact integrity, authentication | Commit-boundary exit/storage failure, hash/format and auth/rotation tests pass |
| 10–12: actual Studio data, reproducible benchmarks, tests | Five browser workflows, ten three-trial scenarios and available runtime matrices pass |
| 13–14: documentation and packaging | Current API/architecture/operations guides, wheel/source builds and fresh Windows/Linux installs verified |
| 15: critical security findings | No unresolved critical finding identified by performed review/tests; no universal security assurance |
| 16: unimplemented scope | macOS runtime qualification pending; remote/GPU/container/distributed execution explicitly excluded |

Recommended next action before public stable publication: execute the authored macOS CI and external release/security qualification. Publishing and account access were not authorized or performed. Installations and verification tools remained in project-local environments.

Packaging verification initially hit sandbox cache permissions; a rerun with workspace-local TEMP/TMP/PIP_CACHE_DIR outside the sandbox passed. No product workaround or global environment change was required.
