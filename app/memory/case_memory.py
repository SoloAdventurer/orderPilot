"""Case memory (spec section 9; policy in docs/memory.md).

What is written: structured facts produced by the backend (order IDs a tool verified for this
customer, case references, executed or declined actions), never customer message text.
Who can read it: only the same customer. Every query filters on the customer_id of the
authenticated session; there is no API that takes a customer_id from the request or the model.
Retention: MEMORY_TTL_DAYS (default 30); expired rows are never read and are purged at start-up.
Deletion: `forget(customer_id)` (DELETE /memory) removes all of a customer's rows.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg.types.json import Jsonb

from app.config import get_settings
from app.database.db import connection
from app.tools.schemas import ORDER_ID_PATTERN

MAX_FACTS = 8
_CASE_ID = re.compile(r"^CASE-[0-9a-f]{8}$")


def _write(customer_id: str, session_id: str, kind: str, fact: dict[str, Any], order_id: str | None) -> None:
    if order_id is not None and not re.match(ORDER_ID_PATTERN, order_id):
        return
    expires = datetime.now(timezone.utc) + timedelta(days=get_settings().memory_ttl_days)
    with connection() as conn:
        conn.execute(
            "INSERT INTO case_memory (customer_id, session_id, order_id, kind, fact, expires_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (customer_id, session_id, order_id, kind, Jsonb(fact), expires),
        )


def remember_turn(*, customer_id: str, session_id: str, intent: str | None, outcome: str,
                  order_id: str | None, case_id: str | None, evidence: list[dict[str, Any]],
                  pending_action: dict[str, Any] | None, decision: str | None = None,
                  action_result: dict[str, Any] | None = None) -> None:
    """Write rules: only facts the backend produced or verified this turn."""
    verified_orders = {e["ref"] for e in evidence if e.get("kind") in ("order", "tracking", "eligibility", "action")}
    if case_id and _CASE_ID.match(case_id):
        queue = next((e["text"] for e in evidence if e.get("kind") == "case" and e.get("ref") == case_id), "")
        _write(customer_id, session_id, "case_opened", {"case_id": case_id, "summary": queue[:80]},
               order_id if order_id in verified_orders else None)
    if decision and pending_action:
        target = pending_action["arguments"]["order_id"]
        if decision == "approved" and action_result:
            _write(customer_id, session_id, "action_executed",
                   {"action": pending_action["tool"], **{k: str(v) for k, v in action_result.items()}}, target)
        elif decision == "rejected":
            _write(customer_id, session_id, "approval_rejected", {"action": pending_action["tool"]}, target)
    elif order_id and order_id in verified_orders:
        _write(customer_id, session_id, "order_discussed", {"intent": intent or "unknown", "outcome": outcome},
               order_id)


def _line(row: dict[str, Any]) -> str:
    day = row["created_at"].date().isoformat()
    f = row["fact"]
    order = row["order_id"] or "no order"
    if row["kind"] == "case_opened":
        return f"{day}: support case {f['case_id']} opened for {order}. {f.get('summary', '')}".strip()
    if row["kind"] == "action_executed":
        what = "cancelled" if f["action"] == "request_cancellation" else f"refunded {f.get('amount', '')}".strip()
        return f"{day}: {order} was {what} after the customer approved."
    if row["kind"] == "approval_rejected":
        what = "cancellation" if f["action"] == "request_cancellation" else "refund"
        return f"{day}: the customer declined the proposed {what} of {order}."
    return f"{day}: customer asked about {order} ({f.get('intent')}, outcome {f.get('outcome')})."


def load(customer_id: str, limit: int = MAX_FACTS) -> list[str]:
    """Newest fact per (kind, order) for this customer only, unexpired."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM (SELECT DISTINCT ON (kind, order_id) kind, order_id, fact, created_at FROM case_memory "
            "WHERE customer_id = %s AND expires_at > now() ORDER BY kind, order_id, created_at DESC) latest "
            "ORDER BY created_at DESC LIMIT %s",
            (customer_id, limit),
        ).fetchall()
    return [_line(r) for r in rows]


def forget(customer_id: str) -> int:
    with connection() as conn:
        return conn.execute("DELETE FROM case_memory WHERE customer_id = %s", (customer_id,)).rowcount


def purge_expired() -> int:
    with connection() as conn:
        return conn.execute("DELETE FROM case_memory WHERE expires_at <= now()").rowcount
