# 0003 Scope = 25 km from Chișinău centre, enforced per ad (2026-12-05)

Supersedes the scope part of 0001 (5 whole raions, 30 km applied only to photos).

**Decision.** Radius 25 km straight-line from Piața Marii Adunări Naționale (Dima's choice).
- Sweep the raions that intersect the circle (Chișinău mun., Ialoveni, Strășeni, Criuleni, Anenii Noi,
  Hîncești, Dubăsari). Search pages are cheap (200 ads each); details and photos are the expensive part.
- Each ad's village (999 feature 8) is looked up in a GeoNames extract (tracker/places.csv).
  Village > 25 + 3 km: never stored. Village <= 25 km: in scope. 25–28 km or unknown name: details are
  fetched and the map pin decides; no pin and unknown village stays undecided (in_scope NULL).
- Map pin always wins over the village distance.
- Out-of-scope rows already stored are kept (add-only rule) with in_scope=false and are not refreshed.

**Why not filter by village id on 999's side?** It would need the full village-id list from 999's
dependent filter options; doable later, but the saving is a handful of search pages per day.
