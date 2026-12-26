# 999-price-tracker

Archives 999.md real-estate ads (apartments 1404, houses 1406, land 1407) within ~30 km of Chișinău centre,
so price history survives after 999 hides or deletes ads. Groups reposts of the same flat/plot into one
**property** so you can follow its price across reposts. Postgres is the single source of truth; a dashboard
(`dashboard/`, see below) reads it through its own `dash_` views.

## How it works

| Step | What | 999 requests |
|---|---|---|
| `sweep` | Pages through every search result (200 ads/page, 5 raions × 3 categories). Records new ads, price changes, and ads that disappeared. | ~165/day |
| `details` | One GraphQL call per new/changed/missing ad: all attributes, map pin, seller id, dates, 999's own price history. Confirms removals. Order: removal checks, new ads, then the backlog land > houses > apartments. | = new ads/day (~300-800) |
| `images` | Downloads the first 5 photos of each in-radius ad from the CDN, stores a 1024px WebP + perceptual hashes. A photo reused by a repost is downloaded once. Order: land, then houses, then apartments, newest first in each. | ~5 per new ad |
| `dedup` | Groups ads into properties: shared photos (pHash) + compatible attributes, or same seller + identical attributes. Manual overrides win. Then logs liquidity status changes. | 0 |
| `daily` | All of the above in order. | |

Data source: 999.md's own (unofficial, undocumented) GraphQL API at `https://999.md/graphql`, verified live 2026-12-05.
It can change without notice. If a run reports `error`/`blocked`, check `run_log`.

## Politeness (hard rule)

* One request at a time, random 8–15 s pause between API calls (floor 6–12 s; config can only make it slower).
* 1.5–3 s between photo downloads; a 1–3 minute pause every 40 requests.
* Per-run ceilings: 1500 API calls, 3000 photos (hard caps 3000 / 10000).
* 429/403/5xx/challenge page → back off 1, 5, 15 min; 3 in a row → stop the run.
* No proxies, no IP rotation, no fingerprint tricks.

Floors live in `tracker/config.py`. `tests/test_politeness.py` fails if anyone lowers them via env.

## Privacy

Seller phone numbers are never stored; only a salted SHA-256 (for matching reposts by the same seller).
Keep `PHONE_HASH_SALT` secret and constant, or matching breaks. Personal use only: don't republish ads.

## Setup (macOS)

```bash
brew install python@3.12 postgresql@16 && brew services start postgresql@16
createuser -s tracker && createdb -O tracker tracker   # or: docker compose up -d db
python3.12 -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
cp .env.example .env    # set PHONE_HASH_SALT (e.g. `openssl rand -hex 32`) and DATABASE_URL
tracker init
tracker probe           # 3 requests; prints a sample ad
tracker daily           # first run: expect it to stop at the per-run budget; just run it again tomorrow
```

Schedule `tracker daily` once a day (launchd/cron), at a random-ish time.

The first backfill (~32k ads, ~250k photos) takes about 3–4 weeks at these rates. That is intended.

## Image storage (Cloudflare R2)

Default is `IMAGE_STORAGE=local` (`./data/images`). To use R2 (free up to 10 GB, then $0.015/GB-month, no egress fees):

1. Cloudflare dashboard → R2 Object Storage → **Create bucket**, e.g. `tracker-999-photos`. Keep it private.
2. R2 → **Manage API tokens** → **Create Account API token**: permission **Object Read & Write**,
   **Apply to specific buckets only** → that bucket. Copy the Access Key ID, Secret Access Key and the
   S3 endpoint `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`.
3. In `.env` (never commit it):
   ```
   IMAGE_STORAGE=s3
   S3_ENDPOINT_URL=https://<ACCOUNT_ID>.r2.cloudflarestorage.com
   S3_BUCKET=tracker-999-photos
   S3_ACCESS_KEY_ID=...
   S3_SECRET_ACCESS_KEY=...
   ```
4. `docker compose up -d scraper` (recreates the container with the new env; **not during a run**: it
   would end today's run), then `docker compose run --rm scraper tracker storage-check`.
5. Optional, once: `docker compose run --rm scraper tracker upload-local` copies already-downloaded photos.

Expected size: ~60–80 KB per stored photo, ~15–20 GB after the backfill, a few GB/month after.

## Tables and views

* `listing`: one row per 999 ad, never deleted. `removed_at` set when 999 confirms it gone.
* `price_observation`: every distinct price we saw (sweep/detail), with EUR conversion at 999's daily rate.
* `photo`, `listing_photo`: deduplicated photos with pHash/dHash.
* `property`, `property_link`: repost groups with match evidence.
* `user_mark`, `match_override`: **dashboard-owned** (favourites, statuses, notes; manual merge/split).
* Views: `listing_price_summary`, `locality_month_stats` (median price and price per m²/ar by locality and month, one vote per property), `property_timeline`, `listing_liquidity` (per ad: active / checking / expired / reposted / probably_sold, days on market, confidence, fast_exit; decision 0004).
* `liquidity_event`: audit log of every liquidity status change, written by `tracker daily` and `tracker dedup`.

## Tests

```bash
pytest                                                # unit tests
TEST_DATABASE_URL=postgresql://... pytest             # + end-to-end against Postgres (drops the schema!)
ruff check && mypy                                    # lint + type check (config in pyproject.toml)
```

Tests never touch the network: `tests/conftest.py` fails any test that opens a non-localhost connection.

## CI and dependencies

GitHub Actions (`.github/workflows/ci.yml`) runs on every pull request and push to main, plus weekly:
install from the lock files with hash checking, check the locks still match `pyproject.toml`, ruff, mypy,
the full test suite against Postgres 16, `pip-audit` (known vulnerabilities), and a build + smoke run of both
Docker images. Decision 0006.

Dependencies are declared in `pyproject.toml` and locked in `requirements/*.txt` (exact versions + sha256 of
every file; the Docker images install from them with `--require-hashes`). After changing dependencies, run
`bash requirements/lock.sh` with Python 3.12 and commit the result. Dependabot proposes updates weekly.

## Running it (Docker, recommended; same on a Mac or a VPS)

```bash
cp .env.example .env      # set PHONE_HASH_SALT; keep the same salt on every machine
docker compose up -d --build
docker compose logs -f scraper
```
`db` is Postgres (bound to 127.0.0.1:5433 for local tools). `scraper` runs supercronic: every hour it calls
`scripts/run_daily.sh`, which runs `tracker daily` at most once per calendar day (marker in
`logs/.ran-YYYY-MM-DD`) and never retries a failed or blocked day. Daily logs: `logs/daily-YYYY-MM-DD.log`.
One-off commands: `docker compose run --rm scraper tracker probe`.

Docker does not change the outgoing IP: requests leave through the host's connection.
On a Mac, runs only happen while Docker Desktop is running and the Mac is awake.

## Dashboard

```bash
docker compose build dashboard
docker compose run --rm --no-deps dashboard dashboard hash-password   # type the password twice
# paste the printed DASHBOARD_PASSWORD_HASH=... line into .env
docker compose up -d dashboard                # then open http://localhost:8999, log in as dima
```
One account (`DASHBOARD_USER`, default `dima`). `.env` holds only a salted scrypt hash of the password, and `.env`
is in `.gitignore`. To change the password, run `hash-password` again, replace the line, `docker compose up -d
dashboard`. Any restart logs every browser out (the session key is never stored). Five wrong passwords in 15 minutes lock logins for 15 minutes, for the
login page and for Basic auth alike; restarting the dashboard clears the lock.
* **Listings**: one card per property (reposts collapsed), or a compact **list view** (☰ Listă) where you can
  star a property and set its status without leaving the list. Filters: a 999-style location tree (raion > locality > Chișinău sector, searchable, checking a raion selects all
  its villages), price, €/m² (€/ar for
  land), rooms, area, land area, floor (not first/last), housing type, condition, private/agency, distance from
  the centre, price drop %, genuinely new (not a repost) or reposted in the last N days (quick chips: Noi 24h / 7 zile,
  Repostate 7 zile; NOU / REPOSTAT badges), "probabil vândut" / ⚡ gone within 30 days (with confidence and
  days on market), favourites/status, only with photos, full-text search. Sorts include
  biggest drop and cheapest €/m².
* **Property page**: photo gallery (arrows, ← → keys, thumbnails; photos the scraper stored, read from R2 with its
  credentials, or for ads not stored yet your browser loads them from 999's CDN; `PHOTO_FALLBACK_999=0` turns that off), price history of every ad of the property, 999's own history, details, your
  favourite/status/note, and "same object" / "not the same object" fixes (applied at the next scraper run).
* **Map** (Hartă in the sidebar, or the switch next to the list): the same filters on a map. Price labels are the
  sellers' own pins; dashed "≈ N" badges count properties without one at their village centre and link to that list.
  Click a price for the side preview: arrows go through its stored photos, and
  "Deschide proprietatea" opens a new tab, so the map stays put. The property page has its own map ("Locație"). Your browser loads the background from
  OpenStreetMap; `MAP_TILE_URL=` (empty) in `.env` turns it off. Decision 0008. The **Satelit** button on either map
  switches to the cadastre agency's 2025–2026 satellite images (`MAP_SAT_URL=` empty removes it; decision 0009).
* **Trends**: median ask, €/m² and count on the market this month; where the metre is dearest (top 10 villages);
  the monthly line (€/m², price or count; stock on the market, one vote per property) from the second month on.
  Add up to 3 raions, villages or Chișinău sectors to compare them as lines.
* **Favorite**: a board by status (De văzut, Sunat, Văzut, Interesant, Respins, Fără status) of everything you
  starred or gave a status.
* **Look** (redesign 2026-12-06): sidebar, tabs for new/reposted/gone, a filter drawer with a live count, a side
  preview when you click a row, statuses that save in place with "Anulează". Works on a phone (bottom bar).

Until the scraper has fetched details for an ad, only its price and locality are known: filters on rooms, area
etc. say how many ads they had to hide for that reason. The dashboard never contacts 999.md; it writes only
`user_mark` and `match_override`, enforced by the `dashboard_app` Postgres role. Without Docker:
`pip install -e '.[dashboard]' && dashboard serve`.
