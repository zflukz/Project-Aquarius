"""Grid MCPP (MSTC-style): balanced region growing + Spanning Tree Coverage per drone.

  1. Area -> coarse cells of 2 x SWEEP m; each coarse cell = 4 sub-cells of SWEEP m
     (distance between two neighbouring flight lines).
  2. Balanced partition: each drone grows a connected region from its seed cell; the drone with the
     fewest cells grows next -> ~1/N of the area each.
  3. Per region a minimum spanning tree over the coarse cells (cheaper along the long side).
  4. Spanning Tree Coverage: walking around the tree visits every sub-cell once (Hamiltonian cycle).

Flight-tested 2026-11-14 (rectangle, 2 drones) and 2026-11-30 (polygon from the web interface).
Moved unchanged from mcpp_mission.py v1 (2026-12-26).
"""
import heapq
import math

from ..geo import inside, path_length
from .base import PlanResult

DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def build_grid(area_w, area_h, sweep):
    """Coarse grid (row = north, col = east) of 2*sweep cells, all free."""
    cell = 2 * sweep
    rows, cols = max(1, int(area_h // cell)), max(1, int(area_w // cell))
    return rows, cols, {(r, c) for r in range(rows) for c in range(cols)}


def polygon_grid(polygon, sweep):
    """Coarse grid over the polygon's bounding box; keeps a coarse cell when at least one of its
    4 sub-cell centres is inside the polygon. Returns rows, cols, cells, origin (SW corner)."""
    cell = 2 * sweep
    ns, es = [p[0] for p in polygon], [p[1] for p in polygon]
    rows = max(1, math.ceil((max(ns) - min(ns)) / cell))
    cols = max(1, math.ceil((max(es) - min(es)) / cell))
    origin = ((max(ns) + min(ns)) / 2 - rows * cell / 2, (max(es) + min(es)) / 2 - cols * cell / 2)
    cells = {(r, c) for r in range(rows) for c in range(cols)
             if any(inside((origin[0] + (2 * r + dr + 0.5) * sweep, origin[1] + (2 * c + dc + 0.5) * sweep),
                           polygon) for dr in (0, 1) for dc in (0, 1))}
    if not cells:
        raise ValueError(f"search area is smaller than one {cell:g} m cell — draw a bigger area or lower SWEEP")
    return rows, cols, cells, origin


def nearest_cell(cells, point, cell, origin, taken=()):
    n, e = point
    return min((c for c in cells if c not in taken),
               key=lambda rc: (origin[0] + (rc[0] + 0.5) * cell - n) ** 2
                            + (origin[1] + (rc[1] + 0.5) * cell - e) ** 2)


def grid_dist(cells, src):
    """BFS steps from src over 4-connected cells (unreachable cells are missing)."""
    dist, todo = {src: 0}, [src]
    for rc in todo:
        for dr, dc in DIRS:
            nb = (rc[0] + dr, rc[1] + dc)
            if nb in cells and nb not in dist:
                dist[nb] = dist[rc] + 1
                todo.append(nb)
    return dist


def spread_seeds(cells, starts, cell, origin):
    """Seeds spread over the area (farthest-point sampling in grid steps), then each drone gets the
    nearest free seed. Used for polygon areas: the drones usually start together outside / at one edge
    of the area, and seeds next to each other there box one drone in (region of 1 cell)."""
    mean = (sum(p[0] for p in starts) / len(starts), sum(p[1] for p in starts) / len(starts))
    centers = [nearest_cell(cells, mean, cell, origin)]
    best = grid_dist(cells, centers[0])
    while len(centers) < len(starts):
        # cells of a separate piece of the area are unreachable (inf) -> picked first: a drone covers it
        nxt = max((c for c in cells if c not in centers), key=lambda c: best.get(c, math.inf))
        centers.append(nxt)
        for c, d in grid_dist(cells, nxt).items():
            best[c] = min(best.get(c, math.inf), d)
    pos = lambda rc: (origin[0] + (rc[0] + 0.5) * cell, origin[1] + (rc[1] + 0.5) * cell)
    pairs = sorted((math.dist(p, pos(c)), i, k) for i, p in enumerate(starts) for k, c in enumerate(centers))
    seeds, used = [None] * len(starts), set()
    for _, i, k in pairs:
        if seeds[i] is None and k not in used:
            seeds[i] = centers[k]
            used.add(k)
    return seeds


def partition(cells, seeds):
    """Balanced region growing. Returns {cell: drone index}."""
    owner = {s: i for i, s in enumerate(seeds)}
    regions = [[s] for s in seeds]
    # per drone: BFS frontier ordered by distance from its seed -> compact regions
    frontier = [[] for _ in seeds]
    dist = [{s: 0} for s in seeds]

    def push(i, rc):
        for dr, dc in DIRS:
            nb = (rc[0] + dr, rc[1] + dc)
            if nb in cells and nb not in owner and nb not in dist[i]:
                dist[i][nb] = dist[i][rc] + 1
                heapq.heappush(frontier[i], (dist[i][nb], nb))

    for i, s in enumerate(seeds):
        push(i, s)
    while len(owner) < len(cells):
        grew = False
        for i in sorted(range(len(seeds)), key=lambda k: len(regions[k])):
            while frontier[i] and frontier[i][0][1] in owner:
                heapq.heappop(frontier[i])
            if frontier[i]:
                _, rc = heapq.heappop(frontier[i])
                owner[rc] = i
                regions[i].append(rc)
                push(i, rc)
                grew = True
                break
        if not grew:   # cells not connected to any drone
            break
    return owner


def spanning_tree(region, prefer_rows):
    """Kruskal MST over 4-connected coarse cells; cheaper along the long axis."""
    region = set(region)
    edges = []
    for r, c in region:
        if (r, c + 1) in region:
            edges.append((1.0 if prefer_rows else 1.5, (r, c), (r, c + 1)))
        if (r + 1, c) in region:
            edges.append((1.5 if prefer_rows else 1.0, (r, c), (r + 1, c)))
    edges.sort()
    parent = {rc: rc for rc in region}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    tree = []
    for _, a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
            tree.append((a, b))
    return tree


def stc_cycle(region, tree):
    """Spanning Tree Coverage: Hamiltonian cycle over all sub-cells (R, C)."""
    edges = set()

    def toggle(a, b, on):
        e = frozenset((a, b))
        (edges.add if on else edges.discard)(e)

    # each coarse cell starts as a small loop around its 4 sub-cells
    for r, c in region:
        R, C = 2 * r, 2 * c
        loop = [(R, C), (R, C + 1), (R + 1, C + 1), (R + 1, C)]
        for k in range(4):
            toggle(loop[k], loop[(k + 1) % 4], True)
    # each tree edge merges the two loops it joins
    for a, b in tree:
        (r1, c1), (r2, c2) = sorted((a, b))
        R, C = 2 * r1, 2 * c1
        if r1 == r2:   # b is east of a
            toggle((R, C + 1), (R + 1, C + 1), False)
            toggle((R, C + 2), (R + 1, C + 2), False)
            toggle((R, C + 1), (R, C + 2), True)
            toggle((R + 1, C + 1), (R + 1, C + 2), True)
        else:          # b is north of a
            toggle((R + 1, C), (R + 1, C + 1), False)
            toggle((R + 2, C), (R + 2, C + 1), False)
            toggle((R + 1, C), (R + 2, C), True)
            toggle((R + 1, C + 1), (R + 2, C + 1), True)

    adj = {}
    for e in edges:
        a, b = tuple(e)
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    assert all(len(v) == 2 for v in adj.values()), "STC: not a cycle"
    start = min(adj)
    cycle, prev, cur = [start], None, start
    while True:
        nxt = adj[cur][0] if adj[cur][0] != prev else adj[cur][1]
        if nxt == start:
            break
        cycle.append(nxt)
        prev, cur = cur, nxt
    assert len(cycle) == 4 * len(region), "STC: cycle misses sub-cells"
    return cycle


def simplify(path):
    """Keep only the corners of a grid path."""
    if len(path) < 3:
        return path
    out = [path[0]]
    for a, b, c in zip(path, path[1:], path[2:]):
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            out.append(b)
    out.append(path[-1])
    return out


def grid_map(owner, rows, cols, cells, sweep):
    lines = [f"MCPP grid: {rows} x {cols} cells of {2 * sweep:g} m  (north up, digit = drone, . = outside area)"]
    for r in reversed(range(rows)):
        lines.append("  " + " ".join(str(owner[(r, c)]) if (r, c) in owner else "#" if (r, c) in cells else "."
                                     for c in range(cols)))
    return lines


def plan(starts, sweep, polygon=None, rect=None):
    """starts: [(north, east)] per drone relative to drone 0 home.
    polygon: [(north, east), ...] search area, or rect = (area_w, area_h, area_n, area_e)."""
    cell = 2 * sweep
    if polygon:
        rows, cols, cells, origin = polygon_grid(polygon, sweep)
    else:
        area_w, area_h, area_n, area_e = rect
        rows, cols, cells = build_grid(area_w, area_h, sweep)
        origin = (area_n - rows * cell / 2, area_e - cols * cell / 2)   # SW corner
    if len(starts) > len(cells):
        raise ValueError(f"{len(starts)} drones but only {len(cells)} cells — bigger area or smaller SWEEP")
    if polygon:
        seeds = spread_seeds(cells, starts, cell, origin)
    else:   # rectangle around home: unchanged (flight-tested) behaviour
        seeds = []
        for p in starts:
            seeds.append(nearest_cell(cells, p, cell, origin, taken=seeds))
    owner = partition(cells, seeds)

    paths = []
    to_ne = lambda RC: (origin[0] + (RC[0] + 0.5) * sweep, origin[1] + (RC[1] + 0.5) * sweep)
    for i, p in enumerate(starts):
        region = [rc for rc, o in owner.items() if o == i]
        cycle = stc_cycle(region, spanning_tree(region, prefer_rows=cols >= rows))
        # start at the sub-cell nearest the drone, go once around the cycle
        k = min(range(len(cycle)),
                key=lambda j: (to_ne(cycle[j])[0] - p[0]) ** 2 + (to_ne(cycle[j])[1] - p[1]) ** 2)
        ordered = cycle[k:] + cycle[:k]
        paths.append([to_ne(RC) for RC in simplify(ordered)])

    summary = grid_map(owner, rows, cols, cells, sweep)
    warnings = []
    if len(owner) < len(cells):
        warnings.append(f"{len(cells) - len(owner)} cells (#) not reachable from any drone's region "
                        "(separate piece of the area) — not covered")
    for i, p in enumerate(paths):
        n_cells = sum(1 for o in owner.values() if o == i)
        summary.append(f"  drone{i}: {n_cells} cells ({n_cells * cell * cell:.0f} m2), {len(p)} waypoints, "
                       f"{path_length(p):.0f} m")
    return PlanResult("mcpp", paths, summary, warnings)
