# Status (single source of truth for where the project stands)

_Last updated: 2026-12-05_

## Built
- Scraper v0.1: sweep, details, images, dedup, daily; politeness floors; Postgres schema + views;
  dashboard-owned tables (user_mark, match_override). Unit tests + one end-to-end test against Postgres
  with a fake 999.md.

## Verified live
- GraphQL queries (search at 200/page, advert detail, rates) against 999.md from Dima's Mac, 2026-12-05.
- **Not yet run end-to-end against the live site.** Next step.

## Next
1. Run `tracker probe`, then a capped `tracker daily` on Dima's Mac; check run_log.
2. Pin houses (1406) feature ids from real payloads; check land area units on 1407.
3. Check what `advert` returns for a removed ad (null vs non-public state) and adjust removal logic.
4. Look at the first dedup results by hand; tune thresholds; record in docs/decisions/.
5. Schedule daily run (launchd). Decide on R2 vs local images.
6. Dashboard: language and design TBD.
