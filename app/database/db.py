"""Connection pools and startup initialisation. All queries are parameterised.

Administrative operations (schema creation, role/grant bootstrap, seeding) use
`admin_connection()` via `ADMIN_DATABASE_URL`. Application runtime queries use
`connection()` via `DATABASE_URL` (the restricted least-privilege role).
"""

from __future__ import annotations

import atexit
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings
from app.database.roles import ensure_runtime_role as _ensure_runtime_role

_SCHEMA = Path(__file__).with_name("schema.sql")
_pool: ConnectionPool | None = None
_admin_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    """Return the restricted runtime connection pool."""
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


def admin_pool() -> ConnectionPool:
    """Return the admin connection pool used for schema, roles, and seeding."""
    global _admin_pool
    if _admin_pool is None:
        admin_url = get_settings().admin_database_url
        if not admin_url:
            raise RuntimeError(
                "ADMIN_DATABASE_URL is not configured; refusing to run administrative "
                "database operations with the runtime connection."
            )
        _admin_pool = ConnectionPool(
            admin_url,
            min_size=1,
            max_size=2,
            timeout=5,
            kwargs={"row_factory": dict_row, "autocommit": True},
            open=True,
        )
        atexit.register(close_admin_pool)
    return _admin_pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def close_admin_pool() -> None:
    global _admin_pool
    if _admin_pool is not None:
        _admin_pool.close()
        _admin_pool = None


@contextmanager
def connection() -> Iterator[psycopg.Connection]:
    """Yield a restricted runtime database connection."""
    with pool().connection() as conn:
        yield conn


@contextmanager
def admin_connection() -> Iterator[psycopg.Connection]:
    """Yield an administrative database connection (schema, roles, seeding only)."""
    with admin_pool().connection() as conn:
        yield conn


def init_schema() -> None:
    """Apply idempotent schema and append-only audit triggers using the admin connection."""
    with admin_connection() as conn:
        conn.execute(_SCHEMA.read_text(encoding="utf-8"))


def ensure_runtime_role() -> None:
    """Idempotently create/update the restricted runtime role and grants."""
    settings = get_settings()
    with admin_connection() as conn:
        _ensure_runtime_role(
            conn,
            role_name=settings.app_db_user,
            password=settings.app_db_password,
        )


def init_db() -> None:
    """Create tables, enforce runtime role privileges, and seed once if empty."""
    from app.database.seed import seed

    init_schema()
    ensure_runtime_role()
    with admin_connection() as conn:
        if conn.execute("SELECT count(*) AS n FROM customers").fetchone()["n"] == 0:
            seed(conn)


def ping() -> bool:
    """Check runtime database connectivity."""
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False


def main() -> None:
    try:
        init_db()
    finally:
        close_admin_pool()


if __name__ == "__main__":
    main()
