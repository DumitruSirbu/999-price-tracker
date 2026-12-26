"""Settings. Rate limits have hard floors: env vars can only make the scraper slower.

This is a deliberate hard rule from the project owner: never hammer 999.md.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

# ---- Hard floors (do not lower these; they are the politeness contract) ----
API_MIN_DELAY_FLOOR_S = 6.0        # min pause between two GraphQL requests
API_MAX_DELAY_FLOOR_S = 12.0       # upper bound of the random pause
IMG_MIN_DELAY_FLOOR_S = 1.0        # images come from the CDN (i.simpalsmedia.com)
IMG_MAX_DELAY_FLOOR_S = 2.5
API_REQUESTS_PER_RUN_CEILING = 3000
IMAGES_PER_RUN_CEILING = 10000
# Every N requests take a longer "coffee break", like a person would.
LONG_PAUSE_EVERY = 40
LONG_PAUSE_RANGE_S = (60.0, 180.0)
# Backoff on 429/403/5xx/challenge pages; after this many consecutive hard errors, stop the run.
BACKOFF_S = (60, 300, 900)
MAX_CONSECUTIVE_HARD_ERRORS = 3

GRAPHQL_URL = "https://999.md/graphql"
IMAGE_URL = "https://i.simpalsmedia.com/999.md/BoardImages/900x900/{name}"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Chișinău centre: Piața Marii Adunări Naționale.
CENTER_LAT = 47.0245
CENTER_LON = 28.8323
RADIUS_KM = 25.0          # Dima's choice, 2026-12-05 (decision 0003)
# Locality-level pre-filter margin: villages spread over a few km, so an ad whose village centre is up to
# this far beyond the radius is still fetched and decided by its map pin.
LOCALITY_MARGIN_KM = 3.0

# Real-estate subcategories: 1404 apartments+rooms, 1406 houses, 1407 land.
SUBCATEGORIES = (1404, 1406, 1407)
# Raion option ids (feature 7) with any village within RADIUS_KM + LOCALITY_MARGIN_KM (verified 2026-12-05):
# Chișinău mun. 12900, Ialoveni 12886, Anenii Noi 12905, Strășeni 12910, Criuleni 12888,
# Hîncești 12876 (Ruseștii Vechi 19.6 km), Dubăsari 12879 (Pîrîta 23.5 km), Orhei 12909 (Peresecina 26.1 km).
# Search pages are cheap; per-ad village/pin checks drop everything beyond the radius.
RAIONS = (12900, 12886, 12905, 12910, 12888, 12876, 12879, 12909)
# Offer types to track (feature 1, filter 16). 776 = Vând (for sale). Rentals, "Cumpăr" (wanted) and
# "Schimb" (swap) are excluded by default: they are not asking prices for an object. Override with
# OFFER_TYPES=776,912 to add rentals.
OFFER_TYPES = tuple(int(x) for x in os.getenv("OFFER_TYPES", "776").split(",") if x.strip())
# A locality centroid is used for pin-less ads only when learned from at least this many pinned ads.
CENTROID_MIN_PINS = 5
# Photos are still fetched for ads removed at most this many days ago, so a repost can be matched and clear a
# "probably sold" tag (decision 0004). Older removals are likely gone from the CDN too. Same nightly budget.
REMOVED_PHOTO_WINDOW_DAYS = 14
# Order for details and photos (Dima, 2026-12-06): land, then houses, then apartments.
# Details: removal checks and brand-new ads (first seen within FRESH_AD_DAYS) still go first in every category,
# so "NOU" and "probabil vândut" keep working everywhere while the backlog drains.
# Photos (Dima, 2026-12-26): strictly this order, new ads included; only just-removed ads go after everything.
BACKFILL_ORDER = (1407, 1406, 1404)
FRESH_AD_DAYS = 2
# Ads in a row that fail to parse or save (then the details step stops), or photos in a row that can't be decoded
# (then the run stops); count. One odd item is skipped; ten in a row means 999's answers or our code changed, and
# asking for more would be wasted requests.
MAX_CONSECUTIVE_BAD = 10


def _f(name: str, default: float, floor: float) -> float:
    v = float(os.getenv(name, default))
    return max(v, floor)


def _i(name: str, default: int, ceiling: int) -> int:
    v = int(os.getenv(name, default))
    return max(1, min(v, ceiling))


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv(
        "DATABASE_URL", "postgresql://tracker:tracker@localhost:5433/tracker"))
    phone_hash_salt: str = field(default_factory=lambda: os.getenv("PHONE_HASH_SALT", ""))
    api_min_delay: float = field(default_factory=lambda: _f("API_MIN_DELAY_S", 8, API_MIN_DELAY_FLOOR_S))
    api_max_delay: float = field(default_factory=lambda: _f("API_MAX_DELAY_S", 15, API_MAX_DELAY_FLOOR_S))
    img_min_delay: float = field(default_factory=lambda: _f("IMG_MIN_DELAY_S", 1.5, IMG_MIN_DELAY_FLOOR_S))
    img_max_delay: float = field(default_factory=lambda: _f("IMG_MAX_DELAY_S", 3, IMG_MAX_DELAY_FLOOR_S))
    max_api_requests: int = field(default_factory=lambda: _i("MAX_API_REQUESTS_PER_RUN", 1500, API_REQUESTS_PER_RUN_CEILING))
    max_images: int = field(default_factory=lambda: _i("MAX_IMAGES_PER_RUN", 3000, IMAGES_PER_RUN_CEILING))
    images_per_listing: int = field(default_factory=lambda: _i("IMAGES_PER_LISTING", 5, 40))
    image_storage: str = field(default_factory=lambda: os.getenv("IMAGE_STORAGE", "local"))
    image_local_dir: str = field(default_factory=lambda: os.getenv("IMAGE_LOCAL_DIR", "./data/images"))
    s3_endpoint_url: str | None = field(default_factory=lambda: os.getenv("S3_ENDPOINT_URL"))
    s3_bucket: str | None = field(default_factory=lambda: os.getenv("S3_BUCKET"))
    s3_key_id: str | None = field(default_factory=lambda: os.getenv("S3_ACCESS_KEY_ID"))
    s3_secret: str | None = field(default_factory=lambda: os.getenv("S3_SECRET_ACCESS_KEY"))

    def __post_init__(self):
        # max must stay above min, whatever the env says
        if self.api_max_delay < self.api_min_delay:
            object.__setattr__(self, "api_max_delay", self.api_min_delay + 4)
        if self.img_max_delay < self.img_min_delay:
            object.__setattr__(self, "img_max_delay", self.img_min_delay + 1)
