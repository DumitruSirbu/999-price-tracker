"""Map page, map data and the location block of the property page."""
import re
from pathlib import Path

import pytest
from starlette.datastructures import QueryParams

from dashboard import queries
from dashboard.queries import Filters
from tests.test_dashboard import URL, _client, _listing, conn, needs_db  # noqa: F401 (conn is a fixture)
from tracker.places import locality_latlon

ROOT = Path(__file__).parent.parent


def test_village_position_needs_one_unambiguous_place():
    lat, lon = locality_latlon("Bubuieci", "Chișinău mun.")
    assert 46.9 < lat < 47.1 and 28.8 < lon < 29.1
    assert locality_latlon("Chișinău", "Chișinău mun.") == (47.0245, 28.8323)
    assert locality_latlon("Nu există", None) is None and locality_latlon(None, None) is None


def test_same_distance_on_opposite_sides_is_not_a_position(monkeypatch):
    from tracker import places
    twins = {"satul nou": [places.Place("x", 15.0, 47.16, 28.83), places.Place("y", 15.0, 46.89, 28.83)]}
    monkeypatch.setattr(places, "_index", lambda: twins)
    assert places.locality_km("Satul Nou", None) == 15.0          # the distance is known...
    assert places.locality_latlon("Satul Nou", None) is None      # ...the place is not


def test_nopin_filter_takes_only_a_village_key():
    assert Filters.parse(QueryParams("nopin=Ialoveni::Bardar")).nopin == "Ialoveni::Bardar"
    assert Filters.parse(QueryParams("nopin=1")).nopin is None
    assert Filters.parse(QueryParams("nopin=a::" + "x" * 300)).nopin is None


@pytest.fixture
def pinned(conn):  # noqa: F811
    """Property 2 has a pin, property 1 a learned village centre, ad 104 nothing, ad 110 an unknown village."""
    from tracker import db as tdb
    with tdb.connect(URL) as owner:
        owner.execute("UPDATE listing SET lat=47.01, lon=28.85, geo_source='pin' WHERE id=103")
        owner.execute("UPDATE listing SET lat=47.05, lon=28.90, geo_source='locality_centroid', locality='Bubuieci' "
                      "WHERE id IN (101, 102)")
        _listing(owner, 110, 41000, locality="Nicăieri")
        owner.commit()
    yield conn


@needs_db
def test_map_shows_every_property_once_and_only_real_pins_as_pins(pinned):
    f = Filters.parse(QueryParams("cat=1404"))
    m = queries.map_points(pinned, f)
    assert [(p["k"], p["lat"], p["lon"], p["price"]) for p in m["pins"]] == [(2, 47.01, 28.85, 50000)]
    v = {x["name"]: x for x in m["villages"]}
    assert set(v) == {"Bubuieci", "Chișinău"} and v["Bubuieci"]["lat"] == 47.05      # learned centre wins
    assert (v["Chișinău"]["lat"], v["Chișinău"]["lon"]) == (47.0245, 28.8323)        # else GeoNames
    assert m["unplaced"] == 1
    assert m["n_pins"] + sum(x["n"] for x in m["villages"]) + m["unplaced"] == queries.search(pinned, f)["total"]
    assert queries.map_points(pinned, Filters.parse(QueryParams("cat=1404&price_max=45000")))["pins"] == []


@needs_db
def test_village_count_links_to_exactly_those_properties(pinned):
    for v in queries.map_points(pinned, Filters.parse(QueryParams("cat=1404")))["villages"]:
        f = Filters.parse(QueryParams({"cat": "1404", "nopin": v["key"]}))
        assert queries.search(pinned, f)["total"] == v["n"], v
    page = _client().get("/", params={"cat": 1404, "nopin": "Chișinău mun.::Chișinău"}).text
    assert "fără pin exact pe hartă" in page and 'name="nopin"' in page          # visible, and kept by the drawer
    assert 'id="g-104"' in page and 'id="g2"' not in page


@needs_db
def test_map_caps_pins_but_reports_the_real_number(pinned, monkeypatch):
    from tracker import db as tdb
    with tdb.connect(URL) as owner:
        owner.execute("UPDATE listing SET lat=47.02, lon=28.86, geo_source='pin' WHERE id=104")
        owner.commit()
    monkeypatch.setattr(queries.config, "MAP_MAX_POINTS", 1)
    m = queries.map_points(pinned, Filters.parse(QueryParams("cat=1404")))
    assert len(m["pins"]) == 1 and m["n_pins"] == 2


@needs_db
def test_map_page_and_data(pinned):
    c = _client()
    page = c.get("/map?cat=1404&price_max=60000&sel=2").text
    assert 'id="map"' in page and 'action="/map"' in page and 'data-sel-lat="47.01"' in page
    assert re.search(r'href="/\?[^"]*price_max=60000[^"]*view=list', page)       # to the list, filters kept
    assert 'href="/map"' in c.get("/trends").text
    assert 'href="/map?price_max=60000&amp;cat=1404"' in c.get("/?cat=1404&price_max=60000").text
    assert c.get("/map/points?cat=1404").json()["n_pins"] == 1
    c.auth = None
    for path in ("/map", "/map/points"):
        assert c.get(path, follow_redirects=False).status_code == 303, path


@needs_db
def test_an_ad_not_grouped_yet_can_be_selected(pinned):
    """Its key is negative; sel= used to drop it, so the preview vanished on reload and after saving a note."""
    assert [queries.parse_gkey(v) for v in ("-104", "2", "x", "1e3", "", None)] == [-104, 2, None, None, None, None]
    c = _client()
    for path in ("/", "/map"):
        assert 'data-gkey="-104"' in re.search(r'id="preview".*?</aside>', c.get(f"{path}?cat=1404&sel=-104").text,
                                               re.S).group(0), path


@needs_db
def test_property_page_never_passes_a_village_centre_off_as_the_address(pinned):
    c = _client()
    exact, village, unknown = (c.get(p).text for p in ("/p/2", "/p/1", "/a/110"))
    assert 'data-lat="47.01"' in exact and 'data-radius="0"' in exact and "aproximativ" not in exact
    assert 'data-radius="1500"' in village and "Locație aproximativă" in village
    assert 'data-radius="6000"' in c.get("/a/104").text                          # the city, not a village
    assert 'id="propmap"' not in unknown and "Nu știm încă unde e" in unknown


@needs_db
def test_map_background_can_be_turned_off(pinned):
    assert 'data-tiles="https://tile.openstreetmap.org/{z}/{x}/{y}.png"' in _client().get("/map").text
    assert 'data-tiles=""' in _client(map_tile_url="").get("/map").text


@needs_db
def test_satellite_view_on_both_maps_and_removable(pinned):
    for path in ("/map", "/p/2"):
        assert 'data-sat="https://maps2.ingeocad.md/' in _client().get(path).text, path
        assert 'data-sat=""' in _client(map_sat_url="").get(path).text, path


@needs_db
def test_preview_has_every_stored_photo_cover_first(pinned):
    from tracker import db as tdb
    key = lambda c: f"{c * 2}/{c * 64}.webp"
    with tdb.connect(URL) as owner:      # property 1 = ads 101 (gone) and 102; one photo of 102 is not stored
        for pid, ad, pos, k in ((1, 102, 0, key("a")), (2, 102, 1, key("b")), (3, 101, 0, key("c")), (4, 102, 2, None)):
            owner.execute("INSERT INTO photo (id, source_name, storage_key) VALUES (%s,%s,%s)", (pid, f"{pid}.jpg", k))
            owner.execute("INSERT INTO listing_photo (listing_id, position, photo_id) VALUES (%s,%s,%s)", (ad, pos, pid))
        owner.commit()
    c = _client()
    many = c.get("/g/1/preview?back=/map").text
    assert f'data-photos="{key("a")} {key("b")} {key("c")}"' in many and "</span> / 3</span>" in many
    assert many.count("data-photo-step") == 2
    assert "data-photo-step" not in c.get("/g/2/preview?back=/map").text          # no photos: no arrows


@needs_db
def test_property_opens_in_a_new_tab_from_the_map_only(pinned):
    c = _client()
    link = lambda html: re.search(r"<a [^>]*>Deschide proprietatea", html).group(0)
    assert 'target="_blank"' in link(c.get("/g/2/preview?back=/map%3Fcat%3D1404").text)
    assert 'target="_blank"' in link(c.get("/map?cat=1404&sel=2").text)           # after a reload too
    assert "target=" not in link(c.get("/g/2/preview?back=/%3Fcat%3D1404").text)


def test_map_assets_and_rules():
    import tomllib
    pkg = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["dashboard"]
    assert "static/vendor/*" in pkg
    head = (ROOT / "dashboard/templates/_maphead.html").read_text()
    urls = re.findall(r'(?:src|href)="([^"?]+)', head)
    assert len(urls) == 5
    for u in urls:                                    # everything but the tiles is served from here
        assert (ROOT / "dashboard" / u.lstrip("/")).is_file(), u
    js = (ROOT / "dashboard/static/map.js").read_text()
    # OpenStreetMap refuses tiles without a Referer, and the dashboard's own policy (same-origin) sends none
    assert "referrerPolicy: 'strict-origin-when-cross-origin'" in js
    # the only innerHTML is our own icon: ad titles are untrusted
    assert [x[:5] for x in re.findall(r"innerHTML = '(.*)", js)] == ["<svg "] and js.count("innerHTML") == 1
