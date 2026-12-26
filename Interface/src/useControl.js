import { useEffect, useRef, useState } from "react";

// control_api.py (Drone-Control/) behind /api — nginx in Docker, vite proxy in `npm run dev`.
export async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const r = await fetch(`/api/${path}`, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

const MAX_LOG = 3000;

// Polls /api/state once a second: job, drones (home / state / progress), planned paths, new log lines.
export function useControl() {
  const [state, setState] = useState({ job: null, drones: {}, plan: [], plan_kind: null });
  const [log, setLog] = useState([]);
  const [online, setOnline] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    let stop = false;
    let timer;
    const tick = async () => {
      try {
        const s = await api(`state?since=${seq.current}`);
        if (s.seq < seq.current) seq.current = 0;   // API restarted -> start the log again
        if (s.log.length) {
          setLog((old) => [...old, ...s.log].slice(-MAX_LOG));
          seq.current = s.log[s.log.length - 1].seq;
        }
        setState(s);
        setOnline(true);
      } catch {
        setOnline(false);
      }
      if (!stop) timer = setTimeout(tick, 1000);
    };
    tick();
    return () => { stop = true; clearTimeout(timer); };
  }, []);

  return { ...state, log, online, clearLog: () => setLog([]) };
}
