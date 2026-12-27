"""Search area input.

Polygon: the web interface's JSON {"points": [{"lat": .., "lng": ..}, ...], "center", "area_m2"}
("lon" also accepted, a closed ring is fine, >= 3 points) — a file path or the JSON text itself.
Rectangle: area_w x area_h metres centred area_n / area_e metres from drone 0's home.
"""
import json
import math

from .geo import latlon_to_ne, polygon_area


def load_area(source):
    """Area JSON (file path or JSON text) -> [(lat, lon), ...] (>= 3 points)."""
    text = source if source.lstrip().startswith(("{", "[")) else open(source, encoding="utf-8").read()
    data = json.loads(text)
    raw = data.get("points", []) if isinstance(data, dict) else data
    points = []
    for p in raw:
        lat, lon = (p["lat"], p.get("lng", p.get("lon"))) if isinstance(p, dict) else p[:2]
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise SystemExit(f"area: invalid point {lat},{lon}")
        points.append((lat, lon))
    if len(points) > 1 and points[0] == points[-1]:   # closed ring (GeoJSON style)
        points.pop()
    if len(points) < 3:
        raise SystemExit(f"area: need at least 3 points, got {len(points)}")
    return points


def area_center(source):
    pts = load_area(source)
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def area_polygon(source, home_lat, home_lon, max_dist):
    """Area JSON -> polygon in metres (north, east) from home; refuses points > max_dist (None without source)."""
    if not source:
        return None
    polygon = [latlon_to_ne(home_lat, home_lon, lat, lon) for lat, lon in load_area(source)]
    far = max(math.hypot(n, e) for n, e in polygon)
    print(f"search area: polygon of {len(polygon)} points, {polygon_area(polygon):.0f} m2, "
          f"farthest point {far:.0f} m from home")
    if far > max_dist:
        raise SystemExit(f"search area point {far:.0f} m from home > MAX_DIST {max_dist:g} m — "
                         "area drawn in the wrong place? raise --max-dist if intended")
    return polygon


def rect_polygon(area_w, area_h, area_n, area_e):
    """Rectangle (east-west width, north-south height, centre) -> polygon [(north, east), ...] (counter-clockwise)."""
    n0, n1 = area_n - area_h / 2, area_n + area_h / 2
    e0, e1 = area_e - area_w / 2, area_e + area_w / 2
    return [(n0, e0), (n0, e1), (n1, e1), (n1, e0)]
