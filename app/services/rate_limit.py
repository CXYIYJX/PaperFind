from __future__ import annotations

import asyncio
import time
from collections import deque


class SlidingWindowRateLimiter:
    """Small in-memory rate limiter suitable for a single web instance."""

    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        self.limit = max(1, int(limit))
        self.window_seconds = float(window_seconds)
        self._hits: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        async with self._lock:
            queue = self._hits.get(key)
            if queue is None:
                queue = deque()
                self._hits[key] = queue

            cutoff = now - self.window_seconds
            while queue and queue[0] <= cutoff:
                queue.popleft()

            if len(queue) >= self.limit:
                retry_after = int(self.window_seconds - (now - queue[0])) + 1
                return False, max(1, retry_after)

            queue.append(now)

            # Opportunistic cleanup so the dictionary cannot grow forever.
            if len(self._hits) > 5000:
                stale = [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]
                for stale_key in stale:
                    self._hits.pop(stale_key, None)

            return True, 0