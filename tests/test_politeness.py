import httpx
import pytest

from tracker import config
from tracker.client import Blocked, BudgetExhausted, Client
from tracker.config import Settings


def test_env_cannot_go_below_floors(monkeypatch):
    monkeypatch.setenv("API_MIN_DELAY_S", "0")
    monkeypatch.setenv("API_MAX_DELAY_S", "0.1")
    monkeypatch.setenv("MAX_API_REQUESTS_PER_RUN", "999999")
    s = Settings()
    assert s.api_min_delay >= config.API_MIN_DELAY_FLOOR_S
    assert s.api_max_delay >= config.API_MAX_DELAY_FLOOR_S
    assert s.max_api_requests <= config.API_REQUESTS_PER_RUN_CEILING


def _client(handler, monkeypatch, budget="50"):
    monkeypatch.setenv("MAX_API_REQUESTS_PER_RUN", budget)
    slept = []
    c = Client(Settings(), sleep=slept.append, transport=httpx.MockTransport(handler))
    return c, slept


def test_requests_are_spaced(monkeypatch):
    c, slept = _client(lambda r: httpx.Response(200, json={"data": {"ok": 1}}), monkeypatch)
    for _ in range(5):
        c.graphql("{ok}")
    # 4 gaps, each at least the floor (time.monotonic barely moves since sleep is mocked)
    gaps = [s for s in slept if s >= config.API_MIN_DELAY_FLOOR_S - 0.5]
    assert len(gaps) == 4


def test_budget_enforced(monkeypatch):
    c, _ = _client(lambda r: httpx.Response(200, json={"data": {"ok": 1}}), monkeypatch, budget="2")
    c.graphql("{ok}"); c.graphql("{ok}")
    with pytest.raises(BudgetExhausted):
        c.graphql("{ok}")


def test_429_backs_off_then_aborts(monkeypatch):
    c, slept = _client(lambda r: httpx.Response(429), monkeypatch)
    with pytest.raises(Blocked):
        c.graphql("{ok}")
    assert config.BACKOFF_S[0] in slept and config.BACKOFF_S[1] in slept


def test_challenge_page_counts_as_block(monkeypatch):
    html = httpx.Response(200, headers={"content-type": "text/html"}, text="<title>Just a moment...</title>")
    c, _ = _client(lambda r: html, monkeypatch)
    with pytest.raises(Blocked):
        c.graphql("{ok}")


def test_floors_themselves_not_lowered():
    # Comparing Settings to config.* alone can't catch someone lowering the constants,
    # so pin the agreed absolute minimums here. Changing these needs Dima's explicit OK.
    assert config.API_MIN_DELAY_FLOOR_S >= 6
    assert config.API_MAX_DELAY_FLOOR_S >= 12
    assert config.IMG_MIN_DELAY_FLOOR_S >= 1
    assert config.API_REQUESTS_PER_RUN_CEILING <= 3000
    assert config.IMAGES_PER_RUN_CEILING <= 10000
    assert config.MAX_CONSECUTIVE_HARD_ERRORS <= 3


def test_local_storage_check(tmp_path, monkeypatch):
    from tracker.images import storage_check
    monkeypatch.setenv("IMAGE_STORAGE", "local")
    monkeypatch.setenv("IMAGE_LOCAL_DIR", str(tmp_path))
    assert storage_check(Settings()).startswith("local storage OK")
    assert not any(tmp_path.rglob("probe.txt"))


def test_storage_check_mismatch_raises_even_without_asserts(tmp_path, monkeypatch):
    # A plain assert would vanish under `python -O` and report a broken store as OK.
    from tracker import images
    monkeypatch.setenv("IMAGE_STORAGE", "local")
    monkeypatch.setenv("IMAGE_LOCAL_DIR", str(tmp_path))
    monkeypatch.setattr(images.Storage, "get", lambda self, key: b"corrupt")
    with pytest.raises(RuntimeError, match="read-back mismatch"):
        images.storage_check(Settings())


def test_s3_requires_all_settings(monkeypatch):
    import pytest as _p

    from tracker.images import Storage
    monkeypatch.setenv("IMAGE_STORAGE", "s3")
    for k in ("S3_ENDPOINT_URL", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(k, raising=False)
    with _p.raises(RuntimeError):
        Storage(Settings())
