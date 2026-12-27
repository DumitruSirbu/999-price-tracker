"""Order: details = removal checks, new ads, then land > houses > apartments; photos = strictly by category."""
import pytest

from tests.test_pipeline import URL
from tracker import db
from tracker.details import fetch_details

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


class Recorder:
    def __init__(self):
        self.ids = []
        self.api = type("P", (), {"count": 0})()

    def graphql(self, q, v=None, lang="ro"):
        self.ids.append(int(v["id"]))
        raise RuntimeError("stop here")  # fetch error: nothing is marked gone


def test_details_order():
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        rows = [  # id, subcategory, first seen days ago, missing
            (1, 1404, 10, False), (2, 1406, 10, False), (3, 1407, 10, False),
            (4, 1404, 0, False),                        # brand-new apartment
            (5, 1404, 10, True),                         # apartment missing from search
        ]
        for i, sub, ago, miss in rows:
            conn.execute("""INSERT INTO listing (id, subcategory_id, first_seen_at, last_seen_at, missing_since)
                            VALUES (%s, %s, now() - %s * interval '1 day', now(), CASE WHEN %s THEN now() END)""",
                         (i, sub, ago, miss))
        conn.commit()
        r = Recorder()
        fetch_details(conn, r, "salt", 10)
        assert r.ids == [5, 4, 3, 2, 1]


class NoPhotos:
    def __init__(self):
        self.img = type("P", (), {"count": 0})()

    def image(self, name):
        return None  # 404: recorded as missing, no network


def test_images_order(monkeypatch):
    from psycopg.types.json import Jsonb

    from tracker.config import Settings
    from tracker.images import fetch_images
    monkeypatch.setenv("IMAGE_LOCAL_DIR", "/tmp/tracker-test-images")
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        for i, sub, ago in [(1, 1404, 10), (2, 1406, 10), (3, 1407, 10), (4, 1404, 0), (5, 1406, 0)]:
            conn.execute("""INSERT INTO listing (id, subcategory_id, first_seen_at, detail_fetched_at, features)
                            VALUES (%s, %s, now() - %s * interval '1 day', now(), %s)""",
                         (i, sub, ago, Jsonb({"14": {"value": [f"x{i}.jpg"]}})))
        conn.commit()
        order = []
        for _ in range(5):
            fetch_images(conn, NoPhotos(), Settings(), 1)
            done = {r["id"] for r in conn.execute("SELECT id FROM listing WHERE images_done")}
            order.append((done - set(order)).pop())
        assert order == [3, 5, 2, 4, 1]    # old land before a brand-new house or apartment


class RecordingPhotos(NoPhotos):
    def __init__(self):
        super().__init__()
        self.requested = []

    def image(self, name):
        self.requested.append(name)
        return None


def test_images_skip_empty_names(monkeypatch):
    """999 lists empty strings among real photo names; requesting one stopped the 2026-12-27 run."""
    from psycopg.types.json import Jsonb

    from tracker.config import Settings
    from tracker.images import fetch_images
    monkeypatch.setenv("IMAGE_LOCAL_DIR", "/tmp/tracker-test-images")
    with db.connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        names = ["", "a.jpg", "  ", None, "b.jpg", ""]
        conn.execute("""INSERT INTO listing (id, subcategory_id, detail_fetched_at, features)
                        VALUES (1, 1404, now(), %s)""", (Jsonb({"14": {"value": names}}),))
        conn.commit()
        client = RecordingPhotos()
        fetch_images(conn, client, Settings(), 1)
        assert client.requested == ["a.jpg", "b.jpg"]
        assert conn.execute("SELECT images_done FROM listing WHERE id=1").fetchone()["images_done"]


def test_usable_photo_names_rejects_non_lists():
    from tracker.images import usable_photo_names
    assert usable_photo_names(None) == []
    assert usable_photo_names("a.jpg") == []
    assert usable_photo_names(["x/../y.jpg", "ok.jpg"]) == ["ok.jpg"]
