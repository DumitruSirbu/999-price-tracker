"""SQL for the dashboard. Every value goes through a bound parameter; only fixed fragments are formatted in."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from tracker.places import locality_latlon

from . import config

SORTS = {
    "new": ("Cele mai noi", "GREATEST(group_first_seen_at, reposted_at) DESC, id DESC"),
    "updated": ("Preț schimbat recent", "last_obs_at DESC NULLS LAST, id DESC"),
    "price_asc": ("Preț crescător", "price_eur ASC NULLS LAST, id DESC"),
    "price_desc": ("Preț descrescător", "price_eur DESC NULLS LAST, id DESC"),
    "unit_asc": ("€/m² (€/ar) crescător", "eur_per_unit ASC NULLS LAST, id DESC"),
    "drop": ("Cea mai mare scădere", "drop_frac DESC NULLS LAST, id DESC"),
    "area_desc": ("Suprafață descrescător", "COALESCE(area_m2, land_area_ar) DESC NULLS LAST, id DESC"),
}
ROOM_CHOICES = ("1", "2", "3", "4+")
EXIT_CHOICES = {"sold": "Probabil vândut", "fast": "Probabil vândut în < 30 zile"}
# Land purpose (999 "Tip lot", see dash_lot_type in sql/views.sql). Order = how 999 lists them by volume.
LOT_CHOICES = {"constructii": "Construcții", "agricol": "Agricol", "gradina": "Grădină",
               "industrial": "Industrial", "lac": "Lângă lac", "plantatii": "Cu plantații",
               "forestier": "Forestier", "unknown": "Nedeterminat"}
LOT_DEFAULT = ["constructii"]     # Dima, 2026-12-06: land opens on construction plots
CONFIDENCE_RO = {"low": "scăzută", "medium": "medie", "high": "ridicată"}


# Input bounds: anything outside is treated as "no filter", never clamped to a guess.
NUM_MAX = 1e12            # largest number accepted in a filter box (EUR, m2, km...)
CAT_ID_MAX = 10**6        # 999 subcategory ids are 4 digits; this only rejects junk
NEW_DAYS_MAX = 3650       # "new in the last N days": 10 years covers any history we will have
LOC_SEP = "::"            # separates raion and locality in a locality checkbox value
# SQL: the seller put a pin on the map. Otherwise lat/lon are empty or a village centre the scraper filled in.
HAS_PIN = "(geo_source IS NOT DISTINCT FROM 'pin' AND lat IS NOT NULL AND lon IS NOT NULL)"
VALUE_MAX_LEN = 200       # characters in one checkbox value (locality names are < 50)


def _num(v: str | None) -> float | None:
    if v is None or not v.strip():
        return None
    try:
        x = float(v.replace(",", ".").replace(" ", ""))
    except ValueError:
        return None
    return x if 0 <= x < NUM_MAX else None


def _int(v: str | None, lo: int, hi: int) -> int | None:
    x = _num(v)
    return int(x) if x is not None and lo <= x <= hi else None


GKEY_RE = re.compile(r"-?[0-9]{1,15}")     # negative = an ad not grouped yet (see dash_listing.gkey)


def parse_gkey(v: str | None) -> int | None:
    return int(v) if v and GKEY_RE.fullmatch(v) else None


@dataclass
class Filters:
    cat: int = 1404
    sale_only: bool = True
    active_only: bool = True
    include_undecided: bool = True   # scope not decided yet still shows; strict=1 hides it (Dima, 2026-12-05)
    region: list[str] = field(default_factory=list)
    locality: list[str] = field(default_factory=list)
    sector: list[str] = field(default_factory=list)
    price_min: float | None = None
    price_max: float | None = None
    unit_min: float | None = None
    unit_max: float | None = None
    rooms: list[str] = field(default_factory=list)
    area_min: float | None = None
    area_max: float | None = None
    land_min: float | None = None
    land_max: float | None = None
    not_first: bool = False
    not_last: bool = False
    housing: list[str] = field(default_factory=list)
    condition: list[str] = field(default_factory=list)
    author: list[str] = field(default_factory=list)
    dist_max: float | None = None
    drop_min_pct: float | None = None
    new_days: int | None = None        # genuinely new properties first seen in the last N days
    repost_days: int | None = None     # properties reposted (new ad id, same object) in the last N days
    fav: bool = False
    status: str | None = None
    q: str | None = None
    sort: str = "new"
    page: int = 1
    photos_only: bool = False
    exit: str = ""                 # '' | sold (probabil vândut) | fast (probabil vândut < 30 zile)
    view: str = "cards"          # cards | list
    lot: list[str] = field(default_factory=list)   # land purpose keys as sent; see lots
    lot_set: bool = False
    nopin: str | None = None       # "raion::locality": only that village's properties without their own map pin

    @classmethod
    def parse(cls, qp) -> Filters:
        """qp: a multi-dict (starlette QueryParams). Unknown or malformed values are dropped, never guessed."""
        g = qp.get
        many = lambda k: [v for v in qp.getlist(k) if v and len(v) <= VALUE_MAX_LEN]
        cat = _int(g("cat"), 0, CAT_ID_MAX)
        f = cls(
            cat=cat if cat in config.SUBCATEGORIES else 1404,
            sale_only=g("offer", "sale") != "all",
            active_only=g("active", "1") != "0",
            include_undecided=g("strict") != "1",
            region=many("region"), locality=many("locality"), sector=many("sector"),
            price_min=_num(g("price_min")), price_max=_num(g("price_max")),
            unit_min=_num(g("unit_min")), unit_max=_num(g("unit_max")),
            rooms=[r for r in qp.getlist("rooms") if r in ROOM_CHOICES],
            area_min=_num(g("area_min")), area_max=_num(g("area_max")),
            land_min=_num(g("land_min")), land_max=_num(g("land_max")),
            not_first=g("not_first") == "1", not_last=g("not_last") == "1",
            housing=many("housing"), condition=many("condition"), author=many("author"),
            dist_max=_num(g("dist_max")),
            drop_min_pct=_int(g("drop_min"), 1, 100),
            new_days=_int(g("new_days"), 1, NEW_DAYS_MAX),
            repost_days=_int(g("repost_days"), 1, NEW_DAYS_MAX),
            fav=g("fav") == "1",
            status=(g("status") or "").strip()[: config.STATUS_MAX_LEN] or None,
            q=(g("q") or "").strip()[: config.QUERY_MAX_LEN] or None,
            sort=g("sort") if g("sort") in SORTS else "new",
            page=_int(g("page"), 1, config.MAX_PAGE) or 1,
            photos_only=g("photos") == "1",
            exit=g("exit") if g("exit") in EXIT_CHOICES else "",
            view="cards" if g("view") == "cards" else "list",   # list is the default (Dima)
        )
        f.lot = [v for v in qp.getlist("lot") if v in LOT_CHOICES]
        f.lot_set = g("lot_set") == "1"
        nopin = g("nopin") or ""
        f.nopin = nopin if LOC_SEP in nopin and len(nopin) <= VALUE_MAX_LEN else None
        return f

    @property
    def lots(self) -> list[str]:
        """Land purposes in effect. The land form always sends lot_set=1, so "every box unchecked" (= every
        purpose) is told apart from a bare link to land, which opens on LOT_DEFAULT. Resolved here, not in
        parse(), because the category can still change after parsing (busiest category on the home page)."""
        if self.cat != config.LAND:
            return []
        return self.lot if (self.lot or self.lot_set) else list(LOT_DEFAULT)

    def where(self) -> list[tuple[str, list[Any], bool]]:
        """(sql, params, needs_details). needs_details: the column is only filled once the scraper has fetched
        the ad's detail page, so ads still waiting for details can't match it (we count them separately)."""
        w: list[tuple[str, list[Any], bool]] = [("subcategory_id = %s", [self.cat], False)]
        add = lambda sql, params=(), det=False: w.append((sql, list(params), det))
        if self.sale_only:
            add("offer_type_id = %s", [config.OFFER_SALE])
        # Liquidity of the representative ad: 'active' while any ad of the property is up; once all are gone,
        # the last one seen tells how it left the market.
        if self.exit == "sold":
            add("id IN (SELECT listing_id FROM listing_liquidity WHERE exit_status = 'probably_sold')")
        elif self.exit == "fast":
            add("id IN (SELECT listing_id FROM listing_liquidity WHERE fast_exit)")
        elif self.active_only:            # an exit filter is about ads that are gone, so it overrides this
            add("n_active > 0")
        # Scraper decision 0003: in_scope true = within the radius, false = outside, NULL = not decided yet.
        add("in_scope IS NOT FALSE" if self.include_undecided else "in_scope")
        # Location tree (like 999's): any checked raion, locality or sector matches (OR). A locality is sent as
        # "raion::locality" because village names repeat across raions; a bare name matches it in any raion.
        if self.region or self.locality or self.sector:
            parts: list[str] = []
            params: list[Any] = []
            if self.region:
                parts.append("region = ANY(%s)"); params.append(self.region)
            pairs = [v.split(LOC_SEP, 1) for v in self.locality if LOC_SEP in v]
            bare = [v for v in self.locality if LOC_SEP not in v]
            if pairs:
                parts.append("(region || %s || locality) = ANY(%s)")
                params += [LOC_SEP, [f"{r}{LOC_SEP}{l}" for r, l in pairs]]
            if bare:
                parts.append("locality = ANY(%s)"); params.append(bare)
            if self.sector:
                parts.append("sector = ANY(%s)"); params.append(self.sector)
            only_sectors = not (self.region or self.locality)   # sector is known only after details
            add("(" + " OR ".join(parts) + ")", params, only_sectors)
        if self.nopin:    # from the map: "show me the ones drawn at the village centre"
            add(f"NOT {HAS_PIN} AND COALESCE(region, '') || %s || locality = %s", [LOC_SEP, self.nopin])
        if self.lots:     # known from the title, so not a details-only filter
            add(*lot_cond(self.lots))
        if self.price_min is not None:
            add("price_eur >= %s", [self.price_min])
        if self.price_max is not None:
            add("price_eur <= %s", [self.price_max])
        if self.unit_min is not None:
            add("eur_per_unit >= %s", [self.unit_min], True)
        if self.unit_max is not None:
            add("eur_per_unit <= %s", [self.unit_max], True)
        if self.rooms:
            exact = [int(r) for r in self.rooms if r.isdigit()]
            parts, params = [], []
            if exact:
                parts.append("rooms = ANY(%s)"); params.append(exact)
            if "4+" in self.rooms:
                parts.append("rooms >= 4")
            add("(" + " OR ".join(parts) + ")", params, True)
        if self.area_min is not None:
            add("area_m2 >= %s", [self.area_min], True)
        if self.area_max is not None:
            add("area_m2 <= %s", [self.area_max], True)
        if self.land_min is not None:
            add("land_area_ar >= %s", [self.land_min], True)
        if self.land_max is not None:
            add("land_area_ar <= %s", [self.land_max], True)
        if self.not_first:
            add("floor > 1", (), True)
        if self.not_last:
            add("floor < floors_total", (), True)
        if self.housing:
            add("housing_type = ANY(%s)", [self.housing], True)
        if self.condition:
            add("condition = ANY(%s)", [self.condition], True)
        if self.author:
            add("author_type = ANY(%s)", [self.author], True)
        if self.dist_max is not None:
            add("dist_km <= %s", [self.dist_max])
        if self.drop_min_pct is not None:
            add("drop_frac >= %s", [self.drop_min_pct / 100])
        if self.new_days is not None and self.repost_days is not None:   # both chips on: either kind
            add("""((is_new AND group_first_seen_at >= now() - make_interval(days => %s))
                    OR reposted_at >= now() - make_interval(days => %s))""", [self.new_days, self.repost_days])
        elif self.new_days is not None:
            add("is_new AND group_first_seen_at >= now() - make_interval(days => %s)", [self.new_days])
        elif self.repost_days is not None:
            add("reposted_at >= now() - make_interval(days => %s)", [self.repost_days])
        if self.photos_only:
            add("has_photos")
        if self.fav:
            add("favorite")
        if self.status:
            add("mark_status = %s", [self.status])
        if self.q:
            add("""gkey IN (SELECT COALESCE(property_id, -id) FROM listing WHERE
                   to_tsvector('simple', coalesce(title,'') || ' ' || coalesce(body_ro,'') || ' ' ||
                   coalesce(body_ru,'')) @@ plainto_tsquery('simple', %s))""", [self.q])
        return w

    def uses_details(self) -> bool:
        return any(det for _, _, det in self.where())


def lot_cond(lots: list[str]) -> tuple[str, list]:
    """SQL for "lot_type is one of these keys"; 'unknown' = no purpose determined (NULL). Empty = no filter."""
    if not lots:
        return "true", []
    known = [k for k in lots if k != "unknown"]
    parts, params = [], []
    if known:
        parts.append("lot_type = ANY(%s)"); params.append(known)
    if "unknown" in lots:
        parts.append("lot_type IS NULL")
    return "(" + " OR ".join(parts) + ")", params


def _join(parts) -> tuple[str, list]:
    return " AND ".join(p[0] for p in parts) or "true", [x for p in parts for x in p[1]]


def search(conn, f: Filters) -> dict:
    parts = f.where()
    sql, params = _join(parts)
    total = conn.execute(f"SELECT count(*) AS n FROM dash_group WHERE {sql}", params).fetchone()["n"]  # noqa: S608
    order = SORTS[f.sort][1]
    rows = conn.execute(
        f"SELECT * FROM dash_group WHERE {sql} ORDER BY {order} LIMIT %s OFFSET %s",  # noqa: S608
        params + [config.PAGE_SIZE, (f.page - 1) * config.PAGE_SIZE]).fetchall()
    hidden = 0
    if f.uses_details():
        # Same filters minus the detail-only ones, restricted to ads still waiting for details.
        base, bparams = _join([p for p in parts if not p[2]])
        hidden = conn.execute(f"SELECT count(*) AS n FROM dash_group WHERE {base} AND NOT has_details",  # noqa: S608
                              bparams).fetchone()["n"]
    undecided = 0
    if not f.include_undecided:
        # Under strict=1: how many more would show with undecided scope (e.g. rows stored before the scraper
        # had a scope check). Shown as a hint so an empty page is never a mystery.
        u = Filters(**{**f.__dict__, "include_undecided": True})
        usql, uparams = _join(u.where())
        undecided = conn.execute(f"SELECT count(*) AS n FROM dash_group WHERE {usql} AND in_scope IS NULL",  # noqa: S608
                                 uparams).fetchone()["n"]
    lot_counts = {}
    if f.cat == config.LAND:
        # Per purpose under every other filter, so the boxes show what a click would add (incl. Nedeterminat).
        a = Filters(**{**f.__dict__, "lot": [], "lot_set": True})
        asql, aparams = _join(a.where())
        lot_counts = {(r["k"] or "unknown"): r["n"] for r in conn.execute(
            f"SELECT lot_type AS k, count(*) AS n FROM dash_group WHERE {asql} GROUP BY 1", aparams).fetchall()}  # noqa: S608
    badge_since = datetime.now(UTC) - timedelta(days=config.BADGE_DAYS)
    for r in rows:
        r["badge"] = ("new" if r["is_new"] and r["group_first_seen_at"] >= badge_since
                      else "repost" if r["reposted_at"] and r["reposted_at"] >= badge_since else None)
    add_liquidity(conn, rows)
    covers = covers_for(conn, [r["cover_listing_id"] for r in rows])
    for r in rows:
        r["cover"] = covers.get(r["cover_listing_id"])
    return {"total": total, "rows": rows, "hidden_no_details": hidden, "undecided": undecided,
            "lot_counts": lot_counts}


LIQ_COLS = ("exit_status", "exit_confidence", "days_on_market", "days_reliable", "fast_exit")


def add_liquidity(conn, rows: list[dict]) -> None:
    """Attach the representative ad's liquidity (scraper view listing_liquidity) to each row, in place."""
    ids = [r["id"] for r in rows]
    liq = {x["listing_id"]: x for x in conn.execute(
        """SELECT listing_id, exit_status, confidence AS exit_confidence, days_on_market, days_reliable,
                  COALESCE(fast_exit, false) AS fast_exit
           FROM listing_liquidity WHERE listing_id = ANY(%s)""", (ids,)).fetchall()} if ids else {}
    for r in rows:
        x = liq.get(r["id"], {})
        r.update({k: x.get(k) for k in LIQ_COLS})


def covers_for(conn, listing_ids: list[int]) -> dict[int, str]:
    if not listing_ids:
        return {}
    rows = conn.execute(
        """SELECT DISTINCT ON (lp.listing_id) lp.listing_id, ph.storage_key
           FROM listing_photo lp JOIN photo ph ON ph.id = lp.photo_id
           WHERE lp.listing_id = ANY(%s) AND ph.storage_key IS NOT NULL
           ORDER BY lp.listing_id, lp.position""", (listing_ids,)).fetchall()
    return {r["listing_id"]: r["storage_key"] for r in rows}


def busiest_category(conn) -> int:
    """The category with most ads on the market, so the default page is never empty when data exists."""
    row = conn.execute(
        """SELECT subcategory_id FROM dash_group WHERE n_active > 0 AND in_scope IS NOT FALSE AND offer_type_id = %s
           GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1""", (config.OFFER_SALE,)).fetchone()
    return row["subcategory_id"] if row and row["subcategory_id"] in config.SUBCATEGORIES else 1404


def location_tree(conn, cat: int) -> list[dict]:
    """[{region, n, localities: [{locality, n, sectors: [{sector, n}]}]}] for on-market groups of a category.
    Raions by size; inside a raion its namesake town first (Chișinău, Ialoveni...), then alphabetical."""
    rows = conn.execute(
        """SELECT region, locality, sector, count(*) AS n, GROUPING(locality, sector) AS lvl FROM dash_group
           WHERE subcategory_id = %s AND n_active > 0 AND in_scope IS NOT FALSE AND region IS NOT NULL
           GROUP BY GROUPING SETS ((region), (region, locality), (region, locality, sector))""", (cat,)).fetchall()
    # lvl 3 = raion total, 1 = raion+locality, 0 = raion+locality+sector (GROUPING bit set = rolled up)
    regions = {r["region"]: {"region": r["region"], "n": r["n"], "localities": {}} for r in rows if r["lvl"] == 3}
    for r in sorted(rows, key=lambda r: -r["lvl"]):
        if r["lvl"] == 3 or r["locality"] is None:
            continue
        locs = regions[r["region"]]["localities"]
        if r["lvl"] == 1:
            locs[r["locality"]] = {"locality": r["locality"], "n": r["n"], "sectors": []}
        elif r["sector"] is not None:
            locs[r["locality"]]["sectors"].append({"sector": r["sector"], "n": r["n"]})
    out = []
    for reg in sorted(regions.values(), key=lambda x: -x["n"]):
        stem = reg["region"].split(" ")[0].lower()
        locs = sorted(reg["localities"].values(),
                      key=lambda l: (not l["locality"].lower().startswith(stem), l["locality"].lower()))
        for l in locs:
            l["sectors"].sort(key=lambda x: x["sector"].lower())
        out.append({"region": reg["region"], "n": reg["n"], "localities": locs})
    return out


def options(conn, cat: int) -> dict:
    """Distinct values (with counts of on-market groups) for the checkbox filters of one category."""
    out = {}
    out["tree"] = location_tree(conn, cat)
    for col in ("housing_type", "condition", "author_type"):
        out[col] = conn.execute(
            f"""SELECT {col} AS v, count(*) AS n FROM dash_group
                WHERE subcategory_id = %s AND n_active > 0 AND in_scope IS NOT FALSE AND {col} IS NOT NULL
                GROUP BY {col} ORDER BY count(*) DESC, {col}""", (cat,)).fetchall()  # noqa: S608
    out["statuses"] = [r["s"] for r in conn.execute(
        "SELECT DISTINCT status AS s FROM user_mark WHERE status IS NOT NULL ORDER BY 1").fetchall()]
    return out


def coverage(conn) -> dict:
    return conn.execute(
        """SELECT count(*) AS ads, count(*) FILTER (WHERE detail_fetched_at IS NOT NULL) AS detailed,
                  count(*) FILTER (WHERE images_done) AS with_photos,
                  count(DISTINCT property_id) AS properties, min(first_seen_at) AS since,
                  max(last_seen_at) AS last_sweep,
                  -- every ad ever stored in the area, gone ones included
                  (SELECT count(*) FROM listing WHERE in_scope IS NOT FALSE) AS total
           FROM listing WHERE removed_at IS NULL AND in_scope IS NOT FALSE""").fetchone()


# ---------- property page ----------

def group_ads(conn, gkey: int) -> list[dict]:
    return conn.execute("SELECT * FROM dash_listing WHERE gkey = %s "
                        "ORDER BY is_active DESC, last_seen_at DESC, id DESC", (gkey,)).fetchall()


def group_summary(conn, gkey: int) -> dict | None:
    g = conn.execute("SELECT * FROM dash_group WHERE gkey = %s", (gkey,)).fetchone()
    if g:
        add_liquidity(conn, [g])
    return g


def group_detail_extra(conn, listing_id: int) -> dict:
    return conn.execute(
        "SELECT body_ro, body_ru, house_no, features->'_price_history_999' AS history_999 "
        "FROM listing WHERE id = %s", (listing_id,)).fetchone()


def observations(conn, ids: list[int]) -> list[dict]:
    return conn.execute(
        """SELECT listing_id, observed_at, price, currency, price_eur, source FROM price_observation
           WHERE listing_id = ANY(%s) ORDER BY observed_at, listing_id""", (ids,)).fetchall()


def photos(conn, ids: list[int]) -> list[str]:
    rows = conn.execute(
        """SELECT ph.storage_key, min(array_position(%s::bigint[], lp.listing_id)) AS ad_rank,
                  min(lp.position) AS pos
           FROM listing_photo lp JOIN photo ph ON ph.id = lp.photo_id
           WHERE lp.listing_id = ANY(%s) AND ph.storage_key IS NOT NULL
           GROUP BY ph.storage_key ORDER BY 2, 3 LIMIT %s""",
        (ids, ids, config.MAX_PHOTOS_PER_PROPERTY)).fetchall()
    return [r["storage_key"] for r in rows]


PHOTO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")   # 999 filenames are hex + extension; reject anything else


def photo_names_999(conn, listing_id: int) -> list[str]:
    """The ad's own photo filenames from its details (feature 14). Untrusted: only safe names pass."""
    row = conn.execute("SELECT features->'14'->'value' AS v FROM listing WHERE id = %s", (listing_id,)).fetchone()
    v = row["v"] if row else None
    if not isinstance(v, list):
        return []
    return [n for n in v if isinstance(n, str) and PHOTO_NAME_RE.match(n)][: config.MAX_PHOTOS_PER_PROPERTY]


def overrides(conn, ids: list[int]) -> list[dict]:
    return conn.execute(
        "SELECT listing_a, listing_b, same, created_at FROM match_override "
        "WHERE listing_a = ANY(%s) OR listing_b = ANY(%s) ORDER BY created_at DESC", (ids, ids)).fetchall()


def link_evidence(conn, ids: list[int]) -> dict[int, dict]:
    rows = conn.execute("SELECT listing_id, score, evidence FROM property_link WHERE listing_id = ANY(%s)",
                        (ids,)).fetchall()
    return {r["listing_id"]: r for r in rows}


# ---------- writes: user_mark and match_override only ----------

def save_mark(conn, ad_ids: list[int], favorite: bool, status: str | None, note: str | None) -> None:
    """Write the mark on every ad of the group (not on the property id): dedup may merge or renumber
    properties, ads keep their ids forever, so the mark can never be orphaned."""
    status = (status or "").strip()[: config.STATUS_MAX_LEN] or None
    note = (note or "").strip()[: config.NOTE_MAX_LEN] or None
    for ad in ad_ids:
        conn.execute(
            """INSERT INTO user_mark (listing_id, favorite, status, note) VALUES (%s,%s,%s,%s)
               ON CONFLICT (listing_id) WHERE listing_id IS NOT NULL
               DO UPDATE SET favorite=EXCLUDED.favorite, status=EXCLUDED.status, note=EXCLUDED.note,
                             updated_at=now()""", (ad, favorite, status, note))
    conn.commit()


def quick_mark(conn, gkey: int, ad_ids: list[int], favorite: bool | None = None, status: str | None = None) -> None:
    """Change one field from the list view, keeping the others as they are."""
    cur = conn.execute("SELECT favorite, mark_status, mark_note FROM dash_group WHERE gkey = %s", (gkey,)).fetchone()
    fav = cur["favorite"] if favorite is None else favorite
    st = cur["mark_status"] if status is None else status
    save_mark(conn, ad_ids, fav, st, cur["mark_note"])


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def set_override(conn, a: int, b: int, same: bool) -> None:
    if a == b:
        raise ValueError("same ad")
    x, y = _pair(a, b)
    conn.execute("""INSERT INTO match_override (listing_a, listing_b, same) VALUES (%s,%s,%s)
                    ON CONFLICT (listing_a, listing_b) DO UPDATE SET same=EXCLUDED.same, created_at=now()""",
                 (x, y, same))


def split_ad(conn, ad: int, group_ids: list[int]) -> int:
    """'Not the same property': never merge this ad with any other ad of its current group."""
    n = 0
    for other in group_ids:
        if other != ad:
            set_override(conn, ad, other, False); n += 1
    conn.commit()
    return n


class NotGroupable(Exception):
    """The scraper's dedup only considers ads with details fetched and not out of scope."""


def merge_ads(conn, ad: int, other: int) -> None:
    """'Same property': force this ad and another ad (by id) into one group."""
    row = conn.execute("SELECT detail_fetched_at IS NOT NULL AS det, in_scope FROM listing WHERE id = %s",
                       (other,)).fetchone()
    if row is None:
        raise LookupError(other)
    if not row["det"] or row["in_scope"] is False:   # mirrors tracker/dedup.py run_dedup's ad set
        raise NotGroupable(other)
    set_override(conn, ad, other, True)
    conn.commit()


def delete_override(conn, a: int, b: int) -> None:
    x, y = _pair(a, b)
    conn.execute("DELETE FROM match_override WHERE listing_a=%s AND listing_b=%s", (x, y))
    conn.commit()


AD_ID_RE = re.compile(r"(?:999\.md/(?:[a-z]{2}/)?)?(\d{4,12})\b")


def parse_ad_ref(text: str) -> int | None:
    """An ad id or a 999.md ad URL -> id. Anything else -> None."""
    m = AD_ID_RE.search((text or "").strip())
    return int(m.group(1)) if m else None


# ---------- trends ----------

def trend_series(f: Filters) -> list[tuple[str, str, list]]:
    """Each checked raion, locality or sector of the location tree becomes one line on the trend chart
    (label, sql, params), at most config.TREND_MAX_SERIES. Nothing checked = one line for everything."""
    out = []
    for r in f.region:
        out.append((r, "region = %s", [r]))
    for v in f.locality:
        if LOC_SEP in v:
            reg, loc = v.split(LOC_SEP, 1)
            out.append((loc, "region = %s AND locality = %s", [reg, loc]))
        else:
            out.append((v, "locality = %s", [v]))
    for sc in f.sector:
        out.append((sc, "sector = %s", [sc]))
    return out[: config.TREND_MAX_SERIES] or [("Toate localitățile", "true", [])]


def trend(conn, cat: int, series: list[tuple[str, str, list]], lots: Sequence[str] = ()) -> dict:
    """Median ask and median EUR per unit per month for each series (land: only the purposes in lots)."""
    lsql, lparams = lot_cond(list(lots))
    out = {}
    for label, cond, params in series:
        out[label] = conn.execute(
            f"""SELECT month, count(*) AS n,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY price_eur) AS median_eur,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY eur_per_unit) AS median_unit,
                       count(eur_per_unit) AS n_unit
                FROM dash_group_month WHERE subcategory_id = %s AND offer_type_id = %s AND {cond} AND {lsql}
                GROUP BY month ORDER BY month""", [cat, config.OFFER_SALE, *params, *lparams]).fetchall()  # noqa: S608
    return out


def locality_table(conn, cat: int, lots: Sequence[str] = ()) -> list[dict]:
    """Current month, per locality: on-market count and medians, plus the same 3 and 12 months ago."""
    lsql, lparams = lot_cond(list(lots))
    return conn.execute(
        f"""WITH m AS (SELECT region, locality, month, count(*) AS n,
                             percentile_cont(0.5) WITHIN GROUP (ORDER BY price_eur) AS med,
                             percentile_cont(0.5) WITHIN GROUP (ORDER BY eur_per_unit) AS med_unit
                      FROM dash_group_month WHERE subcategory_id = %s AND offer_type_id = %s AND {lsql}
                      GROUP BY region, locality, month),
                cur AS (SELECT max(month) AS mo FROM m)
           SELECT a.region, a.locality, a.n, a.med, a.med_unit,
                  b.med_unit AS med_unit_3m, c.med_unit AS med_unit_12m
           FROM m a CROSS JOIN cur
           LEFT JOIN m b ON b.region IS NOT DISTINCT FROM a.region AND b.locality IS NOT DISTINCT FROM a.locality AND b.month = (cur.mo - interval '3 months')::date
           LEFT JOIN m c ON c.region IS NOT DISTINCT FROM a.region AND c.locality IS NOT DISTINCT FROM a.locality AND c.month = (cur.mo - interval '12 months')::date
           WHERE a.month = cur.mo
           ORDER BY a.n DESC, a.locality""", [cat, config.OFFER_SALE, *lparams]).fetchall()  # noqa: S608


# ---------- redesign (2026-12-06): sidebar counts, my list, comparison, live count ----------

def nav_counts(conn) -> dict:
    """Sidebar: properties on the market per category (same scope as an unfiltered list), plus my list."""
    rows = conn.execute(
        """SELECT subcategory_id AS c, count(*) AS n FROM dash_group
           WHERE n_active > 0 AND in_scope IS NOT FALSE AND offer_type_id = %s GROUP BY 1""",
        (config.OFFER_SALE,)).fetchall()
    out = {r["c"]: r["n"] for r in rows}
    out["mine"] = conn.execute(
        "SELECT count(*) AS n FROM dash_group WHERE favorite OR mark_status IS NOT NULL").fetchone()["n"]
    return out


def count(conn, f: Filters) -> int:
    sql, params = _join(f.where())
    return conn.execute(f"SELECT count(*) AS n FROM dash_group WHERE {sql}", params).fetchone()["n"]  # noqa: S608


def map_points(conn, f: Filters) -> dict:
    """Everything the filters match, for the map, so that pins + villages + unplaced = the list's total:
    pins      properties with the seller's own map pin
    villages  the rest, counted per village and placed at its centre; never drawn as if they were exact
    unplaced  how many have no village, or one whose position we do not know"""
    sql, params = _join(f.where())
    n_pins = conn.execute(f"SELECT count(*) AS n FROM dash_group WHERE {sql} AND {HAS_PIN}",  # noqa: S608
                          params).fetchone()["n"]
    rows = conn.execute(
        f"""SELECT gkey, id, lat, lon, price_eur, title, locality, sector, favorite, mark_status, n_active
            FROM dash_group WHERE {sql} AND {HAS_PIN}
            ORDER BY {SORTS['new'][1]} LIMIT %s""", [*params, config.MAP_MAX_POINTS]).fetchall()  # noqa: S608
    pins = [{"k": r["gkey"], "id": r["id"], "lat": r["lat"], "lon": r["lon"], "price": r["price_eur"],
             "title": r["title"] or "", "place": ", ".join(x for x in (r["locality"], r["sector"]) if x),
             "fav": r["favorite"], "rejected": r["mark_status"] == "respins", "gone": r["n_active"] == 0}
            for r in rows]
    villages, unplaced = [], 0
    for r in conn.execute(
            f"""SELECT region, locality, count(*) AS n, avg(lat) AS lat, avg(lon) AS lon
                FROM dash_group WHERE {sql} AND NOT {HAS_PIN} GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2""",  # noqa: S608
            params).fetchall():
        at = approx_latlon(r)
        if at is None:
            unplaced += r["n"]
        else:
            villages.append({"key": f"{r['region'] or ''}{LOC_SEP}{r['locality']}", "name": r["locality"],
                             "n": r["n"], "lat": at[0], "lon": at[1]})
    return {"pins": pins, "n_pins": n_pins, "villages": villages, "unplaced": unplaced}


def approx_latlon(r: dict) -> tuple[float, float] | None:
    """Village centre for a row without its own pin: the one the scraper learned from pinned ads, else GeoNames."""
    if not r["locality"]:
        return None
    if r["lat"] is not None and r["lon"] is not None:
        return r["lat"], r["lon"]
    return locality_latlon(r["locality"], r["region"])


def location(g: dict) -> dict | None:
    """Where to draw one property: {lat, lon, exact, radius_m}, or None when we have no idea."""
    if g["geo_source"] == "pin" and g["lat"] is not None and g["lon"] is not None:
        return {"lat": g["lat"], "lon": g["lon"], "exact": True, "radius_m": 0}
    at = approx_latlon(g)
    if at is None:
        return None
    city = g["locality"].lower().startswith("chișinău")
    return {"lat": at[0], "lon": at[1], "exact": False,
            "radius_m": config.APPROX_RADIUS_CITY_M if city else config.APPROX_RADIUS_M}


def my_list(conn, cat: int | None) -> list[dict]:
    """Favourites board: every property starred OR given a status (a rejected one is rarely starred, and must
    not vanish from the board), retracted ones included. Bounded by MY_LIST_MAX."""
    cond, params = "(favorite OR mark_status IS NOT NULL)", []
    if cat is not None:
        cond += " AND subcategory_id = %s"; params.append(cat)
    rows = conn.execute(f"SELECT * FROM dash_group WHERE {cond} ORDER BY group_first_seen_at DESC, gkey "  # noqa: S608
                        f"LIMIT %s", params + [config.MY_LIST_MAX]).fetchall()
    covers = covers_for(conn, [r["cover_listing_id"] for r in rows])
    for r in rows:
        r["cover"] = covers.get(r["cover_listing_id"])
    return rows


def peer_medians(conn, g: dict) -> dict | None:
    """'Compared with the others in <locality>': median ask and median EUR per unit of the same category's
    properties on the market in the same locality (land: same purpose), this one excluded. None when fewer
    than config.PEER_MIN_SAMPLE peers, because a median of 2 is noise."""
    if not g.get("locality"):
        return None
    lots = [g["lot_type"] or "unknown"] if g["subcategory_id"] == config.LAND else []
    lsql, lparams = lot_cond(lots)
    r = conn.execute(
        f"""SELECT count(*) AS n,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY price_eur) AS med,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY eur_per_unit) AS med_unit
            FROM dash_group WHERE subcategory_id = %s AND offer_type_id = %s AND n_active > 0
              AND in_scope IS NOT FALSE AND region IS NOT DISTINCT FROM %s AND locality = %s
              AND gkey <> %s AND price_eur IS NOT NULL AND {lsql}""",  # noqa: S608
        [g["subcategory_id"], config.OFFER_SALE, g["region"], g["locality"], g["gkey"], *lparams]).fetchone()
    return r if r and r["n"] >= config.PEER_MIN_SAMPLE else None
