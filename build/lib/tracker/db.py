from __future__ import annotations

from contextlib import contextmanager
from importlib.resources import files

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SCHEMA = files("tracker") / "schema.sql"  # shipped inside the package, so it works when pip-installed


@contextmanager
def connect(url: str):
    with psycopg.connect(url, row_factory=dict_row, autocommit=False) as conn:
        yield conn


def init_schema(conn) -> None:
    conn.execute(SCHEMA.read_text())
    conn.commit()


def start_run(conn, command: str) -> int:
    rid = conn.execute("INSERT INTO run_log (command) VALUES (%s) RETURNING id", (command,)).fetchone()["id"]
    conn.commit()
    return rid


def finish_run(conn, rid: int, api: int, img: int, status: str, note: str = "") -> None:
    conn.rollback()  # drop any half-finished transaction before logging
    conn.execute(
        "UPDATE run_log SET finished_at=now(), api_requests=%s, img_requests=%s, status=%s, note=%s WHERE id=%s",
        (api, img, status, note[:2000], rid))
    conn.commit()


def eur(conn, amount: float | None, ccy: str | None) -> float | None:
    if amount is None or ccy is None:
        return None
    if ccy == "EUR":
        return amount
    row = conn.execute(
        "SELECT eur_per_unit FROM fx_rate WHERE currency=%s ORDER BY day DESC LIMIT 1", (ccy,)).fetchone()
    return round(amount * float(row["eur_per_unit"]), 2) if row else None


__all__ = ["connect", "init_schema", "start_run", "finish_run", "eur", "Jsonb"]
