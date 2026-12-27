"""Dashboard tests. Pure-Python parts always run; database parts need TEST_DATABASE_URL (drops the schema!)."""
import os
import re
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from starlette.datastructures import QueryParams

from dashboard import queries
from dashboard.queries import Filters

URL = os.getenv("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
NOW = datetime.now(UTC)


# ---------- pure ----------

def test_filters_drop_malformed_values():
    f = Filters.parse(QueryParams("cat=9999&price_min=abc&price_max=80 000&rooms=2&rooms=7&rooms=4%2B"
                                  "&sort=evil;drop&page=-3&drop_min=500"))
    assert f.cat == 1404 and f.price_min is None and f.price_max == 80000
    assert f.rooms == ["2", "4+"] and f.sort == "new" and f.page == 1 and f.drop_min_pct is None


def test_defaults_list_view_and_undecided_shown():
    f = Filters.parse(QueryParams(""))
    assert f.view == "list" and f.include_undecided
    assert Filters.parse(QueryParams("view=cards")).view == "cards"


def test_detail_only_filters_are_flagged():
    assert not Filters.parse(QueryParams("price_max=1000&locality=Bubuieci")).uses_details()
    assert Filters.parse(QueryParams("rooms=2")).uses_details()
    assert Filters.parse(QueryParams("area_min=40")).uses_details()


def test_sort_and_columns_never_come_from_input():
    for f in (Filters.parse(QueryParams("sort=price_asc")),):
        assert queries.SORTS[f.sort][1].startswith("price_eur")
    sql = " ".join(p[0] for p in Filters.parse(QueryParams("q=x'; drop table listing;--&locality=a'b")).where())
    assert "drop table" not in sql and "a'b" not in sql


def test_location_filter_is_an_or_across_tree_levels():
    w = Filters.parse(QueryParams("region=Ialoveni&locality=Chișinău mun.::Durlești&sector=Botanica")).where()
    loc = next(p for p in w if "region = ANY" in p[0])
    assert " OR " in loc[0] and loc[2] is False            # raion/locality known from the sweep
    assert ["Chișinău mun.::Durlești"] in loc[1]
    only_sector = next(p for p in Filters.parse(QueryParams("sector=Botanica")).where() if "sector" in p[0])
    assert only_sector[2] is True                          # sector alone needs details


def test_trend_series_one_line_per_checked_box():
    f = Filters.parse(QueryParams("region=Ialoveni&locality=Chișinău mun.::Durlești&sector=Botanica&sector=Centru"))
    labels = [x[0] for x in queries.trend_series(f)]
    assert labels == ["Ialoveni", "Durlești", "Botanica"]          # capped at TREND_MAX_SERIES
    assert queries.trend_series(Filters.parse(QueryParams("")))[0][0] == "Toate localitățile"


def test_land_purpose_defaults_to_construction():
    assert Filters.parse(QueryParams("cat=1407")).lots == ["constructii"]            # bare link: Dima's default
    assert Filters.parse(QueryParams("cat=1407&lot_set=1")).lots == []               # form, all unchecked = all
    assert Filters.parse(QueryParams("cat=1407&lot=agricol&lot=unknown&lot=evil")).lots == ["agricol", "unknown"]
    assert Filters.parse(QueryParams("cat=1404&lot=agricol")).lots == []             # only land has a purpose
    f = Filters.parse(QueryParams(""))
    f.cat = 1407                                                                     # busiest-category switch
    assert f.lots == ["constructii"]


def test_parse_ad_ref():
    assert queries.parse_ad_ref("https://999.md/ro/98765432") == 98765432
    assert queries.parse_ad_ref("98765432") == 98765432
    assert queries.parse_ad_ref("hello") is None


# ---------- database ----------

def _listing(conn, id, price, *, prop=None, sub=1404, rooms=2, area=50, details=True, first_seen=None,
             removed=None, locality="Chișinău", in_scope=True, obs=None, title=None):
    first_seen = first_seen or NOW - timedelta(days=10)
    conn.execute(
        """INSERT INTO listing (id, subcategory_id, offer_type_id, title, rooms, area_m2, land_area_ar, floor,
               floors_total, locality, region, price, currency, price_eur, first_seen_at, last_seen_at,
               detail_fetched_at, removed_at, property_id, in_scope, state)
           VALUES (%s,%s,776,%s,%s,%s,%s,3,9,%s,'Chișinău mun.',%s,'EUR',%s,%s,%s,%s,%s,%s,%s,'AD_STATE_PUBLIC')""",
        (id, sub, title or ("10 ari, teren pentru construcții" if sub == 1407 else f"ad {id}"), rooms if details else None, area if details else None,
         10 if sub == 1407 else None, locality, price, price, first_seen, removed or NOW,
         NOW if details else None, removed, prop, in_scope))
    for t, p in (obs or [(first_seen, price)]):
        conn.execute("INSERT INTO price_observation (listing_id, observed_at, price, currency, price_eur, source) "
                     "VALUES (%s,%s,%s,'EUR',%s,'sweep')", (id, t, p, p))


@pytest.fixture
def conn():
    from dashboard import db as ddb
    from tracker import db as tdb
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    with tdb.connect(URL) as c:
        tdb.init_schema(c)
        for pid in (1, 2):
            c.execute("INSERT INTO property (id) VALUES (%s)", (pid,))
        # Property 1: reposted; first ad asked 80k, the repost asks 72k (10% drop).
        _listing(c, 101, 80000, prop=1, removed=NOW - timedelta(days=5), first_seen=NOW - timedelta(days=70))
        _listing(c, 102, 72000, prop=1)
        _listing(c, 103, 50000, prop=2, rooms=1, area=35)
        _listing(c, 104, 60000, details=False)                      # waiting for details
        _listing(c, 105, 30000, details=False, in_scope=False)      # outside 25 km
        _listing(c, 106, 15000, sub=1407, details=True)            # land, 10 ar
        c.commit()
    ddb.init(URL)
    ddb.init(URL)  # idempotent
    with ddb.connect(URL) as c:
        yield c


@needs_db
def test_coverage_total_keeps_gone_ads_in_scope(conn):
    cov = queries.coverage(conn)
    assert cov["ads"] == 4       # 102, 103, 104, 106
    assert cov["total"] == 5     # plus the gone 101; 105 is outside the area


@needs_db
def test_reposts_collapse_into_one_group_with_drop(conn):
    res = queries.search(conn, Filters.parse(QueryParams("strict=1")))
    by = {r["gkey"]: r for r in res["rows"]}
    assert set(by) == {1, 2, -104}          # 105 out of scope, 106 is land
    assert by[1]["id"] == 102 and by[1]["n_ads"] == 2 and by[1]["max_eur"] == 80000
    assert abs(by[1]["drop_frac"] - 0.10) < 1e-9
    assert queries.search(conn, Filters.parse(QueryParams("drop_min=10")))["total"] == 1
    assert queries.search(conn, Filters.parse(QueryParams("")))["total"] == 3   # undecided shown, false stays out


@needs_db
def test_location_tree_and_filter(conn):
    from tracker import db as tdb
    with tdb.connect(URL) as owner:
        owner.execute("UPDATE listing SET locality='Durlești', sector=NULL WHERE id = 103")
        owner.execute("UPDATE listing SET sector='Botanica' WHERE id IN (101, 102)")
        _listing(owner, 107, 40000, locality="Durlești"); owner.execute(
            "UPDATE listing SET region='Ialoveni' WHERE id = 107")   # same village name, other raion
        owner.commit()
    tree = queries.location_tree(conn, 1404)
    assert [r["region"] for r in tree] == ["Chișinău mun.", "Ialoveni"]
    locs = tree[0]["localities"]
    assert [l["locality"] for l in locs] == ["Chișinău", "Durlești"]          # namesake town first
    assert locs[0]["sectors"] == [{"sector": "Botanica", "n": 1}] and tree[0]["n"] == 3
    q = lambda s: {r["gkey"] for r in queries.search(conn, Filters.parse(QueryParams(s)))["rows"]}
    assert q("locality=Chișinău mun.::Durlești") == {2}                       # not Durlești in Ialoveni
    assert q("locality=Durlești") == {2, -107}                                # bare name: any raion
    assert q("region=Ialoveni&sector=Botanica") == {1, -107}                  # OR across levels
    assert q("region=Chișinău mun.") == {1, 2, -104}


@needs_db
def test_new_vs_reposted_properties(conn):
    """Category tracking began with ad 101 (70 days ago). 102 is a repost of 101's flat; 103, 104 are new objects."""
    q = lambda s: {r["gkey"] for r in queries.search(conn, Filters.parse(QueryParams(s)))["rows"]}
    assert q("new_days=30") == {2, -104}                    # property 1 is old stock, reposted, NOT new
    assert q("repost_days=30") == {1}
    assert q("new_days=30&repost_days=30") == {1, 2, -104}
    assert q("new_days=5") == set()                         # all first seen 10 days ago
    from tracker import db as tdb
    with tdb.connect(URL) as owner:
        # 999 says 103 was posted 200 days ago: we only just started seeing it (e.g. a raion added later) -> not new
        owner.execute("UPDATE listing SET posted_at = now() - interval '200 days' WHERE id = 103")
        owner.execute("UPDATE listing SET first_seen_at = now() - interval '1 hour' WHERE id = 104")
        owner.commit()
    assert q("new_days=30") == {-104}
    rows = {r["gkey"]: r for r in queries.search(conn, Filters.parse(QueryParams("")))["rows"]}
    assert rows[-104]["badge"] == "new" and rows[1]["badge"] is None    # repost 10 days ago: past BADGE_DAYS
    assert next(iter(queries.search(conn, Filters.parse(QueryParams("sort=new")))["rows"]))["gkey"] == -104


@needs_db
def test_probably_sold_filter_and_labels(conn):
    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    from tracker import db as tdb
    with tdb.connect(URL) as owner:   # 103 went off 999 20 days ago, 20 days after being posted, never reposted
        owner.execute("""UPDATE listing SET removed_at = now() - interval '20 days',
                             last_seen_at = now() - interval '20 days', posted_at = now() - interval '40 days'
                         WHERE id = 103""")
        owner.commit()
    q = lambda s: {r["gkey"]: r for r in queries.search(conn, Filters.parse(QueryParams(s)))["rows"]}
    sold = q("exit=sold")
    assert set(sold) == {2} and sold[2]["days_on_market"] == 20 and sold[2]["fast_exit"]
    assert sold[2]["exit_confidence"] == "low"              # no photo hashes: a repost could not be matched
    assert set(q("exit=fast")) == {2}
    assert 2 not in q("")                                   # default list: on the market only
    assert q("")[1]["exit_status"] == "active"              # 101 is gone but the property is still listed (102)
    c = TestClient(create_app(Settings(database_url=URL, password="pw", user="u")))
    c.auth = ("u", "pw")
    page = c.get("/?exit=sold").text
    assert "PROBABIL VÂNDUT" in page and "încredere scăzută" in page and ">VÂNDUT<" not in page


@needs_db
def test_baseline_sweep_is_not_new(conn):
    """Everything seen in a category's first sweep (within 24 h of its start) is existing stock."""
    q = lambda s: {r["gkey"] for r in queries.search(conn, Filters.parse(QueryParams(s)))["rows"]}
    from tracker import db as tdb
    with tdb.connect(URL) as owner:   # same first sweep, 2 hours later (first sweeps run for hours)
        _listing(owner, 108, 9000, sub=1407, first_seen=NOW - timedelta(days=10) + timedelta(hours=2)); owner.commit()
    assert q("cat=1407&new_days=3650") == set()


@needs_db
def test_detail_filters_report_hidden_ads(conn):
    res = queries.search(conn, Filters.parse(QueryParams("rooms=2")))
    assert [r["gkey"] for r in res["rows"]] == [1]
    assert res["hidden_no_details"] == 1   # ad 104 could be a 2-room flat; we say so instead of hiding it


@needs_db
def test_land_price_per_ar(conn):
    r = queries.search(conn, Filters.parse(QueryParams("cat=1407")))["rows"][0]
    assert r["eur_per_unit"] == 1500


@needs_db
def test_role_cannot_write_scraper_tables(conn):
    for sql in ("UPDATE listing SET price=1", "DELETE FROM price_observation", "INSERT INTO property DEFAULT VALUES",
                "UPDATE property_link SET score=0", "DELETE FROM photo"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql)
        conn.rollback()


@needs_db
def test_marks_and_overrides(conn):
    queries.save_mark(conn, [101, 102], True, "de văzut", "sună vineri")
    queries.save_mark(conn, [104], True, None, None)
    queries.save_mark(conn, [101, 102], True, "sunat", "")          # upsert, not new rows
    assert conn.execute("SELECT count(*) AS n FROM user_mark").fetchone()["n"] == 3
    favs = queries.search(conn, Filters.parse(QueryParams("fav=1")))["rows"]
    assert {r["gkey"] for r in favs} == {1, -104}
    assert next(r for r in favs if r["gkey"] == 1)["mark_status"] == "sunat"
    assert queries.split_ad(conn, 101, [101, 102]) == 1
    queries.merge_ads(conn, 103, 102)
    with pytest.raises(LookupError):
        queries.merge_ads(conn, 103, 999999)
    with pytest.raises(queries.NotGroupable):      # no details yet: dedup would ignore the override
        queries.merge_ads(conn, 103, 104)
    rows = conn.execute("SELECT listing_a, listing_b, same FROM match_override ORDER BY 1, 2").fetchall()
    assert [(r["listing_a"], r["listing_b"], r["same"]) for r in rows] == [(101, 102, False), (102, 103, True)]


@needs_db
def test_mark_survives_dedup_renumbering(conn):
    """Dedup may move ads to another property id; the mark must stay visible on the new group."""
    queries.save_mark(conn, [103], True, "de văzut", "")
    from tracker import db as tdb
    with tdb.connect(URL) as owner:          # simulate run_dedup merging property 2 into property 1
        owner.execute("UPDATE listing SET property_id = 1 WHERE id = 103"); owner.commit()
    g = queries.group_summary(conn, 1)
    assert g["favorite"] and g["mark_status"] == "de văzut"


@needs_db
def test_out_of_scope_ads_do_not_keep_a_group_active(conn):
    from tracker import db as tdb
    with tdb.connect(URL) as owner:          # 101 is removed; pretend 102 left the radius (never refreshed again)
        owner.execute("UPDATE listing SET in_scope = false WHERE id = 102"); owner.commit()
    assert queries.group_summary(conn, 1)["n_active"] == 0
    assert 1 not in {r["gkey"] for r in queries.search(conn, Filters.parse(QueryParams("")))["rows"]}


@needs_db
def test_trend_counts_unchanged_asks_every_month(conn):
    # Ad 101 was seen ~70 days ago with no price change after; it must still count in the following month,
    # which locality_month_stats (built from price changes only) would miss.
    rows = conn.execute("SELECT month FROM dash_group_month WHERE gkey = 1 ORDER BY month").fetchall()
    months = [r["month"] for r in rows]
    assert len(months) == len(set(months)) >= 3   # one row per month, each month on market


@needs_db
def test_app_pages_auth_and_csrf(conn, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    app = create_app(Settings(database_url=URL, password="pw", user="u", image_local_dir=str(tmp_path)))
    c = TestClient(app)
    r = c.get("/?cat=1407", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=%2F%3Fcat%3D1407"
    assert c.get("/", auth=("u", "wrong"), follow_redirects=False).status_code == 303
    assert c.post("/g/1/mark", data={"favorite": "1"}).status_code == 401
    c.auth = ("u", "pw")
    for path in ("/", "/?cat=1407", "/?rooms=2&sort=drop", "/p/1", "/trends", "/trends?cat=1404&locality=Chișinău",
                 "/trends?cat=1404&region=Chișinău mun.&locality=Chișinău mun.::Chișinău"):
        r = c.get(path)
        assert r.status_code == 200, path
    assert "ascunse" in c.get("/?rooms=2").text
    tr = c.get("/trends?cat=1404&region=Chișinău mun.").text
    assert 'data-cascade="0"' in tr and "Compară" in tr     # trends reuse the tree, without parent->child ticks
    land_only = c.get("/")                      # no cat given: opens the busiest category, in list view
    assert '<table class="list">' in land_only.text
    assert c.get("/a/101", follow_redirects=False).headers["location"] == "/p/1"
    assert c.get("/a/104").status_code == 200
    assert c.get("/photo/../../etc/passwd").status_code == 404
    assert c.post("/g/1/mark", data={"favorite": "1"}, headers={"origin": "https://evil.example"}).status_code == 403
    r = c.post("/g/1/mark", data={"favorite": "1", "status": "de văzut"}, follow_redirects=False)
    assert r.status_code == 303
    assert "de văzut" in c.get("/p/1").text


@needs_db
def test_login_form_sessions(conn):
    from fastapi.testclient import TestClient

    from dashboard.app import COOKIE, create_app
    from dashboard.config import Settings
    c = TestClient(create_app(Settings(database_url=URL, password="pw", user="u")))
    page = c.get("/login")
    assert page.status_code == 200 and "charset=utf-8" in page.headers["content-type"] and "Parolă" in page.text
    bad = c.post("/login", data={"user": "u", "password": "nope", "next": "/trends"}, follow_redirects=False)
    assert bad.status_code == 401 and COOKIE not in bad.cookies
    for evil in ("//evil.example/x", "https://evil.example", "/\\evil.example"):
        r = c.post("/login", data={"user": "u", "password": "pw", "next": evil}, follow_redirects=False)
        assert r.headers["location"] == "/", evil
    r = c.post("/login", data={"user": "u", "password": "pw", "next": "/trends"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/trends"
    assert c.get("/trends").status_code == 200                       # the session cookie is enough
    exp, _, sig = c.cookies[COOKIE].partition(".")
    for forged in (f"{int(exp) + 999}.{sig}", f"{exp}.{'0' * len(sig)}", "1.abc", ""):
        c.cookies.set(COOKIE, forged)
        assert c.get("/trends", follow_redirects=False).status_code == 303, forged
    c.cookies.set(COOKIE, f"{exp}.{sig}")
    assert c.post("/logout", follow_redirects=False).status_code == 303


@needs_db
def test_undecided_hint_counts_hidden_ads(conn):
    from tracker import db as tdb
    with tdb.connect(URL) as owner:          # rows stored before the scraper had a scope check
        owner.execute("UPDATE listing SET in_scope = NULL WHERE id IN (102, 103)"); owner.commit()
    res = queries.search(conn, Filters.parse(QueryParams("strict=1")))
    assert res["undecided"] == 2 and res["total"] == 1          # 2 groups hidden, the page says so
    res = queries.search(conn, Filters.parse(QueryParams("")))   # default: nothing hidden for scope
    assert res["undecided"] == 0 and res["total"] == 3


@needs_db
def test_default_category_is_the_one_with_data(conn):
    assert queries.busiest_category(conn) == 1404
    from tracker import db as tdb
    with tdb.connect(URL) as owner:          # like Dima's DB tonight: only land ads so far
        owner.execute("UPDATE listing SET removed_at = now() WHERE subcategory_id = 1404"); owner.commit()
    assert queries.busiest_category(conn) == 1407


@needs_db
def test_list_view_quick_marks_keep_other_fields(conn):
    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    queries.save_mark(conn, [101, 102], False, "sunat", "sună vineri")
    c = TestClient(create_app(Settings(database_url=URL, password="pw", user="u")))
    c.auth = ("u", "pw")
    page = c.get("/?view=list&rooms=2")
    assert page.status_code == 200 and '<table class="list">' in page.text and 'id="g1"' in page.text
    r = c.post("/g/1/quick", data={"favorite": "1", "back": "/?view=list"}, follow_redirects=False)
    assert r.headers["location"] == "/?view=list#g1"
    g = queries.group_summary(conn, 1)
    assert g["favorite"] and g["mark_status"] == "sunat" and g["mark_note"] == "sună vineri"
    c.post("/g/1/quick", data={"status": "respins", "back": "/"})
    g = queries.group_summary(conn, 1)
    assert g["favorite"] and g["mark_status"] == "respins" and g["mark_note"] == "sună vineri"
    r = c.post("/g/1/quick", data={"favorite": "0", "back": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/#g1" and not queries.group_summary(conn, 1)["favorite"]


KEY = "ab/" + "ab" * 32 + ".webp"


def test_photo_proxy_reads_private_r2(monkeypatch):
    """IMAGE_STORAGE=s3 without a public URL: the dashboard reads R2 with the scraper's credentials."""
    from fastapi.testclient import TestClient

    import tracker.images
    from dashboard.app import create_app
    from dashboard.config import Settings

    class FakeStorage:
        def __init__(self, _s): pass
        def get(self, key):
            if key == KEY:
                return b"RIFFwebp"
            raise Exception("An error occurred (NoSuchKey) when calling the GetObject operation")
    monkeypatch.setattr(tracker.images, "Storage", FakeStorage)
    c = TestClient(create_app(Settings(password="pw", user="u", image_storage="s3", photo_public_base_url="")))
    c.auth = ("u", "pw")
    r = c.get(f"/photo/{KEY}")
    assert r.status_code == 200 and r.content == b"RIFFwebp" and r.headers["content-type"] == "image/webp"
    assert "immutable" in r.headers["cache-control"]
    assert c.get("/photo/cd/" + "cd" * 32 + ".webp").status_code == 404     # missing: 404, not a 500 page
    assert c.get("/photo/../secrets.webp").status_code == 404


@needs_db
def test_gallery_stored_photos_first_else_999_in_browser(conn):
    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    from tracker import db as tdb
    with tdb.connect(URL) as owner:
        owner.execute("""UPDATE listing SET features = '{"14": {"value": ["aa11.jpg", "../../etc.jpg", "bb22.jpg"]}}'
                         WHERE id = 103""")
        ph = owner.execute("INSERT INTO photo (source_name, storage_key) VALUES ('x.jpg', %s) RETURNING id",
                           (KEY,)).fetchone()["id"]
        owner.execute("INSERT INTO listing_photo (listing_id, photo_id, position) VALUES (102, %s, 0)", (ph,))
        owner.commit()
    c = TestClient(create_app(Settings(database_url=URL, password="pw", user="u")))
    c.auth = ("u", "pw")
    stored = c.get("/p/1").text
    assert f'src="/photo/{KEY}"' in stored and "simpalsmedia" not in stored and 'class="gallery"' in stored
    assert 'class="lightbox"' in stored
    # a stale cached style.css made the gallery render as a plain pile of photos: the URL must carry a version
    assert re.search(r'href="/static/style\.css\?v=[0-9a-f]{10}"', stored)
    fallback = c.get("/p/2").text
    assert "BoardImages/900x900/aa11.jpg" in fallback and "bb22.jpg" in fallback and "etc.jpg" not in fallback
    off = TestClient(create_app(Settings(database_url=URL, password="pw", user="u", photo_fallback_999=False)))
    off.auth = ("u", "pw")
    assert "simpalsmedia" not in off.get("/p/2").text
    assert f'/photo/{KEY}' in c.get("/?view=list").text                    # list thumbnail


@needs_db
def test_photos_only_filter_and_group_cover(conn):
    from tracker import db as tdb
    with tdb.connect(URL) as owner:   # the photo is on the OLD ad 101 of property 1, not on its representative 102
        ph = owner.execute("INSERT INTO photo (source_name, storage_key) VALUES ('p.jpg', %s) RETURNING id",
                           (KEY,)).fetchone()["id"]
        owner.execute("INSERT INTO listing_photo (listing_id, photo_id, position) VALUES (101, %s, 0)", (ph,))
        owner.execute("INSERT INTO photo (source_name, failed) VALUES ('broken.jpg', true)")   # no storage_key
        owner.execute("""INSERT INTO listing_photo (listing_id, photo_id, position)
                         SELECT 103, id, 0 FROM photo WHERE source_name = 'broken.jpg'""")
        owner.commit()
    rows = queries.search(conn, Filters.parse(QueryParams("photos=1")))["rows"]
    assert [r["gkey"] for r in rows] == [1]          # 103's only photo failed to download: not "with photos"
    assert rows[0]["cover"] == KEY                    # cover found on another ad of the property
    assert queries.search(conn, Filters.parse(QueryParams("")))["total"] == 3


def test_plain_text_errors_declare_utf8():
    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    r = TestClient(create_app(Settings(password="pw"))).post("/g/1/mark")
    assert r.status_code == 401 and r.headers["content-type"] == "text/plain; charset=utf-8"
    assert "necesară" in r.text


def test_app_refuses_to_start_without_password():
    from dashboard.app import create_app
    from dashboard.config import Settings
    with pytest.raises(SystemExit):
        create_app(Settings(password=""))


@needs_db
def test_views_work_on_real_scraper_output(monkeypatch):
    """Contract test: run the scraper's own pipeline with its fake 999, then every dash_ view and page."""
    from tests.test_pipeline import test_pipeline
    test_pipeline(monkeypatch)
    from dashboard import db as ddb
    ddb.init(URL)
    with ddb.connect(URL) as c:
        for v in ("dash_listing", "dash_group", "dash_group_month"):
            c.execute(f"SELECT * FROM {v}").fetchall()  # noqa: S608
        res = queries.search(c, Filters.parse(QueryParams("active=0")))
        assert res["total"] >= 1


@needs_db
def test_land_purpose_from_feature_or_title(conn):
    import json

    from tracker import db as tdb
    with tdb.connect(URL) as owner:
        _listing(owner, 110, 5000, sub=1407, title="30 ari, Teren agricol")
        _listing(owner, 111, 9000, sub=1407, title="Cojușna, 7 ari, teren grădină")
        _listing(owner, 112, 7000, sub=1407, title="Vând lot frumos")                    # no purpose anywhere
        # Feature 258 (999's own "Tip lot") beats a title that says otherwise.
        _listing(owner, 113, 8000, sub=1407, title="10 ari, teren agricol")
        owner.execute("UPDATE listing SET features = %s WHERE id = 113", (json.dumps(
            {"258": {"type": "FEATURE_OPTIONS", "title": "Tip lot", "value": {"value": 1039}}}),))
        # Unexpected shape of feature 258: ignored, the title decides.
        _listing(owner, 114, 6000, sub=1407, title="12 ari, teren industrial")
        owner.execute("""UPDATE listing SET features = '{"258": {"value": "1040"}}' WHERE id = 114""")
        owner.commit()
    types = {r["id"]: r["lot_type"] for r in conn.execute(
        "SELECT id, lot_type FROM dash_listing WHERE subcategory_id = 1407").fetchall()}
    assert types == {106: "constructii", 110: "agricol", 111: "gradina", 112: None, 113: "constructii",
                     114: "industrial"}
    assert conn.execute("SELECT lot_type FROM dash_listing WHERE id = 102").fetchone()["lot_type"] is None

    ids = lambda qs: {r["id"] for r in queries.search(conn, Filters.parse(QueryParams(qs)))["rows"]}
    assert ids("cat=1407") == {106, 113}                                    # default: construction only
    assert ids("cat=1407&lot_set=1") == {106, 110, 111, 112, 113, 114}      # nothing checked: everything
    assert ids("cat=1407&lot=unknown") == {112}
    assert ids("cat=1407&lot=agricol&lot=unknown") == {110, 112}
    res = queries.search(conn, Filters.parse(QueryParams("cat=1407&price_max=8500")))
    assert res["lot_counts"] == {"constructii": 1, "agricol": 1, "unknown": 1, "industrial": 1}   # 113, 110, 112, 114
    assert queries.search(conn, Filters.parse(QueryParams("cat=1404")))["lot_counts"] == {}

    # Trends: medians never mix construction and agricultural plots.
    month = lambda lots: queries.trend(conn, 1407, [("x", "true", [])], lots)["x"][-1]["n"]
    assert month(["constructii"]) == 2 and month(["agricol"]) == 1 and month([]) == 6
    assert sum(t["n"] for t in queries.locality_table(conn, 1407, ["unknown"])) == 1

    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    c = TestClient(create_app(Settings(database_url=URL, password="pw", user="u")))
    c.auth = ("u", "pw")
    page = c.get("/?cat=1407").text
    assert 'name="lot" value="constructii" checked' in page and 'name="lot_set"' in page
    assert "(1 ascunse acum)" in page                                       # ad 112, purpose unknown
    trend_cell = lambda qs: re.search(r"<td>(\d+)</td><td>[^<]*€", c.get("/trends?" + qs).text).group(1)
    assert trend_cell("cat=1407") == "2" and trend_cell("cat=1407&lot_set=1") == "6"   # app passes the purposes


# ---------- redesign (2026-12-06) ----------

def test_price_chart_axis_spans_at_least_a_tenth_of_the_price():
    from dashboard import charts
    svg = charts.line_chart([{"name": "a", "points": [(NOW - timedelta(days=9), 129001), (NOW, 129000)]}])
    ticks = [float(t.replace(" ", "").replace("€", "")) for t in re.findall(r'class="tick"[^>]*>([\d ]+ €)<', svg)]
    assert max(ticks) - min(ticks) >= 12900          # >= 10% of the price: a 1 € change is not a cliff


def test_numbers_use_romanian_decimal_comma():
    from dashboard.app import _fmt_num
    assert _fmt_num(12.84, 1) == "12,8" and _fmt_num(129000) == "129 000" and _fmt_num(None) == "–"


def _client(**kw):
    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    c = TestClient(create_app(Settings(database_url=URL, password="pw", user="u", **kw)))
    c.auth = ("u", "pw")
    return c


@needs_db
def test_login_remember_me_controls_cookie_lifetime(conn):
    from dashboard import config
    from dashboard.app import COOKIE
    c = _client()
    c.auth = None
    short = c.post("/login", data={"user": "u", "password": "pw"}, follow_redirects=False)
    hdr = short.headers["set-cookie"]
    assert "Max-Age" not in hdr                                   # dies with the browser
    exp = int(short.cookies[COOKIE].split(".")[0])
    assert abs(exp - (NOW.timestamp() + config.SESSION_SHORT_HOURS * 3600)) < 120
    long = c.post("/login", data={"user": "u", "password": "pw", "remember": "1"}, follow_redirects=False)
    assert f"Max-Age={config.SESSION_DAYS * 86400}" in long.headers["set-cookie"]
    bad = c.post("/login", data={"user": "u", "password": "x"})
    assert bad.status_code == 401 and "nu sunt corecte" in bad.text and 'value="u"' in bad.text


@needs_db
def test_preview_count_and_mark_from_the_list(conn):
    c = _client()
    pv = c.get("/g/1/preview?back=/%3Fcat%3D1404")
    assert pv.status_code == 200 and "72 000 €" in pv.text and "<html" not in pv.text   # a fragment, not a page
    assert c.get("/g/999/preview").status_code == 404
    assert c.get("/count?cat=1404").json()["n"] == queries.search(conn, Filters.parse(QueryParams("cat=1404")))["total"]
    assert c.get("/count?cat=1404&rooms=1").json()["n"] == 1
    # the preview's form keeps you on the list, on the row
    r = c.post("/g/1/mark", data={"status": "sunat", "note": "n", "back": "/?cat=1404"}, follow_redirects=False)
    assert r.headers["location"] == "/?cat=1404#g1"
    g = queries.group_summary(conn, 1)
    assert g["mark_status"] == "sunat" and g["mark_note"] == "n" and not g["favorite"]
    r = c.post("/g/1/mark", data={"status": "sunat", "back": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/#g1"
    page = c.get("/?cat=1404&sel=1")
    assert 'id="preview"' in page.text and "Deschide proprietatea" in page.text


@needs_db
def test_favourites_board_includes_status_without_star(conn):
    queries.save_mark(conn, [103], False, "respins", None)           # rejected, never starred
    queries.save_mark(conn, [101, 102], True, None, None)            # starred, no status yet
    queries.save_mark(conn, [106], True, "de văzut", None)           # land
    keys = lambda rows: {r["gkey"] for r in rows}
    assert keys(queries.my_list(conn, None)) == {1, 2, -106}
    assert keys(queries.my_list(conn, 1407)) == {-106}
    assert queries.nav_counts(conn)["mine"] == 3
    c = _client()
    page = c.get("/favorite").text
    assert "Respins" in page and "Fără status" in page and 'id="g2"' in page and 'id="g1"' in page
    assert 'id="g1"' not in c.get("/favorite?cat=1407").text
    queries.save_mark(conn, [101, 102, 103, 106], False, None, None)
    assert "Nu ai favorite încă" in c.get("/favorite").text


@needs_db
def test_sidebar_counts_match_the_unfiltered_lists(conn):
    n = queries.nav_counts(conn)
    for cat in (1404, 1407):
        assert n[cat] == queries.search(conn, Filters.parse(QueryParams(f"cat={cat}&lot_set=1")))["total"], cat
    assert '<span class="count">3</span>' in _client().get("/?cat=1404").text


@needs_db
def test_peer_comparison_needs_enough_neighbours_and_excludes_itself(conn):
    from dashboard import config
    from tracker import db as tdb
    g = queries.group_summary(conn, 2)                   # 50 000 € in Chișinău; peers: property 1, ad 104
    assert queries.peer_medians(conn, g) is None          # 2 peers < PEER_MIN_SAMPLE
    with tdb.connect(URL) as owner:
        for k in range(config.PEER_MIN_SAMPLE):
            _listing(owner, 200 + k, 100000 + k * 1000)
        owner.commit()
    p = queries.peer_medians(conn, g)
    # peers 60k, 72k, 100k..104k -> median 101 000; with itself (50 000) it would be 100 500
    assert p["n"] == config.PEER_MIN_SAMPLE + 2 and p["med"] == 101000
    assert "Față de apartamentele din Chișinău" in _client().get("/p/2").text


@needs_db
def test_property_price_history_shows_chart_only_after_a_change(conn):
    c = _client()
    assert "Nicio schimbare de preț" in c.get("/p/2").text                 # one price, ever
    p1 = c.get("/p/1").text                                                 # 80 000 then 72 000
    assert "Nicio schimbare de preț" not in p1 and '<svg class="chart"' in p1


@needs_db
def test_trends_first_month_explains_the_missing_line(conn):
    from dashboard import config
    from tracker import db as tdb
    c = _client()
    page = c.get("/trends?cat=1404").text          # fixture: no month has TREND_MIN_SAMPLE properties
    assert "Evoluția apare din luna a doua" in page and "Preț median cerut" in page
    with tdb.connect(URL) as owner:                # enough stock last month and this month: a line
        for k in range(config.TREND_MIN_SAMPLE):
            _listing(owner, 300 + k, 90000 + k * 1000, first_seen=NOW - timedelta(days=40))
        owner.commit()
    page = c.get("/trends?cat=1404").text
    assert "Evoluția apare din luna a doua" not in page and 'aria-label="Evoluția prețului median"' in page


def test_static_assets_ship_with_the_package():
    import tomllib
    from pathlib import Path
    root = Path(__file__).parent.parent
    data = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["dashboard"]
    assert "static/fonts/*" in data and "static/*" in data
    css = (root / "dashboard/static/style.css").read_text()
    for font in re.findall(r"url\(/static/(fonts/[^)]+)\)", css):
        assert (root / "dashboard/static" / font).is_file(), font
    assert "googleapis" not in css and "gstatic" not in css           # nothing loads from outside


def test_side_panels_scroll_inside_and_fit_the_window():
    """Dima, 2026-12-06: the preview's status and note were cut off below the window. The checked browser
    behaviour (Playwright, demo data) rests on these rules; this guards them against a careless CSS edit."""
    from pathlib import Path
    root = Path(__file__).parent.parent / "dashboard/static"
    css = re.sub(r"\s+", " ", (root / "style.css").read_text())
    assert re.search(r"\.preview \{[^}]*min-height:0;[^}]*overflow-y:auto", css)
    assert re.search(r"\.drawer form \{[^}]*flex:1; min-height:0", css)
    assert re.search(r"\.drawerbody \{[^}]*overflow-y:auto[^}]*min-height:0", css)
    js = (root / "app.js").read_text()
    assert "window.innerHeight - top - 16" in js and "pn.style.maxHeight" in js
