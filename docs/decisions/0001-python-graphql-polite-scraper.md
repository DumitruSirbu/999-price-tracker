# 0001 Python scraper on 999.md's GraphQL API, polite by construction (2026-12-05)

**Decision.** Python, single process, Postgres. Data from 999.md's site GraphQL (`/graphql`), not HTML.
Hard politeness floors in code (config.py), tested. No proxies.

**Why.** One ~5 KB GraphQL call per ad returns all attributes, coordinates, seller id, dates and 999's own
price history, versus a ~536 KB HTML page. Search accepts 200 ads/page, so a full daily price sweep of
~32k ads is ~165 requests. Python fits image hashing (imagehash/Pillow) and statistics. Claude maintains
the code (Dima's call, 2026-12-05), so language familiarity for Dima is not a factor.

**Alternatives.** TypeScript/NestJS/BullMQ monorepo (July attempt, real-estate-tracker-md): rejected as
heavier than one daily job needs; its recon (raion ids, filter shape) was reused. HTML parsing: rejected
(fragile, 100x heavier). Proxy pool (July ADR 0006): rejected, unnecessary at these rates.

**Owner rules.** Rate limits are a hard rule (Dima, 2026-12-05). Dashboard writes only to its own tables.
