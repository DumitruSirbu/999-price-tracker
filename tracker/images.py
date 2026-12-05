"""Download photos once, hash them, store a 1024px WebP copy (local dir or S3/R2)."""
from __future__ import annotations

import hashlib
import io
import logging
from pathlib import Path

import imagehash
from PIL import Image

from . import config
from .client import BudgetExhausted, Client
from .config import Settings

log = logging.getLogger(__name__)

MAX_SIDE = 1024
WEBP_QUALITY = 78


def _signed64(h: imagehash.ImageHash) -> int:
    v = int(str(h), 16)
    return v - (1 << 64) if v >= (1 << 63) else v


def process(raw: bytes) -> tuple[bytes, dict]:
    img = Image.open(io.BytesIO(raw))
    img = img.convert("RGB")
    meta = {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "phash": _signed64(imagehash.phash(img)),
        "dhash": _signed64(imagehash.dhash(img)),
    }
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "WEBP", quality=WEBP_QUALITY, method=6)
    data = out.getvalue()
    meta.update(width=img.width, height=img.height, bytes=len(data))
    return data, meta


class Storage:
    def __init__(self, s: Settings):
        self.kind = s.image_storage
        if self.kind == "s3":
            import boto3
            self.bucket = s.s3_bucket
            self.s3 = boto3.client("s3", endpoint_url=s.s3_endpoint_url,
                                   aws_access_key_id=s.s3_key_id, aws_secret_access_key=s.s3_secret)
        else:
            self.root = Path(s.image_local_dir)

    def put(self, key: str, data: bytes) -> None:
        if self.kind == "s3":
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType="image/webp",
                               CacheControl="public, max-age=31536000, immutable")
        else:
            p = self.root / key
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)


def fetch_images(conn, client: Client, settings: Settings, limit_listings: int) -> dict:
    store = Storage(settings)
    rows = conn.execute(
        """SELECT id, features->'14'->'value' AS names FROM listing
           WHERE NOT images_done AND detail_fetched_at IS NOT NULL AND removed_at IS NULL
             AND (dist_center_km IS NULL OR dist_center_km <= %s)
           ORDER BY first_seen_at DESC LIMIT %s""", (config.RADIUS_KM, limit_listings)).fetchall()
    stats = {"listings": 0, "downloaded": 0, "reused": 0, "missing": 0}
    for r in rows:
        names = (r["names"] or [])[: settings.images_per_listing]
        try:
            for pos, name in enumerate(names):
                ph = conn.execute("SELECT id FROM photo WHERE source_name=%s", (name,)).fetchone()
                if ph is None:
                    raw = client.image(name)
                    if raw is None:
                        conn.execute("INSERT INTO photo (source_name, failed, fetched_at) VALUES (%s,true,now()) "
                                     "ON CONFLICT DO NOTHING", (name,))
                        stats["missing"] += 1
                        continue
                    data, m = process(raw)
                    key = f"{m['sha256'][:2]}/{m['sha256']}.webp"
                    dup = conn.execute("SELECT storage_key FROM photo WHERE sha256=%s AND storage_key IS NOT NULL "
                                       "LIMIT 1", (m["sha256"],)).fetchone()
                    if dup is None:
                        store.put(key, data)
                    ph = conn.execute(
                        """INSERT INTO photo (source_name, sha256, phash, dhash, storage_key, width, height, bytes, fetched_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,now())
                           ON CONFLICT (source_name) DO UPDATE SET sha256=EXCLUDED.sha256 RETURNING id""",
                        (name, m["sha256"], m["phash"], m["dhash"], key, m["width"], m["height"], m["bytes"])).fetchone()
                    stats["downloaded"] += 1
                else:
                    stats["reused"] += 1
                conn.execute("INSERT INTO listing_photo (listing_id, photo_id, position) VALUES (%s,%s,%s) "
                             "ON CONFLICT DO NOTHING", (r["id"], ph["id"], pos))
                conn.commit()
        except BudgetExhausted:
            conn.commit()
            break
        conn.execute("UPDATE listing SET images_done=true WHERE id=%s", (r["id"],))
        conn.commit()
        stats["listings"] += 1
    return stats
