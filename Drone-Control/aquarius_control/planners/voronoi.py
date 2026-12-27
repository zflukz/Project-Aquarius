"""Voronoi + boustrophedon planner (DEFAULT since 2026-12-26), built on Drone-Control/algorithms/
(branch `algo`, cf01040):

  1. compute_balanced_seeds: Lloyd relaxation (centroidal Voronoi) -> N seeds with ~equal-area cells
     inside the search polygon (convex or concave).
  2. compute_bounded_voronoi: Voronoi cells clipped to the polygon -> union = the whole area, no overlap
     (a concave area can give a drone a MultiPolygon cell; every piece is swept).
  3. Each drone gets the cell whose centroid is nearest its start (greedy, nearest pair first).
  4. generate_boustrophedon_path: lawnmower lines along the cell's long axis, line spacing = SWEEP,
     entered at the corner nearest the drone.

Coordinates: algorithms/ use [x, y] = [north, east] metres (same as this package). Only the corners are
kept as PX4 mission waypoints (PX4 flies straight lines between mission items; the 12 m densifying of
algorithms/ is meant for offboard setpoints).

Needs shapely + numpy (Drone-Control/requirements.txt).
"""
import math

from ..geo import path_length, polygon_area
from .base import PlanResult

NO_DENSIFY = 1e9   # trajectory_sample_spacing: segment endpoints only


def simplify(path, tol=0.05):
    """Drop repeated points and points on a straight line between their neighbours."""
    out = []
    for p in path:
        p = (float(p[0]), float(p[1]))
        if out and math.dist(out[-1], p) < tol:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            cross = (b[0] - a[0]) * (p[1] - b[1]) - (b[1] - a[1]) * (p[0] - b[0])
            dot = (b[0] - a[0]) * (p[0] - b[0]) + (b[1] - a[1]) * (p[1] - b[1])
            if abs(cross) < tol * max(1.0, math.dist(a, p)) and dot > 0:
                out[-1] = p
                continue
        out.append(p)
    return out


def assign(cells, starts):
    """cell index per drone: nearest (start, cell centroid) pair first, each cell once."""
    pairs = sorted((math.dist(s, (c.centroid.x, c.centroid.y)) if not c.is_empty else math.inf, i, k)
                   for i, s in enumerate(starts) for k, c in enumerate(cells))
    out, used = [None] * len(starts), set()
    for _, i, k in pairs:
        if out[i] is None and k not in used:
            out[i] = k
            used.add(k)
    return out


def plan(starts, sweep, polygon=None, rect=None):
    """starts: [(north, east)] per drone; polygon [(north, east), ...] or rect (area_w, area_h, area_n, area_e)."""
    try:
        from algorithms.voronoi import compute_balanced_seeds, compute_bounded_voronoi
        from algorithms.boustrophedon import generate_boustrophedon_path
    except ImportError as e:
        raise ValueError(f"voronoi planner needs shapely + numpy ({e}) — pip install -r requirements.txt, "
                         "or use --algo mcpp")
    if not polygon:
        from ..area import rect_polygon
        polygon = rect_polygon(*rect)
    boundary = [[n, e] for n, e in polygon]
    total = polygon_area(polygon)
    if total < 10:
        raise ValueError(f"search area {total:.0f} m2 is too small")

    seeds = compute_balanced_seeds(n=len(starts), boundary_polygon=boundary)
    cells = compute_bounded_voronoi(seeds, boundary_polygon=boundary)
    order = assign(cells, starts)

    paths, summary, warnings = [], [], []
    summary.append(f"Voronoi + boustrophedon: {len(starts)} cell(s) over {total:.0f} m2, line spacing {sweep:g} m")
    covered = 0.0
    for i, start in enumerate(starts):
        cell = cells[order[i]]
        covered += cell.area
        if cell.is_empty or cell.area < 1.0:
            warnings.append(f"drone{i}: empty Voronoi cell — not flying")
            paths.append([])
            continue
        res = generate_boustrophedon_path(cell, step=sweep, start_pos=start,
                                          trajectory_sample_spacing=NO_DENSIFY)
        path = simplify(res["waypoints"])
        paths.append(path)
        parts = len(cell.geoms) if cell.geom_type == "MultiPolygon" else 1
        summary.append(f"  drone{i}: cell {cell.area:.0f} m2 ({100 * cell.area / total:.0f} %"
                       + (f", {parts} pieces" if parts > 1 else "") + f"), {res['swath_count']} lines "
                       f"at {res['angle_deg']:.0f} deg, {len(path)} waypoints, {path_length(path):.0f} m")
    if abs(covered - total) > 0.01 * total:
        warnings.append(f"cells cover {covered:.0f} of {total:.0f} m2 (self-intersecting area polygon?)")
    return PlanResult("voronoi", paths, summary, warnings)
