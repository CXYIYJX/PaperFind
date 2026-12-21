from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import hashlib
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Iterable
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from app.errors import PDFUnavailableError
from app.services.cache import TTLCache
from app.services.clock import utc_now_iso
from app.services.http_client import HttpClient
from app.services.urls import canonicalize_url, clean_http_url, host_of

logger = logging.getLogger(__name__)

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
PDF_MAGIC = b"%PDF-"
PAYWALL_HINTS = (
    "sign in",
    "log in",
    "login",
    "access through your institution",
    "purchase",
    "buy article",
    "subscribe",
    "paywall",
    "access denied",
)


class UnsafeURLError(Exception):
    pass


class URLResolutionError(Exception):
    pass


class RedirectError(Exception):
    pass


@dataclass(slots=True)
class PdfCheckResult:
    status: str
    message: str
    is_pdf: bool = False
    direct_access: bool = False
    final_url: str | None = None
    http_status: int | None = None
    content_type: str | None = None
    checked_at: str = field(default_factory=utc_now_iso)
    cached: bool = False

    @property
    def verified(self) -> bool:
        return self.status == "verified_pdf" and self.is_pdf and self.direct_access

    def to_cache_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "is_pdf": self.is_pdf,
            "direct_access": self.direct_access,
            "final_url": self.final_url,
            "http_status": self.http_status,
            "content_type": self.content_type,
            "checked_at": self.checked_at,
        }


async def ensure_public_url(url: str, *, resolve_dns: bool = True) -> None:
    """Reject non-http(s), credentialed and private/loopback targets (basic SSRF guard)."""

    cleaned = clean_http_url(url)
    if not cleaned:
        raise UnsafeURLError("链接格式无效")

    parts = urlsplit(cleaned)
    host = (parts.hostname or "").strip().lower()
    if not host:
        raise UnsafeURLError("链接缺少域名")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise UnsafeURLError("不允许访问本机或局域网地址")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            raise UnsafeURLError("不允许访问非公网 IP 地址")
        return

    if not resolve_dns:
        return

    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise URLResolutionError(f"无法解析域名 {host}") from exc

    if not infos:
        raise URLResolutionError(f"无法解析域名 {host}")

    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeURLError("目标地址无效") from exc
        if not ip.is_global:
            raise UnsafeURLError("目标域名解析到非公网地址")


def _decode_html(body: bytes, content_type: str | None) -> str:
    charset = "utf-8"
    if content_type and "charset=" in content_type.lower():
        candidate = content_type.lower().split("charset=", 1)[1].split(";", 1)[0].strip().strip('"\'')
        if candidate:
            charset = candidate
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


class _PdfLinkParser(HTMLParser):
    """Conservative parser for PDF links explicitly exposed by an OA landing page."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._base_host = host_of(base_url)
        self._found: list[tuple[int, int, str]] = []
        self._order = 0
        self._anchor_stack: list[dict[str, object]] = []

    def _add(self, raw_href: str | None, priority: int) -> None:
        if not raw_href:
            return
        absolute = clean_http_url(urljoin(self.base_url, raw_href.strip()))
        if not absolute:
            return
        if canonicalize_url(absolute) == canonicalize_url(self.base_url):
            return
        self._order += 1
        self._found.append((priority, self._order, absolute))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {key.lower(): (value or "") for key, value in attrs}

        if tag == "meta":
            name = values.get("name", "").strip().lower()
            if name in {"citation_pdf_url", "eprints.document_url", "wy_citation_pdf_url"}:
                self._add(values.get("content"), 0)

        elif tag == "link":
            link_type = values.get("type", "").strip().lower()
            rel = values.get("rel", "").strip().lower().split()
            if link_type == "application/pdf" or "pdf" in rel:
                self._add(values.get("href"), 1)

        elif tag == "a":
            href = values.get("href")
            if href:
                self._anchor_stack.append(
                    {
                        "href": href,
                        "text": [],
                        "title": values.get("title", ""),
                        "aria": values.get("aria-label", ""),
                        "type": values.get("type", "").lower(),
                        "download": "download" in values,
                    }
                )

    def handle_data(self, data: str) -> None:
        if self._anchor_stack:
            current = self._anchor_stack[-1]
            text_parts = current.get("text")
            if isinstance(text_parts, list):
                text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "a" or not self._anchor_stack:
            return
        current = self._anchor_stack.pop()
        href = str(current.get("href") or "")
        text = " ".join("".join(current.get("text") or []).split())
        title = str(current.get("title") or "")
        aria = str(current.get("aria") or "")
        label = " ".join(f"{text} {title} {aria}".split()).lower()

        absolute = clean_http_url(urljoin(self.base_url, href.strip()))
        if not absolute:
            return
        path = urlsplit(absolute).path.lower()
        host = host_of(absolute)
        same_host = bool(host and self._base_host and (host == self._base_host or host.endswith("." + self._base_host)))
        is_pdf_path = path.endswith(".pdf")
        looks_like_pdf_link = (
            is_pdf_path
            or "pdf" in label
            or current.get("type") == "application/pdf"
            or bool(current.get("download"))
        )
        if not looks_like_pdf_link:
            return
        # Only follow same-host anchor links during landing-page discovery.
        # Cross-host .pdf anchors are often cited papers, ads or supplementary
        # files on third-party domains and can match an unrelated PDF.
        if not same_host:
            return
        self._add(href, 2)

    def candidates(self) -> list[str]:
        ordered = sorted(self._found, key=lambda item: (item[0], item[1]))
        results: list[str] = []
        seen: set[str] = set()
        for _, _, url in ordered:
            canonical = canonicalize_url(url)
            if canonical in seen:
                continue
            seen.add(canonical)
            results.append(url)
        return results


class PdfService:
    def __init__(
        self,
        http: HttpClient,
        *,
        check_timeout: float = 8.0,
        resolve_dns: bool = True,
        max_redirects: int = 5,
        openalex_api_key: str | None = None,
        check_cache_ttl_seconds: int = 300,
        cache: Any | None = None,
        redis_cache_ttl_seconds: int = 24 * 3600,
        redis_invalid_cache_ttl_seconds: int = 3600,
    ) -> None:
        self.http = http
        self.check_timeout = float(check_timeout)
        self.resolve_dns = bool(resolve_dns)
        self.max_redirects = max(1, int(max_redirects))
        self.openalex_api_key = (openalex_api_key or "").strip() or None
        self._check_cache = TTLCache(ttl_seconds=check_cache_ttl_seconds, max_items=512)
        self.cache = cache
        self.redis_cache_ttl_seconds = max(60, int(redis_cache_ttl_seconds))
        self.redis_invalid_cache_ttl_seconds = max(30, int(redis_invalid_cache_ttl_seconds))

    @staticmethod
    def _cache_key(url: str) -> str:
        digest = hashlib.sha256(canonicalize_url(url).encode("utf-8")).hexdigest()
        return f"pdf:check:v2:{digest}"

    def _auth_url(self, url: str) -> str:
        """Attach provider credentials server-side; never expose them in tokens."""

        if not self.openalex_api_key:
            return url
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if host != "content.openalex.org":
            return url
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        if "api_key" not in query:
            query["api_key"] = self.openalex_api_key
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))

    @asynccontextmanager
    async def _stream_following(
        self,
        url: str,
        headers: dict[str, str],
        *,
        timeout: float,
        max_redirects: int | None = None,
    ) -> AsyncIterator[httpx.Response]:
        current = url
        limit = self.max_redirects if max_redirects is None else max_redirects
        for _ in range(limit + 1):
            await ensure_public_url(current, resolve_dns=self.resolve_dns)
            request_url = self._auth_url(current)

            async with self.http.stream(
                "GET",
                request_url,
                headers=headers,
                follow_redirects=False,
                timeout=timeout,
            ) as response:
                if response.status_code in REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise RedirectError("重定向响应缺少目标地址")
                    # A URL may legitimately be visited twice: some publishers set an
                    # access cookie on the identity provider and then redirect back.
                    # The redirect-count limit still protects against true loops.
                    current = urljoin(str(response.url), location)
                    continue
                yield response
                return
        raise RedirectError("重定向次数过多")

    @staticmethod
    def _result(
        status: str,
        message: str,
        *,
        final_url: str | None = None,
        http_status: int | None = None,
        content_type: str | None = None,
        verified: bool = False,
    ) -> PdfCheckResult:
        return PdfCheckResult(
            status=status,
            message=message,
            is_pdf=verified,
            direct_access=verified,
            final_url=final_url,
            http_status=http_status,
            content_type=content_type,
        )

    def _classify_non_pdf(
        self,
        chunk: bytes,
        *,
        content_type: str | None,
        final_url: str,
        http_status: int,
    ) -> PdfCheckResult:
        lowered = chunk[:2048].decode("utf-8", errors="ignore").lower()
        is_html = (
            content_type in HTML_CONTENT_TYPES
            or "<html" in lowered
            or "<!doctype html" in lowered
        )
        if is_html:
            if any(hint in lowered for hint in PAYWALL_HINTS):
                return self._result(
                    "blocked",
                    "页面要求登录、订阅或购买，不是可直接访问的 PDF。",
                    final_url=final_url,
                    http_status=http_status,
                    content_type=content_type,
                )
            return self._result(
                "not_pdf",
                "来源返回的是网页，不是 PDF 文件。",
                final_url=final_url,
                http_status=http_status,
                content_type=content_type,
            )
        if content_type and "json" in content_type:
            return self._result(
                "not_pdf",
                "来源返回的是数据接口内容，不是 PDF 文件。",
                final_url=final_url,
                http_status=http_status,
                content_type=content_type,
            )
        if not chunk:
            return self._result(
                "unreachable",
                "来源返回了空内容。",
                final_url=final_url,
                http_status=http_status,
                content_type=content_type,
            )
        suffix = f"（Content-Type: {content_type}）" if content_type else ""
        return self._result(
            "not_pdf",
            f"文件头不是 %PDF-，不是有效 PDF{suffix}。",
            final_url=final_url,
            http_status=http_status,
            content_type=content_type,
        )

    async def check_pdf(self, url: str) -> PdfCheckResult:
        cleaned = clean_http_url(url)
        if not cleaned:
            return self._result("unreachable", "PDF 链接格式无效。")

        cached = self._check_cache.get(cleaned)
        if isinstance(cached, PdfCheckResult):
            return replace(cached, cached=True)

        cache_key = self._cache_key(cleaned)
        if self.cache is not None:
            cached_data = await self.cache.get_json(cache_key)
            if isinstance(cached_data, dict) and cached_data.get("status"):
                try:
                    restored = PdfCheckResult(
                        status=str(cached_data.get("status") or "unreachable"),
                        message=str(cached_data.get("message") or ""),
                        is_pdf=bool(cached_data.get("is_pdf")),
                        direct_access=bool(cached_data.get("direct_access")),
                        final_url=cached_data.get("final_url"),
                        http_status=cached_data.get("http_status"),
                        content_type=cached_data.get("content_type"),
                        checked_at=str(cached_data.get("checked_at") or utc_now_iso()),
                        cached=True,
                    )
                    self._check_cache.set(cleaned, restored)
                    return restored
                except Exception:
                    pass

        result = await self._check_pdf_uncached(cleaned)
        if result.status not in {"timeout"}:
            self._check_cache.set(cleaned, result)
            if self.cache is not None:
                ttl = (
                    self.redis_cache_ttl_seconds
                    if result.verified
                    else self.redis_invalid_cache_ttl_seconds
                )
                await self.cache.set_json(cache_key, result.to_cache_dict(), ttl)
        return result

    async def _check_pdf_uncached(self, cleaned: str) -> PdfCheckResult:
        headers = {
            "Range": "bytes=0-2047",
            "Accept": "application/pdf,*/*;q=0.8",
        }
        try:
            async with self._stream_following(cleaned, headers, timeout=self.check_timeout) as response:
                http_status = response.status_code
                final_url = str(response.url)
                raw_content_type = response.headers.get("content-type") or ""
                content_type = raw_content_type.split(";", 1)[0].strip().lower() or None

                if http_status in (401, 403):
                    return self._result(
                        "blocked",
                        f"来源站点拒绝访问（HTTP {http_status}），可能需要登录或授权。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                    )
                if http_status in (404, 410):
                    return self._result(
                        "unreachable",
                        f"链接已失效（HTTP {http_status}）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                    )
                if http_status == 429:
                    return self._result(
                        "blocked",
                        "来源站点暂时限制了访问频率（HTTP 429）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                    )
                if http_status not in (200, 206):
                    return self._result(
                        "unreachable",
                        f"来源返回异常状态（HTTP {http_status}）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                    )

                chunk = bytearray()
                try:
                    async for part in response.aiter_bytes():
                        chunk.extend(part)
                        if len(chunk) >= 2048:
                            break
                except httpx.TimeoutException:
                    return self._result(
                        "timeout",
                        "读取 PDF 文件头超时。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                    )
                except httpx.HTTPError:
                    return self._result(
                        "unreachable",
                        "读取 PDF 文件时连接中断。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                    )

                head = bytes(chunk[:2048])
                if PDF_MAGIC in head[:1024]:
                    return self._result(
                        "verified_pdf",
                        "已通过 PDF 可靠性检查。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verified=True,
                    )
                return self._classify_non_pdf(
                    head,
                    content_type=content_type,
                    final_url=final_url,
                    http_status=http_status,
                )
        except UnsafeURLError as exc:
            return self._result("blocked", f"出于安全考虑，已拒绝访问该地址：{exc}。")
        except URLResolutionError as exc:
            return self._result("unreachable", f"无法访问来源站点：{exc}。")
        except RedirectError as exc:
            return self._result("unreachable", f"链接跳转异常：{exc}。")
        except httpx.TimeoutException:
            return self._result("timeout", "检查 PDF 链接超时。")
        except httpx.HTTPError:
            return self._result("unreachable", "无法连接到 PDF 来源站点。")
        except OSError:
            return self._result("unreachable", "无法连接到 PDF 来源站点。")

    async def resolve_pdf_candidates(self, landing_url: str) -> list[str]:
        """Try to discover an explicitly exposed PDF link from a public OA landing page."""

        cleaned = clean_http_url(landing_url)
        if not cleaned:
            return []

        headers = {
            "Range": "bytes=0-131071",
            "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.5",
        }
        try:
            async with self._stream_following(
                cleaned,
                headers,
                timeout=self.check_timeout,
                max_redirects=min(4, self.max_redirects),
            ) as response:
                if response.status_code not in (200, 206):
                    return []
                raw_content_type = response.headers.get("content-type") or ""
                content_type = raw_content_type.split(";", 1)[0].strip().lower() or None
                final_url = str(response.url)

                body = bytearray()
                try:
                    async for part in response.aiter_bytes():
                        body.extend(part)
                        if len(body) >= 131072:
                            break
                except httpx.HTTPError:
                    return []

                raw = bytes(body[:131072])
                if PDF_MAGIC in raw[:1024] or content_type == "application/pdf":
                    return [final_url]
                if content_type and content_type not in HTML_CONTENT_TYPES and content_type != "":
                    if b"<html" not in raw[:512].lower() and b"<!doctype html" not in raw[:512].lower():
                        return []

                parser = _PdfLinkParser(final_url)
                parser.feed(_decode_html(raw, response.headers.get("content-type")))
                return parser.candidates()[:3]
        except (UnsafeURLError, URLResolutionError, RedirectError, httpx.HTTPError, OSError):
            return []

    @asynccontextmanager
    async def stream_verified(self, url: str, *, range_header: str | None = None) -> AsyncIterator[httpx.Response]:
        """Validate and open a PDF stream for inline preview, Range reading or download."""

        check = await self.check_pdf(url)
        if not check.verified:
            raise PDFUnavailableError(check.message or "该 PDF 链接当前无法直接访问。")

        target = check.final_url or clean_http_url(url)
        if not target:
            raise PDFUnavailableError("PDF 链接格式无效。")

        headers = {"Accept": "application/pdf,*/*;q=0.8"}
        if range_header and range_header.startswith("bytes="):
            headers["Range"] = range_header.strip()[:80]
        try:
            async with self.http.stream(
                "GET",
                target,
                headers=headers,
                follow_redirects=True,
                timeout=self.check_timeout,
            ) as response:
                if response.status_code not in (200, 206):
                    raise PDFUnavailableError(f"PDF 来源返回异常状态（HTTP {response.status_code}）。")
                raw_type = response.headers.get("content-type") or ""
                content_type = raw_type.split(";", 1)[0].strip().lower()
                if content_type in HTML_CONTENT_TYPES:
                    raise PDFUnavailableError("PDF 来源返回了网页而不是文件。")
                yield response
        except PDFUnavailableError:
            raise
        except httpx.TimeoutException as exc:
            raise PDFUnavailableError("连接 PDF 来源超时，请稍后重试。") from exc
        except httpx.HTTPError as exc:
            raise PDFUnavailableError("PDF 文件传输中断，请稍后重试。") from exc

    async def fetch_verified_bytes(self, url: str, *, max_bytes: int = 30 * 1024 * 1024) -> bytes:
        """Download a verified PDF into memory for server-side text extraction.

        The PDF is never persisted as a raw file; only extracted structured text is
        stored. Size limit and %PDF- header checks are enforced.
        """
        cleaned = clean_http_url(url)
        if not cleaned:
            raise PDFUnavailableError("PDF 链接格式无效。")
        check = await self.check_pdf(cleaned)
        if not check.verified:
            raise PDFUnavailableError(check.message or "该 PDF 链接当前无法直接访问。")
        target = check.final_url or cleaned
        chunks: list[bytes] = []
        total = 0
        headers = {"Accept": "application/pdf,*/*;q=0.8"}
        try:
            async with self.http.stream(
                "GET",
                target,
                headers=headers,
                follow_redirects=True,
                timeout=max(self.check_timeout, 20.0),
            ) as response:
                if response.status_code not in (200, 206):
                    raise PDFUnavailableError(f"PDF 来源返回异常状态（HTTP {response.status_code}）。")
                raw_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                if raw_type in HTML_CONTENT_TYPES:
                    raise PDFUnavailableError("PDF 来源返回了网页而不是文件。")
                async for chunk in response.aiter_bytes(64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise PDFUnavailableError(
                            f"PDF 文件超过全文解析大小上限（{max_bytes // (1024 * 1024)} MB），未执行全文提取。"
                        )
                    chunks.append(chunk)
        except PDFUnavailableError:
            raise
        except httpx.TimeoutException as exc:
            raise PDFUnavailableError("下载 PDF 超时，请稍后重试。") from exc
        except httpx.HTTPError as exc:
            raise PDFUnavailableError("PDF 文件传输中断，请稍后重试。") from exc
        data = b"".join(chunks)
        if not data.startswith(b"%PDF-"):
            raise PDFUnavailableError("下载内容不是有效 PDF（缺少 %PDF- 文件头）。")
        return data