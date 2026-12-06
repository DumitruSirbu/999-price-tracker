"""Login for the one dashboard account: a salted scrypt hash of the password, and a throttle on wrong guesses.

Standard library only (hashlib.scrypt), so no new dependency. The stored form is
    scrypt:<log2 n>:<r>:<p>:<salt b64>:<hash b64>
with URL-safe base64 and ':' as separator: no '$', which docker compose would try to expand inside .env.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from collections.abc import Callable

from . import config

PREFIX = "scrypt"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _scrypt(password: str, salt: bytes, log_n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** log_n, r=r, p=p,
                          maxmem=config.SCRYPT_MAXMEM_BYTES, dklen=config.SCRYPT_DKLEN)


def hash_password(password: str) -> str:
    salt = os.urandom(config.SCRYPT_SALT_BYTES)
    log_n, r, p = config.SCRYPT_LOG_N, config.SCRYPT_R, config.SCRYPT_P
    return ":".join([PREFIX, str(log_n), str(r), str(p), _b64(salt), _b64(_scrypt(password, salt, log_n, r, p))])


def parse_hash(stored: str) -> tuple[int, int, int, bytes, bytes]:
    """Validate the stored hash; raises ValueError on any unexpected shape (the app then refuses to start)."""
    parts = stored.strip().split(":")
    if len(parts) != 6 or parts[0] != PREFIX:
        raise ValueError("not a scrypt hash made by `dashboard hash-password`")
    log_n, r, p = (int(x) for x in parts[1:4])
    if not (config.SCRYPT_LOG_N_MIN <= log_n <= config.SCRYPT_LOG_N_MAX and 1 <= r <= config.SCRYPT_R_MAX
            and 1 <= p <= config.SCRYPT_P_MAX):
        raise ValueError("scrypt parameters out of range")
    # scrypt needs about 128*r*(n + p + 2) bytes; past maxmem hashlib raises at login time, so refuse it at startup.
    if 128 * r * (2 ** log_n + p + 2) > config.SCRYPT_MAXMEM_BYTES:
        raise ValueError("scrypt parameters need more memory than SCRYPT_MAXMEM_BYTES")
    salt, digest = _unb64(parts[4]), _unb64(parts[5])
    if len(salt) < config.SCRYPT_MIN_BYTES or len(digest) < config.SCRYPT_MIN_BYTES:
        raise ValueError("salt or hash too short")
    return log_n, r, p, salt, digest


def verify_password(password: str, stored: str) -> bool:
    """Constant-time compare. A malformed hash never verifies (fail closed)."""
    try:
        log_n, r, p, salt, digest = parse_hash(stored)
        return hmac.compare_digest(_scrypt(password, salt, log_n, r, p), digest)
    except ValueError:      # bad shape, or hashlib refusing the parameters: never a 500, never a pass
        return False


class Throttle:
    """Wrong passwords per client: after LOGIN_MAX_FAILURES within LOGIN_WINDOW_S, every attempt (even a right
    one, or the guesser would just keep going) is refused for LOGIN_LOCKOUT_S. In memory: a restart clears it,
    which is fine for one user on his own machine. Behind Docker's port mapping every browser shares one
    client address, so in practice this is a global lock. A success does not clear the count: with one shared
    address that would let a guesser reset his tally whenever the owner logs in (decision 0007)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.fails: dict[str, list[float]] = {}
        self.locked_until: dict[str, float] = {}

    def wait_s(self, key: str) -> int:
        """Seconds left on a lockout, 0 if attempts are allowed."""
        left = self.locked_until.get(key, 0) - self.clock()
        return int(left) + 1 if left > 0 else 0

    def failed(self, key: str) -> None:
        now = self.clock()
        recent = [t for t in self.fails.get(key, []) if now - t < config.LOGIN_WINDOW_S] + [now]
        self.fails[key] = recent
        if len(recent) >= config.LOGIN_MAX_FAILURES:
            self.locked_until[key] = now + config.LOGIN_LOCKOUT_S
            self.fails[key] = []

