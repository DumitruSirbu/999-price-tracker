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
