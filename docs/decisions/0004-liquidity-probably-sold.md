# 0004: Liquidity signal, "probabil vândut" (2026-12-06)

## Ask (Dima)
An ad that disappears from 999 within ~30 days and is not posted again (new id, same object) is ~90%
sold. Tag it, keep it forever, filter on it, and know after how many days it went. False tags are
acceptable: a later repost must clear the tag, and tag changes must be auditable.

## Decision
- Status is computed live in the view `listing_liquidity` (no stored tag), so a repost matched later,
  or a dedup that improves as photos backfill, changes it with no extra step.
- `exit_status`: active / checking / expired / reposted / probably_sold. Never "sold".
- Gone is decided per ad, not by absence: a completed sweep (>= 90% of 999's count) sets
  `missing_since`; the details step then asks `advert(id)` for that ad. Only a missing/non-public answer
  sets `removed_at`. A fetch error leaves it `checking`; a partial or aborted sweep marks nothing.
  This replaces a "missing N sweeps in a row" grace period: one direct check is stronger and N times faster.
- Removal checks go to the front of the details queue (time-sensitive; costs a few hundred of the 1,500
  nightly requests). Photos are still fetched for ads removed in the last `REMOVED_PHOTO_WINDOW_DAYS` (14),
  but after active ads: what the CDN returns for a deleted ad's photo is unverified, and a 403 counts as a
  block and ends the run. Move them first once a live 404 is seen. Same budgets, same politeness floors.
- If 999 still returns the gone ad, it only fills columns that are still empty (posted date, photos
  list); it never overwrites what was stored while public and adds no price point.
- Expired (999's `isExpired`, or gone within ±2 days of `expire_at`) is not a sale. An old expire date
  (ad renewed since, details not refetched) does not count.
- Reposted = another in-scope listing of the same property is confirmed still up (not itself missing),
  or appeared after this one vanished. Two parallel copies that vanish together are both probably_sold.
- `days_on_market` = last day seen - 999's posted date (our first-seen date if unknown).
  `days_reliable` is false when 999's posted date is unknown.
- `confidence`: low (no photo hashes, so a repost could not be matched), medium (confirmed gone < 14 days, a
  repost may still appear), high. `fast_exit` = probably_sold and days_on_market < 30.
- `liquidity_event` (scraper-owned) logs every change of (status, confidence) nightly, with prev_status.
  A listing's first event is dated at its removal.

## Known weaknesses
- Agents reposting with different photos and a different phone/account beat dedup: those show as sold.
- Owner withdrew / sold elsewhere / moderation removal look identical to a sale.
- What `advert` returns for an owner-deleted ad is not yet seen live; any non-public state counts as gone.
- If 999 answers `advert` for a deleted ad with a GraphQL error, the ad stays `checking` and is re-asked
  nightly (one request each). Never marked gone on an error (CLAUDE.md). Watch for a growing `checking` pile.
- Until the photo backfill finishes (~3 weeks), old ads that vanish are mostly `low` confidence.
