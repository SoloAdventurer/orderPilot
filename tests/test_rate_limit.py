import pytest
from fastapi import HTTPException

from app.api.rate_limit import CustomerRateLimiter


def test_allows_requests_within_limit():
    limiter = CustomerRateLimiter(requests=2, window_seconds=60)
    limiter.check("CUS-100")
    limiter.check("CUS-100")


def test_rejects_request_over_limit():
    limiter = CustomerRateLimiter(requests=2, window_seconds=60)
    limiter.check("CUS-100")
    limiter.check("CUS-100")

    with pytest.raises(HTTPException) as exc:
        limiter.check("CUS-100")

    assert exc.value.status_code == 429
    assert int(exc.value.headers["Retry-After"]) > 0


def test_customers_have_independent_limits():
    limiter = CustomerRateLimiter(requests=1, window_seconds=60)
    limiter.check("CUS-100")
    limiter.check("CUS-101")

    with pytest.raises(HTTPException):
        limiter.check("CUS-100")


def test_quota_resets_after_window():
    now = [100.0]
    limiter = CustomerRateLimiter(
        requests=1,
        window_seconds=60,
        clock=lambda: now[0],
    )
    limiter.check("CUS-100")

    now[0] = 161.0
    limiter.check("CUS-100")

def test_api_enforces_limit_after_authentication(db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import rate_limit_dependency
    from app.main import app

    limiter = CustomerRateLimiter(requests=1, window_seconds=60)
    monkeypatch.setattr(rate_limit_dependency, "get_rate_limiter", lambda: limiter)

    with TestClient(app) as client:
        invalid = client.delete("/memory", headers={"X-Customer-Id": "CUS-999"})
        assert invalid.status_code == 401

        headers = {"X-Customer-Id": "CUS-100"}
        first = client.delete("/memory", headers=headers)
        assert first.status_code == 200, first.text

        second = client.delete("/memory", headers=headers)
        assert second.status_code == 429
        assert int(second.headers["Retry-After"]) > 0
