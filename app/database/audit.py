"""Append-only audit trail (C13). Never store message text or personal data here."""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

from app.database.db import connection


def write_audit_event(
    *,
    correlation_id: str,
    actor: str,
    action: str,
    outcome: str,
    session_id: str | None = None,
    resource: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO audit_events (correlation_id, session_id, actor, action, resource, outcome, details) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (correlation_id, session_id, actor, action, resource, outcome, Jsonb(details or {})),
        )
