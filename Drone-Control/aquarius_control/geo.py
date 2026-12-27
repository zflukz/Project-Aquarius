"""Local flat-earth geometry: metres (north, east) relative to drone 0's home <-> lat / lon."""
import math

EARTH_R = 6378137.0


def ne_to_latlon(home_lat, home_lon, n, e):
    lat = home_lat + math.degrees(n / EARTH_R)
    lon = home_lon + math.degrees(e / (EARTH_R * math.cos(math.radians(home_lat))))
    return lat, lon


def latlon_to_ne(home_lat, home_lon, lat, lon):
    n = math.radians(lat - home_lat) * EARTH_R
    e = math.radians(lon - home_lon) * EARTH_R * math.cos(math.radians(home_lat))
    return n, e


def parse_latlon(text):
    """'LAT,LON' (also '{LAT,LON}') -> (lat, lon)."""
    lat, lon = (float(v) for v in text.strip("{} ").split(","))
    return lat, lon


def inside(point, polygon):
    """Ray casting: is (north, east) inside the polygon [(north, east), ...]?"""
    n, e = point
    hit = False
    for (n1, e1), (n2, e2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (n1 > n) != (n2 > n) and e < e1 + (n - n1) * (e2 - e1) / (n2 - n1):
            hit = not hit
    return hit


def polygon_area(polygon):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1]))) / 2


def path_length(path):
    return sum(math.dist(a, b) for a, b in zip(path, path[1:]))
