"""FastAPI app: listings, property page, trends. Server-rendered; the only writes are marks and match fixes."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import auth, charts, config, queries
from .config import Settings
from .db import connect

HERE = Path(__file__).parent
log = logging.getLogger("dashboard")
PHOTO_KEY_RE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{64}\.webp$")   # the scraper's storage_key shape
COOKIE = "dash_session"
PUBLIC_PATHS = ("/login", "/static/")   # reachable without a session


def _fmt_num(v, digits=0):
    if v is None:
        return "–"
    # Romanian style, as in the design: thin-space thousands, decimal comma (1 075; 12,8)
    return f"{float(v):,.{digits}f}".replace(",", " ").replace(".", ",")


def _fmt_date(v):
    return v.strftime("%d.%m.%Y") if v else "–"


CAT_ICON = {1404: "flat", 1406: "house", 1407: "map"}
CAT_SINGULAR = {1404: "Apartament", 1406: "Casă", 1407: "Teren"}
LOT_TYPE_RO = {"constructii": "Teren pentru construcții", "agricol": "Teren agricol", "gradina": "Teren grădină",
               "industrial": "Teren industrial", "lac": "Teren lângă lac", "plantatii": "Teren cu plantații",
               "forestier": "Teren forestier"}
MONTHS_RO = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie",
             "octombrie", "noiembrie", "decembrie")


def active_filter_count(f: queries.Filters) -> int:
    """Filters set in the drawer (the badge on the Filtre button). Tabs, land purpose, search, sort and view
    have their own visible controls, so they are not counted."""
    return sum(bool(x) for x in (
        f.price_min is not None or f.price_max is not None, f.area_min is not None or f.area_max is not None,
        f.land_min is not None or f.land_max is not None, f.unit_min is not None or f.unit_max is not None,
        f.rooms, f.not_first or f.not_last, f.region or f.locality or f.sector, f.condition, f.author, f.housing,
        f.dist_max is not None, f.drop_min_pct, f.fav, f.status, not f.include_undecided, not f.active_only,
        not f.sale_only, f.photos_only))


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings()
    # One account: DASHBOARD_USER + a password. Fail closed: the same compose file runs on a VPS, where an open
    # dashboard would leak notes and marks.
    if s.password_hash:
        try:
            auth.parse_hash(s.password_hash)
        except ValueError as e:
            raise SystemExit(f"DASHBOARD_PASSWORD_HASH is not valid ({e}). Make a new one with "
                             "`dashboard hash-password`.") from None
        stored_hash = s.password_hash
        if s.password:
            log.warning("Both DASHBOARD_PASSWORD_HASH and DASHBOARD_PASSWORD are set; the hash is used. "
                        "Delete the DASHBOARD_PASSWORD line from .env.")
    elif s.password:
        stored_hash = auth.hash_password(s.password)     # in memory only; same check path as a stored hash
        log.warning("The dashboard password is stored in plain text (DASHBOARD_PASSWORD). Run "
                    "`dashboard hash-password` and put DASHBOARD_PASSWORD_HASH in .env instead.")
    else:
        raise SystemExit("No dashboard password. Run `dashboard hash-password` and put the "
                         "DASHBOARD_PASSWORD_HASH line it prints into .env.")
    throttle = auth.Throttle()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    tpl = Jinja2Templates(directory=HERE / "templates")
    tpl.env.filters.update(eur=charts.eur, num=_fmt_num, date=_fmt_date)
    # Cache-busting: the browser keeps style.css; a new version must get a new URL or new pages render unstyled.
    static_v = hashlib.sha256((HERE / "static" / "style.css").read_bytes()
                              + (HERE / "static" / "app.js").read_bytes()
                              + (HERE / "static" / "map.js").read_bytes()).hexdigest()[:10]
    tpl.env.globals.update(SUBCATEGORIES=config.SUBCATEGORIES, AD_URL=config.AD_URL, LAND=config.LAND,
                           CONFIDENCE_RO=queries.CONFIDENCE_RO, STATUS_UI=config.STATUS_UI, CAT_ICON=CAT_ICON,
                           CAT_SINGULAR=CAT_SINGULAR, LOT_TYPE_RO=LOT_TYPE_RO, MONTHS_RO=MONTHS_RO,
                           STATIC_V=static_v, TILE_URL=s.map_tile_url, TILE_ATTRIBUTION=s.map_tile_attribution,
                           SAT_URL=s.map_sat_url, SAT_LAYER=s.map_sat_layer, SAT_ATTRIBUTION=s.map_sat_attribution)
    # Session cookies are signed with a random key made at startup and never stored (decision 0007). Anything kept
    # in .env next to the hash would let whoever reads .env forge a login without the password. Cost: a restart
    # (or a new password, which needs one) logs everyone out. Cookie value = "<expiry unix s>.<hmac>".
    key = secrets.token_bytes(32)
    # One password check at a time, with the lockout re-read inside: otherwise 200 parallel guesses all pass the
    # lockout check before the first failure is recorded. One user, so serializing costs nothing.
    checking = asyncio.Lock()
    basic_ok: set[str] = set()     # HMACs of Basic headers already verified, so scripts don't pay scrypt per request

    def _check(user: str, password: str) -> bool:
        user_ok = secrets.compare_digest(user.encode(), s.user.encode())
        return auth.verify_password(password, stored_hash) and user_ok

    def _sign(exp: int) -> str:
        return f"{exp}." + hmac.new(key, str(exp).encode(), hashlib.sha256).hexdigest()

    def _valid_cookie(v: str | None) -> bool:
        if not v or "." not in v:
            return False
        exp, _, _sig = v.partition(".")
        if not exp.isdigit() or int(exp) < time.time():
            return False
        return hmac.compare_digest(v, _sign(int(exp)))

    def _client(request: Request) -> str:
        return request.client.host if request.client else "?"

    async def _attempt(request: Request, user: str, password: str) -> bool | int:
        """True = right; False = wrong (counted, then the same pause as the form); an int = locked, seconds left."""
        async with checking:
            wait = throttle.wait_s(_client(request))
            if wait:     # locked: refuse even the right password, or a guesser would simply keep going
                return wait
            if await asyncio.to_thread(_check, user, password):     # scrypt off the event loop
                return True
            throttle.failed(_client(request))
        await asyncio.sleep(config.LOGIN_FAIL_DELAY_S)
        return False

    async def _basic(request: Request) -> bool | None:
        """Basic auth, for curl and scripts. None = no Basic header. Wrong passwords count toward the lockout
        exactly like the login form, so this is not a side door for guessing."""
        h = request.headers.get("authorization", "")
        if not h.lower().startswith("basic "):
            return None
        tag = hmac.new(key, h.encode(), hashlib.sha256).hexdigest()
        if tag in basic_ok:
            return True
        try:
            user, _, pw = base64.b64decode(h[6:], validate=True).decode().partition(":")
        except (ValueError, UnicodeDecodeError):
            user, pw = "", ""
        if await _attempt(request, user, pw) is True:
            basic_ok.add(tag)
            return True
        return False

    async def _authed(request: Request) -> bool:
        if _valid_cookie(request.cookies.get(COOKIE)):     # an existing login is never locked out
            return True
        return bool(await _basic(request))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method == "POST":
            # Refuse cross-site form posts (the cookie is SameSite=Lax too; this also covers Basic auth).
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
                return PlainTextResponse("Cerere refuzată (alt site).", status_code=403)
        if not request.url.path.startswith(PUBLIC_PATHS) and not await _authed(request):
            if request.method == "GET":
                nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
                return RedirectResponse("/login?" + urlencode({"next": nxt}), status_code=303)
            return PlainTextResponse("Autentificare necesară.", status_code=401)
        resp = await call_next(request)
        # No framing (clickjacking on the mark forms), no MIME sniffing, no full URLs (filters) to other sites.
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    def _safe_next(n: str | None) -> str:
        # only same-site paths: "/x" yes, "//evil.com" or "https://..." no
        return n if n and n.startswith("/") and not n.startswith("//") and "\\" not in n else "/"

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request, next: str = "/"):
        return tpl.TemplateResponse(request, "login.html", {"next": _safe_next(next), "error": None})

    @app.post("/login")
    async def login(request: Request, user: str = Form(""), password: str = Form(""), next: str = Form("/"),
                    remember: str = Form("")):
        form = {"next": _safe_next(next), "user": user[:100], "remember": remember == "1"}
        ok = await _attempt(request, user, password)
        if ok is not True and ok is not False:
            return tpl.TemplateResponse(request, "login.html", {**form, "error":
                f"Prea multe încercări greșite. Încearcă din nou peste {-(-ok // 60)} min."}, status_code=429)
        if not ok:
            return tpl.TemplateResponse(request, "login.html", {
                **form, "error": "Utilizatorul sau parola nu sunt corecte. Încearcă din nou."}, status_code=401)
        r = RedirectResponse(_safe_next(next), status_code=303)
        # "Ține-mă conectat": a 30-day cookie. Otherwise a browser-session cookie (no max_age) that the server
        # also stops honouring after SESSION_SHORT_HOURS, in case the browser is never closed.
        if remember == "1":
            r.set_cookie(COOKIE, _sign(int(time.time()) + config.SESSION_DAYS * 86400),
                         max_age=config.SESSION_DAYS * 86400, httponly=True, samesite="lax", path="/",
                         secure=request.url.scheme == "https")
        else:
            r.set_cookie(COOKIE, _sign(int(time.time()) + config.SESSION_SHORT_HOURS * 3600), httponly=True,
                         samesite="lax", path="/", secure=request.url.scheme == "https")
        return r

    @app.post("/logout")
    def logout():
        r = RedirectResponse("/login", status_code=303)
        r.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax")
        return r

    def db():
        return connect(s.database_url)

    def qs(request: Request, **change) -> str:
        items = [(k, v) for k, v in request.query_params.multi_items() if k not in change and v != ""]
        items += [(k, v) for k, v in change.items() if v is not None]
        return "?" + urlencode(items)

    def toggle(request: Request, key: str, value: str, current: list, **change) -> str:
        """Link that adds or removes one value of a repeated parameter (e.g. lot=), keeping the rest."""
        vals = [v for v in current if v != value] + ([] if value in current else [value])
        items = [(k, v) for k, v in request.query_params.multi_items() if k != key and k not in change and v != ""]
        items += [(key, v) for v in vals] + [(k, v) for k, v in change.items() if v is not None]
        return "?" + urlencode(items)

    def here(request: Request) -> str:
        return request.url.path + (f"?{request.url.query}" if request.url.query else "")

    def page(request: Request, name: str, conn, ctx: dict, status_code: int = 200):
        """Every full page gets the sidebar: counts per category and the scraper's coverage."""
        ctx.setdefault("nav", queries.nav_counts(conn))
        ctx.setdefault("cov", queries.coverage(conn))
        ctx.setdefault("here", here(request))
        ctx.setdefault("qs", lambda **c: qs(request, **c))
        ctx.setdefault("toggle", lambda key, value, current, **c: toggle(request, key, value, current, **c))
        ctx.setdefault("statuses", config.STATUS_SUGGESTIONS)
        return tpl.TemplateResponse(request, name, ctx, status_code=status_code)

    def _preview_row(conn, gkey: int) -> dict | None:
        g = queries.group_summary(conn, gkey)
        if g is None:
            return None
        g["cover"] = queries.covers_for(conn, [g["cover_listing_id"]]).get(g["cover_listing_id"])
        g["loc"] = queries.location(g)
        stored = queries.photos(conn, [a["id"] for a in queries.group_ads(conn, gkey)])
        # the cover first (it is the picture shown in the list), then every other stored photo of the property
        g["photos"] = ([g["cover"]] if g["cover"] else []) + [k for k in stored if k != g["cover"]]
        return g

    @app.get("/", response_class=HTMLResponse)
    def listings(request: Request):
        return _listings(request, mapmode=False)

    @app.get("/map", response_class=HTMLResponse)
    def map_page(request: Request):
        """The same filters, tabs and side preview as the list, drawn on a map (map.js loads /map/points)."""
        return _listings(request, mapmode=True)

    @app.get("/map/points")
    def map_points(request: Request):
        f = queries.Filters.parse(request.query_params)
        f.nopin = None          # a list-only filter (see _listings)
        with db() as conn:
            return JSONResponse(queries.map_points(conn, f))

    def _listings(request: Request, mapmode: bool):
        f = queries.Filters.parse(request.query_params)
        if mapmode:
            f.nopin = None      # "properties without a pin, in this village" is a list the map links to
        sel_key = queries.parse_gkey(request.query_params.get("sel"))
        with db() as conn:
            if "cat" not in request.query_params:
                f.cat = queries.busiest_category(conn)
            res = queries.search(conn, f)
            opts = queries.options(conn, f.cat)
            sel = _preview_row(conn, sel_key) if sel_key else None
            rows = res["rows"]
            return page(request, "listings.html", conn, {
                "f": f, "res": res, "opts": opts, "sorts": queries.SORTS,
                "section": "map" if mapmode else f.cat, "mapmode": mapmode, "base": "/map" if mapmode else "/",
                "exit_choices": queries.EXIT_CHOICES, "lot_choices": queries.LOT_CHOICES,
                "room_choices": queries.ROOM_CHOICES, "page": f.page,
                "pages": min(max(1, -(-res["total"] // config.PAGE_SIZE)), config.MAX_PAGE),
                "now": datetime.now(UTC), "sel": sel, "close_url": qs(request, sel=None),
                "request_panel": request.query_params.get("panel"), "nfilters": active_filter_count(f),
                "nodetail_share": (sum(not r["has_details"] for r in rows) / len(rows)) if rows else 0})

    @app.get("/g/{gkey}/preview", response_class=HTMLResponse)
    def preview(request: Request, gkey: int, back: str = "/"):
        """The list's side panel, loaded by app.js when a row is clicked (the row link is the fallback)."""
        with db() as conn:
            sel = _preview_row(conn, gkey)
        if sel is None:
            raise HTTPException(404)
        return tpl.TemplateResponse(request, "_preview.html", {
            "sel": sel, "here": _safe_next(back), "close_url": _safe_next(back),
            "statuses": config.STATUS_SUGGESTIONS})

    @app.get("/count")
    def count(request: Request):
        """How many properties the drawer's filters match, for its "Arată N proprietăți" button."""
        f = queries.Filters.parse(request.query_params)
        with db() as conn:
            return JSONResponse({"n": queries.count(conn, f)})

    @app.get("/favorite", response_class=HTMLResponse)
    def favorites(request: Request):
        cat = queries._int(request.query_params.get("cat"), 0, queries.CAT_ID_MAX)
        cat = cat if cat in config.SUBCATEGORIES else None
        with db() as conn:
            rows = queries.my_list(conn, cat)
            return page(request, "favorites.html", conn, {"rows": rows, "cat": cat, "section": "fav"})

    def _group_url(gkey: int) -> str:
        return f"/p/{gkey}" if gkey > 0 else f"/a/{-gkey}"

    @app.get("/a/{ad_id}")
    def ad(request: Request, ad_id: int):
        with db() as conn:
            row = conn.execute("SELECT gkey FROM dash_listing WHERE id = %s", (ad_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Anunț necunoscut")
        if row["gkey"] > 0:
            return RedirectResponse(f"/p/{row['gkey']}", status_code=307)
        return _group_page(request, row["gkey"])

    @app.get("/p/{pid}")
    def prop(request: Request, pid: int):
        if pid <= 0:
            raise HTTPException(404)
        return _group_page(request, pid)

    def _group_page(request: Request, gkey: int):
        with db() as conn:
            g = queries.group_summary(conn, gkey)
            if g is None:
                raise HTTPException(404, "Proprietate necunoscută")
            ads = queries.group_ads(conn, gkey)
            ids = [a["id"] for a in ads]
            extra = queries.group_detail_extra(conn, g["id"])
            obs = queries.observations(conn, ids)
            stored = queries.photos(conn, ids)
            photos = [{"src": f"/photo/{k}", "stored": True} for k in stored]
            if not photos and s.photo_fallback_999:
                photos = [{"src": config.PHOTO_999_URL.format(name=n), "stored": False}
                          for n in queries.photo_names_999(conn, g["id"])]
            ovr = queries.overrides(conn, ids)
            ev = queries.link_evidence(conn, ids)
            now = datetime.now(UTC)
            by_ad: dict[int, list] = {}
            for o in obs:
                by_ad.setdefault(o["listing_id"], []).append((o["observed_at"], o["price_eur"]))
            series = [{"name": f"#{a['id']}", "points": by_ad.get(a["id"], []), "end": a["removed_at"] or now}
                      for a in ads[: config.MAX_CHART_SERIES]]
            peer = queries.peer_medians(conn, g)
            chart = charts.line_chart(series, step=True, x_end=now, title="Istoricul prețului",
                                      size=charts.SIDE_SIZE)
            colors = {a["id"]: charts.SERIES[i] for i, a in enumerate(ads[: config.MAX_CHART_SERIES])}
            # A flat line says nothing; the design shows "no price change yet" until an ask moves or a
            # second ad of the property asks a different price.
            price_changed = len({o["price_eur"] for o in obs if o["price_eur"] is not None}) > 1
            return page(request, "property.html", conn, {
                "g": g, "ads": ads, "extra": extra, "obs": obs, "photos": photos, "overrides": ovr, "ev": ev,
                "chart": chart, "colors": colors, "gkey": gkey, "group_url": _group_url(gkey), "peer": peer,
                "price_changed": price_changed, "section": g["subcategory_id"],
                "loc": queries.location(g), "msg": request.query_params.get("msg")})

    def _back(gkey: int, msg: str) -> RedirectResponse:
        return RedirectResponse(f"{_group_url(gkey)}?{urlencode({'msg': msg})}", status_code=303)

    def _group_ids(conn, gkey: int) -> list[int]:
        ids = [a["id"] for a in queries.group_ads(conn, gkey)]
        if not ids:
            raise HTTPException(404)
        return ids

    @app.post("/g/{gkey}/mark")
    def mark(gkey: int, favorite: str = Form(""), status: str = Form(""), note: str = Form(""),
             back: str = Form("")):
        with db() as conn:
            ids = _group_ids(conn, gkey)
            queries.save_mark(conn, ids, favorite == "1", status, note)
        if back:     # the list's preview panel: stay on the list, on this row
            return RedirectResponse(_safe_next(back) + f"#g{gkey}", status_code=303)
        return _back(gkey, "Salvat.")

    @app.post("/g/{gkey}/quick")
    def quick(gkey: int, favorite: str = Form(""), status: str | None = Form(None), back: str = Form("/")):
        with db() as conn:
            ids = _group_ids(conn, gkey)
            queries.quick_mark(conn, gkey, ids,
                               favorite={"1": True, "0": False}.get(favorite), status=status)
        return RedirectResponse(_safe_next(back) + f"#g{gkey}", status_code=303)

    @app.post("/g/{gkey}/split/{ad_id}")
    def split(gkey: int, ad_id: int):
        with db() as conn:
            ids = _group_ids(conn, gkey)
            if ad_id not in ids or len(ids) < 2:
                raise HTTPException(400)
            queries.split_ad(conn, ad_id, ids)
        return _back(gkey, f"Anunțul #{ad_id} va fi separat la următoarea rulare a scraperului.")

    @app.post("/g/{gkey}/merge")
    def merge(gkey: int, other: str = Form("")):
        other_id = queries.parse_ad_ref(other)
        with db() as conn:
            ids = _group_ids(conn, gkey)
            if other_id is None or other_id in ids:
                return _back(gkey, "Introdu ID-ul sau linkul altui anunț 999.md.")
            try:
                queries.merge_ads(conn, ids[0], other_id)
            except LookupError:
                return _back(gkey, f"Anunțul #{other_id} nu e în baza de date.")
            except queries.NotGroupable:
                return _back(gkey, f"Anunțul #{other_id} nu are încă detalii sau e în afara razei; "
                                   "scraperul nu îl poate grupa. Încearcă după ce îi descarcă detaliile.")
        return _back(gkey, f"Unit cu #{other_id} la următoarea rulare a scraperului.")

    @app.post("/g/{gkey}/override/{a}/{b}/delete")
    def unoverride(gkey: int, a: int, b: int):
        with db() as conn:
            _group_ids(conn, gkey)
            queries.delete_override(conn, a, b)
        return _back(gkey, "Corecția a fost ștearsă.")

    @app.get("/trends", response_class=HTMLResponse)
    def trends(request: Request):
        f = queries.Filters.parse(request.query_params)
        metric = request.query_params.get("metric")
        metric = metric if metric in ("unit", "price", "n") else "unit"
        show_all = request.query_params.get("all") == "1"
        with db() as conn:
            if "cat" not in request.query_params:
                f.cat = queries.busiest_category(conn)
            picked = len(f.region) + len(f.locality) + len(f.sector)
            series = queries.trend_series(f)
            data = queries.trend(conn, f.cat, series, f.lots)
            whole = queries.trend(conn, f.cat, [("all", "true", [])], f.lots)["all"]
            table = queries.locality_table(conn, f.cat, f.lots)
            opts = {"tree": queries.location_tree(conn, f.cat)}
            unit = "ar" if f.cat == config.LAND else "m²"
            key = {"unit": "median_unit", "price": "median_eur", "n": "n"}[metric]
            fmt = {"unit": lambda v: f"{v:,.0f}".replace(",", " "), "price": charts.eur,
                   "n": lambda v: f"{v:,.0f}".replace(",", " ")}[metric]
            lines = [{"name": k, "points": [(r["month"], r[key]) for r in rows if r["n"] >= config.TREND_MIN_SAMPLE]}
                     for k, rows in data.items()]
            month_ro = lambda t: MONTHS_RO[t.month - 1][:3] + "." + (f" {t.year}" if t.month == 1 else "")
            # Chips for what is compared now, each with a link that drops it (the rest stay).
            picked_series = []
            qp = request.query_params
            for idx, (label, _sql, _p) in enumerate(series if picked else []):
                kind, val = (("region", f.region[idx]) if idx < len(f.region) else
                             ("locality", f.locality[idx - len(f.region)])
                             if idx < len(f.region) + len(f.locality) else
                             ("sector", f.sector[idx - len(f.region) - len(f.locality)]))
                items = [(k, v) for k, v in qp.multi_items() if not (k == kind and v == val)]
                picked_series.append({"label": label, "color": charts.SERIES[idx], "dash": charts.DASHES[idx],
                                      "remove": "?" + urlencode(items)})
            ranked = [t for t in table if t["med_unit"] and t["n"] >= config.TREND_MIN_SAMPLE]
            bars = sorted(ranked[: config.TREND_TOP_LOCALITIES], key=lambda t: -t["med_unit"])
            return page(request, "trends.html", conn, {
                "f": f, "cat": f.cat, "opts": opts, "data": data, "unit": unit, "metric": metric,
                "table": table if show_all else table[: config.TREND_TOP_LOCALITIES], "show_all": show_all,
                "table_more": len(table) > config.TREND_TOP_LOCALITIES, "top_n": config.TREND_TOP_LOCALITIES,
                "kpi": whole[-1] if whole else None, "bars": bars,
                # months that can carry a point: below TREND_MIN_SAMPLE a month's median is not drawn
                "months": sum(r["n"] >= config.TREND_MIN_SAMPLE for r in whole),
                "picked": picked, "dropped": max(0, picked - config.TREND_MAX_SERIES),
                "picked_series": picked_series, "section": "trends",
                "chart": charts.line_chart(lines, x_label=month_ro, fmt=fmt, end_labels=True,
                                           title="Evoluția prețului median"),
                "min_n": config.TREND_MIN_SAMPLE, "max_series": config.TREND_MAX_SERIES,
                "tree_cascade": False, "lot_choices": queries.LOT_CHOICES,
                "tree_title": f"Compară (bifează până la {config.TREND_MAX_SERIES})"})

    store = {}

    def _s3():
        if "c" not in store:   # one client per process, created on first photo
            from tracker.config import Settings as TS
            from tracker.images import Storage
            store["c"] = Storage(TS())
        return store["c"]

    @app.get("/photo/{key:path}")
    def photo(key: str):
        if not PHOTO_KEY_RE.match(key):
            raise HTTPException(404)
        cache = {"Cache-Control": f"private, max-age={config.PHOTO_CACHE_S}, immutable"}
        if s.image_storage == "s3":
            if s.photo_public_base_url:
                return RedirectResponse(f"{s.photo_public_base_url}/{key}", status_code=302)
            # Private bucket (R2): read it with the scraper's credentials and pass it through.
            try:
                data = _s3().get(key)
            except Exception as e:   # NoSuchKey, auth, network: no photo rather than a 500 page
                if "NoSuchKey" not in type(e).__name__ + str(e):
                    log.warning("photo %s: %s", key, e)
                raise HTTPException(404) from None
            return Response(data, media_type="image/webp", headers=cache)
        path = Path(s.image_local_dir) / key
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/webp", headers=cache)

    @app.get("/healthz")
    def healthz():
        with db() as conn:
            conn.execute("SELECT 1 FROM dash_group LIMIT 1")
        return {"ok": True}

    return app
