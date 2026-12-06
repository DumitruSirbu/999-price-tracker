"""End-to-end against a real Postgres with a fake 999.md. Runs only if TEST_DATABASE_URL is set."""
import copy
import io
import os
from datetime import UTC

import pytest
from PIL import Image, ImageDraw

from tests.fixtures import ADVERT, SEARCH_AD
from tracker import db
from tracker.config import Settings
from tracker.dedup import run_dedup
from tracker.details import fetch_details, fill_locality_centroids
from tracker.images import fetch_images
from tracker.sweep import sweep

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


def _img(seed: int) -> bytes:
    im = Image.new("RGB", (400, 300), (seed * 40 % 255, 120, 200))
    d = ImageDraw.Draw(im)
    for k in range(6):
        x = seed * 37 % 300 + k * 10
        d.rectangle([x, k * 40, x + 60, k * 40 + 30], fill=(k * 40, seed * 70 % 255, 50))
    b = io.BytesIO(); im.save(b, "JPEG", quality=90); return b.getvalue()


class Fake:
    """Ads 1 and 2: same flat reposted with the same photos. Ad 3: a different flat."""
    def __init__(self):
        self.prices = {"1": 70000, "2": 69000, "3": 90000}
        self.api = type("P", (), {"count": 0})(); self.img = type("P", (), {"count": 0})()

    def graphql(self, q, v=None, lang="ro"):
        self.api.count += 1
        if "getMainCurrenciesRates" in q:
            return {"getMainCurrenciesRates": {"mainCurrenciesRates": [
                {"key": "RATES_MAIN_CURRENCY_MDL", "ratios": [{"key": "RATES_MAIN_CURRENCY_EUR", "value": 0.05}]}]}}
        if "searchAds" in q:
            ads = []
            if v["input"]["subCategoryId"] == 1404:
                for i, p in self.prices.items():
                    a = copy.deepcopy(SEARCH_AD); a["id"] = i; a["price"]["value"]["value"] = p; ads.append(a)
            return {"searchAds": {"count": len(ads), "ads": ads}}
        i = v["id"]
        if i not in self.prices:
            return {"advert": None}
        a = copy.deepcopy(ADVERT); a["id"] = i
        a["groups"][2]["controls"][0]["feature"]["value"]["value"] = self.prices[i]
        a["groups"][5]["controls"][0]["feature"]["value"] = ["p1.jpg", "p2.jpg"] if i in "12" else ["p3.jpg", "p4.jpg"]
        if i == "3":
            a["groups"][1]["controls"][4]["feature"]["value"]["translated"] = "8"
            a["owner"]["id"] = "other"
        return {"advert": a}

    def image(self, name):
        self.img.count += 1
        return _img(int(name[1]))


def test_pipeline(monkeypatch):
    monkeypatch.setenv("IMAGE_LOCAL_DIR", "/tmp/tracker-test-images")
    s = Settings()
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        f = Fake()
        assert sweep(conn, f)["new"] == 3
        assert fetch_details(conn, f, "salt", 100)["fetched"] == 3
        fill_locality_centroids(conn)
        im = fetch_images(conn, f, s, 100)
        assert im["downloaded"] == 4 and im["reused"] == 2
        assert run_dedup(conn)["properties_multi"] == 1
        props = conn.execute("SELECT id, property_id FROM listing ORDER BY id").fetchall()
        assert props[0]["property_id"] == props[1]["property_id"] != props[2]["property_id"]

        # Day 2: price drop on ad 1, ad 3 disappears.
        f.prices["1"] = 65000; del f.prices["3"]
        st = sweep(conn, f)
        assert st["price"] == 1 and st["missing"] == 1
        assert fetch_details(conn, f, "salt", 100)["removed"] == 1
        hist = conn.execute("SELECT price FROM price_observation WHERE listing_id=1 ORDER BY observed_at").fetchall()
        assert [float(h["price"]) for h in hist] == [70000, 65000]
        assert conn.execute("SELECT removed_at FROM listing WHERE id=3").fetchone()["removed_at"] is not None
        before = {r["id"]: r["property_id"] for r in conn.execute("SELECT id, property_id FROM listing")}
        run_dedup(conn)
        after = {r["id"]: r["property_id"] for r in conn.execute("SELECT id, property_id FROM listing")}
        assert before == after
        assert conn.execute("SELECT count(*) AS n FROM locality_month_stats").fetchone()["n"] >= 1


def test_scope_filter(monkeypatch):
    """Ads in villages beyond 25+3 km are never stored; a pin beyond 25 km marks an ad out of scope."""
    from tracker import config as cfg
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        f = Fake()
        far = copy.deepcopy(SEARCH_AD); far["id"] = "9"; far["city"]["value"]["translated"] = "Bulboaca"
        far["region"]["value"]["translated"] = "Anenii Noi"
        orig = f.graphql
        def g(q, v=None, lang="ro"):
            r = orig(q, v, lang)
            if "searchAds" in q and v["input"]["subCategoryId"] == 1404:
                r["searchAds"]["ads"].append(far); r["searchAds"]["count"] += 1
            return r
        f.graphql = g
        st = sweep(conn, f)
        assert st["outside"] == 1 and st["new"] == 3
        assert conn.execute("SELECT count(*) AS n FROM listing WHERE id=9").fetchone()["n"] == 0
        # pin of ad 3 beyond the radius -> out of scope after details
        monkeypatch.setattr(cfg, "RADIUS_KM", 3.0)
        fetch_details(conn, f, "salt", 100)
        assert conn.execute("SELECT count(*) AS n FROM listing WHERE in_scope IS FALSE").fetchone()["n"] == 3


def test_never_merge_override_splits_existing_property():
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        f = Fake()
        sweep(conn, f); fetch_details(conn, f, "salt", 100)
        fetch_images(conn, f, Settings(), 100); run_dedup(conn)
        p1, p2 = (conn.execute("SELECT property_id FROM listing WHERE id=%s", (i,)).fetchone()["property_id"] for i in (1, 2))
        assert p1 == p2
        conn.execute("INSERT INTO user_mark (property_id, favorite) VALUES (%s, true)", (p1,))
        conn.execute("INSERT INTO match_override (listing_a, listing_b, same) VALUES (1, 2, false)"); conn.commit()
        st = run_dedup(conn)
        q1, q2 = (conn.execute("SELECT property_id FROM listing WHERE id=%s", (i,)).fetchone()["property_id"] for i in (1, 2))
        assert q1 != q2 and p1 in (q1, q2) and st["split"] == 1
        # the scraper never touches dashboard-owned rows
        assert conn.execute("SELECT property_id FROM user_mark").fetchone()["property_id"] == p1


def test_pin_wins_over_village_and_backfill(monkeypatch):
    from tracker.sweep import backfill_scope
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        f = Fake()
        sweep(conn, f); fetch_details(conn, f, "salt", 100)   # pins ~4 km -> in scope
        # Village says far away, but the pin said inside: must stay in scope.
        far = copy.deepcopy(SEARCH_AD); far["id"] = "1"; far["city"]["value"]["translated"] = "Bulboaca"
        from datetime import datetime

        from tracker.normalize import normalize_search_ad
        from tracker.sweep import upsert_seen
        assert upsert_seen(conn, 1404, normalize_search_ad(far), datetime.now(UTC)) != "outside"
        assert conn.execute("SELECT in_scope FROM listing WHERE id=1").fetchone()["in_scope"] is True
        # Rows from before scope existed get backfilled from their pin.
        conn.execute("UPDATE listing SET in_scope=NULL"); conn.commit()
        assert backfill_scope(conn) == 3
        assert conn.execute("SELECT count(*) AS n FROM listing WHERE in_scope").fetchone()["n"] == 3
