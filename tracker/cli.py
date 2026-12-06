"""Command line entry point.

  tracker init                  create tables
  tracker sweep                 daily price/new/removed sweep (~165 requests)
  tracker details [--limit N]   full details for new/changed/missing ads
  tracker images  [--limit N]   download + hash photos for N listings
  tracker scrub-phones          mask phone numbers already stored in titles/bodies (one-off, no network)
  tracker dedup                 group reposts into properties (no network)
  tracker daily                 sweep -> details -> geo -> images -> dedup -> liquidity log
  tracker probe                 3 requests, to check access and politeness settings
  tracker storage-check         write/read/delete one object in the image store (no 999 traffic)
  tracker upload-local          copy photos from the local dir to S3/R2 (one-off, after switching)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import config, db, queries
from .client import Blocked, BudgetExhausted, Client
from .config import Settings
from .dedup import run_dedup
from .liquidity import log_liquidity
from .details import fetch_details, fill_locality_centroids
from .images import fetch_images
from .normalize import normalize_advert, normalize_search_ad
from .sweep import sweep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tracker")
    ap.add_argument("command", choices=["init", "sweep", "details", "images", "dedup", "daily", "probe", "storage-check", "upload-local", "scrub-phones"])
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--subcat", type=int, action="append", help="limit sweep to these subcategories")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = Settings()
    log = logging.getLogger("tracker")
    log.info("pacing: api %.1f-%.1fs (max %d/run), images %.1f-%.1fs (max %d/run)",
             s.api_min_delay, s.api_max_delay, s.max_api_requests, s.img_min_delay, s.img_max_delay, s.max_images)

    if a.command == "probe":
        return probe(s)
    if a.command == "storage-check":
        from .images import storage_check
        print(storage_check(s))
        return 0

    if not s.phone_hash_salt and a.command in ("details", "daily"):
        log.error("PHONE_HASH_SALT is empty; set it in .env first")
        return 2

    with db.connect(s.database_url) as conn:
        if a.command == "init":
            db.init_schema(conn)
            log.info("schema ready")
            return 0
        if a.command == "upload-local":
            from .images import upload_local_to_s3
            log.info("upload-local: %s", upload_local_to_s3(conn, s))
            return 0
        if a.command == "scrub-phones":
            from .privacy import scrub_phones
            log.info("scrub-phones: %s", scrub_phones(conn))
            return 0
        if a.command == "dedup":
            rid = db.start_run(conn, "dedup")
            res = run_dedup(conn)
            liq = log_liquidity(conn)
            db.finish_run(conn, rid, 0, 0, "ok", f"dedup={res} liquidity={liq}")
            log.info("dedup: %s", res)
            return 0
        client = Client(s)
        rid = db.start_run(conn, a.command)
        status, note = "ok", ""
        try:
            if a.command in ("sweep", "daily"):
                note += f"sweep={sweep(conn, client, tuple(a.subcat or config.SUBCATEGORIES))} "
            if a.command in ("details", "daily"):
                note += f"details={fetch_details(conn, client, s.phone_hash_salt, a.limit or s.max_api_requests)} "
                note += f"geo_filled={fill_locality_centroids(conn)} "
            if a.command in ("images", "daily"):
                # enough listings to use the whole nightly photo budget (Dima, 2026-12-06)
                img_listings = a.limit or -(-s.max_images // s.images_per_listing)
                note += f"images={fetch_images(conn, client, s, img_listings)} "
            if a.command == "daily":
                note += f"dedup={run_dedup(conn)} liquidity={log_liquidity(conn)}"
        except BudgetExhausted as e:
            status, note = "budget", note + str(e)
        except Blocked as e:
            status, note = "blocked", note + str(e)
            log.error("%s. Stopping. Do not retry today.", e)
        except Exception as e:  # noqa: BLE001
            status, note = "error", note + repr(e)
            raise
        finally:
            db.finish_run(conn, rid, client.api.count, client.img.count, status, note)
            client.close()
            log.info("%s: %s | api=%d img=%d | %s", a.command, status, client.api.count, client.img.count, note)
    return 0 if status in ("ok", "budget") else 1


def probe(s: Settings) -> int:
    """Three requests: search 3 ads, fetch one advert, fetch one image. Prints a summary, writes nothing."""
    c = Client(s)
    try:
        d = c.graphql(queries.SEARCH, {"input": queries.search_input(1404, config.RAIONS, 0, limit=3, offer_types=config.OFFER_TYPES)})
        res = d["searchAds"]
        ads = [normalize_search_ad(x) for x in res["ads"]]
        print(json.dumps({"count_1404": res["count"], "sample": ads}, default=str, ensure_ascii=False, indent=1))
        ad = c.graphql(queries.ADVERT, {"id": str(ads[0]["id"])})["advert"]
        n = normalize_advert(ad, s.phone_hash_salt or "probe")
        n.pop("features")
        n["phone_hashes"] = len(n["phone_hashes"])
        print(json.dumps(n, default=str, ensure_ascii=False, indent=1)[:4000])
        if n["images"]:
            img = c.image(n["images"][0])
            print("image bytes:", len(img or b""))
    finally:
        c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
