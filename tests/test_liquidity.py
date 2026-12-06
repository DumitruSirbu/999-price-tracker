"""Liquidity ("probabil vândut", decision 0004) against a real Postgres with a fake 999.md."""
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_pipeline import URL, Fake
from tracker import db
from tracker.config import Settings
from tracker.dedup import run_dedup
from tracker.details import fetch_details
from tracker.images import fetch_images
from tracker.liquidity import log_liquidity
from tracker.sweep import sweep

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


class Fake2(Fake):
    """Adds: per-ad posted date, ad 4 = repost of ad 3 (same photos/attributes), expired ads, fetch errors,
    and an inflated search count (a partial sweep)."""
    def __init__(self):
        super().__init__()
        self.posted, self.expired, self.errors, self.extra_count = {}, set(), set(), 0
        self.hidden, self.strip_gone = set(), False

    def graphql(self, q, v=None, lang="ro"):
        if "searchAds" in q:
            d = super().graphql(q, v, lang)
            d["searchAds"]["ads"] = [a for a in d["searchAds"]["ads"] if a["id"] not in self.hidden]
            d["searchAds"]["count"] = len(d["searchAds"]["ads"]) + (self.extra_count if d["searchAds"]["ads"] else 0)
            return d
        if "advert" in q and v and v.get("id") in self.errors:
            self.api.count += 1
            raise RuntimeError("graphql error")
        if "advert" in q and v and v.get("id") in self.expired:
            self.prices[v["id"]] = self.prices.get(v["id"], 1)
            d = super().graphql(q, {"id": v["id"]}, lang)
            del self.prices[v["id"]]
            d["advert"]["isExpired"] = True
            if self.strip_gone:  # a gone ad returned with most fields missing
                d["advert"]["owner"] = None
                d["advert"]["groups"] = [g for g in d["advert"]["groups"] if g["title"] != "Contacte"]
            return d
        d = super().graphql(q, v, lang)
        a = d.get("advert") if isinstance(d, dict) else None
        if a:
            i = a["id"]
            if i == "4":  # repost of 3: same photos and attributes, same seller
                a["groups"][5]["controls"][0]["feature"]["value"] = ["p3.jpg", "p4.jpg"]
                a["groups"][1]["controls"][4]["feature"]["value"]["translated"] = "8"
                a["owner"]["id"] = "other"
            if i in self.posted:
                a["posted"] = self.posted[i]
        return d


def _night(conn, f, s):
    sweep(conn, f)
    fetch_details(conn, f, "salt", 100)
    fetch_images(conn, f, s, 100)
    run_dedup(conn)
    return log_liquidity(conn)


def _st(conn, lid):
    return conn.execute("SELECT * FROM listing_liquidity WHERE listing_id=%s", (lid,)).fetchone()


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("IMAGE_LOCAL_DIR", "/tmp/tracker-test-images")
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        yield conn, Fake2(), Settings()


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_sold_then_cleared_by_repost(env):
    conn, f, s = env
    f.posted["3"] = _ago(10)
    assert _night(conn, f, s) == {}                       # all active: nothing logged
    del f.prices["3"]
    sweep(conn, f)
    assert _st(conn, 3)["exit_status"] == "checking"      # missed once: not called sold yet
    fetch_details(conn, f, "salt", 100)
    r = _st(conn, 3)
    assert r["exit_status"] == "probably_sold" and r["confidence"] == "medium"
    assert r["days_on_market"] == 10 and r["days_reliable"] and r["fast_exit"]
    assert log_liquidity(conn) == {"probably_sold": 1}
    assert log_liquidity(conn) == {}                      # idempotent
    # Repost of the same flat under a new id: the tag clears and the change is logged.
    f.prices["4"] = 90000
    _night(conn, f, s)
    assert _st(conn, 3)["exit_status"] == "reposted" and not _st(conn, 3)["fast_exit"]
    ev = conn.execute("SELECT exit_status, prev_status FROM liquidity_event WHERE listing_id=3 ORDER BY id").fetchall()
    assert [(e["exit_status"], e["prev_status"]) for e in ev] == [("probably_sold", None), ("reposted", "probably_sold")]


def test_parallel_duplicate_still_listed_is_not_sold(env):
    conn, f, s = env
    _night(conn, f, s)
    del f.prices["1"]                                     # ad 2 (same flat) stays up
    _night(conn, f, s)
    assert _st(conn, 1)["exit_status"] == "reposted"
    del f.prices["2"]                                     # now both gone: sold
    _night(conn, f, s)
    assert _st(conn, 1)["exit_status"] == "probably_sold"
    assert _st(conn, 2)["exit_status"] == "probably_sold"


def test_fetch_error_never_marks_gone(env):
    conn, f, s = env
    _night(conn, f, s)
    del f.prices["3"]; f.errors.add("3")
    _night(conn, f, s)
    r = _st(conn, 3)
    assert r["removed_at"] is None and r["exit_status"] == "checking"


def test_expired_is_not_sold(env):
    conn, f, s = env
    _night(conn, f, s)
    del f.prices["3"]; f.expired.add("3")
    _night(conn, f, s)
    assert _st(conn, 3)["exit_status"] == "expired"


def test_partial_sweep_marks_nothing_missing(env):
    conn, f, s = env
    _night(conn, f, s)
    del f.prices["3"]; f.extra_count = 1                  # 2 of 3 paged: below the 90% bar
    assert sweep(conn, f)["missing"] == 0
    assert _st(conn, 3)["exit_status"] == "active"


def test_removal_checks_jump_the_details_backlog(env):
    conn, f, s = env
    _night(conn, f, s)
    del f.prices["3"]
    f.prices.update({"5": 1, "6": 2})                     # new ads waiting for details
    sweep(conn, f)
    fetch_details(conn, f, "salt", 1)
    assert _st(conn, 3)["exit_status"] == "probably_sold"


def test_confidence_low_without_photos_high_after_window(env):
    conn, f, s = env
    sweep(conn, f); fetch_details(conn, f, "salt", 100)   # no photos fetched
    del f.prices["3"]
    sweep(conn, f); fetch_details(conn, f, "salt", 100)
    assert _st(conn, 3)["confidence"] == "low"
    fetch_images(conn, f, s, 100)                         # just-removed ads still get photos
    assert _st(conn, 3)["confidence"] == "medium"
    conn.execute("UPDATE listing SET removed_at = now() - interval '20 days' WHERE id=3")
    assert _st(conn, 3)["confidence"] == "high"


def test_unknown_posted_date_on_first_sweep_is_unreliable(env):
    conn, f, s = env
    sweep(conn, f)                                         # no details: posted_at unknown
    assert _st(conn, 1)["days_reliable"] is False


def test_gone_before_details_still_keeps_its_details(env):
    conn, f, s = env
    sweep(conn, f)                                         # seen, never detailed
    del f.prices["3"]; f.expired.add("3")
    sweep(conn, f); fetch_details(conn, f, "salt", 100)
    r = conn.execute("SELECT posted_at, removed_at, state FROM listing WHERE id=3").fetchone()
    assert r["posted_at"] is not None and r["removed_at"] is not None and r["state"] == "EXPIRED"


def test_dropped_from_search_but_public_is_active(env):
    conn, f, s = env
    _night(conn, f, s)
    f.hidden.add("3")                                      # paging shift: not in search, still public
    _night(conn, f, s)
    assert _st(conn, 3)["exit_status"] == "active"


def test_removed_ads_get_photos_after_active_ones(env):
    conn, f, s = env
    sweep(conn, f); fetch_details(conn, f, "salt", 100)
    del f.prices["3"]
    sweep(conn, f); fetch_details(conn, f, "salt", 100)
    fetch_images(conn, f, s, 2)                            # 1 and 2 (active) before 3 (removed)
    done = {r["id"] for r in conn.execute("SELECT id FROM listing WHERE images_done")}
    assert done == {1, 2}


def test_gone_payload_never_overwrites_stored_details(env):
    conn, f, s = env
    _night(conn, f, s)
    before = conn.execute("SELECT owner_id, phone_hashes FROM listing WHERE id=3").fetchone()
    n_obs = conn.execute("SELECT count(*) AS n FROM price_observation WHERE listing_id=3").fetchone()["n"]
    del f.prices["3"]; f.expired.add("3"); f.strip_gone = True
    _night(conn, f, s)
    after = conn.execute("SELECT owner_id, phone_hashes, removed_at FROM listing WHERE id=3").fetchone()
    assert after["removed_at"] is not None
    assert (after["owner_id"], after["phone_hashes"]) == (before["owner_id"], before["phone_hashes"])
    assert conn.execute("SELECT count(*) AS n FROM price_observation WHERE listing_id=3").fetchone()["n"] == n_obs


def test_stale_expire_date_does_not_hide_a_sale(env):
    conn, f, s = env
    _night(conn, f, s)
    conn.execute("UPDATE listing SET expire_at = now() - interval '30 days' WHERE id=3"); conn.commit()
    del f.prices["3"]                                      # renewed long ago, now deleted
    _night(conn, f, s)
    assert _st(conn, 3)["exit_status"] == "probably_sold"


def test_sibling_still_being_checked_is_not_a_repost(env):
    conn, f, s = env
    _night(conn, f, s)
    del f.prices["1"]; del f.prices["2"]                   # both copies vanish; budget confirms one
    sweep(conn, f); fetch_details(conn, f, "salt", 1)
    st = {r["listing_id"]: r["exit_status"] for r in conn.execute(
        "SELECT listing_id, exit_status FROM listing_liquidity WHERE listing_id IN (1, 2)")}
    assert sorted(st.values()) == ["checking", "probably_sold"]


def test_first_event_is_dated_at_removal(env):
    conn, f, s = env
    _night(conn, f, s)
    del f.prices["3"]
    sweep(conn, f); fetch_details(conn, f, "salt", 100)
    conn.execute("UPDATE listing SET removed_at = now() - interval '5 days' WHERE id=3"); conn.commit()
    log_liquidity(conn)
    e = conn.execute("SELECT at, (SELECT removed_at FROM listing WHERE id=3) AS r FROM liquidity_event").fetchone()
    assert e["at"] == e["r"]
