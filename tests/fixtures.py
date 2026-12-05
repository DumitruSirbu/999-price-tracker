"""Synthetic payloads shaped like live 999.md responses (values fabricated)."""

ADVERT = {
    "id": "100000001", "title": "Apartament cu 2 camere, 69 m², 4 etaj", "state": "AD_STATE_PUBLIC",
    "isExpired": False, "subCategory": {"id": 1404},
    "owner": {"id": "00000000-0000-0000-0000-000000000001", "login": "agency1"},
    "posted": "2026-10-09T12:53:02Z", "reseted": "2026-12-05T17:38:00Z", "expire": "2027-03-05T17:38:00Z",
    "groups": [
        {"title": "Tipul ofertei", "controls": [{"title": "Tipul ofertei", "feature": {"id": 1, "type": "FEATURE_OFFER_TYPE", "value": {"translated": "Vând", "value": 776}}}]},
        {"title": "Caracteristici", "controls": [
            {"title": "Autorul anunțului", "feature": {"id": 795, "type": "FEATURE_OPTIONS", "value": {"translated": "Agenție", "value": 18894}}},
            {"title": "Număr de camere", "feature": {"id": 241, "type": "FEATURE_OPTIONS", "value": {"translated": "Apartament cu 2 camere", "value": 894}}},
            {"title": "Suprafață totală", "feature": {"id": 244, "type": "FEATURE_INT_UNIT", "value": {"unit": "UNIT_METER_SQUARE", "value": 69}}},
            {"title": "Fond locativ", "feature": {"id": 852, "type": "FEATURE_OPTIONS", "value": {"translated": "Construcţii noi", "value": 19108}}},
            {"title": "Etaj", "feature": {"id": 248, "type": "FEATURE_OPTIONS", "value": {"translated": "4", "value": 929}}},
            {"title": "Număr de etaje", "feature": {"id": 249, "type": "FEATURE_OPTIONS", "value": {"translated": "9", "value": 896}}},
            {"title": "Starea apartamentului", "feature": {"id": 253, "type": "FEATURE_OPTIONS", "value": {"translated": "Euroreparație", "value": 916}}},
        ]},
        {"title": "Preț", "controls": [{"title": "Preț", "feature": {"id": 2, "type": "FEATURE_PRICE", "value": {"bargain": False, "measurement": "UNIT_EUR", "mode": "PM_FIXED", "unit": "UNIT_EUR", "value": 169900}}}]},
        {"title": "Titlu și text", "controls": [{"title": "Textul anunțului", "feature": {"id": 13, "type": "FEATURE_BODY", "value": {"ro": "Se vinde", "ru": "Продается"}}}]},
        {"title": "Regiune", "controls": [
            {"title": "Regiune", "feature": {"id": 7, "type": "FEATURE_OPTIONS", "value": {"translated": "Chișinău mun.", "value": 12900}}},
            {"title": "Localitate", "feature": {"id": 8, "type": "FEATURE_OPTIONS", "value": {"translated": "Chișinău", "value": 13859}}},
            {"title": "Sector", "feature": {"id": 9, "type": "FEATURE_OPTIONS", "value": {"translated": "Botanica", "value": 15665}}},
            {"title": "Stradă", "feature": {"id": 10, "type": "FEATURE_TEXT", "value": "bd. Exemplu"}},
            {"title": "Harta", "feature": {"id": 3, "type": "FEATURE_MAP_POINT", "value": {"lat": 46.99, "lon": 28.86, "zoom": 18}}},
        ]},
        {"title": "Media", "controls": [{"title": "Fotografii", "feature": {"id": 14, "type": "FEATURE_IMAGES", "value": ["a.jpg", "b.jpg"]}}]},
        {"title": "Contacte", "controls": [{"title": "Contacte", "feature": {"id": 16, "type": "FEATURE_CONTACTS", "value": {"phone_numbers": ["37360000000"]}}}]},
    ],
    "priceHistory": {"count": 1, "history": [{"priceValue": 169900, "priceCurrency": "UNIT_EUR", "date": "", "delta": None}]},
}

SEARCH_AD = {
    "id": "100000001", "title": "x", "state": "AD_STATE_PUBLIC", "reseted": "2026-12-05T17:35:00Z",
    "price": {"value": {"unit": "UNIT_EUR", "mode": "PM_FIXED", "value": 55000}},
    "offer": {"value": {"translated": "Vând", "value": 776}},
    "region": {"value": {"translated": "Ialoveni", "value": 12886}},
    "city": {"value": {"translated": "Bubuieci", "value": 1}},
}
