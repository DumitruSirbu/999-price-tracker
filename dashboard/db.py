from __future__ import annotations

from contextlib import contextmanager
from importlib.resources import files

import psycopg
from psycopg.rows import dict_row
from psycopg.types.numeric import FloatLoader

SQL = files("dashboard") / "sql"
ROLE = "dashboard_app"


def init(url: str) -> None:
    """Create/refresh the dash_ views and the restricted role. Needs the scraper schema to exist."""
    with psycopg.connect(url, autocommit=False) as conn:
        row = conn.execute("SELECT to_regclass('public.listing')").fetchone()
        if row is None or row[0] is None:
            raise SystemExit("Tables missing: run `tracker init` first (the scraper owns the schema).")
        conn.execute((SQL / "views.sql").read_text())
        conn.execute((SQL / "role.sql").read_text())
        conn.commit()


@contextmanager
def connect(url: str):
    """A connection that acts as dashboard_app for its whole life: read everything, write only user_mark and
    match_override. RESET ROLE is never issued by the app."""
    with psycopg.connect(url, row_factory=dict_row, autocommit=False) as conn:
        conn.adapters.register_loader("numeric", FloatLoader)   # display only; floats are plenty for prices
        conn.execute(f"SET ROLE {ROLE}")
        conn.commit()
        yield conn
