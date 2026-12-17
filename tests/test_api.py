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
    assert actions == ["request_received", "response_sent"]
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
