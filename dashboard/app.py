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
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import charts, config, queries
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
    return f"{float(v):,.{digits}f}".replace(",", " ")


def _fmt_date(v):
    return v.strftime("%d.%m.%Y") if v else "–"


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings()
    if not s.password:
        # Fail closed: the same compose file runs on a VPS, where an open dashboard would leak notes and marks.
        raise SystemExit("DASHBOARD_PASSWORD is not set. Put it in .env (any long random string).")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    tpl = Jinja2Templates(directory=HERE / "templates")
    tpl.env.filters.update(eur=charts.eur, num=_fmt_num, date=_fmt_date)
    # Cache-busting: the browser keeps style.css; a new version must get a new URL or new pages render unstyled.
    static_v = hashlib.sha256((HERE / "static" / "style.css").read_bytes()).hexdigest()[:10]
    tpl.env.globals.update(SUBCATEGORIES=config.SUBCATEGORIES, AD_URL=config.AD_URL, LAND=config.LAND,
                           CONFIDENCE_RO=queries.CONFIDENCE_RO,
                           STATIC_V=static_v)
    expected = "Basic " + base64.b64encode(f"{s.user}:{s.password}".encode()).decode()
    # Session cookies are signed with a key derived from the password: changing DASHBOARD_PASSWORD logs
    # everyone out. Cookie value = "<expiry unix s>.<hmac>".
    key = hashlib.sha256(b"dash-session:" + s.password.encode()).digest()

    def _sign(exp: int) -> str:
        return f"{exp}." + hmac.new(key, str(exp).encode(), hashlib.sha256).hexdigest()

    def _valid_cookie(v: str | None) -> bool:
        if not v or "." not in v:
            return False
        exp, _, _sig = v.partition(".")
        if not exp.isdigit() or int(exp) < time.time():
            return False
        return hmac.compare_digest(v, _sign(int(exp)))

    def _authed(request: Request) -> bool:
        if _valid_cookie(request.cookies.get(COOKIE)):
            return True
        # Basic auth still accepted, for curl and scripts.
        return secrets.compare_digest(request.headers.get("authorization", "").encode(), expected.encode())

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method == "POST":
            # Refuse cross-site form posts (the cookie is SameSite=Lax too; this also covers Basic auth).
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
                return PlainTextResponse("Cerere refuzată (alt site).", status_code=403)
        if not request.url.path.startswith(PUBLIC_PATHS) and not _authed(request):
            if request.method == "GET":
                nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
                return RedirectResponse("/login?" + urlencode({"next": nxt}), status_code=303)
            return PlainTextResponse("Autentificare necesară.", status_code=401)
        return await call_next(request)

    def _safe_next(n: str | None) -> str:
        # only same-site paths: "/x" yes, "//evil.com" or "https://..." no
        return n if n and n.startswith("/") and not n.startswith("//") and "\\" not in n else "/"

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request, next: str = "/"):
        return tpl.TemplateResponse(request, "login.html", {"next": _safe_next(next), "error": None})

    @app.post("/login")
    async def login(request: Request, user: str = Form(""), password: str = Form(""), next: str = Form("/")):
        ok = secrets.compare_digest(user.encode(), s.user.encode()) & secrets.compare_digest(
            password.encode(), s.password.encode())
        if not ok:
            await asyncio.sleep(config.LOGIN_FAIL_DELAY_S)
            return tpl.TemplateResponse(request, "login.html", {"next": _safe_next(next),
                                        "error": "Utilizator sau parolă greșită."}, status_code=401)
        r = RedirectResponse(_safe_next(next), status_code=303)
        r.set_cookie(COOKIE, _sign(int(time.time()) + config.SESSION_DAYS * 86400),
                     max_age=config.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                     secure=request.url.scheme == "https")
        return r

    @app.post("/logout")
    def logout():
        r = RedirectResponse("/login", status_code=303)
        r.delete_cookie(COOKIE)
        return r

    def db():
        return connect(s.database_url)

    def qs(request: Request, **change) -> str:
        items = [(k, v) for k, v in request.query_params.multi_items() if k not in change and v != ""]
        items += [(k, v) for k, v in change.items() if v is not None]
        return "?" + urlencode(items)

    @app.get("/", response_class=HTMLResponse)
    def listings(request: Request):
        f = queries.Filters.parse(request.query_params)
        with db() as conn:
            if "cat" not in request.query_params:
                f.cat = queries.busiest_category(conn)
            res = queries.search(conn, f)
            opts = queries.options(conn, f.cat)
            cov = queries.coverage(conn)
        pages = max(1, -(-res["total"] // config.PAGE_SIZE))
        return tpl.TemplateResponse(request, "listings.html", {
            "f": f, "res": res, "opts": opts, "cov": cov, "sorts": queries.SORTS,
            "exit_choices": queries.EXIT_CHOICES, "lot_choices": queries.LOT_CHOICES,
            "room_choices": queries.ROOM_CHOICES, "page": f.page, "pages": min(pages, config.MAX_PAGE),
            "qs": lambda **c: qs(request, **c), "now": datetime.now(timezone.utc),
            "here": request.url.path + (f"?{request.url.query}" if request.url.query else ""),
            "statuses": config.STATUS_SUGGESTIONS})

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
        now = datetime.now(timezone.utc)
        by_ad = {}
        for o in obs:
            by_ad.setdefault(o["listing_id"], []).append((o["observed_at"], o["price_eur"]))
        series = [{"name": f"#{a['id']}", "points": by_ad.get(a["id"], []), "end": a["removed_at"] or now}
                  for a in ads[: config.MAX_CHART_SERIES]]
        chart = charts.line_chart(series, step=True, x_end=now, title="Istoricul prețului")
        colors = {a["id"]: charts.SERIES[i] for i, a in enumerate(ads[: config.MAX_CHART_SERIES])}
        return tpl.TemplateResponse(request, "property.html", {
            "g": g, "ads": ads, "extra": extra, "obs": obs, "photos": photos, "overrides": ovr, "ev": ev,
            "chart": chart, "colors": colors, "gkey": gkey, "group_url": _group_url(gkey),
            "statuses": config.STATUS_SUGGESTIONS, "msg": request.query_params.get("msg")})

    def _back(gkey: int, msg: str) -> RedirectResponse:
        return RedirectResponse(f"{_group_url(gkey)}?{urlencode({'msg': msg})}", status_code=303)

    def _group_ids(conn, gkey: int) -> list[int]:
        ids = [a["id"] for a in queries.group_ads(conn, gkey)]
        if not ids:
            raise HTTPException(404)
        return ids

    @app.post("/g/{gkey}/mark")
    def mark(gkey: int, favorite: str = Form(""), status: str = Form(""), note: str = Form("")):
        with db() as conn:
            ids = _group_ids(conn, gkey)
            queries.save_mark(conn, ids, favorite == "1", status, note)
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
        with db() as conn:
            if "cat" not in request.query_params:
                f.cat = queries.busiest_category(conn)
            picked = len(f.region) + len(f.locality) + len(f.sector)
            series = queries.trend_series(f)
            data = queries.trend(conn, f.cat, series, f.lots)
            table = queries.locality_table(conn, f.cat, f.lots)
            opts = {"tree": queries.location_tree(conn, f.cat)}
        unit = "ar" if f.cat == config.LAND else "m²"
        mk = lambda key: [{"name": k, "points": [(r["month"], r[key]) for r in rows
                                                  if r["n"] >= config.TREND_MIN_SAMPLE]} for k, rows in data.items()]
        mlabel = lambda t: t.strftime("%m.%Y")
        return tpl.TemplateResponse(request, "trends.html", {
            "f": f, "cat": f.cat, "opts": opts, "data": data, "table": table, "unit": unit,
            "picked": picked, "dropped": max(0, picked - config.TREND_MAX_SERIES),
            "chart_price": charts.line_chart(mk("median_eur"), x_label=mlabel, title="Preț median"),
            "chart_unit": charts.line_chart(mk("median_unit"), x_label=mlabel, title=f"€/{unit} median"),
            "min_n": config.TREND_MIN_SAMPLE, "max_series": config.TREND_MAX_SERIES,
            "series_colors": charts.SERIES, "tree_cascade": False, "lot_choices": queries.LOT_CHOICES,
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
                raise HTTPException(404)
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
