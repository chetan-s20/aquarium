import { useEffect, useState } from "react";
import { api, type Reading, type SensorStatus, type Tank } from "./api";
import { ago, METRICS, metricInfo, type Status } from "./metrics";
import { StatusMark } from "./ui";

const POLL_MS = 3_000;
const SILENT_S = 120; // the board reports every few seconds, the camera every minute

type Row = SensorStatus & { recent: Reading[] };
const ORDER: string[] = [...METRICS.filter((m) => m.group !== "camera"), ...METRICS.filter((m) => m.group === "camera")].map((m) => m.key);

export function SensorsPage({ tanks, onError }: { tanks: Tank[]; onError: (e: string | null) => void }) {
  const [rows, setRows] = useState<Record<string, Row[]>>({});

  useEffect(() => {
    const poll = async () => {
      const start = new Date(Date.now() - 5 * 60_000).toISOString();
      try {
        const next: Record<string, Row[]> = {};
        for (const t of tanks) {
          const [sensors, recent] = await Promise.all([
            api<SensorStatus[]>(`/tanks/${t.id}/sensors`),
            api<Reading[]>(`/readings?tank_id=${t.id}&start=${encodeURIComponent(start)}&limit=5000`),
          ]);
          next[t.id] = sensors
            .map((s) => ({ ...s, recent: recent.filter((r) => r.sensor_id === s.id) }))
            .sort((a, b) => ORDER.indexOf(a.metric) - ORDER.indexOf(b.metric));
        }
        setRows(next);
        onError(null);
      } catch (e) {
        onError(`Couldn't load the sensors: ${(e as Error).message}`);
      }
    };
    poll();
    const id = setInterval(poll, POLL_MS);
    return () => clearInterval(id);
  }, [tanks, onError]);

  return (
    <div className="page">
      {tanks.map((t) => (
        <section key={t.id} className="panel" aria-labelledby={`sensors-${t.id}`}>
          <div className="panel-head">
            <h2 id={`sensors-${t.id}`}>Sensors in {t.name}</h2>
            <p className="lede">Updates every {POLL_MS / 1000} s. Use it to check each sensor is connected and to read probe volts while calibrating.</p>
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
                {(rows[t.id] ?? []).map((s) => (
                  <SensorRow key={s.id} s={s} />
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}

      <section className="panel" aria-labelledby="cal-h">
        <h2 id="cal-h">Calibrating pH and turbidity</h2>
        <ol className="hint steps">
          <li>
            Put the probe in the first reference: pH 7 buffer, or clean water for turbidity (0 NTU). Wait until its <em>Last 5 min</em> range
            stops changing, then note the volts.
          </li>
          <li>Rinse it, put it in the second reference (pH 4 buffer, or water of a known NTU) and note the volts again.</li>
          <li>
            Restart the serial bridge with both points, for example <code>--ph 7=1.62,4=2.11</code> or <code>--turbidity 0=1.657,100=1.20</code>.
            The reading then shows pH or NTU instead of volts.
          </li>
        </ol>
      </section>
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
  const silentFor = r ? (Date.now() - Date.parse(r.observed_at)) / 1000 : Infinity;

  let status: Status = "good";
  let label = "Receiving";
  if (!r) [status, label] = ["none", "No data yet"];
  else if (silentFor > SILENT_S) [status, label] = ["critical", `Silent for ${ago(r.observed_at).replace(" ago", "")}`];
  else if (volts != null && !valid) [status, label] = ["warning", "Receiving, not calibrated"];

  return (
    <tr>
      <td>
        {info?.label ?? s.metric}
        <small>{s.id}</small>
      </td>
      <td>{valid ? `${r!.value!.toFixed(info?.digits ?? 2)} ${info?.unit ?? s.unit}` : "—"}</td>
      <td>{volts != null ? `${volts.toFixed(3)} V` : "—"}</td>
      <td>
        {series.length
          ? `${Math.min(...series).toFixed(digits)} – ${Math.max(...series).toFixed(digits)} ${unit}`
          : "—"}
        {series.length > 0 && <small>{series.length} readings</small>}
      </td>
      <td>{r ? ago(r.observed_at) : "—"}</td>
      <td>
        <StatusMark status={status} label={label} />
      </td>
    </tr>
  );
}
