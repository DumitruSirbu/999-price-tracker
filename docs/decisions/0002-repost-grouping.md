# 0002 Grouping reposts into properties (2026-12-05)

**Decision.** Every ad belongs to a `property`. Two ads join when:
- they share >= 2 photos (pHash distance <= 4) and attributes are compatible; or
- they share 1 photo and the same seller (999 account id or hashed phone); or
- same seller and strictly identical attributes (area within 1%, same rooms, floor, street).
Photos used by >= 3 sellers or >= 12 ads are "generic" (developer renders, stock) and ignored.
Compatible = same subcategory and offer type, same rooms/floor/floors when both known, area within 5%,
same locality. Manual overrides (match_override) always win. Property ids stay stable across runs.

**Why.** Details alone false-merge identical units in new blocks; photos alone false-merge units that
share developer renders. Requiring both cuts both error types.

**Known gaps.** Union-find is transitive, so a "never merge" override can be bypassed through a third ad.
Thresholds are first guesses; tune on real data and record the change here as a new decision.
