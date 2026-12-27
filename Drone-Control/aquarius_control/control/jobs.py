"""Job runner of the control API: runs the planner / mission_cli scripts as child processes, collects their
output into one numbered log, parses drone state (home, waypoint i/n, last message) and the PLAN lines."""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # Drone-Control/
PY = sys.executable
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
                    text = (f"[drone{p['drone']}] planned path ({p.get('algo', '?')}): "
                            f"{len(p['waypoints'])} waypoints at {p['alt']:g} m")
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
