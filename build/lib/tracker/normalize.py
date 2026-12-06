"""Turn 999.md GraphQL payloads into flat rows. Pure functions, no I/O."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from . import geo

UNIT_TO_CCY = {"UNIT_EUR": "EUR", "UNIT_USD": "USD", "UNIT_MDL": "MDL"}

# Feature ids that are stable across 999 categories.
F_OFFER, F_PRICE, F_MAP, F_REGION, F_LOCALITY, F_SECTOR = 1, 2, 3, 7, 8, 9
F_STREET, F_HOUSE, F_BODY, F_IMAGES, F_CONTACTS, F_AUTHOR = 10, 11, 13, 14, 16, 795
# Category-specific ids seen on apartments (1404) / land (1407).
F_ROOMS, F_AREA, F_FLOOR, F_FLOORS, F_HOUSING, F_CONDITION, F_LAND_AREA = 241, 244, 248, 249, 852, 253, 245

# Fallback by Romanian title, for categories whose ids we haven't pinned (e.g. houses 1406).
TITLE_HINTS = {
    "rooms": ("număr de camere",),
    "area": ("suprafață totală", "suprafața totală"),
    "land_area": ("suprafață teren", "suprafața terenului", "suprafață lot", "suprafața lotului"),
    "floor": ("etaj",),
    "floors_total": ("număr de etaje", "numărul de etaje"),
    "condition": ("starea apartamentului", "starea casei", "stare"),
    "housing": ("fond locativ",),
}


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def price_of(value: dict | None) -> tuple[float | None, str | None, str | None]:
    if not isinstance(value, dict):
        return None, None, None
    v = value.get("value")
    ccy = UNIT_TO_CCY.get(value.get("unit") or value.get("measurement") or "")
    v = float(v) if v not in (None, 0, "0") else None
    return v, ccy, value.get("mode")


def _opt(value: Any) -> tuple[int | None, str | None]:
    if isinstance(value, dict):
        return value.get("value"), value.get("translated")
    if isinstance(value, str):
        return None, value
    return None, None


def _first_int(s: str | None) -> int | None:
    if not s:
        return None
    if "garsonier" in s.lower():
        return 1
    m = re.search(r"-?\d+", s)
    return int(m.group()) if m else None


def _area(value: Any, want: str) -> float | None:
    """INT_UNIT {unit, value} -> m2 (want='m2') or ari (want='ar')."""
    if not isinstance(value, dict) or value.get("value") in (None, ""):
        return None
    v = float(value["value"])
    unit = (value.get("unit") or "").upper()
    m2 = {"UNIT_METER_SQUARE": v, "UNIT_AR": v * 100, "UNIT_ARE": v * 100,
          "UNIT_HECTARE": v * 10_000, "UNIT_HA": v * 10_000}.get(unit, v if want == "m2" else v * 100)
    return round(m2 if want == "m2" else m2 / 100, 2)


def hash_phone(phone: str, salt: str) -> str:
    digits = re.sub(r"\D", "", phone)[-8:]  # last 8 digits: ignores +373/0 prefix differences
    return hashlib.sha256((salt + digits).encode()).hexdigest()


def flatten_features(groups: list[dict] | None) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for g in groups or []:
        for c in g.get("controls") or []:
            f = c.get("feature")
            if f and f.get("id") is not None:
                out[int(f["id"])] = {"title": c.get("title"), "type": f.get("type"), "value": f.get("value")}
    return out


def _by_title(feats: dict[int, dict], key: str) -> dict | None:
    hints = TITLE_HINTS[key]
    for f in feats.values():
        t = (f.get("title") or "").strip().lower()
        if t in hints:
            return f
    return None


def _pick(feats: dict[int, dict], fid: int, key: str) -> dict | None:
    return feats.get(fid) or _by_title(feats, key)


def normalize_advert(ad: dict, phone_salt: str) -> dict[str, Any]:
    feats = flatten_features(ad.get("groups"))
    val = lambda fid: (feats.get(fid) or {}).get("value")  # noqa: E731

    price, ccy, mode = price_of(val(F_PRICE))
    offer_id, offer = _opt(val(F_OFFER))
    region_id, region = _opt(val(F_REGION))
    loc_id, loc = _opt(val(F_LOCALITY))
    sec_id, sec = _opt(val(F_SECTOR))
    _, author = _opt(val(F_AUTHOR))

    rooms_f = _pick(feats, F_ROOMS, "rooms")
    area_f = _pick(feats, F_AREA, "area")
    land_f = _pick(feats, F_LAND_AREA, "land_area")
    floor_f = _pick(feats, F_FLOOR, "floor")
    floors_f = _pick(feats, F_FLOORS, "floors_total")
    cond_f = _pick(feats, F_CONDITION, "condition")
    housing_f = _pick(feats, F_HOUSING, "housing")

    mp = val(F_MAP) or {}
    lat, lon = mp.get("lat"), mp.get("lon")
    if not geo.plausible(lat, lon):
        lat = lon = None

    body = val(F_BODY) or {}
    if isinstance(body, str):
        body = {"ro": body}

    contacts = val(F_CONTACTS) or {}
    phones = contacts.get("phone_numbers") or [] if isinstance(contacts, dict) else []

    # Never keep raw phone numbers in the stored features blob.
    feats_clean = {str(k): v for k, v in feats.items() if k != F_CONTACTS}

    owner = ad.get("owner") or {}
    return {
        "id": int(ad["id"]),
        "subcategory_id": (ad.get("subCategory") or {}).get("id"),
        "offer_type": offer, "offer_type_id": offer_id,
        "title": ad.get("title"),
        "body_ro": body.get("ro"), "body_ru": body.get("ru"),
        "rooms": _first_int(_opt(rooms_f["value"])[1]) if rooms_f else None,
        "area_m2": _area(area_f["value"], "m2") if area_f else None,
        "land_area_ar": _area(land_f["value"], "ar") if land_f else None,
        "floor": _first_int(_opt(floor_f["value"])[1]) if floor_f else None,
        "floors_total": _first_int(_opt(floors_f["value"])[1]) if floors_f else None,
        "housing_type": _opt(housing_f["value"])[1] if housing_f else None,
        "condition": _opt(cond_f["value"])[1] if cond_f else None,
        "author_type": author,
        "region_id": region_id, "region": region,
        "locality_id": loc_id, "locality": loc,
        "sector_id": sec_id, "sector": sec,
        "street": val(F_STREET) if isinstance(val(F_STREET), str) else None,
        "house_no": val(F_HOUSE) if isinstance(val(F_HOUSE), str) else None,
        "lat": lat, "lon": lon,
        "geo_source": "pin" if lat is not None else None,
        "dist_center_km": geo.dist_center_km(lat, lon),
        "owner_id": owner.get("id"), "owner_login": owner.get("login"),
        "phone_hashes": sorted({hash_phone(p, phone_salt) for p in phones if p}),
        "features": feats_clean,
        "state": ad.get("state"),
        "price": price, "currency": ccy, "price_mode": mode,
        "posted_at": parse_ts(ad.get("posted")),
        "reseted_at": parse_ts(ad.get("reseted")),
        "expire_at": parse_ts(ad.get("expire")),
        "images": list(val(F_IMAGES) or []),
        "price_history": ((ad.get("priceHistory") or {}).get("history") or []),
    }


def normalize_search_ad(ad: dict) -> dict[str, Any]:
    price, ccy, mode = price_of((ad.get("price") or {}).get("value"))
    offer_id, offer = _opt((ad.get("offer") or {}).get("value"))
    region_id, region = _opt((ad.get("region") or {}).get("value"))
    loc_id, loc = _opt((ad.get("city") or {}).get("value"))
    return {
        "id": int(ad["id"]), "title": ad.get("title"), "state": ad.get("state"),
        "price": price, "currency": ccy, "price_mode": mode,
        "offer_type": offer, "offer_type_id": offer_id,
        "region_id": region_id, "region": region, "locality_id": loc_id, "locality": loc,
        "reseted_at": parse_ts(ad.get("reseted")),
    }
