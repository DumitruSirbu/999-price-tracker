"""The only place that talks to 999.md. Single connection, sequential, jittered, capped.

Politeness rules (hard):
* one request at a time, never concurrent;
* random pause between requests, never below the floors in config.py;
* a longer pause every LONG_PAUSE_EVERY requests;
* per-run request ceilings;
* on 429/403/5xx/challenge page: back off, and after a few in a row abort the run.
"""
from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import Any

import httpx

from . import config
from .config import Settings

log = logging.getLogger(__name__)


class Blocked(RuntimeError):
    """999.md is refusing us. Stop the run; try again another day."""


class BudgetExhausted(RuntimeError):
    """Per-run request ceiling reached."""


def _looks_like_challenge(resp: httpx.Response) -> bool:
    ctype = resp.headers.get("content-type", "")
    if "text/html" in ctype and resp.request.url.path.endswith("graphql"):
        return True
    head = resp.text[:2000].lower() if "text" in ctype else ""
    return "just a moment" in head or "cf-challenge" in head or "captcha" in head


class _Pacer:
    def __init__(self, lo: float, hi: float, budget: int, name: str,
                 sleep: Callable[[float], None] = time.sleep):
        self.lo, self.hi, self.budget, self.name = lo, hi, budget, name
        self.count = 0
        self._last = 0.0
        self._sleep = sleep

    def wait(self) -> None:
        if self.count >= self.budget:
            raise BudgetExhausted(f"{self.name}: per-run limit of {self.budget} requests reached")
        if self._last:
            target = random.uniform(self.lo, self.hi)  # noqa: S311 (politeness jitter, not crypto)
            if self.count and self.count % config.LONG_PAUSE_EVERY == 0:
                target += random.uniform(*config.LONG_PAUSE_RANGE_S)  # noqa: S311 (jitter, not crypto)
                log.info("%s: taking a longer pause (%.0fs)", self.name, target)
            elapsed = time.monotonic() - self._last
            if elapsed < target:
                self._sleep(target - elapsed)
        self._last = time.monotonic()
        self.count += 1


class Client:
    def __init__(self, settings: Settings, sleep: Callable[[float], None] = time.sleep,
                 transport: httpx.BaseTransport | None = None):
        self.s = settings
        self._sleep = sleep
        self.api = _Pacer(settings.api_min_delay, settings.api_max_delay,
                          settings.max_api_requests, "api", sleep)
        self.img = _Pacer(settings.img_min_delay, settings.img_max_delay,
                          settings.max_images, "img", sleep)
        self._http = httpx.Client(
            http2=False, timeout=30, transport=transport,
            headers={
                "User-Agent": config.USER_AGENT,
                "Accept-Language": "ro-RO,ro;q=0.9,ru;q=0.8,en;q=0.7",
            },
        )
        self._hard_errors = 0

    def close(self) -> None:
        self._http.close()

    # ---- error policy shared by API and image calls ----
    def _hard_error(self, what: str) -> None:
        self._hard_errors += 1
        if self._hard_errors >= config.MAX_CONSECUTIVE_HARD_ERRORS:
            raise Blocked(f"{what}: {self._hard_errors} hard errors in a row, aborting run")
        pause = config.BACKOFF_S[min(self._hard_errors - 1, len(config.BACKOFF_S) - 1)]
        log.warning("%s: backing off %ss", what, pause)
        self._sleep(pause)

    def graphql(self, query: str, variables: dict[str, Any] | None = None,
                lang: str = "ro") -> dict[str, Any]:
        while True:
            self.api.wait()
            try:
                resp = self._http.post(
                    config.GRAPHQL_URL,
                    json={"query": query, "variables": variables or {}},
                    headers={"Content-Type": "application/json", "lang": lang,
                             "Origin": "https://999.md", "Referer": "https://999.md/ro/"},
                )
            except httpx.TransportError as e:
                self._hard_error(f"network error {e!r}")
                continue
            if resp.status_code in (403, 429) or resp.status_code >= 500 or _looks_like_challenge(resp):
                self._hard_error(f"graphql HTTP {resp.status_code}")
                continue
            resp.raise_for_status()
            body = resp.json()
            if body.get("errors") and not body.get("data"):
                raise RuntimeError(f"GraphQL error: {body['errors'][:2]}")
            self._hard_errors = 0
            return body["data"]

    def image(self, name: str) -> bytes | None:
        """Fetch a 900x900 photo by 999 filename. None if it no longer exists."""
        while True:
            self.img.wait()
            try:
                resp = self._http.get(config.IMAGE_URL.format(name=name),
                                      headers={"Referer": "https://999.md/"})
            except httpx.TransportError as e:
                self._hard_error(f"image network error {e!r}")
                continue
            if resp.status_code == 404:
                self._hard_errors = 0
                return None
            if resp.status_code in (403, 429) or resp.status_code >= 500:
                self._hard_error(f"image HTTP {resp.status_code}")
                continue
            resp.raise_for_status()
            if not resp.headers.get("content-type", "").startswith("image/"):
                self._hard_error("image: non-image response")
                continue
            self._hard_errors = 0
            return resp.content
