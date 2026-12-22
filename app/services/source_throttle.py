from __future__ import annotations

import asyncio
import os
import time


def arxiv_min_interval_seconds() -> float:
    """Official arXiv API guidance is one request every 3 seconds."""

    try:
        value = float(os.getenv("ARXIV_MIN_INTERVAL_SECONDS", "3.0"))
    except ValueError:
        value = 3.0
    return max(0.0, value)


class SourceThrottle:
    """Small in-process per-source rate limiter and cooldown registry.

    The app runs a single uvicorn worker; sharing spacing/cooldown between
    metadata and fulltext clients for the same upstream avoids hammering
    public APIs (notably arXiv and Semantic Scholar) when several requests
    are processed concurrently.
    """

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_request_at: dict[str, float] = {}
        self._cooldown_until: dict[str, float] = {}

    def _lock_for(self, source: str) -> asyncio.Lock:
        lock = self._locks.get(source)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[source] = lock
        return lock

    def remaining_cooldown(self, source: str) -> float:
        now = time.monotonic()
        until = self._cooldown_until.get(source, 0.0)
        return max(0.0, until - now)

    def set_cooldown(self, source: str, seconds: float) -> None:
        delay = max(0.0, float(seconds))
        self._cooldown_until[source] = max(
            self._cooldown_until.get(source, 0.0), time.monotonic() + delay
        )

    async def wait(self, source: str, min_interval: float) -> None:
        interval = max(0.0, float(min_interval))
        async with self._lock_for(source):
            now = time.monotonic()
            last = self._last_request_at.get(source, 0.0)
            wait_seconds = interval - (now - last)
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)
            self._last_request_at[source] = time.monotonic()

    def reset(self, source: str | None = None) -> None:
        if source is None:
            self._last_request_at.clear()
            self._cooldown_until.clear()
        else:
            self._last_request_at.pop(source, None)
            self._cooldown_until.pop(source, None)


THROTTLE = SourceThrottle()


def get_throttle() -> SourceThrottle:
    return THROTTLE