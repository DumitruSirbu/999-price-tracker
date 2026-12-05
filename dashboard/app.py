"""FastAPI app: listings, property page, trends. Server-rendered; the only writes are marks and match fixes."""
from __future__ import annotations

import base64
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import charts, config, queries
from .config import Settings
from .db import connect

HERE = Path(__file__).parent
PHOTO_KEY_RE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{64}\.webp$")   # the scraper's storage_key shape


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
    tpl.env.globals.update(SUBCATEGORIES=config.SUBCATEGORIES, AD_URL=config.AD_URL, LAND=config.LAND)
    expected = "Basic " + base64.b64encode(f"{s.user}:{s.password}".encode()).decode()

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not secrets.compare_digest(request.headers.get("authorization", "").encode(), expected.encode()):
            return Response("Autentificare necesară", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="999 tracker"'})
        if request.method == "POST":
            # Browsers resend Basic credentials to any page that POSTs here; refuse cross-site form posts.
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
                return Response("Cross-site request refused", status_code=403)
        return await call_next(request)

    def db():
        return connect(s.database_url)

    def qs(request: Request, **change) -> str:
        items = [(k, v) for k, v in request.query_params.multi_items() if k not in change]
        items += [(k, v) for k, v in change.items() if v is not None]
        return "?" + urlencode(items)

    @app.get("/", response_class=HTMLResponse)
    def listings(request: Request):
        f = queries.Filters.parse(request.query_params)
        with db() as conn:
            res = queries.search(conn, f)
            opts = queries.options(conn, f.cat)
            cov = queries.coverage(conn)
        pages = max(1, -(-res["total"] // config.PAGE_SIZE))
        return tpl.TemplateResponse(request, "listings.html", {
            "f": f, "res": res, "opts": opts, "cov": cov, "sorts": queries.SORTS,
            "room_choices": queries.ROOM_CHOICES, "page": f.page, "pages": min(pages, config.MAX_PAGE),
            "qs": lambda **c: qs(request, **c), "now": datetime.now(timezone.utc)})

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
            photos = queries.photos(conn, ids)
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
        qp = request.query_params
        cat = queries._int(qp.get("cat"), 0, queries.CAT_ID_MAX)
        cat = cat if cat in config.SUBCATEGORIES else 1404
        locs = [x for x in qp.getlist("locality") if x][: config.TREND_MAX_LOCALITIES]
        with db() as conn:
            data = queries.trend(conn, cat, locs)
            table = queries.locality_table(conn, cat)
        unit = "ar" if cat == config.LAND else "m²"
        mk = lambda key: [{"name": k or "Toate localitățile",
                           "points": [(r["month"], r[key]) for r in rows
                                      if r["n"] >= config.TREND_MIN_SAMPLE]} for k, rows in data.items()]
        mlabel = lambda t: t.strftime("%m.%Y")
        return tpl.TemplateResponse(request, "trends.html", {
            "cat": cat, "locs": locs, "data": data, "table": table, "unit": unit,
            "chart_price": charts.line_chart(mk("median_eur"), x_label=mlabel, title="Preț median"),
            "chart_unit": charts.line_chart(mk("median_unit"), x_label=mlabel, title=f"€/{unit} median"),
            "min_n": config.TREND_MIN_SAMPLE, "max_locs": config.TREND_MAX_LOCALITIES,
            "series_colors": charts.SERIES})

    @app.get("/photo/{key:path}")
    def photo(key: str):
        if not PHOTO_KEY_RE.match(key):
            raise HTTPException(404)
        if s.image_storage == "s3":
            if not s.photo_public_base_url:
                raise HTTPException(404, "PHOTO_PUBLIC_BASE_URL not set")
            return RedirectResponse(f"{s.photo_public_base_url}/{key}", status_code=302)
        path = Path(s.image_local_dir) / key
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/webp",
                            headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/healthz")
    def healthz():
        with db() as conn:
            conn.execute("SELECT 1 FROM dash_group LIMIT 1")
        return {"ok": True}

    return app
