import pytest
from fastapi.testclient import TestClient

from app.agent import runtime
from app.agent.llm import ScriptedLLM
from app.api import chat as chat_module
from app.database.db import connection
from app.main import app
from tests.conftest import finish, tool_use


@pytest.fixture
def client(db, monkeypatch):
    script = [
        [tool_use("t1", "get_order", order_id="ORD-1001")],
        [tool_use("t2", "get_tracking_status", order_id="ORD-1001")],
        [finish(response="ORD-1001 is in transit.", order_id="ORD-1001")],
    ]
    monkeypatch.setattr(chat_module, "run_turn",
                        lambda turn: runtime.run_turn(turn, llm=ScriptedLLM(list(script))))
    with TestClient(app) as c:
        yield c


def test_health(client):
    body = client.get("/health").json()
    assert body["database"] is True and "get_order" in body["tools_available"]


def test_chat_end_to_end_and_audit(client):
    r = client.post("/chat", json={"message": "Where is ORD-1001?"}, headers={"X-Customer-Id": "CUS-100"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "answer" and body["session_id"].startswith("SES-")
    assert [t["name"] for t in body["tool_calls"]] == ["get_order", "get_tracking_status"]
    with connection() as conn:
        actions = [row["action"] for row in conn.execute(
            "SELECT action FROM audit_events WHERE correlation_id = %s ORDER BY event_id", (body["correlation_id"],))]
        history = conn.execute("SELECT history FROM sessions WHERE session_id = %s",
                               (body["session_id"],)).fetchone()["history"]
    assert actions[0] == "request_received" and actions[-1] == "response_sent"
    assert history[-1] == {"role": "assistant", "content": "ORD-1001 is in transit."}


def test_identity_required_and_validated(client):
    assert client.post("/chat", json={"message": "hi"}).status_code == 422
    assert client.post("/chat", json={"message": "hi"}, headers={"X-Customer-Id": "CUS-999"}).status_code == 401
    assert client.post("/chat", json={"message": "hi"}, headers={"X-Customer-Id": "admin"}).status_code == 422


def test_session_cannot_be_used_by_another_customer(client):
    sid = client.post("/chat", json={"message": "hi"}, headers={"X-Customer-Id": "CUS-100"}).json()["session_id"]
    r = client.post("/chat", json={"message": "hi", "session_id": sid}, headers={"X-Customer-Id": "CUS-101"})
    assert r.status_code == 404


def test_oversized_message_rejected(client):
    r = client.post("/chat", json={"message": "x" * 5000}, headers={"X-Customer-Id": "CUS-100"})
    assert r.status_code == 422


def test_agent_crash_returns_graceful_escalation(client, monkeypatch):
    def boom(turn):
        raise RuntimeError("bug")

    monkeypatch.setattr(chat_module, "run_turn", boom)
    r = client.post("/chat", json={"message": "hi"}, headers={"X-Customer-Id": "CUS-100"})
    assert r.status_code == 200 and r.json()["outcome"] == "escalate"
    assert "bug" not in r.text


CANCEL_SCRIPT = [
    [tool_use("t1", "get_order", order_id="ORD-1042")],
    [tool_use("t2", "check_cancellation_eligibility", order_id="ORD-1042")],
    [finish(intent="cancel_order", outcome="request_approval", order_id="ORD-1042", response="Cancel ORD-1042?",
            proposed_action={"action": "request_cancellation", "order_id": "ORD-1042"})],
]


@pytest.fixture
def approval_client(fresh_db, monkeypatch):
    monkeypatch.setattr(chat_module, "run_turn",
                        lambda turn: runtime.run_turn(turn, llm=ScriptedLLM(list(CANCEL_SCRIPT))))
    with TestClient(app) as c:
        yield c


def test_approve_button_executes_the_displayed_action(approval_client):
    h = {"X-Customer-Id": "CUS-100"}
    body = approval_client.post("/chat", json={"message": "cancel ORD-1042"}, headers=h).json()
    pending = body["pending_action"]
    assert body["outcome"] == "request_approval" and pending["tool"] == "request_cancellation"
    assert body["confidence_label"] in {"high", "medium", "low"} and body["evidence"]

    url = f"/approvals/{pending['approval_id']}"
    other = approval_client.post(url, json={"session_id": body["session_id"], "decision": "approve"},
                                 headers={"X-Customer-Id": "CUS-101"})
    assert other.status_code == 404  # wrong customer (session belongs to CUS-100)

    r = approval_client.post(url, json={"session_id": body["session_id"], "decision": "approve"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "execute_action" and r.json()["approval_status"] == "approved"
    again = approval_client.post(url, json={"session_id": body["session_id"], "decision": "approve"}, headers=h)
    assert again.status_code == 409
    with connection() as conn:
        status = conn.execute("SELECT status FROM orders WHERE order_id = 'ORD-1042'").fetchone()["status"]
    assert status == "CANCELLED"


def test_malformed_approval_id_rejected(approval_client):
    r = approval_client.post("/approvals/DROP-TABLE", json={"session_id": "SES-000000000000", "decision": "approve"},
                             headers={"X-Customer-Id": "CUS-100"})
    assert r.status_code == 422


def test_ui_is_served(approval_client):
    r = approval_client.get("/")
    assert r.status_code == 200 and "OrderPilot" in r.text
