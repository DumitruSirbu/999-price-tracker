"""Dashboard login: one account, password stored as a scrypt hash, lockout after repeated wrong guesses."""
import base64
import os

import pytest

from dashboard import auth, config

URL = os.getenv("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
PW = "correct horse battery"


def test_hash_roundtrip_salted_and_safe_in_env_files():
    h1, h2 = auth.hash_password(PW), auth.hash_password(PW)
    assert h1 != h2                                         # salted
    assert auth.verify_password(PW, h1) and not auth.verify_password(PW + "x", h1)
    assert PW not in h1 and "$" not in h1 and "#" not in h1 and " " not in h1   # compose/.env would mangle these
    assert h1.startswith(f"scrypt:{config.SCRYPT_LOG_N}:")


@pytest.mark.parametrize("bad", ["", "pw", "bcrypt:15:8:1:aaaa:bbbb", "scrypt:30:8:1:" + "a" * 22 + ":" + "b" * 43,
                                 "scrypt:15:8:1:YQ:YQ", "scrypt:x:8:1:aaaa:bbbb",
                                 # valid shape, but needs more than SCRYPT_MAXMEM_BYTES: hashlib would raise at login
                                 "scrypt:16:8:1:" + "a" * 22 + ":" + "b" * 43])
def test_malformed_hash_never_verifies(bad):
    assert not auth.verify_password(PW, bad)
    with pytest.raises(ValueError):
        auth.parse_hash(bad)


def test_throttle_locks_after_max_failures_and_expires():
    now = [1000.0]
    t = auth.Throttle(clock=lambda: now[0])
    for _ in range(config.LOGIN_MAX_FAILURES - 1):
        t.failed("ip")
    assert t.wait_s("ip") == 0
    t.failed("ip")
    assert 0 < t.wait_s("ip") <= config.LOGIN_LOCKOUT_S + 1 and t.wait_s("other") == 0
    now[0] += config.LOGIN_LOCKOUT_S + 1
    assert t.wait_s("ip") == 0
    # failures older than the window don't add up
    for _ in range(config.LOGIN_MAX_FAILURES - 1):
        t.failed("ip")
    now[0] += config.LOGIN_WINDOW_S + 1
    t.failed("ip")
    assert t.wait_s("ip") == 0


def test_app_refuses_a_malformed_hash():
    from dashboard.app import create_app
    from dashboard.config import Settings
    with pytest.raises(SystemExit, match="DASHBOARD_PASSWORD_HASH"):
        create_app(Settings(password_hash="scrypt:nope", password=""))
    with pytest.raises(SystemExit, match="hash-password"):
        create_app(Settings(password_hash="", password=""))


def test_hash_password_command_prints_a_working_line(monkeypatch, capsys):
    from dashboard import __main__ as cli
    answers = iter([PW, PW])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    monkeypatch.setattr(cli.sys, "argv", ["dashboard", "hash-password"])
    cli.main()                                   # must not touch the database (no DATABASE_URL needed)
    line = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("DASHBOARD_PASSWORD_HASH=")][0]
    assert auth.verify_password(PW, line.split("=", 1)[1]) and PW not in line
    short = iter(["short", "short"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(short))
    with pytest.raises(SystemExit):
        cli.main()


def _app(**kw):
    from fastapi.testclient import TestClient

    from dashboard.app import create_app
    from dashboard.config import Settings
    return TestClient(create_app(Settings(database_url=URL or "postgresql://x/y", user="admin", **kw)))


def test_login_with_stored_hash_and_lockout(monkeypatch):
    monkeypatch.setattr(config, "LOGIN_FAIL_DELAY_S", 0)
    c = _app(password_hash=auth.hash_password(PW), password="")
    ok = c.post("/login", data={"user": "admin", "password": PW, "next": "/static/style.css"}, follow_redirects=False)
    assert ok.status_code == 303 and "dash_session=" in ok.headers["set-cookie"]
    hdr = ok.headers["set-cookie"].lower()
    assert "httponly" in hdr and "samesite=lax" in hdr and "path=/" in hdr
    c.cookies.clear()
    for _ in range(config.LOGIN_MAX_FAILURES):
        assert c.post("/login", data={"user": "admin", "password": "guess"}).status_code == 401
    locked = c.post("/login", data={"user": "admin", "password": PW}, follow_redirects=False)
    assert locked.status_code == 429 and "Prea multe" in locked.text and "set-cookie" not in locked.headers


def test_basic_auth_guesses_count_toward_the_lockout(monkeypatch):
    monkeypatch.setattr(config, "LOGIN_FAIL_DELAY_S", 0)
    c = _app(password_hash=auth.hash_password(PW), password="")
    basic = lambda pw: {"Authorization": "Basic " + base64.b64encode(f"admin:{pw}".encode()).decode()}
    for _ in range(config.LOGIN_MAX_FAILURES):
        assert c.get("/trends", headers=basic("guess"), follow_redirects=False).status_code == 303
    # locked now: the right password is refused too, on both doors
    assert c.get("/trends", headers=basic(PW), follow_redirects=False).status_code == 303
    assert c.post("/login", data={"user": "admin", "password": PW}).status_code == 429


@needs_db
def test_security_headers_on_pages():
    c = _app(password_hash=auth.hash_password(PW), password="")
    r = c.get("/login")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "same-origin"


def test_parallel_guesses_cannot_slip_past_the_lockout(monkeypatch):
    """All guesses sent at once must still stop at LOGIN_MAX_FAILURES checks."""
    import asyncio

    import httpx

    from dashboard.app import create_app
    from dashboard.config import Settings
    monkeypatch.setattr(config, "LOGIN_FAIL_DELAY_S", 0)
    checks = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda pw, h: checks.append(pw) or real(pw, h))
    app = create_app(Settings(database_url="postgresql://x/y", user="admin", password_hash=auth.hash_password(PW),
                              password=""))

    async def burst():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return await asyncio.gather(*[c.post("/login", data={"user": "admin", "password": f"g{i}"})
                                          for i in range(4 * config.LOGIN_MAX_FAILURES)])
    codes = [r.status_code for r in asyncio.run(burst())]
    assert len(checks) == config.LOGIN_MAX_FAILURES
    assert codes.count(401) == config.LOGIN_MAX_FAILURES and codes.count(429) == 3 * config.LOGIN_MAX_FAILURES


def test_session_cookie_cannot_be_forged_from_env(monkeypatch):
    """The signing key must not come from .env: a cookie from one app is worthless to another with the same .env."""
    h = auth.hash_password(PW)
    a, b = _app(password_hash=h, password=""), _app(password_hash=h, password="")
    ok = a.post("/login", data={"user": "admin", "password": PW, "next": "/static/style.css"}, follow_redirects=False)
    cookie = ok.cookies["dash_session"]
    import hashlib
    import hmac
    exp = cookie.split(".")[0]
    old_style = exp + "." + hmac.new(hashlib.sha256(b"dash-session:" + h.encode()).digest(), exp.encode(),
                                     hashlib.sha256).hexdigest()
    for v in (cookie, old_style):
        b.cookies.set("dash_session", v)
        assert b.get("/trends", follow_redirects=False).status_code == 303
