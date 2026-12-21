"""Demo identity and session handling. The customer identity comes from the
X-Customer-Id header (demo auth) and is bound to the session at creation."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Header, HTTPException
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.database.db import connection
from app.tools.schemas import CUSTOMER_ID_PATTERN

HISTORY_TURNS_KEPT = 10  # session context only; long-term memory is M2's Day 3 work


def authenticated_customer(
    x_customer_id: str = Header(..., pattern=CUSTOMER_ID_PATTERN, description="Demo identity"),
) -> str:
    with connection() as conn:
        found = conn.execute("SELECT 1 FROM customers WHERE customer_id = %s", (x_customer_id,)).fetchone()
    if not found:
        raise HTTPException(status_code=401, detail="Unknown customer.")
    return x_customer_id


def load_or_create_session(session_id: str | None, customer_id: str) -> tuple[str, list[dict[str, str]]]:
    now = datetime.now(timezone.utc)
    with connection() as conn:
        if session_id:
            row = conn.execute(
                "SELECT customer_id, expires_at, history FROM sessions WHERE session_id = %s", (session_id,)
            ).fetchone()
            # Same response for "missing" and "owned by someone else": no session probing.
            if row is None or row["customer_id"] != customer_id:
                raise HTTPException(status_code=404, detail="Session not found.")
            if row["expires_at"] < now:
                raise HTTPException(status_code=410, detail="Session expired. Start a new one.")
            return session_id, row["history"]
        new_id = f"SES-{uuid.uuid4().hex[:12]}"
        conn.execute(
            "INSERT INTO sessions (session_id, customer_id, expires_at) VALUES (%s, %s, %s)",
            (new_id, customer_id, now + timedelta(hours=get_settings().session_ttl_hours)),
        )
        return new_id, []


def append_history(session_id: str, history: list[dict[str, str]], user: str, assistant: str) -> None:
    # Postgres JSONB rejects U+0000; the request schema already refuses it, this covers model output.
    user, assistant = user.replace("\x00", ""), assistant.replace("\x00", "")
    turns = history + [{"role": "user", "content": user}, {"role": "assistant", "content": assistant}]
    with connection() as conn:
        conn.execute(
            "UPDATE sessions SET history = %s, last_seen = now() WHERE session_id = %s",
            (Jsonb(turns[-2 * HISTORY_TURNS_KEPT:]), session_id),
        )
