"""Dashboard settings. Every limit has a name, a unit and a reason."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

# Cards per listings page. 48 fills 2, 3, 4 or 6 columns evenly and keeps a page query well under 1 s.
PAGE_SIZE = 48
# Deepest page we serve (pages). Past this, narrowing the filters is the answer; it bounds OFFSET cost.
MAX_PAGE = 200
# Browser cache lifetime for a stored photo (seconds). Keys are content hashes, so a key never changes content.
PHOTO_CACHE_S = 31536000
# 999 CDN photo URL, used only as an <img src> in your browser (see Settings.photo_fallback_999).
PHOTO_999_URL = "https://i.simpalsmedia.com/999.md/BoardImages/900x900/{name}"
# Photos shown on a property page (count). The scraper stores at most 8 per ad, a group rarely has > 3 ads.
MAX_PHOTOS_PER_PROPERTY = 24
# Lines on one price-history chart (ads). Past 8 the colours stop being distinguishable; the rest are
# still listed in the table under the chart.
MAX_CHART_SERIES = 8
# A trend point needs at least this many properties (count) in the month, or its median is noise.
TREND_MIN_SAMPLE = 5
# Lines compared on one trend chart (count): 3 colours stay distinguishable for colour-blind readers.
TREND_MAX_SERIES = 3
# Length caps on what you type (characters): status label, note, search box.
STATUS_MAX_LEN = 40
NOTE_MAX_LEN = 4000
QUERY_MAX_LEN = 200

# Favourites board: most properties shown (count). Far more than one person marks; bounds the page.
MY_LIST_MAX = 500
# "Compared with <locality>" on a property page needs at least this many other properties there (count).
PEER_MIN_SAMPLE = 5
# Localities in the trends bar chart and in the table before "Toate localitățile" (count).
TREND_TOP_LOCALITIES = 10
# Login without "Ține-mă conectat": the cookie dies with the browser, and the server stops honouring it after
# this long (hours) even if the browser is never closed. One working day.
SESSION_SHORT_HOURS = 12

# "Nou" / "Repostat" badges show for this long after the event (days). A week matches checking a few times a week.
BADGE_DAYS = 7

# Login: how long a session cookie stays valid (days). One user on his own machine; a month avoids re-typing.
SESSION_DAYS = 30
# Pause after a wrong password (seconds), so guessing is slow without needing a lockout table.
LOGIN_FAIL_DELAY_S = 1.0

SUBCATEGORIES = {1404: "Apartamente", 1406: "Case", 1407: "Terenuri"}
LAND = 1407
OFFER_SALE = 776           # "Vând"; the scraper tracks only this since the first run
STATUS_SUGGESTIONS = ("de văzut", "sunat", "văzut", "interesant", "respins")
# How each status looks (redesign): label, icon name (templates/_icons.html), css class.
STATUS_UI = {"de văzut": ("De văzut", "eye", "st-see"), "sunat": ("Sunat", "phone", "st-called"),
             "văzut": ("Văzut", "check", "st-seen"), "interesant": ("Interesant", "heart", "st-int"),
             "respins": ("Respins", "ban", "st-rej")}
AD_URL = "https://999.md/ro/{id}"   # link only; the dashboard itself never requests 999.md


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv(
        "DATABASE_URL", "postgresql://tracker:tracker@localhost:5433/tracker"))
    password: str = field(default_factory=lambda: os.getenv("DASHBOARD_PASSWORD", ""))
    user: str = field(default_factory=lambda: os.getenv("DASHBOARD_USER", "dima"))
    image_storage: str = field(default_factory=lambda: os.getenv("IMAGE_STORAGE", "local"))
    image_local_dir: str = field(default_factory=lambda: os.getenv("IMAGE_LOCAL_DIR", "./data/images"))
    # Public base URL of the R2/S3 bucket (only when IMAGE_STORAGE=s3), e.g. https://img.example.com
    photo_public_base_url: str = field(default_factory=lambda: os.getenv("PHOTO_PUBLIC_BASE_URL", "").rstrip("/"))
    # Property page only: for ads whose photos the scraper has not stored yet, let the BROWSER load them from 999's
    # CDN (like opening the ad on 999). The dashboard server itself never requests 999. 0 turns it off.
    photo_fallback_999: bool = field(default_factory=lambda: os.getenv("PHOTO_FALLBACK_999", "1") != "0")
