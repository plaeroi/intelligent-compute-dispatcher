# Security boundaries

ICD is local trusted-code orchestration, not an untrusted-code sandbox. CPU, memory and slot reservations are advisory; there are no OS-enforced quotas. Python/NumPy execute with the dispatcher's user privileges. Built-ins are enabled by default; installed entry-point plugins require an explicit trusted allowlist. No shell command, source evaluation, arbitrary Python file import or pickle interchange is accepted.

The CLI's API server binds to 127.0.0.1. Every API route requires an Authorization bearer token of at least 32 characters. Use a cryptographically random session token and rotate through authenticated Studio Settings or the session endpoint. Sessions expire after 24 hours by default. Tokens are not accepted in URLs, stored in browser storage, returned by info endpoints, or written to application logs. Cookie authentication is absent. Cross-origin API requests are rejected and wildcard CORS is absent. Host validation limits DNS rebinding. Do not place the service behind a reverse proxy or expose it remotely; remote transport/authentication/isolation are not implemented.

Ordinary requests and job specifications are capped at 64 KiB; explicit artifact import/upload routes allow 16 MiB. JSON nesting is limited to 64. Workload parameter sizes, integer ranges and numerical inputs are validated. Artifact reads are bounded to 16 MiB; IDs are lowercase SHA-256 hashes. Numeric `.npy` headers are checked before allocation, object arrays and pickle are forbidden. Keep the workspace on a local filesystem you control; protection against a hostile same-user actor racing filesystem changes is outside the threat model. Artifact replacement is atomic with file fsync, but full power-loss durability across every filesystem is not demonstrated.

Process cancellation is confirmed after exit. Cancellation checkpoints do not interrupt arbitrary native calls. A lifetime pipe terminates built-in workers after owner death; the Windows behavior has an integration test. Windows Job Objects and POSIX process groups clean up ordinary descendants, with integration tests. Trusted code can escape containment; these mechanisms are not a security sandbox.

One OS file lock owns a workspace. SQLite uses WAL and FULL synchronous mode. Operational event/attempt journals remain durable and can grow; host metric history is capped at 1,000 samples and metrics responses at 1,000 attempts. CLI application logs rotate at 2 MiB with three backups; access logging is disabled. Archive whole closed workspaces for retention. Avoid shared/network-drive SQLite workspaces.

Report vulnerabilities privately to the repository owner; no public reporting address has been configured. Do not include tokens or proprietary artifact contents. No external side-effect execution or exactly-once guarantee is provided. Recovery never infers success from a disappeared worker.

## Private disclosure on GitHub

Use **Security → Report a vulnerability** when available. If the option is unavailable, request a private contact without describing the issue publicly. Include affected versions, impact and a small synthetic reproduction. Remove credentials, local account names and proprietary model data.
