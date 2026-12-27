import { useEffect, useMemo, useRef, useState } from "react";
import { MapContainer, TileLayer, useMapEvents } from "react-leaflet";
import "leaflet/dist/leaflet.css";
import AreaPolygon from "./AreaPolygon.jsx";
import MapOverlays, { color } from "./MapOverlays.jsx";
import { api, useControl } from "./useControl.js";

// Same basemap + start view as the Grafana Fleet map (docker/grafana/dashboards/aquarius.json): Esri World Imagery,
// no API key. KMUTT drone home area.
const TILES = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
const START = [13.6508, 100.4938];
const r7 = (n) => +n.toFixed(7);

// Geodesic polygon area in m² (spherical, R = 6378137 like Google's computeArea).
function areaM2(pts) {
  if (pts.length < 3) return 0;
  const R = 6378137, rad = Math.PI / 180;
  let sum = 0;
  pts.forEach((a, i) => {
    const b = pts[(i + 1) % pts.length];
    sum += (b.lng - a.lng) * rad * (2 + Math.sin(a.lat * rad) + Math.sin(b.lat * rad));
  });
  return Math.abs((sum * R * R) / 2);
}

function MapEvents({ onClick, onMove }) {
  useMapEvents({ click: (e) => onClick(e.latlng), mousemove: (e) => onMove(e.latlng) });
  return null;
}

// Mission settings: [key, label, default, min, max, step]
const FIELDS = [
  ["drones", "Drones", 2, 1, 10, 1],
  ["alt", "Altitude m", 40, 5, 120, 1],
  ["alt_step", "+ per drone m", 3, 0, 20, 1],
  ["sweep", "Line spacing m", 5, 1, 50, 1],
  ["speed", "Speed m/s", 5, 1, 20, 0.5],
];
// Coverage planner (Drone-Control/aquarius_control/planners): voronoi = default since v2.0.0
const ALGOS = [
  ["voronoi", "Voronoi + boustrophedon (default)"],
  ["mcpp", "Grid MCPP (old)"],
];

export default function App() {
  const [points, setPoints] = useState([]);
  const [cursor, setCursor] = useState(null);
  const [settings, setSettings] = useState(Object.fromEntries(FIELDS.map(([k, , d]) => [k, d])));
  const [algo, setAlgo] = useState(ALGOS[0][0]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [map, setMap] = useState(null);
  const ctl = useControl();
  const running = !!ctl.job?.running;

  // Same format as before (points / center / area_m2) — what coverage_mission.py --area-json reads.
  const area = useMemo(() => {
    const pts = points.map((p) => ({ lat: r7(p.lat), lng: r7(p.lng) }));
    const data = { points: pts };
    if (pts.length) {
      data.center = {
        lat: r7(pts.reduce((s, p) => s + p.lat, 0) / pts.length),
        lng: r7(pts.reduce((s, p) => s + p.lng, 0) / pts.length),
      };
    }
    if (pts.length > 2) data.area_m2 = Math.round(areaM2(pts));
    return data;
  }, [points]);

  const send = async (path, body, confirmText) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(true);
    setError("");
    try {
      await api(path, body);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const missionBody = () => ({
    area, algo, ...Object.fromEntries(Object.entries(settings).map(([k, v]) => [k, Number(v)])),
  });

  const loadFile = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    try {
      const data = JSON.parse(await file.text());
      const pts = (data.points || data).map((p) => ({ lat: +p.lat, lng: +(p.lng ?? p.lon) }));
      if (pts.length < 3 || pts.some((p) => Number.isNaN(p.lat) || Number.isNaN(p.lng))) throw new Error("need >= 3 points with lat / lng");
      setPoints(pts);
      setError("");
    } catch (err) {
      setError(`area file: ${err.message}`);
    }
  };

  const canPlan = points.length >= 3 && ctl.online && !busy && !running;

  return (
    <div className="app">
      <MapContainer className="map" center={START} zoom={18} maxZoom={21} doubleClickZoom={false} ref={setMap}>
        <TileLayer url={TILES} attribution="Tiles &copy; Esri" maxNativeZoom={19} maxZoom={21} />
        <MapEvents onClick={(ll) => setPoints((p) => [...p, { lat: ll.lat, lng: ll.lng }])} onMove={setCursor} />
        <AreaPolygon points={points} onChange={setPoints} />
        <MapOverlays plan={ctl.plan} planKind={ctl.plan_kind} drones={ctl.drones} />
      </MapContainer>

      <aside>
        <header>
          <h1>Search mission</h1>
          <span className={`dot ${ctl.online ? "ok" : "bad"}`} title="control API (drone-control)" />
          <small>{ctl.online ? "control API online" : "control API offline"}</small>
        </header>

        <section>
          <h2>1 · Search area</h2>
          <p>Click the map to add points, drag to move, right-click a point to delete, drag a small midpoint to insert.</p>
          <div className="meta">
            {points.length} points{area.area_m2 ? ` · ${area.area_m2.toLocaleString()} m²` : ""}
          </div>
          <div className="row">
            <button onClick={() => setPoints((p) => p.slice(0, -1))} disabled={!points.length}>Undo</button>
            <button onClick={() => setPoints([])} disabled={!points.length}>Clear</button>
            <button onClick={() => navigator.clipboard.writeText(JSON.stringify(area, null, 2))} disabled={!points.length}>Copy JSON</button>
            <label className="button">Load JSON<input type="file" accept=".json,application/json" onChange={loadFile} hidden /></label>
          </div>
          <GoToDrones map={map} drones={ctl.drones} />
        </section>

        <section>
          <h2>2 · Mission</h2>
          <div className="fields">
            {FIELDS.map(([k, label, , min, max, step]) => (
              <label key={k}>
                <span>{label}</span>
                <input type="number" min={min} max={max} step={step} value={settings[k]}
                  onChange={(e) => setSettings((s) => ({ ...s, [k]: e.target.value }))} />
              </label>
            ))}
            <label>
              <span>Planner</span>
              <select value={algo} onChange={(e) => setAlgo(e.target.value)}>
                {ALGOS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
              </select>
            </label>
          </div>
          <div className="row">
            <button onClick={() => send("preview", missionBody())} disabled={!canPlan}>Preview plan</button>
            <button className="primary" disabled={!canPlan}
              onClick={() => send("mission", missionBody(),
                `Start the search mission?\n\n${settings.drones} drone(s) take off to ${settings.alt} m, cover the area, then return to launch.`)}>
              Start search
            </button>
          </div>
          <div className="row">
            <button className="warn" disabled={!ctl.online || busy}
              onClick={() => send("command", { action: "rtl", drones: Number(settings.drones) }, "Return all drones to launch?")}>
              Return to launch
            </button>
            <button className="danger" disabled={!ctl.online || busy}
              onClick={() => send("command", { action: "land", drones: Number(settings.drones) }, "Land all drones where they are now?")}>
              Land now
            </button>
          </div>
          {error && <div className="error">{error}</div>}
        </section>

        <section>
          <h2>3 · Status</h2>
          <JobLine job={ctl.job} />
          <DroneList drones={ctl.drones} plan={ctl.plan} />
        </section>

        <LogView log={ctl.log} onClear={ctl.clearLog} />
        <div className="cursor">{cursor ? `${r7(cursor.lat)}, ${r7(cursor.lng)}` : " "}</div>
      </aside>
    </div>
  );
}

function GoToDrones({ map, drones }) {
  const homes = Object.values(drones).map((d) => d.home).filter(Boolean);
  if (!map || !homes.length) return null;
  const go = () => map.panTo(homes[0]);
  return <button onClick={go}>Go to drones (home of drone {Object.keys(drones).find((k) => drones[k].home)})</button>;
}

function JobLine({ job }) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!job?.running) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [job?.running]);
  if (!job) return <div className="meta">No mission sent yet.</div>;
  const secs = Math.round((job.ended || Date.now() / 1000) - job.started);
  const time = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
  const status = job.running ? "running" : job.exit_code === 0 ? "finished OK" : `failed (exit ${job.exit_code})`;
  const cls = job.running ? "run" : job.exit_code === 0 ? "ok" : "bad";
  return <div className={`job ${cls}`}>{job.kind}: {status} · {time}</div>;
}

function DroneList({ drones, plan }) {
  const ids = Object.keys(drones).sort((a, b) => a - b);
  if (!ids.length) return null;
  return (
    <ul className="drones">
      {ids.map((i) => {
        const d = drones[i];
        const p = plan.find((x) => String(x.drone) === i);
        const pct = d.total ? Math.round((100 * d.wp) / d.total) : 0;
        return (
          <li key={i}>
            <span className="swatch" style={{ background: color(i) }} />
            <b>drone {i}</b>
            <span className="state" title={d.state}>{d.state || "-"}</span>
            <div className="bar"><div style={{ width: `${pct}%`, background: color(i) }} /></div>
            <small>{d.total ? `waypoint ${d.wp}/${d.total}` : p ? `${p.waypoints.length} waypoints planned` : ""}</small>
          </li>
        );
      })}
    </ul>
  );
}

function LogView({ log, onClear }) {
  const box = useRef(null);
  const [follow, setFollow] = useState(true);
  useEffect(() => {
    if (follow && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [log, follow]);
  const onScroll = () => {
    const el = box.current;
    setFollow(el.scrollHeight - el.scrollTop - el.clientHeight < 30);
  };
  const cls = (t) => (/FAILED|error|refused|Traceback|WARNING|not ready/i.test(t) ? "bad" : /PASSED|finished OK|landed|DONE/.test(t) ? "ok" : t.startsWith("===") ? "head" : "");
  return (
    <section className="logsec">
      <div className="loghead">
        <h2>Feedback log</h2>
        <button onClick={onClear}>Clear view</button>
      </div>
      <pre ref={box} onScroll={onScroll}>
        {log.map((l) => (
          <div key={l.seq} className={cls(l.text)}>
            <time>{new Date(l.t * 1000).toLocaleTimeString()}</time> {l.text}
          </div>
        ))}
      </pre>
    </section>
  );
}
