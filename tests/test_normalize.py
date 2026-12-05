import json

from tests.fixtures import ADVERT, SEARCH_AD
from tracker.normalize import hash_phone, normalize_advert, normalize_search_ad


def test_advert_fields():
    n = normalize_advert(ADVERT, "salt")
    assert n["id"] == 100000001 and n["subcategory_id"] == 1404
    assert (n["rooms"], n["area_m2"], n["floor"], n["floors_total"]) == (2, 69, 4, 9)
    assert (n["price"], n["currency"]) == (169900.0, "EUR")
    assert n["locality"] == "Chișinău" and n["sector"] == "Botanica" and n["region_id"] == 12900
    assert n["geo_source"] == "pin" and 0 < n["dist_center_km"] < 10
    assert n["images"] == ["a.jpg", "b.jpg"]
    assert n["posted_at"].year == 2026
    assert n["owner_id"].endswith("1")


def test_raw_phone_never_kept():
    n = normalize_advert(ADVERT, "salt")
    blob = json.dumps(n, default=str)
    assert "37360000000" not in blob
    assert n["phone_hashes"] == [hash_phone("37360000000", "salt")]


def test_phone_hash_ignores_prefix():
    assert hash_phone("+373 60 000 000", "s") == hash_phone("060000000", "s")


def test_search_ad():
    a = normalize_search_ad(SEARCH_AD)
    assert a["price"] == 55000.0 and a["region_id"] == 12886 and a["reseted_at"].day == 5


def test_negotiable_price_is_none():
    ad = json.loads(json.dumps(SEARCH_AD))
    ad["price"]["value"]["value"] = 0
    assert normalize_search_ad(ad)["price"] is None


def test_offer_filter_in_search_input():
    from tracker import queries
    inp = queries.search_input(1407, (12900,), 0, offer_types=(776,))
    assert {"filterId": 16, "features": [{"featureId": 1, "optionIds": [776]}]} in inp["filters"]


def test_expired_ad_with_public_state_is_marked_expired():
    from tracker.details import removed_state
    # shape seen live for an ad that expired in 2017
    assert removed_state({"state": "AD_STATE_PUBLIC", "isExpired": True, "owner": None}) == "EXPIRED"
    assert removed_state(None) == "GONE"


def test_schema_ships_with_package():
    # Regression: the Docker image pip-installs the package; schema.sql must be found there.
    from tracker.db import SCHEMA
    assert "CREATE TABLE IF NOT EXISTS listing" in SCHEMA.read_text()
