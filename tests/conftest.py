import pytest

from app.database.db import connection, init_schema, ping
from app.database.seed import seed


@pytest.fixture(scope="session")
def db():
    """Fresh seeded database. Skips DB tests when Postgres isn't running
    (start it with: docker compose up -d postgres)."""
    if not ping():
        pytest.skip("Postgres not reachable")
    init_schema()
    with connection() as conn:
        seed(conn, reset=True)
    yield


@pytest.fixture
def fresh_db(db):
    """Re-seed before a test that changes business data (cancellations, refunds)."""
    with connection() as conn:
        seed(conn, reset=True)
    yield


def tool_use(id_, name, **inp):
    return {"type": "tool_use", "id": id_, "name": name, "input": inp}


def finish(id_="f1", **overrides):
    args = {"intent": "track_order", "outcome": "answer", "response": "ok", "confidence": 0.9}
    args.update(overrides)
    return {"type": "tool_use", "id": id_, "name": "finish", "input": args}
