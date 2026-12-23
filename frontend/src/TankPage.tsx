import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Alert, type FishReport, type Reading, type SensorStatus, type Tank, type Threshold } from "./api";
import { TrendChart } from "./charts";
import { ago, fmt, METRICS, metricInfo, series, statusOf, timeFmt, type MetricKey, type Point } from "./metrics";
import { DayPicker, FishIcon, FishStatusMark, lastDays, StatusMark, waterVerdict } from "./ui";

const REFRESH_MS = 60_000;
const WATER = METRICS.filter((m) => m.group === "water");
const CAMERA = METRICS.filter((m) => m.group === "camera");
const TILES = METRICS.filter((m) => m.group !== "camera"); // water probes, then the sensor box
const LIVE_MS = 5_000;
// ml/camera_stream.py; on the same machine as the dashboard unless VITE_CAMERA_URL says otherwise
const CAMERA_URL: string = import.meta.env.VITE_CAMERA_URL ?? `http://${window.location.hostname}:8081`;

export function TankPage({ tank, onError, refreshKey }: { tank: Tank; onError: (e: string | null) => void; refreshKey: number }) {
  const days = useMemo(() => lastDays(3), []);
  const [day, setDay] = useState(days[0].value);
  const [readings, setReadings] = useState<Reading[]>([]);
  const [limits, setLimits] = useState<Threshold[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [report, setReport] = useState<FishReport | null>(null);
  const [dawnDo, setDawnDo] = useState<number | null>(null);
  const [picked, setChartMetric] = useState<MetricKey | null>(null);
  const [live, setLive] = useState<SensorStatus[]>([]);
  const [dimensions, setDimensions] = useState<Tank | null>(null);

  // Newest reading of every sensor, every few seconds: the tiles are live, the charts refresh each minute.
  useEffect(() => {
    const poll = () => api<SensorStatus[]>(`/tanks/${tank.id}/sensors`).then(setLive).catch(() => null);
    poll();
    const id = setInterval(poll, LIVE_MS);
    return () => clearInterval(id);
  }, [tank.id]);

  const load = useCallback(async () => {
    const start = new Date(Date.now() - 24 * 3600_000).toISOString();
    try {
      const [r, t, a, f, fc] = await Promise.all([
        api<Reading[]>(`/readings?tank_id=${tank.id}&start=${encodeURIComponent(start)}&limit=20000`),
        api<Threshold[]>(`/tanks/${tank.id}/thresholds`),
        api<Alert[]>(`/alerts?tank_id=${tank.id}&limit=50`),
        api<FishReport>(`/tanks/${tank.id}/fish?day=${day}`),
        api<{ dissolved_oxygen: number | null }>(`/tanks/${tank.id}/forecast`),
      ]);
      setReadings(r);
      setLimits(t);
      setAlerts(a);
      setReport(f);
      setDawnDo(fc.dissolved_oxygen);
      onError(null);
    } catch (e) {
      onError(`Couldn't load ${tank.name}: ${(e as Error).message}`);
    }
  }, [tank, day, onError]);

  useEffect(() => {
    load();
    const id = setInterval(load, REFRESH_MS);
    return () => clearInterval(id);
  }, [load, refreshKey]);

  const points = useMemo(() => Object.fromEntries(METRICS.map((m) => [m.key, series(readings, m.key)])), [readings]);
  const liveOf = (k: string) => live.find((s) => s.metric === k)?.latest ?? null;
  const latest: Record<string, number | undefined> = Object.fromEntries(
    TILES.map((m) => {
      const r = liveOf(m.key);
      return [m.key, r?.quality_status === "valid" ? (r.value ?? undefined) : undefined];
    }),
  );
  // until a tile is clicked, chart the first measurement that has data (oxygen, once a probe is fitted)
  const chartMetric = picked ?? WATER.find((m) => latest[m.key] != null)?.key ?? "dissolved_oxygen";
  const limit = (k: string) => limits.find((t) => t.metric === k);
  const lastReading = live.map((s) => s.latest?.observed_at ?? "").sort().at(-1);
  const verdict = waterVerdict(latest, limits, Boolean(lastReading));
  const active = alerts.filter((a) => a.status !== "resolved");
  // Shown only as a heads-up when low: the forecast isn't validated on real nights, so it must never reassure.
  const doLimit = limit("dissolved_oxygen");
  const dawnTone = statusOf(dawnDo, doLimit);

  const fish = report?.fish ?? [];
  const inTank = fish.filter((f) => f.in_tank);
  const counts = (["check", "watch", "healthy"] as const).map((s) => [s, inTank.filter((f) => f.status === s).length] as const);

  async function acknowledge(id: string) {
    try {
      await api(`/alerts/${id}/acknowledge?by=dashboard`, { method: "POST" });
      load();
    } catch (e) {
      onError(`Couldn't mark the alert as seen: ${(e as Error).message}`);
    }
  }

  return (
    <div className="page">
      {/* ---------- water ---------- */}
      <section className={`panel verdict s-edge-${verdict.tone}`} aria-labelledby="water-h">
        <div className="verdict-head">
          <div>
            <h2 id="water-h" className="verdict-title">{verdict.title}</h2>
            <p className="verdict-advice">{verdict.advice}</p>
          </div>
          <p className="sub">{lastReading ? `Last reading ${ago(lastReading)}` : ""}</p>
        </div>

        {(dawnTone === "warning" || dawnTone === "critical") && (
          <p className={`forecast s-edge-${dawnTone}`}>
            <StatusMark status={dawnTone} label="Tonight" /> Oxygen could fall to about {fmt(dawnDo, "dissolved_oxygen")} mg/L
            before dawn (keep it above {doLimit?.low_warning} mg/L). Be ready to run the aerator early.
          </p>
        )}

        <div className="tiles">
          {TILES.map((m) => {
            const st = statusOf(latest[m.key], limit(m.key));
            const volts = latest[m.key] == null ? liveOf(m.key)?.raw_value : null; // uncalibrated probe: show its volts
            return (
              <button key={m.key} className={`tile${chartMetric === m.key ? " on" : ""}`} onClick={() => setChartMetric(m.key)} aria-pressed={chartMetric === m.key}>
                <span className="tile-label">{m.label}</span>
                <span className="tile-value">
                  {volts != null ? volts.toFixed(3) : fmt(latest[m.key], m.key)}
                  <span className="tile-unit">{volts != null ? "V" : m.unit}</span>
                </span>
                <StatusMark
                  status={st}
                  label={volts != null ? "Not calibrated" : st === "none" ? (latest[m.key] == null ? "No data" : "No limit set") : undefined}
                />
              </button>
            );
          })}
        </div>

        <div className="water-chart">
          <p className="chart-title">
            {metricInfo(chartMetric)?.label} over the last 24 hours
            <small className="chart-note">shaded bands are outside the safe range</small>
          </p>
          <TrendChart points={points[chartMetric] ?? []} metric={chartMetric} threshold={limit(chartMetric)} height={190} />
        </div>

        {active.length > 0 && (
          <ul className="alert-list">
            {active.map((a) => (
              <li key={a.id} className={`alert s-edge-${a.severity}`}>
                <StatusMark status={a.severity} />
                <p className="alert-reason">{a.reason}</p>
                <p className="alert-meta">
                  Since {timeFmt(Date.parse(a.triggered_at), true)}
                  {a.status === "acknowledged" && ` · seen by ${a.acknowledged_by}`}
                </p>
                {a.status === "open" && (
                  <button className="btn small" onClick={() => acknowledge(a.id)}>
                    Mark as seen
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* ---------- fish ---------- */}
      <section className="panel" aria-labelledby="fish-h">
        <div className="panel-head row wrap">
          <div>
            <h2 id="fish-h">Fish in {tank.name}</h2>
            <p className="lede">
              {inTank.length} fish tracked by the camera.{" "}
              {counts.filter(([, n]) => n).map(([s, n], i) => (
                <span key={s}>
                  {i > 0 && ", "}
                  {n} {s === "check" ? (n === 1 ? "needs a check" : "need a check") : s === "watch" ? "to keep an eye on" : "healthy"}
                </span>
              ))}
              {counts.some(([, n]) => n) && "."}
            </p>
          </div>
          <DayPicker value={day} onChange={setDay} days={days} />
        </div>

        <LiveView tankId={tank.id} name={tank.name} />

        {report?.camera_view !== "overhead" && <SmallCharts metrics={CAMERA} points={points} />}
        <button className="link" onClick={async () => {
          try { setDimensions(await api<Tank>(`/tanks/${tank.id}`)); }
          catch (e) { onError((e as Error).message); }
        }}>Edit tank dimensions</button>
        {dimensions?.id === tank.id && (
          <form className="rename" onSubmit={async (e) => {
            e.preventDefault();
            const fields = new FormData(e.currentTarget);
            const body = Object.fromEntries(["length_cm", "width_cm", "depth_cm"].map(key => {
              const value = fields.get(key);
              return [key, value ? Number(value) : null];
            }));
            try {
              await api(`/tanks/${tank.id}/dimensions`, { method: "PATCH", body: JSON.stringify(body) });
              setDimensions(null);
              await load();
            } catch (e) { onError((e as Error).message); }
          }}>
            {([ ["length_cm", "Length (cm)"], ["width_cm", "Width (cm)"], ["depth_cm", "Water depth (cm)"] ] as const).map(([key, label]) => (
              <label className="field" key={key}>{label}
                <input name={key} type="number" min="0.1" step="any" defaultValue={dimensions[key] ?? ""} />
              </label>
            ))}
            <button className="btn primary small" type="submit">Save dimensions</button>
            <button className="btn small" type="button" onClick={() => setDimensions(null)}>Cancel</button>
          </form>
        )}

        <ul className="fish-grid">
          {fish.map((f) => (
            <li key={f.id}>
              <a href={`#/fish/${f.id}`} className={`fish-card st-${f.status}`}>
                <FishIcon color={f.color_hex} size={52} faded={!f.in_tank} />
                <div className="fish-card-body">
                  <span className="fish-name">{f.name}</span>
                  <FishStatusMark status={f.status} />
                  <span className="fish-line">{f.flags[0]?.text ?? (f.status === "healthy" ? "Behaving normally" : f.status === "unknown" ? "Hardly seen on this day" : "")}</span>
                  {f.samples > 0 && (
                    <span className="fish-facts">
                      Moving {f.active_pct.toFixed(0)}% · swam {f.distance_m.toFixed(0)} m
                    </span>
                  )}
                </div>
              </a>
            </li>
          ))}
        </ul>
        {fish.length === 0 && (
          <p className="empty">No fish tracked yet. Start the camera tracker (ml/track_fish.py) for this tank and fish will appear here.</p>
        )}
      </section>
    </div>
  );
}

function SmallCharts({ metrics, points }: { metrics: typeof METRICS; points: Record<string, Point[]> }) {
  return (
    <div className="two camera-charts">
      {metrics.map((m) => (
        <div key={m.key}>
          <p className="chart-title">
            {m.label} over the last 24 hours
            <small className="chart-note">{m.hint}</small>
          </p>
          <TrendChart points={points[m.key] ?? []} metric={m.key} height={140} />
        </div>
      ))}
    </div>
  );
}

function LiveView({ tankId, name }: { tankId: string; name: string }) {
  const [attempt, setAttempt] = useState(0);
  const [off, setOff] = useState(false);
  useEffect(() => {
    if (!off) return;
    const id = setTimeout(() => {
      setOff(false);
      setAttempt((n) => n + 1); // new URL, so the browser asks the camera again
    }, 10_000);
    return () => clearTimeout(id);
  }, [off]);
  if (import.meta.env.VITE_REQUIRE_LOGIN === "true") return <p className="hint live-off">Live video is available on the local aquarium computer.</p>;
  if (off)
    return (
      <p className="hint live-off">
        Live camera is off. Start it with <code>python ml/camera_stream.py --source 1 --tank {tankId}</code>. Trying again every 10 s.
      </p>
    );
  return <img className="live-view" src={`${CAMERA_URL}/${tankId}.mjpg?try=${attempt}`} alt={`Live camera view of ${name}`} onError={() => setOff(true)} />;
}
