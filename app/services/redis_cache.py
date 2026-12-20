from __future__ import annotations

import copy
import json
import logging
import time
from typing import Any

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)


class RedisCache:
    """Async Redis JSON cache with an in-process TTL fallback.

    Redis is never the only source of truth: a missing/unavailable Redis simply
    degrades to per-process memory (and then to upstream APIs / PostgreSQL).
    Every cache key is namespaced under ``paperfind:`` and callers must include
    all query-defining parameters in the key themselves.
    """

    def __init__(
        self,
        redis_url: str | None,
        *,
        prefix: str = "paperfind:",
        client: Any | None = None,
        connect_timeout: float = 2.0,
        socket_timeout: float = 2.0,
    ) -> None:
        self.redis_url = (redis_url or "").strip() or None
        self.prefix = prefix
        self.connect_timeout = connect_timeout
        self.socket_timeout = socket_timeout
        self._client: Any | None = client
        self._injected_client = client is not None
        self.configured = bool(self.redis_url or client)
        self.connected = False
        self._closed = False
        self._memory: dict[str, tuple[float, Any]] = {}
        self._max_memory_items = 2048
        self.hits = 0
        self.misses = 0
        self.sets = 0
        self.deletes = 0
        self.errors = 0
        self.last_error: str | None = None

    async def startup(self) -> None:
        if not self.configured:
            self.connected = False
            return
        try:
            if self._client is None and self.redis_url:
                self._client = aioredis.from_url(
                    self.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=self.connect_timeout,
                    socket_timeout=self.socket_timeout,
                    retry_on_timeout=False,
                )
            await self._client.ping()
            self.connected = True
            self.last_error = None
        except Exception as exc:  # noqa: BLE001 - Redis outage must not break the app
            self.connected = False
            self.errors += 1
            self.last_error = f"{type(exc).__name__}: Redis 连接失败，已降级为进程内缓存"
            logger.warning("Redis unavailable; falling back to in-process cache (%s)", type(exc).__name__)
            if self._client is not None and not self._injected_client:
                try:
                    await self._client.aclose()
                except Exception:
                    pass
                self._client = None

    def _full_key(self, key: str) -> str:
        return key if key.startswith(self.prefix) else f"{self.prefix}{key}"

    def _memory_get(self, full_key: str) -> Any | None:
        item = self._memory.get(full_key)
        if item is None:
            return None
        expires_at, value = item
        if expires_at <= time.monotonic():
            self._memory.pop(full_key, None)
            return None
        return copy.deepcopy(value)

    def _memory_set(self, full_key: str, value: Any, ttl_seconds: int) -> None:
        if len(self._memory) >= self._max_memory_items and full_key not in self._memory:
            oldest = next(iter(self._memory))
            self._memory.pop(oldest, None)
        self._memory[full_key] = (time.monotonic() + max(1, int(ttl_seconds)), copy.deepcopy(value))

    def _record_error(self, exc: Exception) -> None:
        self.errors += 1
        self.last_error = f"{type(exc).__name__}: 缓存操作降级为进程内缓存"
        logger.warning("Redis cache operation failed; using in-process fallback (%s)", type(exc).__name__)

    async def get_json(self, key: str) -> Any | None:
        full_key = self._full_key(key)
        if self.connected and self._client is not None:
            try:
                raw = await self._client.get(full_key)
                if raw is None:
                    self.misses += 1
                    return None
                self.hits += 1
                return json.loads(raw)
            except Exception as exc:  # noqa: BLE001
                self._record_error(exc)
                # fall through to in-process fallback
        value = self._memory_get(full_key)
        if value is None:
            self.misses += 1
            return None
        self.hits += 1
        return value

    async def set_json(self, key: str, value: Any, ttl_seconds: int) -> bool:
        full_key = self._full_key(key)
        ttl = max(1, int(ttl_seconds))
        self.sets += 1
        if self.connected and self._client is not None:
            try:
                payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
                await self._client.set(full_key, payload, ex=ttl)
                return True
            except Exception as exc:  # noqa: BLE001
                self._record_error(exc)
        self._memory_set(full_key, value, ttl)
        return False

    async def delete(self, key: str) -> None:
        full_key = self._full_key(key)
        self.deletes += 1
        self._memory.pop(full_key, None)
        if self._client is not None:
            try:
                await self._client.delete(full_key)
            except Exception as exc:  # noqa: BLE001
                self._record_error(exc)

    async def clear_prefix(self, key_prefix: str) -> int:
        """Best-effort prefix invalidation (used only by tests/admin helpers)."""

        full_prefix = self._full_key(key_prefix)
        removed = 0
        for key in [k for k in self._memory if k.startswith(full_prefix)]:
            self._memory.pop(key, None)
            removed += 1
        if self._client is not None:
            try:
                keys = [k async for k in self._client.scan_iter(match=f"{full_prefix}*", count=200)]
                if keys:
                    removed += int(await self._client.delete(*keys))
            except Exception as exc:  # noqa: BLE001
                self._record_error(exc)
        return removed

    def status(self) -> dict[str, Any]:
        fallback_active = self.configured and not self.connected
        return {
            "configured": self.configured,
            "connected": bool(self.connected),
            "backend": "redis" if self.connected else "memory_fallback",
            "fallback": fallback_active,
            "hits": self.hits,
            "misses": self.misses,
            "sets": self.sets,
            "deletes": self.deletes,
            "errors": self.errors,
            "last_error": self.last_error,
        }

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._client is not None and not self._injected_client:
            try:
                await self._client.aclose()
            except Exception:
                pass
        self.connected = False