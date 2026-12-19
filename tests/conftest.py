import psycopg
import pytest

from app.config import get_settings
from app.database.db import admin_connection, ensure_runtime_role, init_schema, ping
from app.database.seed import seed


@pytest.fixture(scope="session")
def db():
    """Fresh seeded database. Skips DB tests when Postgres isn't running
    (start it with: docker compose up -d postgres)."""
    if get_settings().admin_database_url:
        try:
            init_schema()
            ensure_runtime_role()
        except psycopg.Error:
            pytest.skip("Postgres not reachable")
    if not ping():
        pytest.skip("Postgres not reachable")
    with admin_connection() as conn:
        seed(conn, reset=True)
    yield


@pytest.fixture
def fresh_db(db):
    """Re-seed before a test that changes business data (cancellations, refunds)."""
    with admin_connection() as conn:
        seed(conn, reset=True)
    yield


def tool_use(id_, name, **inp):
    return {"type": "tool_use", "id": id_, "name": name, "input": inp}


def finish(id_="f1", **overrides):
    args = {"intent": "track_order", "outcome": "answer", "response": "ok", "confidence": 0.9}
    args.update(overrides)
    return {"type": "tool_use", "id": id_, "name": "finish", "input": args}
