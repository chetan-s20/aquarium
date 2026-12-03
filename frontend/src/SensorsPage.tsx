import { useEffect, useRef, useState } from "react";
import { api, type BoardLines, type CalibrationPoint, type Reading, type SensorStatus, type Tank } from "./api";
import { ago, METRICS, metricInfo, secondsSince, type Status } from "./metrics";
import { StatusMark } from "./ui";

const POLL_MS = 3_000;
const SILENT_S = 120; // the board reports every few seconds, the camera every minute
const FRESH_S = 90; // calibration points only from a reading this recent (the bridge sends every 5 or 60 s)

type Row = SensorStatus & { recent: Reading[] };
type TankData = { sensors: Row[]; boards: BoardLines[] };
const ORDER: string[] = [...METRICS.filter((m) => m.group !== "camera"), ...METRICS.filter((m) => m.group === "camera")].map((m) => m.key);
const MAPPABLE = METRICS.filter((m) => m.group === "water"); // probes on the board; the sensor box and camera are built in

const CAL_HINT: Record<string, string> = {
  ph: "Use pH 7 and pH 4 buffer solutions (a third, pH 9 or 10, makes it better). Rinse the probe between them.",
  turbidity: "Clean water is 0 NTU. The second point needs water of a known turbidity: a standard, or a turbidity meter's reading.",
};

export function SensorsPage({ tanks, onError }: { tanks: Tank[]; onError: (e: string | null) => void }) {
  const [data, setData] = useState<Record<string, TankData>>({});
  const [refresh, setRefresh] = useState(0);
  const loadFailed = useRef(false); // clear only our own load error, never a save error the user still needs to read

  useEffect(() => {
    const poll = async () => {
      const start = new Date(Date.now() - 5 * 60_000).toISOString();
      try {
        const next: Record<string, TankData> = {};
        for (const t of tanks) {
          const [sensors, recent, boards] = await Promise.all([
            api<SensorStatus[]>(`/tanks/${t.id}/sensors`),
            api<Reading[]>(`/readings?tank_id=${t.id}&start=${encodeURIComponent(start)}&limit=5000`),
            api<BoardLines[]>(`/tanks/${t.id}/board-lines`),
          ]);
          next[t.id] = {
            sensors: sensors
              .map((s) => ({ ...s, recent: recent.filter((r) => r.sensor_id === s.id) }))
              .sort((a, b) => ORDER.indexOf(a.metric) - ORDER.indexOf(b.metric)),
            boards,
          };
        }
        setData(next);
        if (loadFailed.current) {
          loadFailed.current = false;
          onError(null);
        }
      } catch (e) {
        loadFailed.current = true;
        onError(`Couldn't load the sensors: ${(e as Error).message}`);
      }
    };
    poll();
    const id = setInterval(poll, POLL_MS);
    return () => clearInterval(id);
  }, [tanks, onError, refresh]);

  const saved = () => {
    onError(null);
    setRefresh((n) => n + 1);
  };

  return (
    <div className="page">
      {tanks.map((t) => {
        const d = data[t.id];
        const volts = (d?.sensors ?? []).filter((s) => s.raw_unit);
        return (
          <div key={t.id} className="page">
            <section className="panel" aria-labelledby={`sensors-${t.id}`}>
              <div className="panel-head">
                <h2 id={`sensors-${t.id}`}>Sensors in {t.name}</h2>
                <p className="lede">Updates every {POLL_MS / 1000} s. Check here that each sensor is connected.</p>
              </div>
              <div className="table-scroll">
                <table className="sensor-table">
                  <thead>
                    <tr>
                      <th>Sensor</th>
                      <th>Reading</th>
                      <th>Probe volts</th>
                      <th>Last 5 min</th>
                      <th>Updated</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(d?.sensors ?? []).map((s) => (
                      <SensorRow key={s.id} s={s} />
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="panel" aria-labelledby={`setup-${t.id}`}>
              <div className="panel-head">
                <h2 id={`setup-${t.id}`}>Sensor setup</h2>
                <p className="lede">
                  Which line of the board feeds which measurement, and probe calibration. Changes apply to the next reading, with no
                  restart. Log in to save.
                </p>
              </div>

              <h3 className="setup-h">Board lines</h3>
              {(d?.boards ?? []).length === 0 && <p className="empty">The board hasn't reported its lines yet. Is the ESP32 plugged in and the bridge running?</p>}
              {(d?.boards ?? []).map((b) => (
                <div key={b.device_id} className="table-scroll">
                  <table className="sensor-table">
                    <thead>
                      <tr>
                        <th>Line on {b.device_name}</th>
                        <th>Now</th>
                        <th>Feeds</th>
                        <th>The line is</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(b.lines).map(([label, value]) => {
                        const current = d!.sensors.find((s) => s.device_id === b.device_id && s.source_label === label);
                        return (
                          <BoardLineRow
                            key={`${label}|${current?.id ?? ""}|${current?.raw_unit ?? ""}`}
                            label={label}
                            value={value}
                            current={current}
                            sensors={d!.sensors}
                            tankId={t.id}
                            onSaved={saved}
                            onError={onError}
                          />
                        );
                      })}
                    </tbody>
                  </table>
                  <p className="hint">Board reported {ago(b.updated_at)}.</p>
                </div>
              ))}

              <h3 className="setup-h">Calibration</h3>
              {volts.length === 0 && <p className="empty">No line is set as probe volts.</p>}
              <div className="cal-grid">
                {volts.map((s) => (
                  <CalibrationCard key={s.id} s={s} onSaved={saved} onError={onError} />
                ))}
              </div>
            </section>
          </div>
        );
      })}
    </div>
  );
}

function SensorRow({ s }: { s: Row }) {
  const info = metricInfo(s.metric);
  const r = s.latest;
  const valid = r?.quality_status === "valid" && r.value != null;
  const volts = r?.raw_value != null && r.raw_value !== r.value ? r.raw_value : null; // probes that report volts
  const series = s.recent.map((x) => (volts != null ? x.raw_value : x.value)).filter((v): v is number => v != null);
  const unit = volts != null ? "V" : (info?.unit ?? s.unit);
  const digits = volts != null ? 3 : (info?.digits ?? 2);
  const silentFor = r ? secondsSince(r.observed_at) : Infinity;

  let status: Status = "good";
  let label = "Receiving";
  if (!r) [status, label] = ["none", "No data yet"];
  else if (silentFor > SILENT_S) [status, label] = ["critical", `Silent for ${ago(r.observed_at).replace(" ago", "")}`];
  else if (volts != null && !valid) [status, label] = ["warning", "Receiving, not calibrated"];

  return (
    <tr>
      <td>
        {info?.label ?? s.metric}
        <small>{s.source_label ? `from "${s.source_label}"` : s.id}</small>
      </td>
      <td>{valid ? `${r!.value!.toFixed(info?.digits ?? 2)} ${info?.unit ?? s.unit}` : "—"}</td>
      <td>{volts != null ? `${volts.toFixed(3)} V` : "—"}</td>
      <td>
        {series.length ? `${Math.min(...series).toFixed(digits)} – ${Math.max(...series).toFixed(digits)} ${unit}` : "—"}
        {series.length > 0 && <small>{series.length} readings</small>}
      </td>
      <td>{r ? ago(r.observed_at) : "—"}</td>
      <td>
        <StatusMark status={status} label={label} />
      </td>
    </tr>
  );
}

type RowProps = {
  label: string;
  value: number;
  current: SensorStatus | undefined;
  sensors: SensorStatus[];
  tankId: string;
  onSaved: () => void;
  onError: (e: string | null) => void;
};

function BoardLineRow({ label, value, current, sensors, tankId, onSaved, onError }: RowProps) {
  const [metric, setMetric] = useState(current?.metric ?? "");
  const [isVolts, setIsVolts] = useState(Boolean(current?.raw_unit));
  const [busy, setBusy] = useState(false);
  const changed = metric !== (current?.metric ?? "") || isVolts !== Boolean(current?.raw_unit);

  async function save() {
    setBusy(true);
    try {
      if (!metric) {
        if (current) await api(`/sensors/${current.id}`, { method: "PATCH", body: JSON.stringify({ source_label: null }) });
      } else {
        const body = { source_label: label, raw_unit: isVolts ? "V" : null };
        const target = sensors.find((s) => s.metric === metric);
        if (target) await api(`/sensors/${target.id}`, { method: "PATCH", body: JSON.stringify(body) });
        else await api(`/tanks/${tankId}/sensors`, { method: "POST", body: JSON.stringify({ metric, ...body }) });
      }
      onSaved();
    } catch (e) {
      onError(`Couldn't save the board line: ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr>
      <td>{label}</td>
      <td>{value}</td>
      <td>
        <select value={metric} onChange={(e) => setMetric(e.target.value)} aria-label={`What "${label}" measures`}>
          <option value="">— not used</option>
          {MAPPABLE.map((m) => (
            <option key={m.key} value={m.key}>
              {m.label}
            </option>
          ))}
        </select>
      </td>
      <td>
        <select value={isVolts ? "V" : ""} onChange={(e) => setIsVolts(e.target.value === "V")} disabled={!metric} aria-label={`Unit of "${label}"`}>
          <option value="">in {metricInfo(metric)?.unit || "its own unit"}</option>
          <option value="V">probe volts (needs calibration)</option>
        </select>
      </td>
      <td>
        <button className="btn small" onClick={save} disabled={!changed || busy}>
          {busy ? "Saving…" : "Save"}
        </button>
      </td>
    </tr>
  );
}

function CalibrationCard({ s, onSaved, onError }: { s: SensorStatus; onSaved: () => void; onError: (e: string | null) => void }) {
  const info = metricInfo(s.metric);
  const [points, setPoints] = useState<CalibrationPoint[]>([]);
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  // a point must come from what the probe reads now, not a reading from before it was moved
  const fresh = s.latest != null && secondsSince(s.latest.observed_at) < FRESH_S;
  const live = fresh ? (s.latest!.raw_value ?? null) : null;
  const ref = Number(reference);
  const canAdd = live != null && reference.trim() !== "" && Number.isFinite(ref) && !points.some((p) => p.raw === live);

  async function save() {
    setBusy(true);
    try {
      await api(`/sensors/${s.id}/calibrations`, { method: "POST", body: JSON.stringify({ points }) });
      setPoints([]);
      onSaved();
    } catch (e) {
      onError(`Couldn't save the calibration: ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="cal-card">
      <h4>{info?.label ?? s.metric}</h4>
      <p className="cal-live">
        Probe now: <strong>{live != null ? `${live.toFixed(3)} V` : "waiting for a fresh reading"}</strong>
        {s.latest && <small> · {ago(s.latest.observed_at)}</small>}
      </p>
      <p className="hint">
        {s.calibration?.points
          ? `Calibrated ${new Date(s.calibration.calibrated_at).toLocaleDateString()} by ${s.calibration.performed_by ?? "?"}: ` +
            s.calibration.points.map((p) => `${p.value} at ${p.raw.toFixed(3)} V`).join(", ")
          : "Not calibrated: it shows volts until it is."}
      </p>
      <p className="hint">{CAL_HINT[s.metric] ?? "Put the probe in each reference, wait until the volts stop changing, then add the point."}</p>
      <div className="cal-add">
        <label className="field">
          Reference ({info?.unit || "value"})
          <input type="number" step="any" value={reference} onChange={(e) => setReference(e.target.value)} placeholder={s.metric === "ph" ? "e.g. 7" : "e.g. 0"} />
        </label>
        <button
          className="btn small"
          disabled={!canAdd}
          onClick={() => {
            setPoints([...points, { value: ref, raw: live! }]);
            setReference("");
          }}
        >
          Add point at {live != null ? `${live.toFixed(3)} V` : "—"}
        </button>
      </div>
      {points.length > 0 && (
        <ul className="cal-points">
          {points.map((p, i) => (
            <li key={i}>
              {p.value} {info?.unit} at {p.raw.toFixed(3)} V{" "}
              <button className="link" onClick={() => setPoints(points.filter((_, j) => j !== i))} aria-label="Remove this point">
                remove
              </button>
            </li>
          ))}
        </ul>
      )}
      <button className="btn primary small" onClick={save} disabled={points.length < 2 || busy}>
        {busy ? "Saving…" : `Save calibration${points.length < 2 ? " (needs 2 points)" : ""}`}
      </button>
    </div>
  );
}
