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


class UnreadablePhoto(Exception):
    """The downloaded bytes are not a picture we can decode. Hashing and storage errors are ours, not this."""


def _signed64(h: imagehash.ImageHash) -> int:
    v = int(str(h), 16)
    return v - (1 << 64) if v >= (1 << 63) else v


def process(raw: bytes) -> tuple[bytes, dict]:
    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as e:
        raise UnreadablePhoto(type(e).__name__) from e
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
            if not (s.s3_endpoint_url and s.s3_bucket and s.s3_key_id and s.s3_secret):
                raise RuntimeError("IMAGE_STORAGE=s3 needs S3_ENDPOINT_URL, S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY")
            self.s3 = boto3.client("s3", endpoint_url=s.s3_endpoint_url, region_name="auto",  # R2 wants "auto"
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


    def get(self, key: str) -> bytes:
        if self.kind == "s3":
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return (self.root / key).read_bytes()

    def delete(self, key: str) -> None:
        """Only used by storage-check for its own probe object."""
        if self.kind == "s3":
            self.s3.delete_object(Bucket=self.bucket, Key=key)
        else:
            (self.root / key).unlink(missing_ok=True)


def storage_check(settings: Settings) -> str:
    """Write, read back and delete one tiny object. No 999.md traffic."""
    st = Storage(settings)
    key, data = "_healthcheck/probe.txt", b"ok"
    st.put(key, data)
    if st.get(key) != data:  # not assert: `python -O` strips asserts and the check would always pass
        raise RuntimeError("storage check: read-back mismatch")
    st.delete(key)
    return f"{st.kind} storage OK" + (f" (bucket {st.bucket})" if st.kind == "s3" else f" ({st.root})")


def upload_local_to_s3(conn, settings: Settings) -> dict:
    """One-off: copy photos already saved in the local dir to S3/R2. Local files are left in place."""
    if settings.image_storage != "s3":
        raise RuntimeError("set IMAGE_STORAGE=s3 first")
    st = Storage(settings)
    root = Path(settings.image_local_dir)
    done = missing = 0
    for r in conn.execute("SELECT DISTINCT storage_key FROM photo WHERE storage_key IS NOT NULL"):
        p = root / r["storage_key"]
        if p.exists():
            st.put(r["storage_key"], p.read_bytes()); done += 1
        else:
            missing += 1
    return {"uploaded": done, "missing_locally": missing}


def usable_photo_names(raw: object) -> list[str]:
    """The photo filenames worth requesting. 999 sometimes lists empty strings among the real names; requesting
    one fetches the bare image directory, which answers with a page instead of a picture and counts as a hard
    error (three end the run, 2026-12-27). Anything that is not a plain non-empty filename is skipped."""
    if not isinstance(raw, list):
        return []
    return [n.strip() for n in raw if isinstance(n, str) and n.strip() and "/" not in n]


def fetch_images(conn, client: Client, settings: Settings, limit_listings: int) -> dict:
    store = Storage(settings)
    rows = conn.execute(
        """SELECT id, features->'14'->'value' AS names FROM listing
           WHERE NOT images_done AND detail_fetched_at IS NOT NULL
             AND (removed_at IS NULL OR removed_at > now() - %s * interval '1 day')
             AND in_scope IS NOT FALSE   -- undecided ads get photos too, so reposts can be matched
           -- just-removed ads last: what the CDN answers for a deleted ad's photo is unverified, and a 403
           -- there counts as a block and ends the run (decision 0004)
           ORDER BY (removed_at IS NOT NULL),
                    array_position(%s::int[], subcategory_id) NULLS LAST,  -- land, houses, apartments; newest first in each
                    first_seen_at DESC LIMIT %s""",
        (config.REMOVED_PHOTO_WINDOW_DAYS, list(config.BACKFILL_ORDER), limit_listings)).fetchall()
    stats = {"listings": 0, "downloaded": 0, "reused": 0, "missing": 0}
    bad_in_a_row = 0
    for r in rows:
        names = usable_photo_names(r["names"])[: settings.images_per_listing]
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
                    try:
                        data, m = process(raw)
                        bad_in_a_row = 0
                    except UnreadablePhoto as e:  # skip this photo, not the whole run
                        bad_in_a_row += 1
                        if bad_in_a_row >= config.MAX_CONSECUTIVE_BAD:
                            raise
                        log.warning("photo %s: unreadable: %s", name, e)
                        conn.execute("INSERT INTO photo (source_name, failed, fetched_at) VALUES (%s,true,now()) "
                                     "ON CONFLICT DO NOTHING", (name,))
                        stats["unreadable"] = stats.get("unreadable", 0) + 1
                        continue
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
