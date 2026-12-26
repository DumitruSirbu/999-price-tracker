# Notes for Claude (the maintainer of this repo)

The owner (Dima) does not edit code; Claude maintains it. Keep this file and README.md current.

Start every session by reading docs/STATUS.md (where things stand) and docs/decisions/ (why).
A dated decision is not silently overturned: write a new one that supersedes it.

Working rules (adapted from Dima's Lemnaria projects, the parts that apply here):
- Report only what you ran. A claim like "works" or "tests pass" needs a command you executed and its
  output; say "by reading" or "inference" otherwise.
- Env vars and provisioned resources (DB, buckets) are add-only. Never drop data, never print secrets.
- Constants get a name, unit and reason (see config.py). No unexplained literals for limits or thresholds.
- Treat 999 responses as untrusted input: fail closed on unexpected shapes, never guess a value, never
  mark an ad removed on a fetch error.
- Every behaviour change ships with a test that would fail without it. Before trusting a guard test,
  break the thing it guards and watch it go red.
- For risky changes (politeness, dedup, schema), get an independent review (/code-review) before pushing.

CI (.github/workflows/ci.yml, decision 0006) must stay green: ruff check, mypy, pytest with Postgres, lock check,
pip-audit, Docker builds. Dependencies change in pyproject.toml, then `bash requirements/lock.sh` (Python 3.12);
never hand-edit requirements/*.txt. A new f-string SQL needs `# noqa: S608` only after checking every
interpolated piece is code, never input.

Hard rules:
- Never weaken the politeness floors in tracker/config.py, never add concurrency, proxies, IP rotation or
  anti-bot evasion. If 999 starts blocking, slow down or stop and tell Dima.
- Never store raw phone numbers. Only salted hashes.
- Dashboard login (decision 0007): one account; the password belongs in .env only as DASHBOARD_PASSWORD_HASH
  (scrypt, `dashboard hash-password`); plain DASHBOARD_PASSWORD is deprecated but still accepted. .env stays
  git-ignored. Never log or print a password, never derive the session key from .env, never weaken the lockout.
- The dashboard may write only to user_mark and match_override; the scraper never writes those.
- Schema changes must be additive and idempotent (tracker/schema.sql is re-run by `tracker init`).
- The dashboard (dashboard/, decision 0005) lists and aggregates through its own dash_ views, reads scraper tables
  directly only for one property's page, and runs as the dashboard_app role (writes: user_mark, match_override).
  Changing a listing/price_observation column? Run tests/test_dashboard.py against Postgres too.

- Map (decision 0008): a pin only for `geo_source='pin'`; anything else is drawn as approximate. 999 text reaches
  map.js through textContent only. Leaflet lives in dashboard/static/vendor (update by hand). Tiles are browser-only
  and need the referrerPolicy in map.js. Satellite view (decision 0009): the cadastre agency's public WMS, also
  browser-only, loaded only while switched on.

API facts (verified 2026-12-05, POST https://999.md/graphql, header `lang: ro`):
- searchAds(input: Ads_SearchInput) accepts pagination.limit 200. Region filter: filterId 32 / featureId 7.
  Offer type: filterId 16 / featureId 1 (776 = Vând). Dates need `(input:{format:"2006-01-02T15:04:05Z07:00"})`
  or they come back empty.
- advert(input:{id}) + groups(placement: VIEW_ONE_DESKTOP) returns every feature with its Romanian title.
  Feature ids: 1 offer, 2 price, 3 map pin, 7 raion, 8 locality, 9 sector, 10 street, 11 house no, 13 body,
  14 images, 16 contacts, 795 author type, 241 rooms, 244 total area, 248 floor, 249 floors, 852 housing
  type, 253 condition, 245 land area. Houses (1406) ids not pinned; normalize.py falls back to titles.
- advert.priceHistory exists (999's own); `date` came back empty on the first sample.
- Photos: https://i.simpalsmedia.com/999.md/BoardImages/900x900/<filename from feature 14>.
- Raion option ids (feature 7): Chișinău 12900, Ialoveni 12886, Anenii Noi 12905, Strășeni 12910, Criuleni 12888,
  Hîncești 12876, Dubăsari 12879, Orhei 12909, Nisporeni 12877, Călărași 12907. Full list:
  `{ feature(input:{id:7}) { id title { translated } options { id title { translated } } } }`.
- Scope: 25 km (decision 0003); tracker/places.csv is a GeoNames extract (places within 40 km).
- Earlier July research (TypeScript, abandoned) lives in ~/Documents/Personal projects/real-estate-tracker-md/docs.
