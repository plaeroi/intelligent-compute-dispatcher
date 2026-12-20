import { useEffect, useState } from "react";
import { TimeChart } from "./Charts";
import { histogram, throughput } from "./metrics";

export type Api = <T = any>(path: string, init?: RequestInit) => Promise<T>;
export type Attempt = {
  job_id: string;
  number: number;
  status: string;
  started: number;
  ended: number | null;
  duration: number | null;
  queue_wait_seconds?: number | null;
  queue_wait_estimated?: boolean;
  startup_seconds?: number | null;
  computation_seconds?: number | null;
  cleanup_seconds?: number | null;
  peak_memory_mb?: number | null;
  error: string | null;
};

export function ExecutionTimeline({
  attempts,
  inspect,
}: {
  attempts: Attempt[];
  inspect: (id: string) => void;
}) {
  const [zoom, setZoom] = useState(1);
  const rows = attempts.slice(-50);
  const now = Date.now() / 1000;
  const start = Math.min(...rows.map((a) => a.started));
  const end = Math.max(...rows.map((a) => a.ended ?? now));
  const span = Math.max(0.001, end - start);
  return (
    <section className="panel">
      <div className="section-head">
        <h2>Execution timeline</h2>
        <label>
          Timeline zoom
          <input
            aria-label="Timeline zoom"
            type="range"
            min={1}
            max={5}
            value={zoom}
            onChange={(e) => setZoom(Number(e.target.value))}
          />
        </label>
      </div>
      {!rows.length ? (
        <p className="empty">No execution attempts yet.</p>
      ) : (
        <div className="timeline-scroll">
          <div style={{ width: `${zoom * 100}%` }}>
            {rows.map((a) => (
              <div className="timeline-row" key={`${a.job_id}:${a.number}`}>
                <span>
                  {a.job_id.slice(0, 10)} / {a.number}
                </span>
                <div className="timeline-track">
                  <button
                    aria-label={`Inspect attempt ${a.number} of ${a.job_id}`}
                    title={`${new Date(a.started * 1000).toLocaleString()} → ${a.ended ? new Date(a.ended * 1000).toLocaleString() : "active at observation"} · ${a.status}`}
                    className={`timeline-bar ${a.status.toLowerCase()}`}
                    style={{
                      marginLeft: `${((a.started - start) / span) * 100}%`,
                      width: `${Math.max(0.5, (((a.ended ?? now) - a.started) / span) * 100)}%`,
                    }}
                    onClick={() => inspect(a.job_id)}
                  >
                    {a.status}
                  </button>
                </div>
              </div>
            ))}
            <p className="muted">
              {new Date(start * 1000).toLocaleTimeString()} →{" "}
              {new Date(end * 1000).toLocaleTimeString()} · local wall clock ·
              latest {rows.length} attempts; active bars extend to this
              observation.
            </p>
          </div>
        </div>
      )}
    </section>
  );
}

export function AnalyticsExtra({ attempts }: { attempts: Attempt[] }) {
  const latencies = histogram(
    attempts.flatMap((a) =>
      a.queue_wait_seconds == null || a.queue_wait_estimated
        ? []
        : [a.queue_wait_seconds],
    ),
  );
  const errors = new Map<string, number>();
  for (const a of attempts)
    if (a.error) errors.set(a.error, (errors.get(a.error) ?? 0) + 1);
  const retries = attempts.filter((a) => a.number > 1).length;
  return (
    <>
      <div className="two-col">
        <TimeChart
          title="Completion throughput"
          unit="jobs/min"
          points={throughput(attempts)}
        />
        <section className="panel">
          <h2>Queue wait distribution · measured seconds</h2>
          {!latencies.length ? (
            <p className="empty">
              No measured queue wait yet. Restored estimates are excluded.
            </p>
          ) : (
            latencies.map((b) => (
              <div className="bar-row" key={b.label}>
                <span>{b.label}</span>
                <meter
                  min={0}
                  max={Math.max(1, ...latencies.map((x) => x.count))}
                  value={b.count}
                />
                <strong>{b.count}</strong>
              </div>
            ))
          )}
        </section>
      </div>
      <section className="panel">
        <h2>Retry and failure analysis</h2>
        <p>{retries} retry attempts in retained history</p>
        {!errors.size ? (
          <p className="muted">No recorded attempt failures.</p>
        ) : (
          [...errors].map(([reason, count]) => (
            <p key={reason}>
              <code>{reason}</code> · {count}
            </p>
          ))
        )}
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Job / attempt</th>
                <th>Queue wait (s)</th>
                <th>Startup (s)</th>
                <th>Compute (s)</th>
                <th>Cleanup (s)</th>
                <th>Peak process memory (MiB)</th>
              </tr>
            </thead>
            <tbody>
              {attempts.slice(-50).map((a) => (
                <tr key={`${a.job_id}:${a.number}`}>
                  <td>
                    {a.job_id.slice(0, 10)} / {a.number}
                  </td>
                  <td>
                    {a.queue_wait_seconds?.toFixed(4) ?? "Unavailable"}
                    {a.queue_wait_estimated ? " (estimate)" : ""}
                  </td>
                  <td>{a.startup_seconds?.toFixed(4) ?? "Unavailable"}</td>
                  <td>{a.computation_seconds?.toFixed(4) ?? "Unavailable"}</td>
                  <td>{a.cleanup_seconds?.toFixed(4) ?? "Unavailable"}</td>
                  <td>{a.peak_memory_mb?.toFixed(1) ?? "Unavailable"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

export function QueuePanel({
  api,
  inspect,
}: {
  api: Api;
  inspect: (id: string) => void;
}) {
  const [snapshot, setSnapshot] = useState<any>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const value = await api("queue/snapshot");
        if (active) {
          setSnapshot(value);
          setError("");
        }
      } catch (e) {
        if (active) setError(String(e));
      }
    }
    void refresh();
    const timer = setInterval(() => void refresh(), 2000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [api]);
  return (
    <section className="panel">
      <h2>Admission gates · {snapshot?.policy ?? "loading"}</h2>
      {error && <p role="alert">{error}</p>}
      {snapshot?.items.length === 0 ? (
        <p className="empty">No jobs waiting for admission.</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Job</th>
                <th>State</th>
                <th>Reason</th>
                <th>Wait (s)</th>
                <th>Priority</th>
              </tr>
            </thead>
            <tbody>
              {snapshot?.items.map((j: any) => (
                <tr key={j.job_id}>
                  <td>
                    <button
                      className="text-button"
                      onClick={() => inspect(j.job_id)}
                    >
                      {j.job_id.slice(0, 12)}
                    </button>
                  </td>
                  <td>{j.status}</td>
                  <td>{j.reason}</td>
                  <td>{j.wait_seconds.toFixed(2)}</td>
                  <td>{j.priority}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="muted">
        Current admission reasons, refreshed every two seconds. Runtime values
        used for shortest-job and fair-share ordering are estimates.
      </p>
    </section>
  );
}

export function WorkersPanel({ api }: { api: Api }) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const value = await api("workers");
        if (active) setData(value);
      } catch (e) {
        if (active) setError(String(e));
      }
    }
    void refresh();
    const id = setInterval(() => void refresh(), 2000);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [api]);
  return (
    <section className="panel">
      <h2>Worker identity and observations</h2>
      {error && <p role="alert">{error}</p>}
      {data?.items.length === 0 ? (
        <p className="empty">No worker records yet.</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Worker / job</th>
                <th>Backend</th>
                <th>PID</th>
                <th>Health</th>
                <th>Last observed</th>
                <th>Reserved CPU / MiB / slots</th>
              </tr>
            </thead>
            <tbody>
              {data?.items.map((w: any) => (
                <tr key={w.id}>
                  <td>
                    {w.id.slice(0, 10)}
                    <small style={{ display: "block" }}>
                      {w.job_id?.slice(0, 12)} / {w.attempt}
                    </small>
                  </td>
                  <td>{w.backend}</td>
                  <td>{w.process_id ?? "Not started"}</td>
                  <td>{w.health}</td>
                  <td>
                    {w.last_seen_at
                      ? new Date(w.last_seen_at * 1000).toLocaleTimeString()
                      : "Unavailable"}
                  </td>
                  <td>
                    {w.resources
                      ? `${w.resources.cpu_cores} / ${w.resources.memory_mb} / ${w.resources.slots}`
                      : "Unavailable"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="muted">
        Readiness and identity are observed by the owning driver. EXITED records
        are history; LOST means the old owner could not adopt that worker.
        Reservations are advisory.
      </p>
    </section>
  );
}

export function ArtifactPanel({
  api,
  download,
}: {
  api: Api;
  download: (digest: string) => Promise<void>;
}) {
  const [data, setData] = useState<any>(null);
  const [offset, setOffset] = useState(0);
  const [format, setFormat] = useState("json");
  const [text, setText] = useState("[1,2,3]");
  const [notice, setNotice] = useState("");
  const [preview, setPreview] = useState<any>(null);
  const [gc, setGc] = useState<any>(null);
  async function refresh() {
    setData(await api(`artifacts?limit=100&offset=${offset}`));
  }
  useEffect(() => {
    void refresh().catch((e) => setNotice(String(e)));
  }, [api, offset]);
  async function importValues() {
    try {
      await api("artifacts", {
        method: "POST",
        body: JSON.stringify({ format, values: JSON.parse(text) }),
      });
      setNotice("Artifact imported and pinned.");
      await refresh();
    } catch (e) {
      setNotice(String(e));
    }
  }
  async function upload(file: File | undefined) {
    if (!file) return;
    try {
      if (file.size > 16 * 1024 * 1024) throw new Error("File exceeds 16 MiB");
      const extension = file.name.split(".").pop();
      if (!["json", "npy", "csv"].includes(extension ?? ""))
        throw new Error("Choose JSON, NPY or CSV");
      await api(`artifacts/upload?format=${extension}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: await file.arrayBuffer(),
      });
      setNotice("File imported and pinned.");
      await refresh();
    } catch (e) {
      setNotice(String(e));
    }
  }
  async function collect(apply: boolean) {
    try {
      setGc(
        await api("artifacts/collect", {
          method: "POST",
          body: JSON.stringify({ dry_run: !apply }),
        }),
      );
      await refresh();
    } catch (e) {
      setNotice(String(e));
    }
  }
  return (
    <>
      <section className="panel">
        <h2>Import scientific data</h2>
        <div className="form-grid">
          <label>
            Artifact format
            <select value={format} onChange={(e) => setFormat(e.target.value)}>
              <option>json</option>
              <option>npy</option>
              <option>csv</option>
            </select>
          </label>
          <label>
            Upload JSON / NPY / CSV
            <input
              type="file"
              accept=".json,.npy,.csv"
              onChange={(e) => void upload(e.target.files?.[0])}
            />
          </label>
        </div>
        <label>
          Values as JSON
          <textarea
            rows={4}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <button onClick={() => void importValues()}>Import values</button>
        {notice && <p role="status">{notice}</p>}
        <p className="muted">
          Imports are pinned by default. Reference a hash in Job Submission to
          use it as a workload parameter.
        </p>
      </section>
      <section className="panel">
        <h2>Content-addressed artifacts · {data?.total ?? 0} total</h2>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>SHA-256</th>
                <th>Format / shape</th>
                <th>Bytes</th>
                <th>Pinned</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {data?.items.map((a: any) => (
                <tr key={a.sha256}>
                  <td>
                    <code title={a.sha256}>{a.sha256.slice(0, 16)}</code>
                  </td>
                  <td>
                    {a.format} {a.shape?.join(" × ")}
                  </td>
                  <td>{a.size_bytes}</td>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Pin ${a.sha256}`}
                      checked={a.pinned}
                      onChange={async (e) => {
                        try {
                          await api(`artifacts/${a.sha256}/pin`, {
                            method: "POST",
                            body: JSON.stringify({ pinned: e.target.checked }),
                          });
                          await refresh();
                        } catch (err) {
                          setNotice(String(err));
                        }
                      }}
                    />
                  </td>
                  <td>
                    <button
                      className="subtle"
                      onClick={() =>
                        void api(`artifacts/${a.sha256}/preview`)
                          .then(setPreview)
                          .catch((e) => setNotice(String(e)))
                      }
                    >
                      Verify & preview
                    </button>{" "}
                    <button
                      className="subtle"
                      onClick={() =>
                        void download(a.sha256).catch((e) =>
                          setNotice(String(e)),
                        )
                      }
                    >
                      Download
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {data?.items.length === 0 && <p className="empty">No artifacts yet.</p>}
        <div className="pagination">
          <button
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - 100))}
          >
            Previous artifacts
          </button>
          <button
            disabled={!data || offset + 100 >= data.total}
            onClick={() => setOffset(offset + 100)}
          >
            Next artifacts
          </button>
        </div>
        {preview && <pre>{JSON.stringify(preview, null, 2)}</pre>}
      </section>
      <section className="panel">
        <h2>Safe artifact retention</h2>
        <p className="muted">
          Only unpinned data with no job references, older than 24 hours, is
          eligible. Hashes and protected references are rechecked under the
          workspace lock.
        </p>
        <button className="subtle" onClick={() => void collect(false)}>
          Preview garbage collection
        </button>
        {gc && (
          <p>
            {gc.eligible.length} eligible · {gc.removed.length} removed ·{" "}
            {gc.protected_references} protected references
          </p>
        )}
        {gc?.eligible.length > 0 && gc.dry_run && (
          <button className="subtle" onClick={() => void collect(true)}>
            Delete eligible unreferenced artifacts
          </button>
        )}
      </section>
    </>
  );
}

export function SettingsPanel({
  api,
  rotate,
  refresh,
}: {
  api: Api;
  rotate: (token: string) => void;
  refresh: () => Promise<void>;
}) {
  const [settings, setSettings] = useState<any>(null);
  const [plugins, setPlugins] = useState<any[]>([]);
  const [session, setSession] = useState<any>(null);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let active = true;
    Promise.all([api("settings"), api<any>("plugins"), api("session")])
      .then(([s, p, t]) => {
        if (active) {
          setSettings(s);
          setPlugins(p.items);
          setSession(t);
        }
      })
      .catch((e) => setNotice(String(e)));
    return () => {
      active = false;
    };
  }, [api]);
  async function save() {
    try {
      setSettings(
        await api("settings", {
          method: "PATCH",
          body: JSON.stringify(settings),
        }),
      );
      setNotice("Workspace settings saved.");
      await refresh();
    } catch (e) {
      setNotice(String(e));
    }
  }
  async function renew() {
    try {
      const result = await api<any>("session/rotate", { method: "POST" });
      rotate(result.token);
      setSession(result);
      setNotice("Session token rotated. This browser is using the new token.");
    } catch (e) {
      setNotice(String(e));
    }
  }
  return (
    <section className="panel">
      <h2>Workspace settings and security</h2>
      {settings && (
        <>
          <div className="form-grid">
            <label>
              Scheduler policy
              <select
                value={settings.policy}
                onChange={(e) =>
                  setSettings({ ...settings, policy: e.target.value })
                }
              >
                {[
                  "fifo",
                  "priority",
                  "shortest",
                  "best_fit",
                  "aging",
                  "fair_share",
                ].map((p) => (
                  <option key={p}>{p}</option>
                ))}
              </select>
            </label>
            <label>
              Queue capacity
              <input
                type="number"
                min={1}
                max={100000}
                value={settings.queue_capacity}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    queue_capacity: Number(e.target.value),
                  })
                }
              />
            </label>
            {[
              ["cpu_cores", "CPU core capacity"],
              ["memory_mb", "Memory capacity (MiB)"],
              ["slots", "Worker slots"],
            ].map(([key, label]) => (
              <label key={key}>
                {label}
                <input
                  type="number"
                  min={1}
                  value={settings.capacity[key]}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      capacity: {
                        ...settings.capacity,
                        [key]: Number(e.target.value),
                      },
                    })
                  }
                />
              </label>
            ))}
            {[
              ["max_job_cpu_cores", "Per-job CPU limit"],
              ["max_job_memory_mb", "Per-job memory limit (MiB)"],
            ].map(([key, label]) => (
              <label key={key}>
                {label}
                <input
                  type="number"
                  min={1}
                  placeholder="Global capacity"
                  value={settings[key] ?? ""}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      [key]: e.target.value ? Number(e.target.value) : null,
                    })
                  }
                />
              </label>
            ))}
          </div>
          <h2>Explicitly trusted installed plugins</h2>
          {plugins.length === 0 ? (
            <p className="muted">No installed workload plugins found.</p>
          ) : (
            plugins.map((p) => (
              <label className="plugin-option" key={p.name}>
                <input
                  type="checkbox"
                  checked={settings.trusted_plugins.includes(p.name)}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      trusted_plugins: e.target.checked
                        ? [...settings.trusted_plugins, p.name]
                        : settings.trusted_plugins.filter(
                            (name: string) => name !== p.name,
                          ),
                    })
                  }
                />
                Trust {p.name} ({p.distribution} {p.version})
              </label>
            ))
          )}
          <p className="muted">
            Enabling an installed plugin executes trusted Python code with your
            user privileges. ICD does not load arbitrary Python files and does
            not provide a sandbox.
          </p>
          <button onClick={() => void save()}>Save workspace settings</button>
        </>
      )}
      <hr />
      <h2>Local session</h2>
      <p className="muted">
        Bearer token held in browser memory · expires{" "}
        {session
          ? new Date(session.expires_at * 1000).toLocaleString()
          : "loading"}{" "}
        · no remote execution
      </p>
      <button className="subtle" onClick={() => void renew()}>
        Rotate session token
      </button>
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}
