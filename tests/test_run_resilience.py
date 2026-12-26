"""One odd ad or photo must not cost the rest of the run, but a block must end it (real Postgres, fake 999.md)."""
import pytest

from tests.test_liquidity import env  # noqa: F401 - fixture
from tests.test_pipeline import URL
from tracker import config, details
from tracker.client import Blocked
from tracker.details import fetch_details
from tracker.images import UnreadablePhoto, fetch_images
from tracker.sweep import sweep

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


def _set_photos(f, monkeypatch, photos):
    """photos: ad id -> file names; None = 999 sends no photo feature at all, like an ad without photos."""
    real = f.graphql

    def graphql(q, v=None, lang="ro"):
        d = real(q, v, lang)
        ad = d.get("advert") if isinstance(d, dict) else None
        if ad and ad["id"] in photos:
            names = photos[ad["id"]]
            for g in ad["groups"]:
                for c in list(g["controls"]):
                    if c["feature"]["id"] == 14:
                        if names is None:
                            g["controls"].remove(c)
                        else:
                            c["feature"]["value"] = names
        return d
    monkeypatch.setattr(f, "graphql", graphql)


def _done(conn, lid):
    return conn.execute("SELECT images_done, detail_needed FROM listing WHERE id=%s", (lid,)).fetchone()


def _refresh(conn, f, lid):
    conn.execute("UPDATE listing SET detail_needed=true WHERE id=%s", (lid,)); conn.commit()
    return fetch_details(conn, f, "salt", 100)


def test_refreshing_an_ad_without_photos(env, monkeypatch):  # noqa: F811
    """25-26 December: images_done became NULL for such an ad and the whole run died before the photo step."""
    conn, f, s = env
    photos = {"1": None}
    _set_photos(f, monkeypatch, photos)
    sweep(conn, f); fetch_details(conn, f, "salt", 100); fetch_images(conn, f, s, 100)
    assert _refresh(conn, f, 1) == {"fetched": 1, "removed": 0}
    assert _done(conn, 1) == {"images_done": True, "detail_needed": False}      # still none: nothing to fetch
    photos["1"] = ["p9.jpg"]                                                     # the seller adds one
    _refresh(conn, f, 1)
    assert _done(conn, 1)["images_done"] is False
    fetch_images(conn, f, s, 100)
    photos["1"] = None                                                           # and takes it away
    assert _refresh(conn, f, 1) == {"fetched": 1, "removed": 0}


def test_one_bad_ad_is_skipped(env, monkeypatch):  # noqa: F811
    conn, f, _ = env
    real = details.save_advert

    def save(conn, n, now):
        if n["id"] == 1:
            conn.execute("UPDATE listing SET images_done=NULL WHERE id=1")       # a real database error
        real(conn, n, now)
    monkeypatch.setattr(details, "save_advert", save)
    sweep(conn, f)
    n = conn.execute("SELECT count(*) AS n FROM listing WHERE detail_needed").fetchone()["n"]
    assert fetch_details(conn, f, "salt", 100) == {"fetched": n - 1, "removed": 0, "not_saved": 1}
    assert _done(conn, 1)["detail_needed"] is True                               # tried again next run


def test_many_bad_ads_in_a_row_stop_details_but_not_photos(env, monkeypatch):  # noqa: F811
    conn, f, _ = env
    monkeypatch.setattr(config, "MAX_CONSECUTIVE_BAD", 2)
    monkeypatch.setattr(details, "normalize_advert", lambda ad, salt: {}["shape changed"])
    sweep(conn, f)
    before = f.api.count
    assert fetch_details(conn, f, "salt", 100) == {"fetched": 0, "removed": 0, "not_saved": 2}   # no exception
    assert f.api.count - before == 2


def test_block_in_details_ends_the_run(env, monkeypatch):  # noqa: F811
    conn, f, _ = env
    sweep(conn, f)
    calls = []

    def refuse(q, v=None, lang="ro"):
        calls.append(v)
        raise Blocked("HTTP 429: 3 hard errors in a row")
    monkeypatch.setattr(f, "graphql", refuse)
    with pytest.raises(Blocked):
        fetch_details(conn, f, "salt", 100)
    assert len(calls) == 1                                                       # not one more request
    assert conn.execute("SELECT count(*) AS n FROM listing WHERE state='FETCH_ERROR'").fetchone()["n"] == 0


def test_unreadable_photo_is_skipped(env, monkeypatch):  # noqa: F811
    conn, f, s = env
    _set_photos(f, monkeypatch, {"1": ["broken.jpg", "p1.jpg"]})
    real = f.image
    monkeypatch.setattr(f, "image", lambda name: b"not an image" if name == "broken.jpg" else real(name))
    sweep(conn, f); fetch_details(conn, f, "salt", 100)
    stats = fetch_images(conn, f, s, 100)
    assert stats["unreadable"] == 1 and stats["downloaded"] > 0
    assert conn.execute("SELECT failed, storage_key FROM photo WHERE source_name='broken.jpg'").fetchone() == {
        "failed": True, "storage_key": None}
    assert not conn.execute("SELECT 1 FROM listing WHERE NOT images_done").fetchall()


def test_our_own_photo_failure_marks_nothing_failed(env, monkeypatch):  # noqa: F811
    conn, f, s = env
    sweep(conn, f); fetch_details(conn, f, "salt", 100)

    def broken(img):
        raise RuntimeError("our bug")
    monkeypatch.setattr("tracker.images.imagehash.phash", broken)
    with pytest.raises(RuntimeError, match="our bug"):
        fetch_images(conn, f, s, 100)
    assert conn.execute("SELECT count(*) AS n FROM photo WHERE failed").fetchone()["n"] == 0


def test_only_unreadable_photos_stop_the_run(env, monkeypatch):  # noqa: F811
    conn, f, s = env
    monkeypatch.setattr(config, "MAX_CONSECUTIVE_BAD", 2)
    monkeypatch.setattr(f, "image", lambda name: b"not an image")
    sweep(conn, f); fetch_details(conn, f, "salt", 100)
    with pytest.raises(UnreadablePhoto):
        fetch_images(conn, f, s, 100)
