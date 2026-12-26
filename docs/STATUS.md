# Status (single source of truth for where the project stands)

_Last updated: 2026-12-26_

## Built
- Scraper v0.1: sweep, details, images, dedup, daily; politeness floors; Postgres schema + views;
  dashboard-owned tables (user_mark, match_override). Unit tests + one end-to-end test against Postgres
  with a fake 999.md.
- Dashboard v0.1 (decision 0005): listings with 999-style filters, property page (photos, price history across
  reposts, marks, merge/split fixes), trends by locality, land purpose filter (default construcții). Tested against Postgres 16 with synthetic data only;
  not yet run on Dima's Mac or against real scraped data.

## Verified live
- GraphQL queries (search at 200/page, advert detail, rates) against 999.md from Dima's Mac, 2026-12-05.
- First live run on Dima's Mac, 2026-12-05: probe + land sweep (4,706 ads, 25 requests) + 15 details +
  12 photos. All HTTP 200, no blocks. Land area parsing correct on all 15.
- Expired ads keep state=AD_STATE_PUBLIC; only isExpired=true marks them (seen on ad id 1).

## Built (2026-12-05, late)
- 25 km scope (decision 0003): 8 raions swept, per-ad village distance (GeoNames) + map pin.
- Docker setup (scraper with supercronic + Postgres). First successful container start not yet confirmed.

## Built (2026-12-06)
- Liquidity / "probabil vândut" (decision 0004): view listing_liquidity, audit table liquidity_event,
  removal checks first in the details queue, photos for just-removed ads. Tests in tests/test_liquidity.py.
- Photo backfill: 5 per ad, nightly run fills the whole image budget.
- Backlog order (Dima): land, then houses, then apartments, for details and photos. Details only: removal checks
  and ads first seen in the last 2 days go first in every category (config.BACKFILL_ORDER, FRESH_AD_DAYS).

- Phones inside free text (title, body, street, login, features) are masked as [tel] at ingest;
  `tracker scrub-phones` masks rows stored earlier (found by the dashboard thread, 2026-12-06).

- Dashboard redesign (Dima's design, 2026-12-06): sidebar, tabs, filter drawer with live count, row preview,
  coloured statuses, favourites board by status, locality comparison, trends KPIs. Decision 0005 (Redesign).
  Checked on fabricated demo data in a cloud sandbox (screenshots in the PR), not yet on Dima's real data.

- CI (decision 0006): GitHub Actions on PRs and main: lint (ruff), types (mypy), tests with Postgres 16,
  hash-locked dependencies (requirements/*.txt, also used by both Dockerfiles), pip-audit, Docker builds.
  Tests are network-guarded (tests/conftest.py). Dependabot weekly. Docker builds not yet seen green in CI.

## Built (2026-12-26)
- Map (decision 0008): `/map` with every list filter, price pins, clusters and per-village "≈" counts for ads without
  a pin; a location map on each property page. No new 999 requests. Checked in Chromium (desktop and phone) on
  fabricated data; not yet seen on Dima's real data, so the share of ads with a real pin is unknown.
- Satellite view on both maps (decision 0009): the "Satelit" button, remembered in the browser.
- Side preview (list and map): arrows through all stored photos. From the map, a property opens in a new tab.
- Photos: strictly land, then houses, then apartments (Dima); new houses and apartments no longer jump ahead of land.
- Fixed: the 25 and 26 December runs crashed in details, before any photo, on an ad without photos being refreshed
  (NULL in images_done). One ad that can't be saved, or one unreadable photo, is now skipped instead of ending the
  run (10 in a row still stop that step). A skipped ad stays queued for the next run. A block during details now really stops the run; before, it was
  counted as a bad ad and the run went on (seen on 23 December, 13 ads).
- Fixed: `sel=` ignored ads not grouped yet (negative key); phone pages were wider than the screen.

## Next
- When Pillow 13.1.0 is out (due 2 January 2027): update it, delete the pip-audit exception (decision 0006).
0. After a few nights: look at which `state` values gone ads get (owner-deleted vs hidden) and at the
   share of probably_sold that later turns reposted; tune 0004 thresholds.
1. Re-sweep with the sale-only filter (added after the first run; the first land sweep stored all offer
   types: rows with offer_type_id != 776 stay in the DB but are no longer refreshed).
2. Pin houses (1406) feature ids from real payloads.
3. Check what `advert` returns for a deleted / never-existing id (very high id).
4. Look at the first dedup results by hand; tune thresholds; record in docs/decisions/.
5. Schedule daily run (launchd). Decide on R2 vs local images.
6. Dashboard: run it on the Mac (`docker compose up -d --build dashboard`, set DASHBOARD_PASSWORD_HASH in .env via `dashboard hash-password`),
   check pages against real data. Ideas not built: saved searches with
   "new matches" alerts, comparing a property to its locality's median.
