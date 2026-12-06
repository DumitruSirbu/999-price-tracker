"""GraphQL documents for 999.md's (unofficial) site API. Verified live 2026-12-05."""

TS = '(input:{format:"2006-01-02T15:04:05Z07:00"})'  # Go layout -> RFC3339

SEARCH = f"""
query Search($input: Ads_SearchInput!) {{
  searchAds(input: $input) {{
    count
    ads {{
      id title state
      reseted{TS}
      price: feature(id: 2) {{ value }}
      offer: feature(id: 1) {{ value }}
      region: feature(id: 7) {{ value }}
      city: feature(id: 8) {{ value }}
    }}
  }}
}}
"""

ADVERT = f"""
query Advert($id: String!) {{
  advert(input: {{id: $id}}) {{
    id title state isExpired
    subCategory {{ id }}
    owner {{ id login }}
    posted{TS} reseted{TS} expire{TS}
    groups(placement: VIEW_ONE_DESKTOP) {{
      title
      controls {{ title feature {{ id type value }} }}
    }}
    priceHistory {{ count history {{ priceValue priceCurrency date delta }} }}
  }}
}}
"""

RATES = """
{ getMainCurrenciesRates { mainCurrenciesRates { key ratios { key value } } } }
"""

PAGE_SIZE = 200  # verified: the API accepts 200 per page


def search_input(subcategory_id: int, raions: tuple[int, ...], skip: int,
                 limit: int = PAGE_SIZE, offer_types: tuple[int, ...] = ()) -> dict:
    return {
        "source": "AD_SOURCE_DESKTOP_REDESIGN",
        "subCategoryId": subcategory_id,
        "sort": "SORT_ADS_DATE_DESC",
        "filters": [
            {"filterId": 32, "features": [{"featureId": 7, "optionIds": list(raions)}]},
        ] + ([{"filterId": 16, "features": [{"featureId": 1, "optionIds": list(offer_types)}]}]
             if offer_types else []),
        "pagination": {"limit": limit, "skip": skip},
    }
