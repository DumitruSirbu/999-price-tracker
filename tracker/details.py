"""Fetch full details (one ~5 KB GraphQL call per ad) for new, changed or possibly-removed ads."""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from . import config, queries
from .client import Blocked, BudgetExhausted, Client
from .db import Jsonb, eur
from .normalize import normalize_advert
from .places import locality_km

log = logging.getLogger(__name__)

COLS = ("subcategory_id offer_type offer_type_id title body_ro body_ru rooms area_m2 land_area_ar floor "
        "floors_total housing_type condition author_type region_id region locality_id locality sector_id "
        "sector street house_no lat lon geo_source dist_center_km owner_id owner_login phone_hashes "
        "state price currency price_mode posted_at reseted_at expire_at").split()


def save_advert(conn, n: dict, now: datetime) -> None:
    price_eur = eur(conn, n["price"], n["currency"])
    feats = dict(n["features"])
    feats["_price_history_999"] = n["price_history"]
    sets = ", ".join(f"{c}=%({c})s" for c in COLS)
    params = {c: n[c] for c in COLS} | {"id": n["id"], "features": Jsonb(feats), "price_eur": price_eur, "now": now}
    cur = conn.execute(
        f"""UPDATE listing SET {sets}, features=%(features)s, price_eur=%(price_eur)s,
                detail_fetched_at=%(now)s, detail_needed=false, removed_at=NULL,
                -- photos unchanged? An ad without photos has no '14' key: plain = would give NULL and fail the save
                images_done = images_done AND features->'14' IS NOT DISTINCT FROM %(features)s->'14'
            WHERE id=%(id)s RETURNING id""", params)  # noqa: S608
    if cur.fetchone() is None:  # fetched directly by id, never swept
        cols = ["id", *COLS, "features", "price_eur", "detail_fetched_at", "detail_needed"]
        vals = ", ".join(f"%({c})s" for c in cols[:-2]) + ", %(now)s, false"
        conn.execute(f"INSERT INTO listing ({', '.join(cols)}) VALUES ({vals})", params)  # noqa: S608
    # Scope: the map pin wins; otherwise the village distance; otherwise undecided.
    lk = locality_km(n["locality"], n["region"])
    if n["dist_center_km"] is not None:
        scope = n["dist_center_km"] <= config.RADIUS_KM
    elif lk is not None:
        scope = lk <= config.RADIUS_KM
    else:
        scope = None
    conn.execute("UPDATE listing SET in_scope=%s, locality_km=%s WHERE id=%s", (scope, lk, n["id"]))
    last = conn.execute("SELECT price, currency FROM price_observation WHERE listing_id=%s "
                        "ORDER BY observed_at DESC LIMIT 1", (n["id"],)).fetchone()
    if last is None or (last["price"] is not None and n["price"] is not None and
                        (float(last["price"]) != n["price"] or last["currency"] != n["currency"])):
        conn.execute("INSERT INTO price_observation (listing_id, observed_at, price, currency, price_eur, source) "
                     "VALUES (%s,%s,%s,%s,%s,'detail')", (n["id"], now, n["price"], n["currency"], price_eur))


def save_gone_details(conn, n: dict, now: datetime) -> None:
    """A gone ad that 999 still returns: fill only columns we don't have yet. Its payload may be stripped
    (shape unseen live), so it never overwrites what we stored while it was public, adds no price point and
    leaves scope alone."""
    sets = ", ".join(f"{c}=COALESCE({c}, %({c})s)" for c in COLS if c != "state")
    params = {c: n[c] for c in COLS} | {"id": n["id"], "features": Jsonb(n["features"]), "now": now}
    conn.execute(f"""UPDATE listing SET {sets}, features=COALESCE(features, %(features)s),
                         detail_fetched_at=COALESCE(detail_fetched_at, %(now)s) WHERE id=%(id)s""", params)  # noqa: S608


def removed_state(ad: dict | None) -> str:
    """999 keeps state=AD_STATE_PUBLIC on expired ads (seen live on a 2017-expired ad); only isExpired tells."""
    if not ad:
        return "GONE"
    if ad.get("isExpired"):
        return "EXPIRED"
    return ad.get("state") or "GONE"


def fetch_details(conn, client: Client, salt: str, limit: int) -> dict:
    ids = [r["id"] for r in conn.execute(
        """SELECT id FROM listing WHERE detail_needed AND in_scope IS NOT FALSE
           ORDER BY (missing_since IS NOT NULL AND removed_at IS NULL) DESC,  -- removal checks first: time-sensitive
                    (detail_fetched_at IS NULL AND first_seen_at > now() - %s * interval '1 day') DESC,  -- new ads
                    (detail_fetched_at IS NULL) DESC,                                -- then the backlog
                    array_position(%s::int[], subcategory_id) NULLS LAST,          -- land, houses, apartments
                    first_seen_at DESC LIMIT %s""",
        (config.FRESH_AD_DAYS, list(config.BACKFILL_ORDER), limit))]
    stats = {"fetched": 0, "removed": 0}
    bad_in_a_row = 0
    for lid in ids:
        try:
            data = client.graphql(queries.ADVERT, {"id": str(lid)})
        except BudgetExhausted:
            break
        except Blocked:  # also a RuntimeError: must stop the run, not count as one bad ad
            raise
        except RuntimeError as e:  # GraphQL-level error for this one ad; don't guess "removed"
            log.warning("advert %s: %s", lid, e)
            conn.execute("UPDATE listing SET detail_needed=false, state='FETCH_ERROR' WHERE id=%s", (lid,))
            conn.commit()
            stats.setdefault("errors", 0)
            stats["errors"] += 1
            continue
        ad = data.get("advert")
        now = datetime.now(UTC)
        if not ad or ad.get("isExpired") or ad.get("state") not in (None, "AD_STATE_PUBLIC"):
            if ad:  # 999 still returns the gone ad: keep its details (posted date, photos) if they parse
                try:
                    save_gone_details(conn, normalize_advert(ad, salt), now)
                except Exception as e:  # noqa: BLE001 - unexpected shape on a gone ad: keep what we had
                    conn.rollback()
                    log.warning("advert %s (gone): details not saved: %s", lid, type(e).__name__)
            conn.execute("UPDATE listing SET removed_at=COALESCE(removed_at,%s), detail_needed=false, state=%s "
                         "WHERE id=%s", (now, removed_state(ad), lid))
            stats["removed"] += 1
            bad_in_a_row = 0
        else:
            try:
                save_advert(conn, normalize_advert(ad, salt), now)
            except Exception as e:  # one ad we can't parse or store must not cost everyone else's details and photos
                conn.rollback()
                bad_in_a_row += 1
                # Type only: a database error's text carries the whole row. The ad stays queued for the next run.
                log.warning("advert %s: not saved: %s", lid, type(e).__name__)
                stats["not_saved"] = stats.get("not_saved", 0) + 1
                if bad_in_a_row >= config.MAX_CONSECUTIVE_BAD:
                    log.error("details stopped: %d ads in a row could not be saved", bad_in_a_row)
                    break
                continue
            bad_in_a_row = 0
            # still public on 999 (missing from search only by paging shift or a filter change): not gone
            conn.execute("UPDATE listing SET missing_since=NULL WHERE id=%s", (lid,))
            stats["fetched"] += 1
        conn.commit()
    return stats


def fill_locality_centroids(conn) -> int:
    """Ads without a map pin get the median pin of their locality (learned from other ads)."""
    cur = conn.execute(
        """WITH c AS (
             SELECT locality_id,
                    percentile_cont(0.5) WITHIN GROUP (ORDER BY lat) AS lat,
                    percentile_cont(0.5) WITHIN GROUP (ORDER BY lon) AS lon,
                    count(*) AS n
             FROM listing WHERE geo_source='pin' AND locality_id IS NOT NULL
             GROUP BY locality_id HAVING count(*) >= %s)
           UPDATE listing l SET lat=c.lat, lon=c.lon, geo_source='locality_centroid'
           FROM c WHERE l.locality_id=c.locality_id AND (l.geo_source IS NULL OR l.geo_source='locality_centroid')
           RETURNING l.id, l.lat, l.lon""", (config.CENTROID_MIN_PINS,))
    rows = cur.fetchall()
    from .geo import dist_center_km
    for r in rows:
        conn.execute("UPDATE listing SET dist_center_km=%s WHERE id=%s", (dist_center_km(r["lat"], r["lon"]), r["id"]))
    conn.commit()
    return len(rows)
