"""`dashboard init` refreshes views and the restricted role; `dashboard serve` runs the web app;
`dashboard hash-password` makes the DASHBOARD_PASSWORD_HASH line for .env."""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from .config import Settings
from .db import init


def main() -> None:
    p = argparse.ArgumentParser(prog="dashboard")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create/refresh dash_ views and the dashboard_app role")
    sv = sub.add_parser("serve", help="init, then serve on HOST:PORT")
    sv.add_argument("--host", default=os.getenv("DASHBOARD_HOST", "127.0.0.1"))
    sv.add_argument("--port", type=int, default=int(os.getenv("DASHBOARD_PORT", "8999")))
    sub.add_parser("hash-password", help="ask for a password, print the DASHBOARD_PASSWORD_HASH line for .env")
    a = p.parse_args()
    if a.cmd == "hash-password":
        hash_password_cmd()
        return
    s = Settings()
    init(s.database_url)
    if a.cmd == "serve":
        import uvicorn

        from .app import create_app
        uvicorn.run(create_app(s), host=a.host, port=a.port, proxy_headers=False)


def hash_password_cmd() -> None:
    """Typed twice, never echoed, never written anywhere by us: only its hash is printed."""
    from . import auth, config
    pw = getpass.getpass("Parola nouă pentru dashboard: ")
    if len(pw) < config.PASSWORD_MIN_LEN:
        sys.exit(f"Prea scurtă: cel puțin {config.PASSWORD_MIN_LEN} caractere.")
    if getpass.getpass("Încă o dată: ") != pw:
        sys.exit("Parolele nu coincid.")
    print("\nPune linia de mai jos în .env (în locul liniei DASHBOARD_PASSWORD=...):\n")
    print(f"DASHBOARD_PASSWORD_HASH={auth.hash_password(pw)}")


if __name__ == "__main__":
    main()
