"""Tiny database helper. One connection per call (no pool), autocommit."""
import psycopg
from psycopg.rows import dict_row

from . import config


def query(sql: str, params: tuple = ()) -> list[dict]:
    with psycopg.connect(config.DATABASE_URL, row_factory=dict_row, autocommit=True) as conn:
        return conn.execute(sql, params).fetchall()


def execute(sql: str, params: tuple = ()) -> dict | None:
    with psycopg.connect(config.DATABASE_URL, row_factory=dict_row, autocommit=True) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchone() if cur.description else None
