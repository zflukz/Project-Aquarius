"""Request handlers of the control API: validate the body, then preview (plan only), start a search mission,
or RTL / land. The planner is coverage_mission.py (default voronoi, "algo": "mcpp" for the old one)."""
import json
import os
import socket
import subprocess
import tempfile

from ..planners import ALGOS, DEFAULT
from .jobs import CTRL, HERE, PY, Conflict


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
        "algo": algo(body),
    }


def algo(body):
    a = body.get("algo") or DEFAULT
    if a not in ALGOS:
        raise ValueError(f"algo must be one of {', '.join(ALGOS)}")
    return a


def planner_cmd(p, area_file):
    return [PY, "-u", "coverage_mission.py", "--algo", p["algo"], "--area-json", area_file, "-n", str(p["drones"]),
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
    CTRL.add(f"=== preview ({p['algo']}): {p['drones']} drone(s), sweep {p['sweep']:g} m"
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
             + f", planner {p['algo']}, {p['drones']} drone(s), alt {p['alt']:g} m (+{p['alt_step']:g} per drone), "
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


