"""Daily sweep: page through every search result (200/page), record prices, find new/changed/gone ads.

Cost: about count/200 requests per subcategory, ~165 requests for all three today.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from . import config, queries
from .client import Client
from .db import eur
from .normalize import normalize_search_ad
from .places import locality_km

log = logging.getLogger(__name__)

CCY_KEYS = {"RATES_MAIN_CURRENCY_EUR": "EUR", "RATES_MAIN_CURRENCY_USD": "USD", "RATES_MAIN_CURRENCY_MDL": "MDL"}


def refresh_fx(conn, client: Client) -> None:
    today = date.today()
    if conn.execute("SELECT 1 FROM fx_rate WHERE day=%s", (today,)).fetchone():
        return
    data = client.graphql(queries.RATES)
    for block in data["getMainCurrenciesRates"]["mainCurrenciesRates"]:
        ccy = CCY_KEYS.get(block["key"])
        if not ccy:
            continue
        for r in block["ratios"]:
            if r["key"] == "RATES_MAIN_CURRENCY_EUR":
                conn.execute("INSERT INTO fx_rate (day, currency, eur_per_unit) VALUES (%s,%s,%s) "
                             "ON CONFLICT DO NOTHING", (today, ccy, r["value"]))
    conn.commit()


def scope_from_locality(lk: float | None) -> bool | None:
    """True inside the radius, None when undecided (unknown village, or in the margin band: pin decides)."""
    if lk is None or lk > config.RADIUS_KM:
        return None
    return True


def upsert_seen(conn, subcat: int, ad: dict, now: datetime) -> str:
    """Returns 'new' | 'price' | 'bumped' | 'same' | 'outside'."""
    lk = locality_km(ad["locality"], ad["region"])
    row = conn.execute("SELECT price, currency, reseted_at, removed_at, in_scope, geo_source FROM listing "
                       "WHERE id=%s", (ad["id"],)).fetchone()
    pinned = row is not None and row["geo_source"] == "pin"   # a map pin already decided scope: it wins
    if pinned and row["in_scope"] is False:
        return "outside"
    if not pinned and lk is not None and lk > config.RADIUS_KM + config.LOCALITY_MARGIN_KM:
        if row is not None and row["in_scope"] is not False:
            conn.execute("UPDATE listing SET in_scope=false, locality_km=%s WHERE id=%s", (lk, ad["id"]))
        return "outside"
    if row is not None and not pinned:
        # village-based scope for rows without a pin (also backfills rows stored before scope existed)
        conn.execute("UPDATE listing SET in_scope=%s, locality_km=%s WHERE id=%s",
                     (scope_from_locality(lk), lk, ad["id"]))
    price_eur = eur(conn, ad["price"], ad["currency"])
    if row is None:
        conn.execute(
            """INSERT INTO listing (id, subcategory_id, title, state, price, currency, price_eur, price_mode,
                   offer_type, offer_type_id, region_id, region, locality_id, locality, reseted_at,
                   first_seen_at, last_seen_at, detail_needed, locality_km, in_scope)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s,%s)""",
            (ad["id"], subcat, ad["title"], ad["state"], ad["price"], ad["currency"], price_eur,
             ad["price_mode"], ad["offer_type"], ad["offer_type_id"], ad["region_id"], ad["region"],
             ad["locality_id"], ad["locality"], ad["reseted_at"], now, now, lk, scope_from_locality(lk)))
        conn.execute("INSERT INTO price_observation (listing_id, observed_at, price, currency, price_eur, source) "
                     "VALUES (%s,%s,%s,%s,%s,'sweep')", (ad["id"], now, ad["price"], ad["currency"], price_eur))
        return "new"

    result = "same"
    price_changed = (row["price"] is None) != (ad["price"] is None) or (
        ad["price"] is not None and (float(row["price"]) != ad["price"] or row["currency"] != ad["currency"]))
    if price_changed:
        conn.execute("INSERT INTO price_observation (listing_id, observed_at, price, currency, price_eur, source) "
                     "VALUES (%s,%s,%s,%s,%s,'sweep')", (ad["id"], now, ad["price"], ad["currency"], price_eur))
        result = "price"
    bumped = ad["reseted_at"] is not None and ad["reseted_at"] != row["reseted_at"]
    if bumped and result == "same":
        result = "bumped"
    conn.execute(
        """UPDATE listing SET last_seen_at=%s, removed_at=NULL, missing_since=NULL, title=%s, state=%s,
               price=%s, currency=%s, price_eur=%s, price_mode=%s, reseted_at=COALESCE(%s, reseted_at),
               detail_needed = detail_needed OR %s
           WHERE id=%s""",
        (now, ad["title"], ad["state"], ad["price"], ad["currency"], price_eur, ad["price_mode"],
         ad["reseted_at"], price_changed or row["removed_at"] is not None, ad["id"]))
    return result


def backfill_scope(conn) -> int:
    """Rows stored before scope existed: decide from the map pin, and drop untracked offer types."""
    n = conn.execute("""UPDATE listing SET in_scope = (dist_center_km <= %s)
                        WHERE in_scope IS NULL AND geo_source = 'pin' AND dist_center_km IS NOT NULL""",
                     (config.RADIUS_KM,)).rowcount
    n += conn.execute("""UPDATE listing SET in_scope = false
                         WHERE in_scope IS NULL AND offer_type_id IS NOT NULL AND NOT (offer_type_id = ANY(%s))""",
                      (list(config.OFFER_TYPES),)).rowcount
    conn.commit()
    return n


def sweep(conn, client: Client, subcats=config.SUBCATEGORIES) -> dict:
    backfill_scope(conn)
    refresh_fx(conn, client)
    stats = {"new": 0, "price": 0, "bumped": 0, "same": 0, "outside": 0, "missing": 0}
    for sub in subcats:
        started = datetime.now(timezone.utc)
        skip, count, seen = 0, None, set()
        while count is None or skip < count:
            data = client.graphql(queries.SEARCH, {"input": queries.search_input(sub, config.RAIONS, skip, offer_types=config.OFFER_TYPES)})
            res = data["searchAds"]
            count = res["count"]
            ads = res["ads"] or []
            if not ads:
                break
            now = datetime.now(timezone.utc)
            for raw in ads:
                ad = normalize_search_ad(raw)
                if ad["id"] in seen:
                    continue  # ordering shifted while paging
                seen.add(ad["id"])
                stats[upsert_seen(conn, sub, ad, now)] += 1
            conn.commit()
            skip += len(ads)
            log.info("sub %s: %s/%s", sub, min(skip, count), count)
        # Completed sweep of this subcategory: anything not seen is a removal candidate.
        # Confirmed (or not) by the details step, since paging can miss a few shifted ads.
        if count and len(seen) >= 0.9 * count:
            cur = conn.execute(
                """UPDATE listing SET detail_needed=true, missing_since=COALESCE(missing_since, %s)
                   WHERE subcategory_id=%s AND removed_at IS NULL AND last_seen_at < %s
                     AND in_scope IS NOT FALSE
                     AND (offer_type_id IS NULL OR offer_type_id = ANY(%s))""",
                (started, sub, started, list(config.OFFER_TYPES)))
            stats["missing"] += cur.rowcount
            conn.commit()
    return stats
