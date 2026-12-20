import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ExecutionTimeline,
  AnalyticsExtra,
  WorkersPanel,
  QueuePanel,
  ArtifactPanel,
  SettingsPanel,
} from "./Advanced";
import { createRoot } from "react-dom/client";
import { distribution, histogram } from "./metrics";
import "./style.css";
import { TimeChart } from "./Charts";

type Job = {
  id: string;
  status: string;
  spec: string;
  created: number;
  updated: number;
  output_hash: string | null;
  provenance: string | null;
};
type Attempt = {
  job_id: string;
  number: number;
  status: string;
  started: number;
  ended: number | null;
  duration: number | null;
  error: string | null;
};
type Resources = {
  capacity: Record<string, number>;
  used: Record<string, number>;
  advisory: boolean;
};
type Sample = {
  timestamp: number;
  cpu_percent: number | null;
  host_memory_mb: number | null;
  queue_depth: number;
  active_slots: number;
  reserved_cpu: number;
  reserved_memory_mb: number;
};
type Metrics = {
  history: Sample[];
  jobs: number;
  completed: number;
  failed: number;
  queue_depth: number;
  attempts: Attempt[];
  resources: Resources;
};
type Info = {
  version: string;
  workloads: Record<
    string,
    { defaults: Record<string, unknown>; limits: Record<string, number> }
  >;
};
const views = [
  "Overview",
  "Job Submission",
  "Queue Explorer",
  "Execution Monitor",
  "Worker Management",
  "Performance Analytics",
  "Artifact Explorer",
  "Provenance Inspector",
  "Settings & Security",
];
const terminal = new Set(["SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT"]);
const date = (seconds: number) => new Date(seconds * 1000).toLocaleString();

function Bars({
  title,
  values,
}: {
  title: string;
  values: [string, number][];
}) {
  const max = Math.max(1, ...values.map(([, v]) => v));
  return (
    <section className="panel">
      <h2>{title}</h2>
      {!values.length ? (
        <p className="empty">No recorded measurements yet.</p>
      ) : (
        <div className="bars">
          {values.map(([label, value]) => (
            <div className="bar-row" key={label}>
              <span>{label}</span>
              <div className="track">
                <div style={{ width: `${(value / max) * 100}%` }} />
              </div>
              <strong>
                {Number.isInteger(value) ? value : value.toFixed(3)}
              </strong>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function App() {
  const [token, updateToken] = useState("");
  const tokenRef = useRef("");
  function setToken(value: string) {
    tokenRef.current = value;
    updateToken(value);
  }
  const [draftToken, setDraftToken] = useState("");
  const [view, setView] = useState("Overview");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [info, setInfo] = useState<Info | null>(null);
  const [error, setError] = useState("");
  const [updated, setUpdated] = useState("");
  const [selected, setSelected] = useState<Job | null>(null);
  const [detail, setDetail] = useState<unknown>(null);
  const [workload, setWorkload] = useState("primes");
  const [parameters, setParameters] = useState('{"limit": 100}');
  const [backend, setBackend] = useState("process");
  const [cpu, setCpu] = useState(1);
  const [memory, setMemory] = useState(128);
  const [priority, setPriority] = useState(0);
  const [timeout, setTimeout] = useState(60);
  const [project, setProject] = useState("default");
  const [inputReferences, setInputReferences] = useState("{}");
  const [attemptLimit, setAttemptLimit] = useState(1);
  const [backoff, setBackoff] = useState(0.1);
  const [dependencies, setDependencies] = useState("");
  const [deadline, setDeadline] = useState("");
  const [estimate, setEstimate] = useState(1);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [light, setLight] = useState(false);
  const api = useCallback(
    async (path: string, init: RequestInit = {}) => {
      const response = await fetch(`/api/${path}`, {
        ...init,
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          ...init.headers,
        },
      });
      const data = await response.json();
      if (!response.ok)
        throw new Error(
          data.error?.message ??
            data.error?.code ??
            `Request failed (${response.status})`,
        );
      return data;
    },
    [token],
  );
  async function refresh() {
    const requestedToken = token;
    try {
      const [j, m, i, h] = await Promise.all([
        api(`jobs?offset=${offset}&limit=100`),
        api("metrics"),
        api("info"),
        api("health"),
      ]);
      if (!h.ok) throw new Error(`Dispatcher stopped: ${h.runner_error}`);
      if (tokenRef.current !== requestedToken) return;
      setJobs(j.items);
      setTotal(j.total);
      setMetrics(m);
      setInfo(i);
      setUpdated(new Date().toLocaleTimeString());
      setError("");
    } catch (e) {
      if (tokenRef.current === requestedToken) setError(String(e));
    }
  }
  useEffect(() => {
    if (!token) {
      setJobs([]);
      setMetrics(null);
      setInfo(null);
      setSelected(null);
      setDetail(null);
      setError("");
      return;
    }
    void refresh();
    const id = setInterval(() => void refresh(), 2000);
    return () => clearInterval(id);
  }, [token, offset]);
  useEffect(() => {
    document.documentElement.dataset.theme = light ? "light" : "dark";
  }, [light]);
  async function inspect(job: Job, kind = "events") {
    setSelected(job);
    setDetail(null);
    try {
      setDetail(await api(`jobs/${job.id}/${kind}`));
    } catch (e) {
      setDetail({ error: String(e) });
    }
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setNotice("");
    try {
      const output = await api("jobs", {
        method: "POST",
        body: JSON.stringify({
          workload,
          parameters: JSON.parse(parameters),
          input_artifacts: JSON.parse(inputReferences),
          retry: { max_attempts: attemptLimit, backoff_seconds: backoff },
          dependencies: dependencies
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          deadline_unix: deadline ? new Date(deadline).getTime() / 1000 : null,
          estimated_seconds: estimate,
          backend,
          resources: { cpu_cores: cpu, memory_mb: memory, slots: 1 },
          priority,
          timeout_seconds: timeout,
          project,
        }),
      });
      setNotice(`Submitted ${output.id}`);
      await refresh();
    } catch (e) {
      setNotice(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function inspectId(id: string) {
    try {
      const job = await api(`jobs/${id}`);
      await inspect(job);
    } catch (e) {
      setError(String(e));
    }
  }
  async function downloadArtifact(digest: string) {
    const response = await fetch(`/api/artifacts/${digest}/download`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!response.ok) throw new Error(`Download failed (${response.status})`);
    const url = URL.createObjectURL(await response.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download =
      response.headers
        .get("Content-Disposition")
        ?.match(/filename="([a-z0-9.]+)"/)?.[1] ?? digest;
    a.click();
    URL.revokeObjectURL(url);
  }
  async function cancel(job: Job) {
    try {
      await api(`jobs/${job.id}/cancel`, { method: "POST" });
      await refresh();
    } catch (e) {
      setError(String(e));
    }
  }
  function exportMetrics() {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(metrics, null, 2)], {
        type: "application/json",
      }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "icd-metrics.json";
    a.click();
    URL.revokeObjectURL(url);
  }
  const filtered = jobs.filter((j) =>
    view === "Queue Explorer"
      ? ["QUEUED", "RETRY_WAIT"].includes(j.status)
      : view === "Artifact Explorer"
        ? Boolean(j.output_hash)
        : true,
  );
  function table() {
    return (
      <section className="panel table-panel">
        <div className="section-head">
          <h2>
            {view === "Queue Explorer" ? "Waiting for admission" : "Job ledger"}
          </h2>
          <span>
            {total} total · {jobs.length} on this page
          </span>
        </div>
        {!filtered.length ? (
          <p className="empty">
            No jobs in this view. Submit a workload to begin.
          </p>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Job / Workload</th>
                  <th>State</th>
                  <th>Project</th>
                  <th>Created</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((job) => {
                  const spec = JSON.parse(job.spec);
                  return (
                    <tr key={job.id}>
                      <td>
                        <button
                          className="text-button"
                          onClick={() =>
                            void inspect(
                              job,
                              view === "Artifact Explorer"
                                ? "result"
                                : view === "Provenance Inspector"
                                  ? "provenance"
                                  : "events",
                            )
                          }
                        >
                          {spec.workload}
                          <small>{job.id.slice(0, 12)}</small>
                        </button>
                      </td>
                      <td>
                        <span className={`badge ${job.status.toLowerCase()}`}>
                          {job.status}
                        </span>
                      </td>
                      <td>{spec.project}</td>
                      <td>{date(job.created)}</td>
                      <td>
                        {!terminal.has(job.status) && (
                          <button
                            className="subtle"
                            onClick={() => void cancel(job)}
                          >
                            Cancel
                          </button>
                        )}
                        {job.output_hash && (
                          <button
                            className="subtle"
                            onClick={() => void inspect(job, "result")}
                          >
                            Result
                          </button>
                        )}
                        <button
                          className="subtle"
                          onClick={() => void inspect(job, "provenance")}
                        >
                          Provenance
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="pagination">
          <button
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - 100))}
          >
            Previous
          </button>
          <button
            disabled={offset + 100 >= total}
            onClick={() => setOffset(offset + 100)}
          >
            Next
          </button>
        </div>
      </section>
    );
  }
  if (!token)
    return (
      <main className="login">
        <div className="brand-mark">
          ICD<span>05</span>
        </div>
        <p className="eyebrow">LOCAL COMPUTE / ENGINEERING SYSTEMS</p>
        <h1>
          Your compute.
          <br />
          Under control.
        </h1>
        <p className="intro">
          A durable workspace for scientific jobs, resource accounting, and
          reproducible execution.
        </p>
        <form
          className="panel login-form"
          onSubmit={(e) => {
            e.preventDefault();
            setToken(draftToken);
            setDraftToken("");
          }}
        >
          <label htmlFor="session">Session token</label>
          <input
            id="session"
            type="password"
            autoComplete="off"
            required
            minLength={32}
            value={draftToken}
            onChange={(e) => setDraftToken(e.target.value)}
          />
          <button type="submit">Connect to local dispatcher →</button>
          <small>
            Use the session.token file shown by the launcher, or ICD_SESSION_TOKEN from the server terminal. Your token
            stays in memory for this session.
          </small>
        </form>
        <p className="muted">
          Loopback connection · Registered workloads · Advisory resource
          accounting
        </p>
      </main>
    );
  return (
    <div className="shell">
      <aside>
        <div className="brand-mark">
          ICD<span>STUDIO</span>
        </div>
        <p className="eyebrow">COMPUTE OPERATIONS</p>
        <nav aria-label="Workspaces">
          {views.map((item, i) => (
            <button
              key={item}
              className={view === item ? "nav-active" : ""}
              onClick={() => {
                setView(item);
                setSelected(null);
              }}
            >
              <span className="nav-number">
                {String(i + 1).padStart(2, "0")}
              </span>
              {item}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <span className="status-dot" />
          Local workspace<small>Remote execution disabled</small>
          <button className="subtle" onClick={() => setToken("")}>
            Disconnect
          </button>
        </div>
      </aside>
      <main className="workspace">
        <header>
          <div>
            <p className="eyebrow">
              INTELLIGENT COMPUTE DISPATCHER / {info?.version ?? "CONNECTING"}
            </p>
            <h1>{view}</h1>
          </div>
          <div className="header-actions">
            <span className="muted">
              {updated ? `Updated ${updated}` : "Connecting…"}
            </span>
            <button className="subtle" onClick={() => setLight(!light)}>
              {light ? "Dark" : "Light"} mode
            </button>
            <button onClick={() => setView("Job Submission")}>
              + Submit job
            </button>
          </div>
        </header>
        {error && (
          <div role="alert" className="alert">
            {error}. Displayed values may be stale.
            <button className="subtle" onClick={() => void refresh()}>
              Retry
            </button>
            <button className="subtle" onClick={() => setToken("")}>
              Change token
            </button>
          </div>
        )}
        {view === "Job Submission" ? (
          <section className="panel submission">
            <p className="eyebrow">NEW COMPUTATION</p>
            <h2>Define a bounded workload</h2>
            <form onSubmit={(e) => void submit(e)}>
              <div className="form-grid">
                <label>
                  Workload
                  <select
                    aria-label="Workload"
                    value={workload}
                    onChange={(e) => {
                      setWorkload(e.target.value);
                      setParameters(
                        JSON.stringify(
                          info?.workloads[e.target.value]?.defaults ?? {},
                          null,
                          2,
                        ),
                      );
                    }}
                  >
                    {Object.keys(info?.workloads ?? { primes: {} }).map(
                      (name) => (
                        <option key={name}>{name}</option>
                      ),
                    )}
                  </select>
                </label>
                <label>
                  Backend
                  <select
                    value={backend}
                    onChange={(e) => setBackend(e.target.value)}
                  >
                    <option value="process">Process · CPU work</option>
                    <option value="thread">Thread · trusted I/O</option>
                    <option value="inprocess">
                      In-process · trusted lightweight
                    </option>
                  </select>
                </label>
                <label>
                  CPU reservations
                  <input
                    type="number"
                    min={1}
                    max={metrics?.resources.capacity.cpu_cores ?? 2}
                    value={cpu}
                    onChange={(e) => setCpu(Number(e.target.value))}
                  />
                </label>
                <label>
                  Memory reservation (MiB)
                  <input
                    type="number"
                    min={1}
                    max={metrics?.resources.capacity.memory_mb ?? 1024}
                    value={memory}
                    onChange={(e) => setMemory(Number(e.target.value))}
                  />
                </label>
                <label>
                  Priority (−100 to 100)
                  <input
                    type="number"
                    min={-100}
                    max={100}
                    value={priority}
                    onChange={(e) => setPriority(Number(e.target.value))}
                  />
                </label>
                <label>
                  Attempt timeout (seconds)
                  <input
                    type="number"
                    min={0.001}
                    max={86400}
                    step="any"
                    value={timeout}
                    onChange={(e) => setTimeout(Number(e.target.value))}
                  />
                </label>
                <label>
                  Project
                  <input
                    value={project}
                    required
                    maxLength={128}
                    onChange={(e) => setProject(e.target.value)}
                  />
                </label>
              </div>
              <div className="form-grid">
                <label>
                  Maximum attempts
                  <input
                    type="number"
                    min={1}
                    max={10}
                    value={attemptLimit}
                    onChange={(e) => setAttemptLimit(Number(e.target.value))}
                  />
                </label>
                <label>
                  Retry backoff (seconds)
                  <input
                    type="number"
                    min={0}
                    max={3600}
                    step="any"
                    value={backoff}
                    onChange={(e) => setBackoff(Number(e.target.value))}
                  />
                </label>
                <label>
                  Estimated runtime (seconds)
                  <input
                    type="number"
                    min={0.001}
                    max={86400}
                    step="any"
                    value={estimate}
                    onChange={(e) => setEstimate(Number(e.target.value))}
                  />
                </label>
                <label>
                  Global deadline (local time)
                  <input
                    type="datetime-local"
                    value={deadline}
                    onChange={(e) => setDeadline(e.target.value)}
                  />
                </label>
              </div>
              <label>
                Prerequisite job IDs (comma separated)
                <input
                  value={dependencies}
                  onChange={(e) => setDependencies(e.target.value)}
                />
              </label>
              <label>
                Input artifact references (parameter to SHA-256)
                <textarea
                  rows={3}
                  value={inputReferences}
                  onChange={(e) => setInputReferences(e.target.value)}
                  spellCheck={false}
                />
              </label>
              <p className="muted">
                Remove referenced parameter keys from inline parameters. Runtime
                estimates guide scheduling; they are not measured durations.
              </p>
              <label>
                Workload parameters (JSON)
                <textarea
                  rows={8}
                  value={parameters}
                  onChange={(e) => setParameters(e.target.value)}
                  spellCheck={false}
                />
              </label>
              <p className="muted">
                Reservations are advisory. Thread and in-process timeouts are
                acknowledged after the trusted call returns.
              </p>
              <button type="submit" disabled={busy}>
                {busy ? "Submitting…" : "Submit computation →"}
              </button>
              {notice && <p role="status">{notice}</p>}
            </form>
          </section>
        ) : (
          <>
            {view === "Overview" && (
              <>
                <p className="intro">
                  Durable execution. Visible decisions. Every result traceable.
                </p>
                <div className="stats">
                  {[
                    ["Total jobs", metrics?.jobs],
                    ["Completed", metrics?.completed],
                    ["Queue depth", metrics?.queue_depth],
                    ["Failed / timed out", metrics?.failed],
                  ].map(([label, value]) => (
                    <section className="stat" key={String(label)}>
                      <span>{label}</span>
                      <strong>{value ?? "—"}</strong>
                      <small>Current durable workspace</small>
                    </section>
                  ))}
                </div>
                <div className="two-col">
                  <Bars
                    title="Job states · current page"
                    values={distribution(jobs)}
                  />
                  <section className="panel">
                    <h2>Reserved capacity</h2>
                    {metrics &&
                      Object.entries(metrics.resources.used).map(
                        ([key, value]) => (
                          <div className="resource" key={key}>
                            <div>
                              <span>{key.replaceAll("_", " ")}</span>
                              <strong>
                                {value} / {metrics.resources.capacity[key]}
                              </strong>
                            </div>
                            <progress
                              value={value}
                              max={metrics.resources.capacity[key]}
                            />
                          </div>
                        ),
                      )}
                    <p className="muted">
                      Advisory accounting; OS quotas are not enforced.
                    </p>
                  </section>
                </div>
              </>
            )}
            {view === "Execution Monitor" && (
              <ExecutionTimeline
                attempts={metrics?.attempts ?? []}
                inspect={(id) => void inspectId(id)}
              />
            )}
            {view === "Performance Analytics" ? (
              <>
                <div className="section-head">
                  <p className="intro">
                    Measured attempt durations, including worker startup.
                  </p>
                  <button onClick={exportMetrics}>Export JSON</button>
                </div>
                <div className="two-col">
                  <Bars
                    title="Attempt latency distribution · seconds"
                    values={histogram(
                      (metrics?.attempts ?? []).flatMap((a) =>
                        a.duration === null ? [] : [a.duration],
                      ),
                    ).map((b) => [b.label, b.count])}
                  />
                  <Bars
                    title="Attempt outcomes · count"
                    values={distribution(metrics?.attempts ?? [])}
                  />
                </div>
                <AnalyticsExtra attempts={metrics?.attempts ?? []} />
                <section className="panel">
                  <h2>Execution history · local wall clock</h2>
                  {!metrics?.attempts.length ? (
                    <p className="empty">No execution history yet.</p>
                  ) : (
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            <th>Job</th>
                            <th>Attempt</th>
                            <th>Started</th>
                            <th>Duration (s)</th>
                            <th>Outcome</th>
                          </tr>
                        </thead>
                        <tbody>
                          {metrics.attempts.map((a) => (
                            <tr key={`${a.job_id}:${a.number}`}>
                              <td>{a.job_id.slice(0, 12)}</td>
                              <td>{a.number}</td>
                              <td>{date(a.started)}</td>
                              <td>{a.duration?.toFixed(3) ?? "Active"}</td>
                              <td>{a.status}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
                <div className="two-col">
                  <TimeChart
                    title="Host CPU utilization"
                    unit="%"
                    points={(metrics?.history ?? []).flatMap((s) =>
                      s.cpu_percent === null
                        ? []
                        : [{ timestamp: s.timestamp, value: s.cpu_percent }],
                    )}
                  />
                  <TimeChart
                    title="Host memory in use"
                    unit="MiB"
                    points={(metrics?.history ?? []).flatMap((s) =>
                      s.host_memory_mb === null
                        ? []
                        : [{ timestamp: s.timestamp, value: s.host_memory_mb }],
                    )}
                  />
                  <TimeChart
                    title="Sampled queue depth"
                    unit="jobs"
                    points={(metrics?.history ?? []).map((s) => ({
                      timestamp: s.timestamp,
                      value: s.queue_depth,
                    }))}
                  />
                  <TimeChart
                    title="Worker slot reservations"
                    unit="slots"
                    points={(metrics?.history ?? []).map((s) => ({
                      timestamp: s.timestamp,
                      value: s.active_slots,
                    }))}
                  />
                  <TimeChart
                    title="CPU reservations"
                    unit="cores"
                    points={(metrics?.history ?? []).map((s) => ({
                      timestamp: s.timestamp,
                      value: s.reserved_cpu,
                    }))}
                  />
                  <TimeChart
                    title="Memory reservations"
                    unit="MiB"
                    points={(metrics?.history ?? []).map((s) => ({
                      timestamp: s.timestamp,
                      value: s.reserved_memory_mb,
                    }))}
                  />
                </div>
                <p className="muted">
                  Host telemetry covers all applications. CPU samples measure 50
                  ms intervals; reservations are advisory. History is bounded to
                  1,000 snapshots from metric requests and execution events.
                  Reservation history includes admission and completion events.
                  Attempt memory peaks and queue estimates are labeled
                  separately above.
                </p>
              </>
            ) : view === "Worker Management" ? (
              <WorkersPanel api={api} />
            ) : view === "Settings & Security" ? (
              <SettingsPanel api={api} rotate={setToken} refresh={refresh} />
            ) : view === "Artifact Explorer" ? (
              <ArtifactPanel api={api} download={downloadArtifact} />
            ) : view === "Queue Explorer" ? (
              <QueuePanel api={api} inspect={(id) => void inspectId(id)} />
            ) : (
              table()
            )}
          </>
        )}
        {selected && (
          <section className="panel detail">
            <div className="section-head">
              <h2>
                Job inspection <small>{selected.id}</small>
              </h2>
              <button className="subtle" onClick={() => setSelected(null)}>
                Close
              </button>
            </div>
            <pre>
              {detail === null ? "Loading…" : JSON.stringify(detail, null, 2)}
            </pre>
          </section>
        )}
        <footer>
          ICD / LOCAL FIRST
          <span>Real workspace data · Polling every 2 seconds</span>
        </footer>
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
