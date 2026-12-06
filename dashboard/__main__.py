"""`dashboard init` refreshes views and the restricted role; `dashboard serve` runs the web app."""
from __future__ import annotations

import argparse
import os

from .config import Settings
from .db import init


def main() -> None:
    p = argparse.ArgumentParser(prog="dashboard")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create/refresh dash_ views and the dashboard_app role")
    sv = sub.add_parser("serve", help="init, then serve on HOST:PORT")
    sv.add_argument("--host", default=os.getenv("DASHBOARD_HOST", "127.0.0.1"))
    sv.add_argument("--port", type=int, default=int(os.getenv("DASHBOARD_PORT", "8999")))
    a = p.parse_args()
    s = Settings()
    init(s.database_url)
    if a.cmd == "serve":
        import uvicorn

        from .app import create_app
        uvicorn.run(create_app(s), host=a.host, port=a.port, proxy_headers=False)


if __name__ == "__main__":
    main()
