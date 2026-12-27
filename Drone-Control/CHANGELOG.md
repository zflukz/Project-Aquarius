# Drone-Control — versions, module map, merge notes

Version = `aquarius_control.__version__`. Newest first.

## v2.0.1 — 2026-12-26 · algo code untouched, full Docker test run

- **Algo code not changed** (user): `swarm_mission.py` reverted to the merged `algo` version (the v2.0.0 fixes of
  conflicts 2–4 and the `mavsdk_grpc` import are undone — they stay listed below as "reported only").
  `git diff origin/algo -- Drone-Control/algorithms Drone-Control/swarm_mission.py` = empty. Only
  `requirements.txt` (shared install list, came with algo) keeps `mavsdk-grpc` instead of `mavsdk`.
- Version 2.0.0 → **2.0.1**. No other code change.

### Test protocol run in Docker (2026-12-26, Docker Desktop 28.3.2, 16 CPU / 11.7 GB)

Images: `drone-control` + `interface` **rebuilt from the repo** (pip layer with shapely 2.2 / numpy, 370 s),
`px4-sim` = existing `flukzzz/aquarius-px4-sim:latest` (KMUTT). Stack `px4-sim drone-control interface`,
2 × `gz_x500`, kmutt, headless; settings as shell env for the command only (`.env` not read / changed).
No telemetry / MQTT / Kafka / Grafana images on this PC → those paths were not run (their code did not change).

| # | Test | Path | Result |
| :--- | :--- | :--- | :--- |
| T1 | `config -q` local / control / server (+ profile interface) | — | ✅ |
| T2 | image: `import aquarius_control, mavsdk_grpc, shapely, numpy`; version; `--plan-only` voronoi + mcpp (+ `mcpp_mission.py` alias) | — | ✅ |
| T3 | sim up, both drones linked (`drone0/1 (sysid 1/2) -> …:14540/14541`) | MAVLink | ✅ ~2.7 min |
| T4 | `aquarius status --drone 0/1`: HOLD, 100 %, FIX_3D 10 sats, armable | MAVLink (MAVSDK) | ✅ |
| T5 | `aquarius start coverage --size 40x30 --drones 2` (**voronoi**, default) | MAVLink mission | ✅ 8 + 8 waypoints, RTL, landed, `=== coverage flight (voronoi) PASSED ===`, 139 s, 0 mavsdk_server left — flew 20 / 23 m: container `ALT` comes from compose / `.env` |
| T6 | same, `--algo mcpp --alt 40`; `--algo bogus` | MAVLink mission | ✅ 14 + 13 waypoints at 40 / 43 m, landed, 151 s; bogus refused |
| T7 | `aquarius start mission 13.65100,100.49380 13.65100,100.49400 --alt 40`; 5.5 km point | MAVLink mission | ✅ `MISSION DONE`; far point refused (MAX_DIST) |
| T8 | web page (nginx 8085): page + Planner select in the JS, `/api/health`, preview voronoi / mcpp, **`/api/mission`** = Start search (5-point polygon, 2 drones, voronoi) | HTTP → API → MAVLink | ✅ 14/14 + 16/16 waypoints at 40 / 43 m, landed, job `finished OK`, 223 s |
| T9 | **RTL** (mcpp mission) and **Land** (voronoi mission) via `/api/command` at waypoint 3 | HTTP → MAVLink | ✅ mission killed at once (exit -15), PX4 "Return: start return … land at destination" / "Landing detected", "Disarmed by landing" for both; 0 mavsdk_server left |
| T10 | refusals: algo `x` 400, `text/plain` 415, 2 points 400, second mission while running 409 | HTTP | ✅ |
| T11 | no drone (drone 9) in the image: coverage exit 1 after 5 s, `mission_cli rtl` exit 1 after 4 s | MAVLink timeout | ✅ |
| T12 | `install_control_computer.sh --no-ros` + `--update` in a fresh `ubuntu:24.04` (repo read-only) | — | ✅ packages copied, 0 CR bytes, imports, both planners, `aquarius --help` |
| T13 | `swarm_mission.py --dry-run --drones 3` (algo file as merged) | — | ✅ plan printed (Windows Thai console needs `PYTHONIOENCODING=utf-8`, Linux fine) |

Not run: telemetry → MQTT / Kafka / Grafana, camera model, split mode (VM ↔ control), `swarm_mission.py --run`
(conflicts 2–5 below), Planner select clicked in a real browser (checked in the served JS only).

## v2.0.0 — 2026-12-26 · branch `algo` merged, new planner is the default, code split into modules

### What changed

| | Before (v1) | Now (v2.0.0) |
| :--- | :--- | :--- |
| Coverage planner | grid MCPP only (`mcpp_mission.py`) | **`voronoi` (default)** = Voronoi partition + boustrophedon (branch `algo`); `mcpp` still there (`--algo mcpp`) |
| Code layout | 3 big scripts (`mcpp_mission.py` 546 lines, `control_api.py` 366, `mission_cli.py` imported from `mcpp_mission`) | package `aquarius_control/` + thin entry scripts |
| Entry for search flights | `mcpp_mission.py` | `coverage_mission.py` (`mcpp_mission.py` = alias, same options) |
| Web interface | MCPP only | **Planner** select (Voronoi default / Grid MCPP); API body `"algo"` |
| `aquarius start coverage` | MCPP | `--algo voronoi\|mcpp` (default voronoi) |
| Python deps | `mavsdk-grpc` | + `shapely`, `numpy` (`requirements.txt`; image + installer) |
| `PLAN {...}` line | drone, alt, waypoints | + `"algo"` |
| End line | `=== MCPP coverage flight PASSED ===` | `=== coverage flight (voronoi) PASSED ===` (CLI still matches `PASSED`) |

### Module map

```
Drone-Control/
  coverage_mission.py        entry: search flight (plan -> upload -> takeoff -> cover -> RTL), --plan-only
  mcpp_mission.py            alias of coverage_mission.py (old name used by CLI docs / AUTO_RUN)
  mission_cli.py             entry: goto / status / rtl / land (aquarius CLI)
  control_api.py             entry: HTTP API for the web interface (port 8086)
  swarm_mission.py           algo team's demo (offboard, local NED, --dry-run / --plot) — not used by the stack
  aquarius_control/
    geo.py                   lat/lon <-> north/east metres, ray casting, polygon area, path length
    area.py                  area JSON (web UI format) -> polygon, MAX_DIST check, rectangle polygon
    planners/__init__.py     plan(algo, ...) + PLAN lines; DEFAULT = "voronoi"
    planners/base.py         PlanResult(algo, paths, summary, warnings)
    planners/voronoi.py      adapter to algorithms/ (seeds -> cells -> drone assignment -> lawnmower corners)
    planners/mcpp.py         grid MCPP (moved unchanged from v1)
    link.py                  mavsdk_grpc connect per drone, timeouts, exit_clean (no leftover mavsdk_server)
    flight.py                fly(): PX4 mission upload, takeoff, mission progress, RTL, landed
    control/jobs.py          API job runner + log + state parsing
    control/handlers.py      API validation + preview / mission / command
    control/server.py        API HTTP routes
  algorithms/                branch algo (unchanged): voronoi.py, boustrophedon.py, coverage_grid.py
```

Rule of thumb: a new planner = one file in `planners/` with `plan(starts, sweep, polygon=None, rect=None) ->
PlanResult` + its name in `planners/__init__.py`; it then works in the CLI, the API and the web page.

### Verified (2026-12-26, Windows, Python 3.11, shapely 2.2, no simulator)

- **MCPP unchanged:** `coverage_mission.py --algo mcpp --plan-only` vs v1 `mcpp_mission.py` — the same map and
  the same PLAN waypoints for 1–4 drones on a rectangle, a 5-point polygon and an L-shaped (concave) polygon (12 / 12 identical).
- **Voronoi plans** for the same 12 cases: no errors; sensor footprint (path buffered by SWEEP/2) covers
  **99.6–100 %** of the area (MCPP: 96.4–99.6 %); cell share 24–37 % for 3–4 drones, 49–51 % for 2.
- Control API on a test port: `/api/preview` with `algo` voronoi / mcpp / missing (= voronoi) → 200 + PLAN paths
  with `algo`; `algo: "bogus"` → 400.
- No drone (drone 9): `coverage_mission.py` exits 1 after the 6 s timeout; `mission_cli.py status` / `rtl` now
  exit 1 after the timeout too (in v1 they hung, see conflict 7); no `mavsdk_server` left.
- `npm run build` (Interface) OK; `bash -n` CLI / installer / uninstaller OK; pyflakes clean on the new modules.
- **Not tested:** a real flight with the voronoi planner (sim not running), the drone-control image build and
  `install_control_computer.sh` (Docker Desktop was stopped), the Planner select in a browser.

### Important conflicts / problems found while merging `algo` (cf01040)

Git merge itself: **no file conflicts** (algo only added files; it branched from `b83d712`, before MCPP / API /
interface). The conflicts are with how this stack works:

| # | Severity | Conflict | What I did |
| :--- | :--- | :--- | :--- |
| 1 | **high** | `requirements.txt` said `mavsdk>=2.0.0` and `swarm_mission.py` imported `mavsdk` — the stack uses **`mavsdk-grpc`** (`import mavsdk_grpc`); PyPI `mavsdk` is now a different native API | requirements → `mavsdk-grpc` (needed by the image / installer); `swarm_mission.py` **left as algo wrote it** (v2.0.1) |
| 2 | **high** | `swarm_mission.py --run` used `udp://localhost:14540+i` — PX4 here *sends* to the control computer's 14540+i, so we must listen with `udpin://0.0.0.0:14540+i` | reported only — algo file unchanged (v2.0.1) |
| 3 | **high** | every drone used `System()` = the same gRPC port 50051 → with 2+ drones they share one mavsdk_server | reported only — algo file unchanged (v2.0.1) |
| 4 | **high** | `asyncio.run(asyncio.gather(...))` → `ValueError: a coroutine was expected` — `--run` could never start | reported only — algo file unchanged (v2.0.1) |
| 5 | **high** | `swarm_mission.py --run` flies **offboard in each drone's own local NED frame**: every drone's (0, 0) is its own spawn point (3 m apart), so the paths are offset per drone; waypoints advance on a fixed `sleep(2)` (no position check); RTL = "go to 0,0 + land"; default altitude 10 m (KMUTT roofs ~13–47 m, our default is 40 m); hard-coded 150 × 150 m geofence, no area input from the web UI | **not fixed** — the stack uses the algorithms through `coverage_mission.py` instead (lat/lon PX4 missions, same takeoff / RTL as the flight-tested MCPP). Keep `swarm_mission.py` for `--dry-run` / `--plot` only |
| 6 | medium | two requirement files: `requirement.txt` (text "gazebo px4 ros2", not installable) and the new `requirements.txt`; neither was used by the image / installer | `requirement.txt` deleted; `requirements.txt` used by the Dockerfile + installer |
| 7 | medium | v1 bug found while testing: `mission_cli.py status / rtl / land` hung forever with no drone (connect outside the timeout) | fixed in `link.simple_connect` |
| 8 | medium | **algorithm quality (algo team's code, not changed):** (a) `compute_balanced_seeds` runs only 12 Lloyd iterations → e.g. 3 drones in a 40 × 30 m rectangle get 43 / 29 / 28 %; (b) `boustrophedon` line count `ceil(h/step)+1` + float noise (15.0000001 / 5) adds a line → 5 lines 2.65 m apart where 4 would do. Result: some voronoi paths are longer than MCPP's (40 × 30, 3 drones: longest 180 m vs 75 m) although coverage is better | reported here; suggested fix: more iterations / stop when seeds move < 0.1 m; `num_swaths = ceil(h/step + 0.1 - 1e-9)` |
| 9 | low | `algorithms/` densifies paths to ≤ 12 m (for offboard setpoints) — as PX4 mission items that is many waypoints | adapter asks for endpoints only and drops collinear points (PX4 flies straight lines between items) |
| 10 | low | `swarm_mission.py` prints `m²` → `UnicodeEncodeError` on a Windows Thai console (cp874) | not changed; works on Linux / with `PYTHONIOENCODING=utf-8` |
| 11 | low | algo files are CRLF in the Windows checkout | installer strips CR from every `.py` / `.txt` (now also in the packages) |
| 12 | info | `CoverageMemoryGrid` (coverage_grid.py) + `SwarmPlanner.replan_after_failure` fit P9 re-planning but are not wired in; `replan_after_failure` ignores `failed_uav_id` | left for P9 |

### Needed before it runs on the VM / control computer

1. Rebuild **`drone-control`** (new pip layer with shapely / numpy + new files). With the old image,
   `aquarius start coverage` (docker mode) fails: `coverage_mission.py` does not exist in it.
2. Native / WSL control: `bash scripts/install_control_computer.sh --update` (now also copies the packages and
   installs `requirements.txt`).
3. Rebuild **`interface`** for the Planner select (the API defaults to voronoi without it).
4. First voronoi flight in the sim: `aquarius start coverage --size 40x30 --drones 2` (default voronoi) and the
   same with `--algo mcpp` to compare.

## v1 — 2026-10-14 … 2026-11-30

`mcpp_mission.py` (grid MCPP, rectangle → polygon from the web UI), `mission_cli.py`, `control_api.py`; history in
the root `CLAUDE.md` change log (2026-10-14 MCPP, 2026-10-17 CLI, 2026-11-30 web control).
