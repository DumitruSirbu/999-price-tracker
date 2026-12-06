"""Raw phone numbers are never stored (CLAUDE.md hard rule), including inside free text."""
import copy
import os

import pytest

from tests.fixtures import ADVERT
from tracker.normalize import PHONE_MASK, mask_phones, normalize_advert

PHONES = ["069123456", "+373 79 123 456", "0 (22) 12-34-56", "(022) 123 456", "+37360123456",
          "069 12 34 56", "079-123-456", "69123456", "69 123 456", "373 69 123 456"]
NOT_PHONES = ["1 250 000 lei", "65 000 €", "0100208123", "0300 108 123", "5530214.093", "anul 2020",
              "60 000 000", "10 000 000 lei", "etaj 4/9", "60.5 m2"]


@pytest.mark.parametrize("p", PHONES)
def test_masks_phone(p):
    assert mask_phones(f"Sunați: {p}, vă rog") == f"Sunați: {PHONE_MASK}, vă rog"


@pytest.mark.parametrize("t", NOT_PHONES)
def test_keeps_non_phone(t):
    assert mask_phones(t) == t


def test_two_phones_side_by_side():
    assert mask_phones("069123456 079123456") == f"{PHONE_MASK} {PHONE_MASK}"


def test_ingest_masks_every_text_field():
    a = copy.deepcopy(ADVERT)
    a["title"] = "Casă, tel 069123456"
    a["owner"]["login"] = "079123456"
    body = a["groups"][3]["controls"][0]["feature"]
    body["value"] = {"ro": "Sunați 069 123 456", "ru": "Звоните +373 79 123 456"}
    a["groups"][4]["controls"][3]["feature"]["value"] = "str. Exemplu, tel 069123456"
    a["groups"][5]["controls"][0]["feature"]["value"] = ["69123456aa.jpg"]
    n = normalize_advert(a, "salt")
    blob = repr({k: v for k, v in n.items() if k not in ("images", "features")}) + repr(
        {k: v for k, v in n["features"].items() if k != "14"})
    assert "123456" not in blob and "123 456" not in blob
    assert n["features"]["14"]["value"] == ["69123456aa.jpg"]   # photo names untouched
    assert "16" not in n["features"]


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set")
def test_scrub_existing_rows():
    from tracker import db
    from tracker.privacy import scrub_phones
    with db.connect(os.environ["TEST_DATABASE_URL"]) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); conn.commit()
        db.init_schema(conn)
        conn.execute("""INSERT INTO listing (id, subcategory_id, title, body_ro, features) VALUES
            (1, 1407, 'Teren 0100208123', 'tel 069123456', '{"13": {"value": {"ro": "tel 069123456"}},
                                                             "14": {"value": ["69123456.jpg"]}}'),
            (2, 1407, 'Teren curat', 'fără telefon', '{}')""")
        conn.commit()
        assert scrub_phones(conn) == {"rows": 2, "scrubbed": 1}
        r = conn.execute("SELECT title, body_ro, features FROM listing WHERE id=1").fetchone()
        assert r["title"] == "Teren 0100208123" and r["body_ro"] == f"tel {PHONE_MASK}"
        assert r["features"]["13"]["value"]["ro"] == f"tel {PHONE_MASK}"
        assert r["features"]["14"]["value"] == ["69123456.jpg"]
        assert scrub_phones(conn) == {"rows": 2, "scrubbed": 0}   # idempotent


def test_sweep_title_masked():
    from tests.fixtures import SEARCH_AD
    from tracker.normalize import normalize_search_ad
    a = copy.deepcopy(SEARCH_AD); a["title"] = "Teren 6 ari, 069123456"
    assert normalize_search_ad(a)["title"] == f"Teren 6 ari, {PHONE_MASK}"
