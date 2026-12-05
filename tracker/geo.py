from __future__ import annotations

import math

from . import config


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def dist_center_km(lat: float | None, lon: float | None) -> float | None:
    if lat is None or lon is None:
        return None
    return round(haversine_km(config.CENTER_LAT, config.CENTER_LON, lat, lon), 2)


def plausible(lat: float | None, lon: float | None) -> bool:
    """Reject default/garbage pins (0,0 or outside Moldova's bounding box)."""
    return lat is not None and lon is not None and 45.4 < lat < 48.5 and 26.6 < lon < 30.2
