"""One-off scrub of phone numbers already stored in free text (rows saved before masking at ingest,
2026-12-06). Idempotent: rows with nothing to mask are not touched. No network."""
from __future__ import annotations

from .db import Jsonb
from .normalize import clean_features, mask_phones

TEXT_COLS = ("title", "body_ro", "body_ru", "owner_login", "street", "house_no")


def scrub_phones(conn) -> dict:
    changed = 0
    rows = conn.execute(f"SELECT id, {', '.join(TEXT_COLS)}, features FROM listing").fetchall()  # noqa: S608
    for r in rows:
        new = {c: mask_phones(r[c]) for c in TEXT_COLS}
        feats = clean_features(r["features"]) if isinstance(r["features"], dict) else r["features"]
        if all(new[c] == r[c] for c in TEXT_COLS) and feats == r["features"]:
            continue
        sets = ", ".join(f"{c}=%({c})s" for c in TEXT_COLS)
        conn.execute(f"UPDATE listing SET {sets}, features=%(features)s WHERE id=%(id)s",  # noqa: S608
                     new | {"features": Jsonb(feats) if feats is not None else None, "id": r["id"]})
        changed += 1
    conn.commit()
    return {"rows": len(rows), "scrubbed": changed}
