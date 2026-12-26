from tracker.places import locality_km, norm


def test_norm_diacritics_and_prefixes():
    assert norm("s. Hîncești") == norm("Hincesti") == "hincesti"
    assert norm("Durleşti") == norm("Durlești")


def test_chisinau_city_is_zero():
    assert locality_km("Chișinău", "Chișinău mun.") == 0.0


def test_same_name_resolved_by_raion():
    assert locality_km("Logănești", "Criuleni") == 16.9
    assert locality_km("Logănești", "Hîncești") == 25.6


def test_ambiguous_name_without_raion_is_unknown():
    assert locality_km("Logănești", None) is None   # 16.9 vs 25.6 km: too far apart to guess


def test_unknown_name():
    assert locality_km("Atlantis", "Ialoveni") is None


def test_empty_raion_row_does_not_match_every_raion():
    # Hruşeva (11.9 km) has no admin1 in GeoNames; it must not count as "same raion" for any region.
    from tracker.places import _index, norm
    assert any(p.raion == "" for p in _index()[norm("Hruşeva")])
    assert locality_km("Hruşeva", "Orhei") == 11.9   # single candidate: used as-is, not via raion match
