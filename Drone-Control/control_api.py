"""
control_api.py — small HTTP API on the control computer so the web interface (Interface/) can send a
search mission and show its feedback log. Python standard library only (runs in the drone-control
image and in the native Drone-Control/.venv).

  POST /api/preview  {"area": {...}, "drones": 2, "alt": 40, "alt_step": 3, "sweep": 5, "speed": 5,
                      "algo": "voronoi" | "mcpp"}   (algo optional, default voronoi)
                     -> plan only (coverage_mission.py --plan-only), no flight
  POST /api/mission  same body -> coverage_mission.py --area-json: connect, upload, takeoff, cover, RTL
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

Code: aquarius_control/control/ (jobs.py = job runner + log, handlers.py = validation + preview / mission /
command, server.py = HTTP routes). This file is only the entry point.
"""
from aquarius_control.control.server import main

if __name__ == "__main__":
    main()
