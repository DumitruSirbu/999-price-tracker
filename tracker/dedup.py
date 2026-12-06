"""Group ads that describe the same real-world object (reposts, agency duplicates).

Signals, strongest first:
  1. shared photos (perceptual hash, Hamming distance <= PHASH_MAX_DIST), ignoring "generic"
     photos that appear across many sellers (developer renders, stock pictures);
  2. same seller (999 account id or hashed phone);
  3. compatible attributes: same subcategory and offer type, same rooms/floor, area within tolerance,
     same locality.
A photo match is never enough on its own: attributes must be compatible, because developers reuse
the same renders for different units of a block.

Your manual corrections in match_override always win.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from itertools import combinations

from .db import Jsonb

log = logging.getLogger(__name__)

PHASH_MAX_DIST = 4
CHUNKS = (13, 13, 13, 13, 12)  # 5 bands: any pair within distance 4 shares at least one band exactly
GENERIC_MIN_OWNERS = 3         # a photo used by >= this many distinct sellers is generic
GENERIC_MIN_LISTINGS = 12
AREA_TOL = 0.05
AREA_TOL_STRICT = 0.01


def _u64(v: int) -> int:
    return v & ((1 << 64) - 1)


def _bands(h: int):
    h = _u64(h)
    shift = 0
    for i, w in enumerate(CHUNKS):
        yield i, (h >> shift) & ((1 << w) - 1)
        shift += w


def _hamming(a: int, b: int) -> int:
    return bin(_u64(a) ^ _u64(b)).count("1")


def _close(a, b, tol) -> bool | None:
    if a is None or b is None:
        return None
    a, b = float(a), float(b)
    return abs(a - b) <= tol * max(a, b, 1)


def compatible(a: dict, b: dict, strict: bool = False) -> bool:
    if a["subcategory_id"] != b["subcategory_id"]:
        return False
    if a["offer_type_id"] and b["offer_type_id"] and a["offer_type_id"] != b["offer_type_id"]:
        return False
    for k in ("rooms", "floor", "floors_total"):
        if a[k] is not None and b[k] is not None and a[k] != b[k]:
            return False
    if strict:
        for k in ("rooms", "floor"):
            if a["subcategory_id"] == 1404 and (a[k] is None or b[k] is None):
                return False
    tol = AREA_TOL_STRICT if strict else AREA_TOL
    for k in ("area_m2", "land_area_ar"):
        c = _close(a[k], b[k], tol)
        if c is False or (strict and c is None and (a[k] or b[k])):
            return False
    if a["locality_id"] and b["locality_id"] and a["locality_id"] != b["locality_id"]:
        return False
    if strict and a["street"] and b["street"] and a["street"].strip().lower() != b["street"].strip().lower():
        return False
    return True


def same_seller(a: dict, b: dict) -> bool:
    if a["owner_id"] and a["owner_id"] == b["owner_id"]:
        return True
    return bool(set(a["phone_hashes"] or []) & set(b["phone_hashes"] or []))


def find_edges(listings: dict[int, dict], photos: list[tuple[int, int]],
               overrides: dict[tuple[int, int], bool]) -> list[tuple[int, int, float, dict]]:
    # --- generic photo detection
    owners_by_hash: dict[int, set] = defaultdict(set)
    listings_by_hash: dict[int, set] = defaultdict(set)
    for lid, h in photos:
        if lid in listings:
            owners_by_hash[h].add(listings[lid]["owner_id"] or lid)
            listings_by_hash[h].add(lid)
    generic = {h for h in listings_by_hash
               if len(owners_by_hash[h]) >= GENERIC_MIN_OWNERS or len(listings_by_hash[h]) >= GENERIC_MIN_LISTINGS}

    # --- LSH candidate pairs from photos
    buckets: dict[tuple[int, int], set[int]] = defaultdict(set)
    uniq = [h for h in listings_by_hash if h not in generic]
    for h in uniq:
        for band in _bands(h):
            buckets[band].add(h)
    similar: dict[int, set[int]] = defaultdict(set)
    for hs in buckets.values():
        if len(hs) < 2:
            continue
        for x, y in combinations(hs, 2):
            if _hamming(x, y) <= PHASH_MAX_DIST:
                similar[x].add(y)
                similar[y].add(x)
    shared: dict[tuple[int, int], int] = defaultdict(int)
    for h in uniq:
        group = set(listings_by_hash[h])
        for s in similar.get(h, ()):
            group |= listings_by_hash[s]
        for a, b in combinations(sorted(group), 2):
            shared[(a, b)] += 1

    edges: dict[tuple[int, int], tuple[float, dict]] = {}
    for (a, b), n in shared.items():
        la, lb = listings[a], listings[b]
        if not compatible(la, lb):
            continue
        seller = same_seller(la, lb)
        if n >= 2:
            edges[(a, b)] = (0.9 if not seller else 0.97, {"photos": n, "same_seller": seller})
        elif n == 1 and seller:
            edges[(a, b)] = (0.8, {"photos": 1, "same_seller": True})

    # --- same seller + strict attributes, no photo needed
    by_seller: dict[tuple, list[int]] = defaultdict(list)
    for lid, l in listings.items():
        keys = {("o", l["owner_id"])} if l["owner_id"] else set()
        keys |= {("p", p) for p in (l["phone_hashes"] or [])}
        for k in keys:
            by_seller[(k, l["subcategory_id"], l["locality_id"])].append(lid)
    for ids in by_seller.values():
        if len(ids) < 2 or len(ids) > 400:
            continue
        for a, b in combinations(sorted(set(ids)), 2):
            if (a, b) in edges:
                continue
            if compatible(listings[a], listings[b], strict=True):
                edges[(a, b)] = (0.7, {"photos": 0, "same_seller": True, "strict_attrs": True})

    out = []
    for (a, b), (score, ev) in edges.items():
        if overrides.get((a, b)) is False:
            continue
        out.append((a, b, score, ev))
    for (a, b), same in overrides.items():
        if same and a in listings and b in listings:
            out.append((a, b, 1.0, {"manual": True}))
    return out


class _UF:
    def __init__(self):
        self.p: dict[int, int] = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


COLS = ("id subcategory_id offer_type_id rooms floor floors_total area_m2 land_area_ar locality_id "
        "street owner_id phone_hashes property_id").split()


def run_dedup(conn) -> dict:
    listings = {r["id"]: r for r in conn.execute(
        f"SELECT {', '.join(COLS)} FROM listing WHERE detail_fetched_at IS NOT NULL AND in_scope IS NOT FALSE")}  # noqa: S608
    photos = [(r["listing_id"], r["phash"]) for r in conn.execute(
        "SELECT lp.listing_id, p.phash FROM listing_photo lp JOIN photo p ON p.id=lp.photo_id "
        "WHERE p.phash IS NOT NULL")]
    overrides = {(r["listing_a"], r["listing_b"]): r["same"]
                 for r in conn.execute("SELECT listing_a, listing_b, same FROM match_override")}
    edges = find_edges(listings, photos, overrides)

    uf = _UF()
    for lid in listings:
        uf.find(lid)
    best: dict[int, tuple[float, dict]] = {}
    for a, b, score, ev in edges:
        uf.union(a, b)
        for x, other in ((a, b), (b, a)):
            if x not in best or score > best[x][0]:
                best[x] = (score, ev | {"matched_with": other})
    comps: dict[int, list[int]] = defaultdict(list)
    for lid in listings:
        comps[uf.find(lid)].append(lid)

    stats = {"listings": len(listings), "edges": len(edges), "properties_multi": 0, "merged": 0, "split": 0}
    claimed: set[int] = set()
    # Biggest components first, so when a property splits the larger part keeps its id.
    for members in sorted(comps.values(), key=lambda m: (-len(m), min(m))):
        existing = sorted({listings[m]["property_id"] for m in members if listings[m]["property_id"]})
        free = [p for p in existing if p not in claimed]
        if free:
            pid = free[0]
        else:
            if existing:
                stats["split"] += 1
            pid = conn.execute("INSERT INTO property DEFAULT VALUES RETURNING id").fetchone()["id"]
        claimed.add(pid)
        stats["merged"] += max(0, len(free) - 1)
        # NB: user_mark belongs to the dashboard (hard rule); marks on a merged-away property stay on
        # that property id, which is kept alive below while a mark references it.
        for m in members:
            score, ev = best.get(m, (1.0, {"single": True}))
            conn.execute("UPDATE listing SET property_id=%s WHERE id=%s", (pid, m))
            conn.execute(
                """INSERT INTO property_link (property_id, listing_id, score, evidence) VALUES (%s,%s,%s,%s)
                   ON CONFLICT (listing_id) DO UPDATE SET property_id=EXCLUDED.property_id,
                       score=EXCLUDED.score, evidence=EXCLUDED.evidence""",
                (pid, m, score, Jsonb(ev)))
        if len(members) > 1:
            stats["properties_multi"] += 1
    conn.execute("DELETE FROM property p WHERE NOT EXISTS (SELECT 1 FROM listing l WHERE l.property_id=p.id) "
                 "AND NOT EXISTS (SELECT 1 FROM user_mark u WHERE u.property_id=p.id)")
    conn.commit()
    return stats
