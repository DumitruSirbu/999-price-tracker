"""Locality -> distance from Chișinău centre, from a GeoNames extract shipped in tracker/places.csv.

999 gives each ad a locality name (feature 8) and a raion (feature 7). We match the name, preferring a
place in the same raion, to get a distance even for ads without a map pin.
"""
from __future__ import annotations

import csv
import re
import unicodedata
from functools import lru_cache
from importlib.resources import files
from typing import NamedTuple

from . import config
from .geo import haversine_km

CHISINAU_CITY_KM = 0.0  # the city itself; all sectors are within ~10 km
# Same village name in several places: trust it only if all candidates lie within this spread (km).
AMBIGUOUS_SPREAD_KM = 5.0
# Raion names differ in form ("Chișinău mun." vs "Chișinău Municipality", "Dubăsari" vs "Dubăsari District");
# comparing this many leading characters of the normalised names is enough to tell Moldovan raions apart.
RAION_PREFIX_CHARS = 5


class Place(NamedTuple):
    raion: str      # normalised admin1 name
    km: float       # from Chișinău centre
    lat: float
    lon: float


def norm(s: str | None) -> str:
    if not s:
        return ""
    s = s.lower().replace("ş", "ș").replace("ţ", "ț")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\b(mun|or|s|sat|com|r-nul|raionul|r)\.?\s+", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return s.strip()


@lru_cache(maxsize=1)
def _index() -> dict[str, list[Place]]:
    idx: dict[str, list[Place]] = {}
    path = files("tracker") / "places.csv"
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            place = Place(norm(r["admin1_name"]), float(r["km"]), float(r["lat"]), float(r["lon"]))
            names = {r["name"], r["asciiname"], *(r.get("ro_names") or "").split("|")}
            for n in names:
                k = norm(n)
                if k:
                    idx.setdefault(k, []).append(place)
    return idx


def _candidates(key: str, region: str | None) -> list[Place]:
    """Places with this normalised name: those in the ad's raion when there are any, else all of them."""
    hits = _index().get(key, [])
    reg = norm(region)
    n = RAION_PREFIX_CHARS
    same = [p for p in hits if reg and p.raion and (p.raion.startswith(reg[:n]) or reg.startswith(p.raion[:n]))]
    return same or hits


def locality_latlon(locality: str | None, region: str | None) -> tuple[float, float] | None:
    """Centre of a 999 locality, for showing an ad without a map pin approximately. None when the name is unknown
    or its candidates are not all in one spot (the same distance from Chișinău is not enough here: two villages
    15 km out can lie on opposite sides of the city)."""
    k = norm(locality)
    if k == "chisinau":
        return config.CENTER_LAT, config.CENTER_LON
    c = _candidates(k, region)
    if not c or any(haversine_km(c[0].lat, c[0].lon, p.lat, p.lon) > AMBIGUOUS_SPREAD_KM for p in c):
        return None
    return c[0].lat, c[0].lon


def locality_km(locality: str | None, region: str | None) -> float | None:
    """Distance in km for a 999 locality name, or None when the name is unknown or ambiguous."""
    k = norm(locality)
    if not k:
        return None
    if k == "chisinau":
        return CHISINAU_CITY_KM
    kms = [p.km for p in _candidates(k, region)]
    if not kms:
        return None
    # several places share the name: only trust it if they agree within 5 km
    return min(kms) if max(kms) - min(kms) <= AMBIGUOUS_SPREAD_KM else None
