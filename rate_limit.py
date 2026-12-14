import time
from collections import defaultdict, deque

from .errors import AppError


class SlidingWindowLimiter:
    """In-memory limiter (per process). Use Redis or a gateway if you run several workers."""

    def __init__(self, max_requests: int, window_seconds: int):
        self.max = max_requests
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.max:
            retry = max(1, int(self.window - (now - q[0])))
            raise AppError("RATE_LIMITED", "Too many requests. Please wait and try again.", 429,
                           headers={"Retry-After": str(retry)})
        q.append(now)
        if len(self._hits) > 10_000:  # cheap cleanup of idle keys
            for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window]:
                del self._hits[k]
