-- 999.md real estate history store. Idempotent: safe to re-run.

-- One row per 999.md ad id. Never deleted: this is the archive.
CREATE TABLE IF NOT EXISTS listing (
  id               bigint PRIMARY KEY,            -- 999.md ad id (= URL /ro/<id>)
  subcategory_id   int NOT NULL,                  -- 1404 apartments, 1406 houses, 1407 land
  offer_type       text,                          -- Vând / Chirie / ...
  offer_type_id    int,
  title            text,
  body_ro          text,
  body_ru          text,
  -- common normalized fields (NULL when not applicable)
  rooms            smallint,
  area_m2          numeric(10,2),                 -- total area (apartments/houses)
  land_area_ar     numeric(12,2),                 -- land plot area in ari (100 m2)
  floor            smallint,
  floors_total     smallint,
  housing_type     text,                          -- Construcţii noi / Secundar
  condition        text,
  author_type      text,                          -- Persoană fizică / Agenție
  region_id        int,  region   text,           -- raion (feature 7)
  locality_id      int,  locality text,           -- village/city (feature 8)
  sector_id        int,  sector   text,           -- Chișinău sector (feature 9)
  street           text,
  house_no         text,
  lat              double precision,
  lon              double precision,
  geo_source       text,                          -- 'pin' | 'locality_centroid'
  dist_center_km   numeric(6,2),
  owner_id         text,                          -- 999 account uuid (stable seller id)
  owner_login      text,
  phone_hashes     text[],                        -- sha256(salt||phone); raw phones never stored
  features         jsonb,                         -- every feature: {id: {title, type, value}}
  -- current state
  state            text,
  price            numeric(14,2),
  currency         text,
  price_eur        numeric(14,2),
  price_mode       text,                          -- PM_FIXED / negotiable etc.
  posted_at        timestamptz,
  reseted_at       timestamptz,                   -- last bump/republish
  expire_at        timestamptz,
  -- our bookkeeping
  first_seen_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at     timestamptz NOT NULL DEFAULT now(),   -- last time seen in a sweep
  detail_fetched_at timestamptz,
  detail_needed    boolean NOT NULL DEFAULT true,
  images_done      boolean NOT NULL DEFAULT false,
  removed_at       timestamptz,                   -- confirmed gone from 999
  property_id      bigint
);
CREATE INDEX IF NOT EXISTS listing_locality_idx ON listing (subcategory_id, locality_id);
CREATE INDEX IF NOT EXISTS listing_detail_needed_idx ON listing (detail_needed) WHERE detail_needed;
CREATE INDEX IF NOT EXISTS listing_owner_idx ON listing (owner_id);
CREATE INDEX IF NOT EXISTS listing_property_idx ON listing (property_id);
CREATE INDEX IF NOT EXISTS listing_fts_idx ON listing USING gin (
  to_tsvector('simple', coalesce(title,'') || ' ' || coalesce(body_ro,'') || ' ' || coalesce(body_ru,'')));

-- Scope (added 2026-12-05): true = within RADIUS_KM, false = outside (kept, not refreshed),
-- NULL = undecided (unknown locality, details pending).
ALTER TABLE listing ADD COLUMN IF NOT EXISTS in_scope boolean;
ALTER TABLE listing ADD COLUMN IF NOT EXISTS locality_km numeric(6,2);

-- Price history: one row each time we observe a different price (plus the first one).
CREATE TABLE IF NOT EXISTS price_observation (
  listing_id   bigint NOT NULL REFERENCES listing(id),
  observed_at  timestamptz NOT NULL DEFAULT now(),
  price        numeric(14,2),
  currency     text,
  price_eur    numeric(14,2),
  source       text NOT NULL,                     -- 'sweep' | 'detail' | '999_history'
  PRIMARY KEY (listing_id, observed_at, source)
);

-- Daily FX from 999 itself, so price_eur matches what the site shows.
CREATE TABLE IF NOT EXISTS fx_rate (
  day        date NOT NULL,
  currency   text NOT NULL,                       -- EUR / USD / MDL
  eur_per_unit numeric(14,8) NOT NULL,
  PRIMARY KEY (day, currency)
);

-- Photos, deduplicated by content. The same photo reused in a repost is stored once.
CREATE TABLE IF NOT EXISTS photo (
  id           bigserial PRIMARY KEY,
  source_name  text UNIQUE NOT NULL,              -- 999 filename, e.g. a0e7...jpg
  sha256       text,
  phash        bigint,                            -- 64-bit perceptual hash (signed)
  dhash        bigint,
  storage_key  text,                              -- object key in local dir / R2
  width        int,
  height       int,
  bytes        int,
  fetched_at   timestamptz,
  failed       boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS photo_phash_idx ON photo (phash);
CREATE INDEX IF NOT EXISTS photo_sha_idx ON photo (sha256);

CREATE TABLE IF NOT EXISTS listing_photo (
  listing_id bigint NOT NULL REFERENCES listing(id),
  photo_id   bigint NOT NULL REFERENCES photo(id),
  position   smallint NOT NULL,
  PRIMARY KEY (listing_id, photo_id)
);

-- A real-world object (flat / house / plot) grouping reposts of it.
CREATE TABLE IF NOT EXISTS property (
  id          bigserial PRIMARY KEY,
  created_at  timestamptz NOT NULL DEFAULT now(),
  reviewed    boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS property_link (
  property_id bigint NOT NULL REFERENCES property(id),
  listing_id  bigint NOT NULL REFERENCES listing(id) UNIQUE,
  score       real NOT NULL,
  evidence    jsonb NOT NULL,                     -- which signals matched
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (property_id, listing_id)
);

-- Every request we make, for auditing politeness and spotting blocks.
CREATE TABLE IF NOT EXISTS run_log (
  id          bigserial PRIMARY KEY,
  started_at  timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  command     text NOT NULL,
  api_requests int DEFAULT 0,
  img_requests int DEFAULT 0,
  status      text,
  note        text
);

-- Convenience view: one row per listing with first/last observed EUR price.
CREATE OR REPLACE VIEW listing_price_summary AS
SELECT l.id, l.subcategory_id, l.offer_type, l.region, l.locality, l.sector, l.rooms,
       l.area_m2, l.land_area_ar, l.property_id, l.dist_center_km,
       (SELECT p.price_eur FROM price_observation p WHERE p.listing_id = l.id
         ORDER BY p.observed_at ASC  LIMIT 1) AS first_price_eur,
       (SELECT p.price_eur FROM price_observation p WHERE p.listing_id = l.id
         ORDER BY p.observed_at DESC LIMIT 1) AS last_price_eur,
       (SELECT count(*) FROM price_observation p WHERE p.listing_id = l.id) AS n_price_points,
       l.first_seen_at, l.last_seen_at, l.removed_at, l.in_scope
FROM listing l;

-- ===== Dashboard-owned tables. The scraper never writes here; the dashboard never writes elsewhere. =====
-- Your own marks on a listing or on a merged property (favourite, status, note).
CREATE TABLE IF NOT EXISTS user_mark (
  id           bigserial PRIMARY KEY,
  listing_id   bigint REFERENCES listing(id),
  property_id  bigint REFERENCES property(id),
  favorite     boolean NOT NULL DEFAULT false,
  status       text,                              -- free text, e.g. 'to visit', 'called', 'rejected'
  note         text,
  updated_at   timestamptz NOT NULL DEFAULT now(),
  CHECK (listing_id IS NOT NULL OR property_id IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS user_mark_listing_uq ON user_mark (listing_id) WHERE listing_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS user_mark_property_uq ON user_mark (property_id) WHERE property_id IS NOT NULL;

-- Your corrections to the automatic repost grouping. The dedup step obeys these.
CREATE TABLE IF NOT EXISTS match_override (
  listing_a   bigint NOT NULL REFERENCES listing(id),
  listing_b   bigint NOT NULL REFERENCES listing(id),
  same        boolean NOT NULL,                   -- true = force same object, false = never merge
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (listing_a, listing_b),
  CHECK (listing_a < listing_b)
);

-- ===== Stable read views for the dashboard =====
-- Monthly asking-price stats per locality. Uses one row per PROPERTY per month (its last price that month),
-- so agencies posting the same flat 5 times don't count 5 times.
CREATE OR REPLACE VIEW locality_month_stats AS
WITH obs AS (
  SELECT l.property_id, l.subcategory_id, l.offer_type, l.region, l.locality, l.sector,
         date_trunc('month', p.observed_at)::date AS month,
         p.price_eur, COALESCE(l.area_m2, l.land_area_ar) AS size,
         row_number() OVER (PARTITION BY l.property_id, date_trunc('month', p.observed_at)
                            ORDER BY p.observed_at DESC) AS rn
  FROM price_observation p JOIN listing l ON l.id = p.listing_id
  WHERE p.price_eur IS NOT NULL AND l.property_id IS NOT NULL AND l.in_scope
)
SELECT subcategory_id, offer_type, region, locality, sector, month,
       count(*) AS properties,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY price_eur) AS median_price_eur,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY price_eur / NULLIF(size, 0)) AS median_eur_per_unit
       -- unit = m2 for apartments/houses, ar (100 m2) for land
FROM obs WHERE rn = 1
GROUP BY subcategory_id, offer_type, region, locality, sector, month;

-- Per property: its whole life across reposts.
CREATE OR REPLACE VIEW property_timeline AS
SELECT l.property_id, p.observed_at, p.price_eur, p.price, p.currency, l.id AS listing_id, p.source
FROM price_observation p JOIN listing l ON l.id = p.listing_id
WHERE l.property_id IS NOT NULL;
