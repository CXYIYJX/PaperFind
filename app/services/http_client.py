from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import httpx

from app.errors import UpstreamError, UpstreamTimeoutError

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class HttpClient:
    """Shared HTTP client with timeout, concurrency cap and gentle retries."""

    def __init__(
        self,
        *,
        timeout: float = 10.0,
        user_agent: str = "PaperFind/1.0",
        max_retries: int = 1,
        retry_backoff: float = 0.5,
        max_concurrency: int = 6,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.timeout_seconds = float(timeout)
        self.timeout = httpx.Timeout(self.timeout_seconds, connect=min(5.0, self.timeout_seconds))
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = max(0.0, float(retry_backoff))
        self._semaphore = asyncio.Semaphore(max(1, int(max_concurrency)))
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json, */*;q=0.5",
            },
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _pause(self, attempt: int, retry_after: str | None) -> None:
        delay = self.retry_backoff * (2**attempt)
        if retry_after:
            try:
                delay = max(delay, min(float(retry_after), 3.0))
            except ValueError:
                pass
        if delay > 0:
            await asyncio.sleep(delay)

    async def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        retries: int | None = None,
        follow_redirects: bool | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        attempts = (self.max_retries if retries is None else max(0, int(retries))) + 1
        last_error: Exception | None = None

        for attempt in range(attempts):
            try:
                async with self._semaphore:
                    response = await self._client.get(
                        url,
                        params=params,
                        headers=headers,
                        follow_redirects=follow_redirects,
                        timeout=timeout if timeout is not None else self.timeout,
                    )
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    await self._pause(attempt, None)
                    continue
                raise UpstreamTimeoutError("外部文献服务响应超时，请稍后重试。") from exc
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    await self._pause(attempt, None)
                    continue
                raise UpstreamError("无法连接外部文献服务，请稍后重试。") from exc

            if response.status_code in RETRYABLE_STATUS and attempt + 1 < attempts:
                await self._pause(attempt, response.headers.get("Retry-After"))
                continue
            return response

        raise UpstreamError("无法连接外部文献服务，请稍后重试。") from last_error

    async def post(
        self,
        url: str,
        *,
        json: Any | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        retries: int | None = None,
        follow_redirects: bool | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        attempts = (self.max_retries if retries is None else max(0, int(retries))) + 1
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                async with self._semaphore:
                    response = await self._client.post(
                        url,
                        json=json,
                        params=params,
                        headers=headers,
                        follow_redirects=follow_redirects,
                        timeout=timeout if timeout is not None else self.timeout,
                    )
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    await self._pause(attempt, None)
                    continue
                raise UpstreamTimeoutError("外部文献服务响应超时，请稍后重试。") from exc
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    await self._pause(attempt, None)
                    continue
                raise UpstreamError("无法连接外部文献服务，请稍后重试。") from exc
            if response.status_code in RETRYABLE_STATUS and attempt + 1 < attempts:
                await self._pause(attempt, response.headers.get("Retry-After"))
                continue
            return response
        raise UpstreamError("无法连接外部文献服务，请稍后重试。") from last_error

    @asynccontextmanager
    async def stream(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        follow_redirects: bool | None = False,
        timeout: float | None = None,
    ) -> AsyncIterator[httpx.Response]:
        await self._semaphore.acquire()
        try:
            async with self._client.stream(
                method,
                url,
                headers=headers,
                params=params,
                follow_redirects=follow_redirects,
                timeout=timeout,
            ) as response:
                yield response
        finally:
            self._semaphore.release()