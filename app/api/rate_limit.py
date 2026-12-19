"""Process-local per-customer HTTP rate limiting."""

from collections import defaultdict, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException


class CustomerRateLimiter:
    def __init__(self, requests: int, window_seconds: int, clock=monotonic):
        if requests < 1 or window_seconds < 1:
            raise ValueError("Rate-limit settings must be positive.")
        self.requests = requests
        self.window_seconds = window_seconds
        self.clock = clock
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, customer_id: str) -> None:
        now = self.clock()
        with self._lock:
            timestamps = self._requests[customer_id]
            cutoff = now - self.window_seconds

            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

            if len(timestamps) >= self.requests:
                retry_after = max(1, int(timestamps[0] + self.window_seconds - now + 0.999))
                raise HTTPException(
                    status_code=429,
                    detail="Rate limit exceeded. Try again later.",
                    headers={"Retry-After": str(retry_after)},
                )

            timestamps.append(now)


_limiter: CustomerRateLimiter | None = None


def get_rate_limiter() -> CustomerRateLimiter:
    global _limiter
    if _limiter is None:
        from app.config import get_settings

        settings = get_settings()
        _limiter = CustomerRateLimiter(
            requests=settings.rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
        )
    return _limiter


def reset_rate_limiter() -> None:
    """Reset limiter state; intended for tests."""
    global _limiter
    _limiter = None
