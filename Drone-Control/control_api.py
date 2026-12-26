"""
control_api.py — small HTTP API on the control computer so the web interface (Interface/) can send a
search mission and show its feedback log. Python standard library only (runs in the drone-control
image and in the native Drone-Control/.venv).

  POST /api/preview  {"area": {...}, "drones": 2, "alt": 40, "alt_step": 3, "sweep": 5, "speed": 5}
                     -> MCPP plan only (mcpp_mission.py --plan-only), no flight
  POST /api/mission  same body -> mcpp_mission.py --area-json: connect, upload, takeoff, cover, RTL
  POST /api/command  {"action": "rtl" | "land", "drones": 2} -> stops the running mission script,
                     then mission_cli.py rtl / land for every drone
  GET  /api/state?since=N -> job, per-drone state / progress / home, planned paths, log lines > N
  GET  /api/health

"area" = the interface's area JSON {"points": [{"lat", "lng"}, ...], "center", "area_m2"}.
Commands go to PX4 over MAVLink only (udp 14540+i, like the aquarius CLI) — never over MQTT / Kafka.

Env:
  CONTROL_API_BIND  default 127.0.0.1 (compose sets 0.0.0.0 so the interface container can reach it)
  CONTROL_API_PORT  default 8086
  MAX_DIST          refuse area points further than this from drone 0 home (m), default 1000
  CONNECT_TIMEOUT   s to wait for the drones, default 300

No login: keep the port on the control computer / LAN / VPN (in compose it is not published; only the
interface's nginx reaches it). POST needs Content-Type application/json, so a foreign web page cannot
send commands through the browser (CORS preflight, no CORS headers here).

Don't run an `aquarius start …` job at the same time: both need udp 14540+i (checked before a start).
"""
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
MAX_BODY = 256 * 1024
WAYPOINT = re.compile(r"^\[drone(\d+)\] waypoint (\d+)/(\d+)")
HOME = re.compile(r"^\[drone(\d+)\] connected, home (-?[\d.]+), (-?[\d.]+)")
DRONE_MSG = re.compile(r"^\[drone(\d+)\] (.+)")
CLI_MSG = re.compile(r"^drone(\d+): (.+)")   # mission_cli.py rtl / land


class Control:
    def __init__(self):
        self.lock = threading.Lock()
        self.log = deque(maxlen=5000)
        self.seq = 0
        self.job = None        # {"kind", "running", "started", "ended", "exit_code", "params"}
        self.procs = []
        self.drones = {}       # "0" -> {"home": [lat, lon], "state": str, "wp": int, "total": int}
        self.plan = []         # [{"drone", "alt", "waypoints": [[lat, lon], ...]}]
        self.plan_kind = None  # "preview" | "mission"
        self.last_drones = 1

    # ------------------------------------------------------------ log + parsing

    def add(self, text, src="api"):
        text = text.rstrip()
        if not text:
            return
        with self.lock:
            if text.startswith("PLAN "):
                try:
                    p = json.loads(text[5:])
                    self.plan = [x for x in self.plan if x["drone"] != p["drone"]] + [p]
                    self.plan.sort(key=lambda x: x["drone"])
                    text = f"[drone{p['drone']}] planned path: {len(p['waypoints'])} waypoints at {p['alt']:g} m"
                except (ValueError, KeyError):
                    pass
            self.parse(text)
            self.seq += 1
            self.log.append({"seq": self.seq, "t": round(time.time(), 3), "src": src, "text": text})
        print(f"[{src}] {text}", flush=True)

    def drone(self, i):
        return self.drones.setdefault(str(i), {"home": None, "state": "", "wp": 0, "total": 0})

    def parse(self, text):
        if m := HOME.match(text):
            self.drone(m[1])["home"] = [float(m[2]), float(m[3])]
        if m := WAYPOINT.match(text):
            d = self.drone(m[1])
            d["wp"], d["total"] = int(m[2]), int(m[3])
        if m := DRONE_MSG.match(text) or CLI_MSG.match(text):
            self.drone(m[1])["state"] = m[2]

    # ------------------------------------------------------------ jobs

    def running(self):
        return bool(self.job and self.job["running"])

    def start(self, kind, cmds, params):
        """Run cmds (lists) in parallel as one job; output -> log. Caller holds no lock."""
        with self.lock:
            if self.running():
                raise Conflict(f"a {self.job['kind']} job is still running")
            self.job = {"kind": kind, "running": True, "started": time.time(), "ended": None,
                        "exit_code": None, "params": params}
            self.procs = []
        self.add(f"=== {kind} started ===")
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        threads = []
        for cmd in cmds:
            self.add("$ " + " ".join(os.path.basename(c) if c == PY else c for c in cmd))
            try:
                p = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace", bufsize=1,
                                     start_new_session=True)   # own process group: stop also kills mavsdk_server
            except OSError as e:
                self.add(f"cannot start: {e}")
                break
            self.procs.append(p)
            t = threading.Thread(target=self._pump, args=(p, kind), daemon=True)
            t.start()
            threads.append(t)
        threading.Thread(target=self._finish, args=(threads, kind), daemon=True).start()

    def _pump(self, p, kind):
        for line in p.stdout:
            self.add(line, kind)
        p.wait()

    def _finish(self, threads, kind):
        for t in threads:
            t.join()
        code = max((p.returncode or 0 for p in self.procs), key=abs) if self.procs else 1
        with self.lock:
            self.job.update(running=False, ended=time.time(), exit_code=code)
        self.add(f"=== {kind} {'finished OK' if code == 0 else f'FAILED (exit {code})'} ===")

    def stop_job(self):
        """Stop the running job at once: TERM to its whole process group (script + its mavsdk_server), then KILL.
        Not SIGINT first: tested 2026-11-30, mcpp_mission ignored it for 5 s and armed / took off meanwhile."""
        procs = [p for p in self.procs if p.poll() is None]
        if not procs:
            return
        self.add(f"stopping the running {self.job['kind']} script ...")
        for sig, wait in ((signal.SIGTERM, 2), (signal.SIGKILL, 2)):
            for p in procs:
                try:
                    os.killpg(p.pid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
            end = time.time() + wait
            while time.time() < end and any(p.poll() is None for p in procs):
                time.sleep(0.1)
            if all(p.poll() is not None for p in procs):
                break
        while self.running():   # let _finish record the end before the next job starts
            time.sleep(0.05)

    def snapshot(self, since):
        with self.lock:
            return {"job": self.job, "drones": self.drones, "plan": self.plan, "plan_kind": self.plan_kind,
                    "seq": self.seq, "log": [x for x in self.log if x["seq"] > since][-1000:]}


class Conflict(Exception):
    pass


CTRL = Control()


def number(body, key, default, lo, hi, cast=float):
    v = body.get(key, default)
    try:
        v = cast(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key}: not a number")
    if not lo <= v <= hi:
        raise ValueError(f"{key} must be {lo}..{hi}, got {v}")
    return v


def mission_params(body):
    area = body.get("area")
    pts = area.get("points") if isinstance(area, dict) else None
    if not isinstance(pts, list) or len(pts) < 3:
        raise ValueError("area: draw at least 3 points")
    clean = []
    for p in pts:
        try:
            lat, lon = float(p["lat"]), float(p.get("lng", p.get("lon")))
        except (TypeError, KeyError, ValueError):
            raise ValueError("area: each point needs lat + lng")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(f"area: invalid point {lat},{lon}")
        clean.append({"lat": lat, "lng": lon})
    return {
        "area": {"points": clean, "area_m2": area.get("area_m2")},
        "drones": number(body, "drones", 1, 1, 10, int),
        "first_drone": number(body, "first_drone", 0, 0, 9, int),
        "alt": number(body, "alt", 40, 5, 120),
        "alt_step": number(body, "alt_step", 3, 0, 20),
        "sweep": number(body, "sweep", 5, 1, 50),
        "speed": number(body, "speed", 5, 1, 20),
    }


def planner_cmd(p, area_file):
    return [PY, "-u", "mcpp_mission.py", "--area-json", area_file, "-n", str(p["drones"]),
            "--drone-id", str(p["first_drone"]), "--alt", f"{p['alt']:g}", "--alt-step", f"{p['alt_step']:g}",
            "--sweep", f"{p['sweep']:g}", "--speed", f"{p['speed']:g}"]


def write_area(p):
    fd, path = tempfile.mkstemp(prefix="aquarius-area-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(p["area"], f)
    return path


def busy_ports(first, n):
    """udp 14540+i already bound (e.g. an `aquarius start …` job / leftover mavsdk_server)?"""
    busy = []
    for i in range(first, first + n):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind(("0.0.0.0", 14540 + i))
        except OSError:
            busy.append(14540 + i)
        finally:
            s.close()
    return busy


def do_preview(body):
    p = mission_params(body)
    if CTRL.running():
        raise Conflict("a job is running — preview after it ends")
    area = write_area(p)
    cmd = planner_cmd(p, area) + ["--plan-only"]
    home = CTRL.drones.get(str(p["first_drone"]), {}).get("home")
    cmd += ["--home", f"{home[0]},{home[1]}"] if home else []
    with CTRL.lock:
        CTRL.plan, CTRL.plan_kind = [], "preview"
    CTRL.add(f"=== preview: {p['drones']} drone(s), sweep {p['sweep']:g} m"
             + (f", drones at their last home" if home else ", drones assumed at the area centre") + " ===")
    try:
        out = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=60, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    finally:
        os.unlink(area)
    for line in (out.stdout + out.stderr).splitlines():
        CTRL.add(line, "preview")
    if out.returncode != 0:
        raise ValueError((out.stderr or out.stdout).strip().splitlines()[-1])
    return {"ok": True, "plan": CTRL.plan}


def do_mission(body):
    p = mission_params(body)
    if CTRL.running():
        raise Conflict(f"a {CTRL.job['kind']} job is running — RTL / land it or wait")
    busy = busy_ports(p["first_drone"], p["drones"])
    if busy:
        raise Conflict(f"udp {', '.join(map(str, busy))} already in use (an `aquarius start …` job or a "
                       "leftover mavsdk_server?) — run `aquarius stop` first")
    area = write_area(p)
    with CTRL.lock:
        CTRL.plan, CTRL.plan_kind, CTRL.last_drones = [], "mission", p["first_drone"] + p["drones"]
        for i in range(p["first_drone"], p["first_drone"] + p["drones"]):
            d = CTRL.drone(i)
            d.update(state="starting", wp=0, total=0)
    CTRL.add(f"search mission: {len(p['area']['points'])}-point area"
             + (f" ({p['area']['area_m2']} m2)" if p["area"].get("area_m2") else "")
             + f", {p['drones']} drone(s), alt {p['alt']:g} m (+{p['alt_step']:g} per drone), "
               f"sweep {p['sweep']:g} m, {p['speed']:g} m/s")
    CTRL.start("mission", [planner_cmd(p, area)], p)
    return {"ok": True}


def do_command(body):
    action = body.get("action")
    if action not in ("rtl", "land"):
        raise ValueError("action must be rtl or land")
    n = number(body, "drones", CTRL.last_drones, 1, 10, int)
    CTRL.add(f"command {action.upper()} for drone 0..{n - 1}")
    CTRL.stop_job()
    busy = busy_ports(0, n)
    if busy:
        CTRL.add(f"WARNING: udp {', '.join(map(str, busy))} still in use — the command may not reach those drones "
                 "(`aquarius stop`?)")
    CTRL.start(action, [[PY, "-u", "mission_cli.py", action, "--drone-id", str(i)] for i in range(n)],
               {"action": action, "drones": n})
    return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    server_version = "aquarius-control/1"

    def log_message(self, fmt, *args):   # no access log per poll
        pass

    def send(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/health":
            return self.send(200, {"ok": True})
        if url.path == "/api/state":
            try:
                since = int(parse_qs(url.query).get("since", ["0"])[0])
            except ValueError:
                since = 0
            return self.send(200, CTRL.snapshot(since))
        self.send(404, {"error": "not found"})

    def do_POST(self):
        routes = {"/api/preview": do_preview, "/api/mission": do_mission, "/api/command": do_command}
        fn = routes.get(urlparse(self.path).path)
        if not fn:
            return self.send(404, {"error": "not found"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(415, {"error": "Content-Type must be application/json"})
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY:
            return self.send(413, {"error": "body too large"})
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            self.send(200, fn(body))
        except Conflict as e:
            self.send(409, {"error": str(e)})
        except (ValueError, json.JSONDecodeError) as e:
            CTRL.add(f"refused: {e}")
            self.send(400, {"error": str(e)})
        except Exception as e:   # keep the server alive; show the error in the UI
            CTRL.add(f"error: {e!r}")
            self.send(500, {"error": repr(e)})


def main():
    bind = os.environ.get("CONTROL_API_BIND", "127.0.0.1")
    port = int(os.environ.get("CONTROL_API_PORT", "8086"))
    srv = ThreadingHTTPServer((bind, port), Handler)
    srv.daemon_threads = True
    CTRL.add(f"control API listening on {bind}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        CTRL.stop_job()


if __name__ == "__main__":
    main()
