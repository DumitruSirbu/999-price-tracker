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

CHISINAU_CITY_KM = 0.0  # the city itself; all sectors are within ~10 km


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
def _index() -> dict[str, list[tuple[str, float]]]:
    idx: dict[str, list[tuple[str, float]]] = {}
    path = files("tracker") / "places.csv"
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            km = float(r["km"])
            names = {r["name"], r["asciiname"], *(r.get("ro_names") or "").split("|")}
            for n in names:
                k = norm(n)
                if k:
                    idx.setdefault(k, []).append((norm(r["admin1_name"]), km))
    return idx


def locality_km(locality: str | None, region: str | None) -> float | None:
    """Distance in km for a 999 locality name, or None when the name is unknown or ambiguous."""
    k = norm(locality)
    if not k:
        return None
    if k == "chisinau":
        return CHISINAU_CITY_KM
    hits = _index().get(k)
    if not hits:
        return None
    reg = norm(region)
    same = [km for r, km in hits if reg and (r.startswith(reg[:5]) or reg.startswith(r[:5]))]
    if len(same) == 1:
        return same[0]
    kms = same or [km for _, km in hits]
    # several places share the name: only trust it if they agree within 5 km
    return min(kms) if max(kms) - min(kms) <= 5 else None
