# Local API

Run `icd studio` with a random ICD_SESSION_TOKEN of at least 32 characters. Every API request requires `Authorization: Bearer TOKEN`. The supplied launcher manages .icd/session.token. Default token lifetime is 24 hours, with rotation in Studio. No secrets in URLs, cookies or wildcard CORS; exact Origin and Host checks apply.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | /api/health, /api/info | Runner health, version, workload limits |
| GET / POST | /api/jobs | SQL-paginated jobs / submit definition |
| GET | /api/jobs/{id} | Durable record and canonical specification |
| POST | /api/jobs/{id}/cancel | Request cancellation; may remain CANCELLING |
| GET | /api/jobs/{id}/events | Up to 1,000 events after sequence `after` |
| GET | /api/jobs/{id}/events/stream | SSE bounded to 30 seconds, 1,000 events, eight concurrent streams |
| GET | /api/jobs/{id}/result, /api/jobs/{id}/provenance | Verified output / attempt history |
| GET | /api/workers | Actual worker identity, readiness and health history |
| GET | /api/resources, /api/metrics | Advisory accounting, measured attempts, rollups, host telemetry |
| GET | /api/queue, /api/queue/snapshot | Waiting records / dependency, capacity and retry gates |
| GET | /api/contracts, /api/plugins | Versioned schemas / installed and enabled trusted factories |
| GET / PATCH | /api/settings | Persisted policy, capacity, queue, per-job and plugin settings |
| GET | /api/session | Expiry information without token |
| POST | /api/session/rotate | Replace credentials; invalidate old token and streams |
| GET / POST | /api/artifacts | Catalog / JSON-value import |
| POST | /api/artifacts/upload?format=csv | Raw JSON, CSV or NPY import |
| GET | /api/artifacts/{sha256} | Integrity-checked JSON content |
| GET | /api/artifacts/{sha256}/preview | Bounded array or JSON preview |
| GET | /api/artifacts/{sha256}/download | Verified original bytes |
| POST | /api/artifacts/{sha256}/pin | Set retention pin |
| POST | /api/artifacts/collect | Conservative collection; dry run by default |

Job pagination uses limit 1–100 and offset 0–1,000,000. Exported schemas describe exact payloads. Ordinary requests/specifications are capped at 64 KiB and nesting depth 64; artifact imports/uploads permit 16 MiB. Input references map parameter names to lowercase SHA-256 and cannot overlap inline parameters.

Previews default to 1,024 values, maximum 4,096. Nonfinite floats appear as null; integers beyond JavaScript precision appear as decimal strings. Responses describe encoding; downloads preserve original data.

Errors use an error.code envelope. Unrecoverable dispatch/storage failure rejects submission/cancellation with HTTP 503 DISPATCHER_RECOVERY_REQUIRED. Inspection remains available. Correct the cause and restart to reconcile. Retry wakeups are Unix timestamps.

Studio holds tokens only in React memory. Packaged static assets require no Node runtime. Vite's development proxy targets loopback port 8765. No remote worker protocol exists.
