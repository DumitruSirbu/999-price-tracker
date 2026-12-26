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
# Pause after a wrong password (seconds), so each guess costs time.
LOGIN_FAIL_DELAY_S = 1.0
# Lockout (dashboard/auth.py Throttle): this many wrong passwords (count) within LOGIN_WINDOW_S (seconds)
# lock logins for LOGIN_LOCKOUT_S (seconds). 5 covers typos; 15 min makes guessing hopeless (~480 tries/day).
LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_S = 900
LOGIN_LOCKOUT_S = 900
# Password hash (scrypt, stdlib). n = 2**15, r = 8, p = 1: ~32 MiB and ~0.1 s per check, the cost a login can
# afford; it makes an offline guess from a leaked .env as slow. Salt 16 bytes, hash 32 bytes.
SCRYPT_LOG_N = 15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_SALT_BYTES = 16
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM_BYTES = 64 * 1024 * 1024   # hashlib's default cap (32 MiB) is just below what n=2**15, r=8 needs
# What parse_hash accepts from .env (anything else: the app refuses to start). log2 n from 10 (too weak below:
# ~1 ms per guess) to 22; r up to 32 and p up to 16 (no sane hash uses more); salt and digest at least 16 bytes.
# The memory check against SCRYPT_MAXMEM_BYTES (128*r*n bytes) is the tighter limit in practice.
SCRYPT_LOG_N_MIN = 10
SCRYPT_LOG_N_MAX = 22
SCRYPT_R_MAX = 32
SCRYPT_P_MAX = 16
SCRYPT_MIN_BYTES = 16
# Shortest password `dashboard hash-password` accepts (characters).
PASSWORD_MIN_LEN = 12

# Map: most pins sent to the browser at once (count). Above every category's size today (~32k ads over three
# categories); it bounds the response (~3 MB). When reached, the page says so.
MAP_MAX_POINTS = 20000
# Circle drawn around a village centre for a property without its own pin (metres): villages here are 2-3 km
# across, Chișinău about 12 km.
APPROX_RADIUS_M = 1500
APPROX_RADIUS_CITY_M = 6000
# Map background. OpenStreetMap's policy (operations.osmfoundation.org/policies/tiles) asks for exactly this URL,
# visible attribution, a Referer header (map.js) and no prefetching. Only your browser requests it.
MAP_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
# Satellite view (decision 0009): the national satellite orthophoto of Moldova, images from January 2025 to April 2026,
# a public WMS of the cadastre agency (AGCC). No key. Requested by the browser, only while the view is switched on.
MAP_SAT_URL = "https://maps2.ingeocad.md/geoserver/orthophoto/wms"
MAP_SAT_LAYER = "orthophoto:sat_ortho_2026"
MAP_SAT_ATTRIBUTION = ('© <a href="https://geoportalinds.gov.md">Agenția Geodezie, Cartografie și Cadastru</a>, '
                       'imagini satelit 2025–2026')
MAP_TILE_ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'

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
    # Preferred: DASHBOARD_PASSWORD_HASH, made by `dashboard hash-password` (the password itself is then stored
    # nowhere). DASHBOARD_PASSWORD (plain text) still works so an existing .env keeps logging in; hash wins.
    password_hash: str = field(default_factory=lambda: os.getenv("DASHBOARD_PASSWORD_HASH", "").strip())
    password: str = field(default_factory=lambda: os.getenv("DASHBOARD_PASSWORD", ""))
    user: str = field(default_factory=lambda: os.getenv("DASHBOARD_USER", "dima"))
    image_storage: str = field(default_factory=lambda: os.getenv("IMAGE_STORAGE", "local"))
    image_local_dir: str = field(default_factory=lambda: os.getenv("IMAGE_LOCAL_DIR", "./data/images"))
    # Public base URL of the R2/S3 bucket (only when IMAGE_STORAGE=s3), e.g. https://img.example.com
    photo_public_base_url: str = field(default_factory=lambda: os.getenv("PHOTO_PUBLIC_BASE_URL", "").rstrip("/"))
    # Property page only: for ads whose photos the scraper has not stored yet, let the BROWSER load them from 999's
    # CDN (like opening the ad on 999). The dashboard server itself never requests 999. 0 turns it off.
    photo_fallback_999: bool = field(default_factory=lambda: os.getenv("PHOTO_FALLBACK_999", "1") != "0")
    # Map background tiles, loaded by the browser. Empty MAP_TILE_URL = no background, pins only, nothing
    # requested from outside. Another provider needs its own attribution text (HTML).
    map_tile_url: str = field(default_factory=lambda: os.getenv("MAP_TILE_URL", MAP_TILE_URL).strip())
    map_tile_attribution: str = field(default_factory=lambda: os.getenv("MAP_TILE_ATTRIBUTION", MAP_TILE_ATTRIBUTION))
    # Satellite view: a WMS server and its layer. Empty MAP_SAT_URL = no satellite button.
    map_sat_url: str = field(default_factory=lambda: os.getenv("MAP_SAT_URL", MAP_SAT_URL).strip())
    map_sat_layer: str = field(default_factory=lambda: os.getenv("MAP_SAT_LAYER", MAP_SAT_LAYER).strip())
    map_sat_attribution: str = field(default_factory=lambda: os.getenv("MAP_SAT_ATTRIBUTION", MAP_SAT_ATTRIBUTION))
