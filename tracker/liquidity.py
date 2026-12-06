"""Liquidity ("probabil vândut") audit log. The status itself is the live view listing_liquidity
(schema.sql, decision 0004); this records every change of it, so a tag set and later cleared by a
repost stays auditable. No network."""
from __future__ import annotations


def log_liquidity(conn) -> dict:
    """Append a liquidity_event for every listing whose (exit_status, confidence) differs from its last
    event. Listings that were only ever 'active' get no rows."""
    rows = conn.execute(
        """INSERT INTO liquidity_event (listing_id, at, exit_status, confidence, days_on_market, prev_status)
           SELECT v.listing_id,
                  -- a listing's first event is dated at its removal, so the deploy-day backfill isn't misdated
                  CASE WHEN last.exit_status IS NULL THEN COALESCE(v.removed_at, now()) ELSE now() END,
                  v.exit_status, v.confidence, v.days_on_market, last.exit_status
           FROM listing_liquidity v
           LEFT JOIN LATERAL (SELECT e.exit_status, e.confidence FROM liquidity_event e
                              WHERE e.listing_id = v.listing_id ORDER BY e.at DESC, e.id DESC LIMIT 1) last ON true
           WHERE (last.exit_status IS NULL AND v.exit_status NOT IN ('active', 'checking'))
              OR (last.exit_status IS NOT NULL
                  AND (last.exit_status, last.confidence) IS DISTINCT FROM (v.exit_status, v.confidence))
           RETURNING exit_status""").fetchall()
    conn.commit()
    out: dict[str, int] = {}
    for r in rows:
        out[r["exit_status"]] = out.get(r["exit_status"], 0) + 1
    return out
