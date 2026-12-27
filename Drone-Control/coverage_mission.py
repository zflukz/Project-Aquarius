"""
coverage_mission.py — automatic search (coverage) flight of N drones over an area, uploaded to PX4 as
normal missions (QGroundControl / Grafana show the planned paths).

Planner (--algo / PLANNER):
  voronoi  DEFAULT: balanced Voronoi partition (Lloyd relaxation) + boustrophedon lawnmower per drone
           (Drone-Control/algorithms/, needs shapely + numpy)
  mcpp     grid MCPP: balanced region growing + Spanning Tree Coverage (v1, flight-tested 2026-11)
Code: aquarius_control/ (area, planners, link, flight) — see Drone-Control/CHANGELOG.md.

Env / args (args win):
  NUM_DRONES   drones to fly together (drone i on udp 14540+i)   default 1
  DRONE_ID     first drone id                                     default 0
  PLANNER      voronoi | mcpp                                     default voronoi
  AREA_W/AREA_H  rectangle size east / north in metres            default 80 / 60
  AREA_N/AREA_E  rectangle centre offset from drone 0 home        default 0 / 0
  AREA_CENTER  rectangle centre as "LAT,LON" instead
  AREA_JSON    search area polygon instead of the rectangle: a file (or the JSON itself) in the
               web interface's format {"points": [{"lat": .., "lng": ..}, ...], ...}
  MAX_DIST     refuse a polygon point further than this from drone 0 home (m) default 1000
  SWEEP        line spacing in metres (sensor footprint)          default 5
  ALT          flight altitude (drone i flies ALT + i*ALT_STEP)   default 40
  SPEED        m/s                                                 default 5

  python3 coverage_mission.py --plan-only -n 3                   # print the plan, no flight
  python3 coverage_mission.py -n 2 --area-json area.json          # polygon from the web interface
  python3 coverage_mission.py -n 2 --algo mcpp                    # old grid planner

Each drone's waypoints are also printed as one machine-readable line
  PLAN {"drone": 0, "alt": 40, "algo": "voronoi", "waypoints": [[lat, lon], ...]}
(read by control_api.py to draw the paths on the web interface's map).
"""
import argparse
import asyncio
import os
import sys

from aquarius_control import planners
from aquarius_control.area import area_center, area_polygon
from aquarius_control.flight import fly
from aquarius_control.geo import latlon_to_ne, parse_latlon
from aquarius_control.link import connect, exit_clean


def make_plan(args, starts, home):
    """Plan for drones at starts [(north, east)] from home (lat, lon) or None (rectangle only)."""
    polygon = area_polygon(args.area_json, *home, args.max_dist) if (home and args.area_json) else None
    if args.center and not polygon and home:
        lat, lon = parse_latlon(args.center)
        args.area_n, args.area_e = latlon_to_ne(*home, lat, lon)
        print(f"area centre {lat:.6f},{lon:.6f} = {args.area_n:+.0f} m N, {args.area_e:+.0f} m E of home")
    rect = (args.area_w, args.area_h, args.area_n, args.area_e)
    result = planners.plan(args.algo, starts, args.sweep, polygon=polygon, rect=rect)
    result.print()
    return result


async def run(args):
    ids = list(range(args.drone_id, args.drone_id + args.num_drones))
    # PX4 sends drone i to <this computer>:14540+i; MAVLINK_URL only for a single drone
    url = os.environ.get("MAVLINK_URL") if len(ids) == 1 else None
    links = await asyncio.gather(*(connect(i, url or f"udpin://0.0.0.0:{14540 + i}", args.connect_timeout)
                                   for i in ids))
    home0 = (links[0][1].latitude_deg, links[0][1].longitude_deg)
    starts = [latlon_to_ne(*home0, h.latitude_deg, h.longitude_deg) for _, h in links]

    try:
        result = make_plan(args, starts, home0)
    except ValueError as e:
        raise SystemExit(f"plan failed: {e}")
    all_wps = planners.plan_lines(*home0, ids, result.paths, args.alt, args.alt_step, result.algo)

    flights = []
    for k, ((drone, _), wps) in enumerate(zip(links, all_wps)):
        if not wps:
            print(f"[drone{ids[k]}] nothing to cover — stays on the ground")
            continue
        # different altitude per drone: transit legs between regions never collide
        flights.append(fly(ids[k], drone, wps, args.alt + k * args.alt_step, args.speed))
    await asyncio.gather(*flights)
    print(f"\n=== coverage flight ({result.algo}) PASSED ===")


def parser(default_algo):
    env = os.environ.get
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-n", "--num-drones", type=int, default=int(env("NUM_DRONES", "1")))
    ap.add_argument("--drone-id", type=int, default=int(env("DRONE_ID", "0")))
    ap.add_argument("--algo", choices=planners.ALGOS, default=env("PLANNER", default_algo),
                    help=f"coverage planner (default {default_algo})")
    ap.add_argument("--area-w", type=float, default=float(env("AREA_W", "80")), help="east-west size, m")
    ap.add_argument("--area-h", type=float, default=float(env("AREA_H", "60")), help="north-south size, m")
    ap.add_argument("--area-n", type=float, default=float(env("AREA_N", "0")), help="centre north of home, m")
    ap.add_argument("--area-e", type=float, default=float(env("AREA_E", "0")), help="centre east of home, m")
    ap.add_argument("--center", default=env("AREA_CENTER", ""), help="area centre LAT,LON (instead of --area-n/-e)")
    ap.add_argument("--area-json", default=env("AREA_JSON", ""),
                    help="search area polygon: web-interface JSON file (or the JSON text) instead of the rectangle")
    ap.add_argument("--max-dist", type=float, default=float(env("MAX_DIST", "1000")),
                    help="refuse polygon points further than this from drone 0 home, m")
    ap.add_argument("--sweep", type=float, default=float(env("SWEEP", "5")), help="line spacing, m")
    ap.add_argument("--alt", type=float, default=float(env("ALT", "40")))
    ap.add_argument("--alt-step", type=float, default=float(env("ALT_STEP", "3")))
    ap.add_argument("--speed", type=float, default=float(env("SPEED", "5")))
    ap.add_argument("--spacing", type=float, default=float(env("DRONE_SPACING", "3")),
                    help="--plan-only: drones assumed DRONE_SPACING m apart to the north (Gazebo spawn)")
    ap.add_argument("--connect-timeout", type=float, default=float(env("CONNECT_TIMEOUT", "300")))
    ap.add_argument("--plan-only", action="store_true", help="print the plan, do not connect")
    ap.add_argument("--home", default=env("HOME_LATLON", ""),
                    help="--plan-only: drone 0 home LAT,LON (default: centre of --area-json) -> PLAN lines")
    return ap


def main(default_algo=planners.DEFAULT):
    args = parser(default_algo).parse_args()
    if args.plan_only:
        starts = [(k * args.spacing, 0.0) for k in range(args.num_drones)]
        home = parse_latlon(args.home) if args.home else (area_center(args.area_json) if args.area_json else None)
        try:
            result = make_plan(args, starts, home)
        except (ValueError, SystemExit) as e:
            sys.exit(f"plan failed: {e}")
        if home:
            ids = list(range(args.drone_id, args.drone_id + args.num_drones))
            planners.plan_lines(*home, ids, result.paths, args.alt, args.alt_step, result.algo)
        return
    exit_clean(run(args))


if __name__ == "__main__":
    main()
