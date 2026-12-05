from tracker.dedup import find_edges


def L(i, **kw):
    base = dict(id=i, subcategory_id=1404, offer_type_id=776, rooms=2, floor=4, floors_total=9, area_m2=69,
                land_area_ar=None, locality_id=13859, street="bd. X", owner_id=f"o{i}", phone_hashes=[],
                property_id=None)
    return base | kw


def test_photo_match_needs_compatible_attrs():
    ls = {1: L(1), 2: L(2), 3: L(3, floor=7)}
    photos = [(1, 111), (1, 222), (2, 111 ^ 1), (2, 222), (3, 111), (3, 222)]
    pairs = {(a, b) for a, b, *_ in find_edges(ls, photos, {})}
    assert (1, 2) in pairs                 # near-identical photos, same flat
    assert (1, 3) not in pairs and (2, 3) not in pairs   # same renders, different floor


def test_generic_photos_ignored():
    ls = {i: L(i) for i in range(1, 6)}
    photos = [(i, 999) for i in range(1, 6)] + [(i, 888) for i in range(1, 6)]
    assert find_edges(ls, photos, {}) == []


def test_same_seller_strict_attrs_without_photos():
    ls = {1: L(1, owner_id="A"), 2: L(2, owner_id="A", area_m2=69.3), 3: L(3, owner_id="A", area_m2=75)}
    pairs = {(a, b) for a, b, *_ in find_edges(ls, [], {})}
    assert pairs == {(1, 2)}


def test_override_wins():
    ls = {1: L(1, owner_id="A"), 2: L(2, owner_id="A")}
    assert find_edges(ls, [], {(1, 2): False}) == []
    assert [e[:2] for e in find_edges({1: L(1), 2: L(2, floor=1)}, [], {(1, 2): True})] == [(1, 2)]
