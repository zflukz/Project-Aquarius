"""Coverage planners. Every planner: plan(starts, sweep, polygon=None, rect=None) -> PlanResult.

  voronoi  DEFAULT — balanced Voronoi partition + boustrophedon sweep (algorithms/, branch algo)
  mcpp     grid MCPP — region growing + Spanning Tree Coverage (v1, flight-tested)
"""
import json

from ..geo import ne_to_latlon
from .base import PlanResult

DEFAULT = "voronoi"
ALGOS = ("voronoi", "mcpp")


def plan(algo, starts, sweep, polygon=None, rect=None):
    if algo == "voronoi":
        from . import voronoi as mod
    elif algo == "mcpp":
        from . import mcpp as mod
    else:
        raise ValueError(f"unknown planner {algo!r} — one of {', '.join(ALGOS)}")
    return mod.plan(starts, sweep, polygon=polygon, rect=rect)


def plan_lines(home_lat, home_lon, ids, paths, alt, alt_step, algo):
    """Print one 'PLAN {json}' line per drone (lat/lon waypoints; read by the control API / web map).
    Returns the lat/lon waypoint list per drone."""
    out = []
    for k, path in enumerate(paths):
        wps = [ne_to_latlon(home_lat, home_lon, n, e) for n, e in path]
        print("PLAN " + json.dumps({"drone": ids[k], "alt": alt + k * alt_step, "algo": algo,
                                    "waypoints": [[round(a, 7), round(b, 7)] for a, b in wps]}))
        out.append(wps)
    return out


__all__ = ["ALGOS", "DEFAULT", "PlanResult", "plan", "plan_lines"]
