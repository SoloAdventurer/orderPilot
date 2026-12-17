"""Connection pool and startup initialisation. All queries are parameterised."""

from __future__ import annotations

import atexit
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

_SCHEMA = Path(__file__).with_name("schema.sql")
_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            get_settings().database_url,
            min_size=1,
            max_size=10,
            timeout=5,
            kwargs={"row_factory": dict_row, "autocommit": True},
            open=True,
        )
        atexit.register(close_pool)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connection() -> Iterator[psycopg.Connection]:
    with pool().connection() as conn:
        yield conn


def init_schema() -> None:
    with connection() as conn:
        conn.execute(_SCHEMA.read_text(encoding="utf-8"))


def init_db() -> None:
    """Create tables and seed once if empty (one-command startup)."""
    from app.database.seed import seed

    init_schema()
    with connection() as conn:
        if conn.execute("SELECT count(*) AS n FROM customers").fetchone()["n"] == 0:
            seed(conn)


def ping() -> bool:
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False
