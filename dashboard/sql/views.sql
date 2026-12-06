-- Dashboard read views. Owned by the dashboard (applied by `dashboard init` / at dashboard start), read-only
-- over scraper tables. Idempotent. Every view is prefixed dash_ so the scraper's own views stay untouched.
--
-- "Group" = what the dashboard shows as one card: a property (repost group) or, for an ad the dedup step has
-- not grouped yet (no details fetched), the ad on its own. gkey = property_id, or -listing_id for lone ads.
-- Ids are positive on both sides, so the sign tells them apart and they never collide.

-- Dropped and recreated on every init so a column change never trips CREATE OR REPLACE. Nothing else
-- depends on dash_ views (the scraper never reads them).
DROP VIEW IF EXISTS dash_group_month, dash_group, dash_listing;

-- Land purpose ("Tip lot", feature 258) as a short key, for land (1407) only; NULL = not determined.
-- Feature 258 is only there once details are fetched (288 of 4979 land ads on 2026-12-06), but 999 builds
-- the land title from it ("N ari, teren pentru construcții"): the title tail matched feature 258 on every
-- ad that had both, and gives the purpose for ~92% of land ads from the search sweep alone.
-- Option ids seen: 1039 construcții, 1040 agricol, 37019 grădină, 37021 industrial, 24342 lângă lac,
-- 37022 cu plantații, 37020 forestier. An unknown id or shape falls back to the title, then to NULL.
CREATE OR REPLACE FUNCTION dash_lot_type(sub int, features jsonb, title text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN sub IS DISTINCT FROM 1407 THEN NULL ELSE COALESCE(
    CASE CASE WHEN jsonb_typeof(features->'258'->'value') = 'object'
              THEN features->'258'->'value'->>'value' END
      WHEN '1039' THEN 'constructii' WHEN '1040' THEN 'agricol' WHEN '37019' THEN 'gradina'
      WHEN '37021' THEN 'industrial' WHEN '24342' THEN 'lac' WHEN '37022' THEN 'plantatii'
      WHEN '37020' THEN 'forestier' END,
    CASE WHEN lower(title) ~ 'teren (pentru|de) construc' THEN 'constructii'
         WHEN lower(title) ~ 'teren agricol' THEN 'agricol'
         WHEN lower(title) ~ 'teren gr[aă]din' THEN 'gradina'
         WHEN lower(title) ~ 'teren industrial' THEN 'industrial'
         WHEN lower(title) ~ 'teren l[aâ]ng[aă] lac' THEN 'lac'
         WHEN lower(title) ~ 'teren cu planta' THEN 'plantatii'
         WHEN lower(title) ~ 'teren forestier' THEN 'forestier' END) END
$$;

CREATE VIEW dash_listing AS
SELECT l.id, l.property_id, COALESCE(l.property_id, -l.id) AS gkey,
       l.subcategory_id, l.offer_type, l.offer_type_id, l.title, l.state,
       l.rooms, l.area_m2, l.land_area_ar, l.floor, l.floors_total,
       l.housing_type, l.condition, l.author_type,
       dash_lot_type(l.subcategory_id, l.features, l.title) AS lot_type,
       l.region_id, l.region, l.locality_id, l.locality, l.sector_id, l.sector, l.street,
       l.lat, l.lon, l.geo_source, l.dist_center_km, l.locality_km, l.in_scope,
       -- best distance we have: the ad's map pin, else its village centre (known from the sweep alone)
       COALESCE(l.dist_center_km, l.locality_km) AS dist_km,
       l.price, l.currency, l.price_eur, l.price_mode,
       l.posted_at, l.reseted_at, l.first_seen_at, l.last_seen_at, l.removed_at,
       l.detail_fetched_at IS NOT NULL AS has_details,
       -- out-of-scope ads are no longer refreshed by the scraper, so their removed_at goes stale: not "active"
       (l.removed_at IS NULL AND l.in_scope IS NOT FALSE) AS is_active,
       -- EUR per m2 (apartments, houses) or per ar = 100 m2 (land, subcategory 1407)
       CASE WHEN l.subcategory_id = 1407 THEN l.price_eur / NULLIF(l.land_area_ar, 0)
            ELSE l.price_eur / NULLIF(l.area_m2, 0) END AS eur_per_unit
FROM listing l;

-- Built as one GROUP BY over listing and then a primary-key join to the representative ad. An earlier
-- DISTINCT ON + three joins version took 18 s on 32k synthetic ads: the planner estimated 1 row after the
-- filters and picked a nested loop. This shape keeps every step a hash join or a PK lookup.
CREATE VIEW dash_group AS
WITH lp AS (    -- per ad: every EUR price we observed
  SELECT listing_id, max(price_eur) AS mx, min(price_eur) AS mn, min(observed_at) AS first_at,
         (array_agg(price_eur ORDER BY observed_at))[1] AS fst, count(*) AS n, max(observed_at) AS last_at
  FROM price_observation WHERE price_eur IS NOT NULL GROUP BY listing_id
), lph AS (    -- ads with at least one photo the scraper stored
  SELECT DISTINCT lp.listing_id FROM listing_photo lp JOIN photo ph ON ph.id = lp.photo_id
  WHERE ph.storage_key IS NOT NULL
), g AS (
  SELECT COALESCE(l.property_id, -l.id) AS gkey,
         bool_or(lph.listing_id IS NOT NULL) AS has_photos,
         -- ad whose first photo is the group's cover: prefer the representative, but any ad with photos will do
         (array_agg(l.id ORDER BY lph.listing_id IS NOT NULL DESC,
                    (l.removed_at IS NULL AND l.in_scope IS NOT FALSE) DESC, l.last_seen_at DESC, l.id DESC))[1]
           AS cover_listing_id,
         -- the ad that represents the group: an active one, most recently seen
         (array_agg(l.id ORDER BY (l.removed_at IS NULL AND l.in_scope IS NOT FALSE) DESC, l.last_seen_at DESC, l.id DESC))[1] AS rep_id,
         count(*) AS n_ads, count(*) FILTER (WHERE l.removed_at IS NULL AND l.in_scope IS NOT FALSE) AS n_active,
         min(l.first_seen_at) AS group_first_seen_at, min(l.posted_at) AS group_first_posted_at,
         max(l.first_seen_at) AS group_last_ad_seen_at,
         max(lp.mx) AS max_eur, min(lp.mn) AS min_eur,
         (array_agg(lp.fst ORDER BY lp.first_at) FILTER (WHERE lp.fst IS NOT NULL))[1] AS first_eur,
         sum(lp.n) AS n_obs, max(lp.last_at) AS last_obs_at
  FROM listing l LEFT JOIN lp ON lp.listing_id = l.id LEFT JOIN lph ON lph.listing_id = l.id
  GROUP BY 1
), base AS (   -- when tracking of each category started: everything seen in that first sweep is old stock
  SELECT subcategory_id, min(first_seen_at) AS t0 FROM listing GROUP BY 1
), mark AS (    -- the dashboard writes marks on every ad of the group, so they follow ads through dedup
                -- merges and splits; the most recently updated one wins. Property-level marks are read too.
  SELECT DISTINCT ON (gkey) gkey, favorite, status, note FROM (
    SELECT um.property_id AS gkey, um.updated_at, um.favorite, um.status, um.note
      FROM user_mark um WHERE um.property_id IS NOT NULL
    UNION ALL
    SELECT COALESCE(l.property_id, -l.id), um.updated_at, um.favorite, um.status, um.note
      FROM user_mark um JOIN listing l ON l.id = um.listing_id
  ) m ORDER BY gkey, updated_at DESC
)
SELECT d.*, g.has_photos, g.cover_listing_id, g.n_ads, g.n_active, g.group_first_seen_at, g.group_first_posted_at,
       g.max_eur, g.min_eur, g.first_eur, g.n_obs, g.last_obs_at,
       CASE WHEN d.price_eur IS NOT NULL AND g.max_eur > 0
            THEN 1 - d.price_eur / g.max_eur END AS drop_frac,      -- 0.10 = 10% below the group's highest ask
       COALESCE(mark.favorite, false) AS favorite, mark.status AS mark_status, mark.note AS mark_note,
       -- NEW = a property (not just an ad id) we first saw after the category's first sweep, i.e. not a repost of
       -- something we already had. BASELINE_GRACE 24 h: a first sweep can run for hours (the 6 Dec one took 10 h).
       -- POSTED_TOLERANCE 3 days: if 999's own post date is older than that before we first saw it, the ad existed
       -- earlier (e.g. a raion we only started sweeping later), so it is not new. posted_at is known once details
       -- are fetched; before that we trust first_seen.
       (g.group_first_seen_at > base.t0 + interval '24 hours'
        AND (g.group_first_posted_at IS NULL
             OR g.group_first_posted_at >= g.group_first_seen_at - interval '3 days')) AS is_new,
       -- REPOSTED = a new ad id joined a property we already knew (agency re-publishing the same object)
       CASE WHEN g.n_ads > 1 AND g.group_last_ad_seen_at > g.group_first_seen_at
            THEN g.group_last_ad_seen_at END AS reposted_at
       -- Liquidity (listing_liquidity, decision 0004) is NOT joined here: computing it for every ad made each
       -- listing query take 3-4 s on 32k ads. queries.search reads it for the page's rows only, and the exit
       -- filter uses it as a subquery.
FROM g JOIN dash_listing d ON d.id = g.rep_id
JOIN base ON base.subcategory_id = d.subcategory_id
LEFT JOIN mark ON mark.gkey = g.gkey;

-- One row per (month, group) the group was on the market that month, with its last known EUR ask by month end.
-- Unlike the scraper's locality_month_stats (which only sees months with a price change, i.e. new or changed
-- asks), this is the STOCK of asks on offer that month. Before tracking began we know nothing, so the first
-- month is simply everything on the market then.
CREATE VIEW dash_group_month AS
WITH obs AS (   -- each observed price holds until the next observation of the same ad
  SELECT p.listing_id, p.observed_at, p.price_eur,
         lead(p.observed_at) OVER (PARTITION BY p.listing_id ORDER BY p.observed_at) AS next_at
  FROM price_observation p WHERE p.price_eur IS NOT NULL
), held AS (    -- months whose END this price was still the ad's ask, and the ad still on the market
  SELECT o.listing_id, o.price_eur, gs::date AS month
  FROM obs o JOIN listing l ON l.id = o.listing_id AND l.in_scope
  CROSS JOIN LATERAL generate_series(
      date_trunc('month', o.observed_at),
      LEAST(COALESCE(date_trunc('month', o.next_at) - interval '1 month', date_trunc('month', now())),
            COALESCE(date_trunc('month', l.removed_at) - interval '1 month', date_trunc('month', now()))),
      interval '1 month') gs
)
SELECT DISTINCT ON (h.month, COALESCE(l.property_id, -l.id))
       h.month, COALESCE(l.property_id, -l.id) AS gkey, l.subcategory_id, l.offer_type_id,
       l.region, l.locality, l.sector, dash_lot_type(l.subcategory_id, l.features, l.title) AS lot_type,
       CASE WHEN l.subcategory_id = 1407 THEN l.land_area_ar ELSE l.area_m2 END AS size,
       h.price_eur,
       h.price_eur / NULLIF(CASE WHEN l.subcategory_id = 1407 THEN l.land_area_ar ELSE l.area_m2 END, 0)
         AS eur_per_unit
FROM held h JOIN listing l ON l.id = h.listing_id
ORDER BY h.month, COALESCE(l.property_id, -l.id), l.id DESC;  -- several live ads of one property count once
