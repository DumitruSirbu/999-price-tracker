# 0005 Dashboard: Python, server-rendered, own views, restricted DB role (2026-12-05)

**Decision.** A FastAPI app in `dashboard/` (same repo and package as the scraper), Jinja2 templates,
charts drawn as SVG on the server, no JavaScript build. Third docker compose service, bound to
127.0.0.1:8999, password from `DASHBOARD_PASSWORD` (refuses to start without it). Login page + HMAC-signed
session cookie (30 days, key derived from the password; Basic auth still accepted for curl). Added the same day
after the browser's Basic-auth popup proved easy to dismiss, leaving a bare 401 page.
- Reads only through its own views `dash_listing`, `dash_group`, `dash_group_month` (dashboard/sql/views.sql),
  dropped and recreated by `dashboard init` at every start. The scraper's tables are the contract;
  `tests/test_dashboard.py::test_views_work_on_real_scraper_output` runs the scraper pipeline and then the views.
- Every request runs as `dashboard_app` (NOLOGIN role, `SET ROLE` after connecting): SELECT on all tables,
  INSERT/UPDATE/DELETE only on user_mark and match_override. A test proves writes to scraper tables fail.
- One card per property (repost group); an ad not grouped yet (no details) is its own card.
- Marks (favourite/status/note) are written on every ad of the group, not on the property id: dedup can merge
  and renumber properties, ad ids never change, so a mark cannot be orphaned.
- An ad is "active" only if not removed AND not out of scope (out-of-scope ads are no longer refreshed).
- Ads with `in_scope` true or still undecided (NULL) show by default; `in_scope = false` never does. A
  "confirmed within 25 km only" checkbox hides the undecided ones. (Changed the same day at Dima's request:
  hiding undecided by default left the page empty for all ads stored before the scope check existed.)
- List view is the default; cards are one click away. With no category chosen, the busiest one opens.
- Filters that need detail fields (rooms, area, floor, condition, sector, €/m²) report how many ads they
  had to hide because details are not fetched yet, instead of silently showing a short list.
- Trends count the STOCK on the market each month (last known ask at month end, one vote per property),
  not only months with a price change as the scraper's `locality_month_stats` does.
- Never requests 999.md. Photos come from the scraper's stored copies (local dir or R2 public URL).
- UI language: Romanian, to match the data and 999.md.

- **New vs reposted** (added 2026-12-06, Dima). "Nou" = a PROPERTY first seen more than 24 h after its
  category's first sweep (everything in the first sweep is existing stock), unless 999's own post date is more
  than 3 days older than our first sighting (the ad existed before, e.g. a raion added to the sweep later).
  "Repostat" = a new ad id joined a property we already knew. Chips: Noi 24h / Noi 7 zile / Repostate 7 zile.
  Push alerts (later): a rule will be a saved filter query string (the same parameters as the listing URL)
  plus "new or reposted since the last check", evaluated after each daily run. Storing rules needs a new
  dashboard-owned table, so that step gets its own decision and a CLAUDE.md update.

- **Liquidity** (added 2026-12-06, from the scraper's `listing_liquidity`, decision 0004): shown as
  "PROBABIL VÂNDUT" with its confidence (scăzută/medie/ridicată), never "vândut"; days on market with "≥" when
  999's post date is unknown; filters "Probabil vândut" and "⚡ Dispărut < 30 zile" (fast_exit). A property's
  status is its representative ad's. Read per page row, not joined into dash_group (3-4 s -> 0.25 s).
- Land purpose ("Tip teren", added 2026-12-06 at Dima's request): `dash_lot_type()` reads 999's feature 258
  "Tip lot" when details exist, else the title, which 999 builds from that feature ("N ari, teren agricol";
  matched feature 258 on every live ad that had both, and covers ~92% of land ads from the sweep). Land opens
  on "Construcții" only; "Nedeterminat" is a choice of its own and the hint counts how many it hides, so
  plots of unknown purpose are never silently lost. Trends for land use the same purposes, so a construction
  median is never mixed with agricultural plots.

**Why.** One language and one package for Claude to maintain; one user, so server rendering is plenty and
every filtered view is a shareable URL. The role makes the "dashboard writes only its two tables" rule
enforced by Postgres, not by review.

**Alternatives.** Metabase/Grafana: cannot write marks or match fixes, weak at photos. Next.js/TypeScript:
a second language and build chain for one user. Streamlit: awkward URL state, reruns the script per click.

**Measured.** 32k synthetic ads / 50k observations on Postgres 16 (cloud sandbox): listings page queries
0.1–0.25 s, trends page ~2 s with 13 months of history. A first version of `dash_group` took 18 s (planner
nested-loop on a misestimate); the GROUP BY + PK-join shape fixed it. If trends gets slow as history grows,
materialize `dash_group_month`.

- **Redesign** (added 2026-12-06, Dima's design "999 tracker: redesign", 15 screens). Same server-rendered app, new
  look: left sidebar with counts per category (bottom bar on a phone), tabs Toate / Noi 24h / Noi 7 zile /
  Repostate 7 zile / Dispărute sub 30 zile, a filter drawer (one GET form; pills open it at their section, a live
  "Arată N proprietăți" count from `/count`), a side preview of the clicked row (`/g/<gkey>/preview`), status as
  five coloured options everywhere (free-text statuses saved earlier still show and stay selectable), a
  favourites board by status (`/favorite`: starred OR given a status, so a rejected, unstarred property is not
  lost), and on the property page a comparison with the median of the same locality (at least 5 others, itself
  excluded). Roboto is served from `dashboard/static/fonts` (no request leaves the server).
  - JavaScript is a thin layer (`static/app.js`): marks save in place with an undo toast, rows open the preview.
    Without it every control still works as a plain form or link.
  - Login: "Ține-mă conectat" keeps the 30-day cookie; without it the cookie ends with the browser and the
    server stops honouring it after 12 h (`SESSION_SHORT_HOURS`). Before, every login got 30 days.
  - Price charts: the y-axis spans at least 10% of the price, so a 1 € change does not read as a crash. The
    property chart appears only once a price actually changed; trends draw a line only from the second month
    with enough properties, and say so until then.
  - Numbers use the decimal comma (12,8 km), as in the design and in Romanian.

- **Login**: the password and session-key parts above are superseded by decision 0007 (2026-12-06).
