from __future__ import annotations

import time
from typing import Any


class TTLCache:
    """Small in-process TTL cache used for upstream metadata and PDF checks.

    Railway currently runs a single replica, so an in-process cache is enough
    to avoid repeated upstream calls during bursts. The interface is kept
    intentionally small so it can later be replaced by Redis.
    """

    def __init__(self, *, ttl_seconds: float = 300.0, max_items: int = 256) -> None:
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self.max_items = max(1, int(max_items))
        self._items: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        if self.ttl_seconds <= 0:
            return None
        item = self._items.get(key)
        if item is None:
            return None
        expires_at, value = item
        if expires_at <= time.monotonic():
            self._items.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any) -> None:
        if self.ttl_seconds <= 0:
            return
        if len(self._items) >= self.max_items and key not in self._items:
            # Drop the oldest inserted item; good enough for a small cache.
            oldest = next(iter(self._items))
            self._items.pop(oldest, None)
        self._items[key] = (time.monotonic() + self.ttl_seconds, value)

    def clear(self) -> None:
        self._items.clear()