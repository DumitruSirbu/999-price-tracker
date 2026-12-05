# Status (single source of truth for where the project stands)

_Last updated: 2026-12-05_

## Built
- Scraper v0.1: sweep, details, images, dedup, daily; politeness floors; Postgres schema + views;
  dashboard-owned tables (user_mark, match_override). Unit tests + one end-to-end test against Postgres
  with a fake 999.md.

## Verified live
- GraphQL queries (search at 200/page, advert detail, rates) against 999.md from Dima's Mac, 2026-12-05.
- First live run on Dima's Mac, 2026-12-05: probe + land sweep (4,706 ads, 25 requests) + 15 details +
  12 photos. All HTTP 200, no blocks. Land area parsing correct on all 15.
- Expired ads keep state=AD_STATE_PUBLIC; only isExpired=true marks them (seen on ad id 1).

## Built (2026-12-05, late)
- 25 km scope (decision 0003): 8 raions swept, per-ad village distance (GeoNames) + map pin.
- Docker setup (scraper with supercronic + Postgres). First successful container start not yet confirmed.

## Next
1. Re-sweep with the sale-only filter (added after the first run; the first land sweep stored all offer
   types: rows with offer_type_id != 776 stay in the DB but are no longer refreshed).
2. Pin houses (1406) feature ids from real payloads.
3. Check what `advert` returns for a deleted / never-existing id (very high id).
4. Look at the first dedup results by hand; tune thresholds; record in docs/decisions/.
5. Schedule daily run (launchd). Decide on R2 vs local images.
6. Dashboard: language and design TBD.
