from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import hashlib
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Iterable
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from app.errors import PDFUnavailableError
from app.services.cache import TTLCache
from app.services.clock import utc_now_iso
from app.services.fulltext.matching import extract_dois, normalize_doi, normalize_title
from app.services.http_client import HttpClient
from app.services.labels import (
    classify_pdf_document_type,
    verification_status_from_check,
)
from app.services.pdf_identity import (
    PdfIdentityResult,
    PdfTextExtraction,
    detect_dangerous_pdf_actions,
    extract_pdf_first_pages,
    identify_pdf_identity,
)
from app.services.urls import (
    canonicalize_url,
    clean_http_url,
    host_of,
    is_probably_internal_host,
    looks_like_direct_pdf_url,
)

logger = logging.getLogger(__name__)

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
PDF_MAGIC = b"%PDF-"
_PDF_IDENTITY_SEMAPHORES: dict[int, asyncio.Semaphore] = {}


def _pdf_identity_semaphore() -> asyncio.Semaphore:
    """Bound concurrent full-PDF identity downloads across all requests.

    The API may process several searches concurrently; each PDF can be up to
    32 MB, so an unbounded set of simultaneous in-memory downloads could
    exhaust the container memory and cause timeouts for unrelated papers.
    """

    loop_id = id(asyncio.get_running_loop())
    semaphore = _PDF_IDENTITY_SEMAPHORES.get(loop_id)
    if semaphore is None:
        semaphore = asyncio.Semaphore(8)
        _PDF_IDENTITY_SEMAPHORES[loop_id] = semaphore
    return semaphore
CAPTCHA_HINTS = (
    "captcha",
    "verify you are human",
    "are you a robot",
    "cloudflare",
    "checking your browser",
    "robot check",
    "人机验证",
    "验证码",
)
RESTRICTED_LICENSE_HINTS = (
    "all rights reserved",
    "保留所有权利",
    "禁止传播",
    "未经授权不得传播",
    "no reuse",
    "not for redistribution",
)
DANGEROUS_PDF_MARKERS = (b"/javascript", b"/launch", b"/embeddedfile")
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
    # Phase 7 deep verification fields
    verification_status: str = ""
    identity_status: str = "unverified"
    identity_reason: str | None = None
    file_size: int | None = None
    structure_checked: bool = False
    has_eof: bool = False
    access_restriction: str | None = None
    header_checked: bool = False
    eof_checked: bool = False
    dangerous_action_found: bool = False
    blocked_reason: str | None = None
    # Phase 8 round 2: PDF-first-page identity evidence
    identity_confidence: str = "none"
    identity_score: float = 0.0
    identity_evidence: list[str] = field(default_factory=list)
    identity_basis: str | None = None
    extracted_doi: str | None = None
    extracted_title: str | None = None
    extracted_authors: list[str] = field(default_factory=list)
    extracted_year: int | None = None
    extracted_journal: str | None = None
    pdf_text_extracted: bool = False
    text_extraction_status: str | None = None
    # Phase 8 round 4: explicit verification evidence fields
    doi_match: bool = False
    title_match: bool = False
    author_match: bool = False
    year_match: bool = False
    source_metadata_match: bool = False
    verification_evidence: list[str] = field(default_factory=list)
    # Final audit fixes: content/document type (full paper vs conference abstract)
    page_count: int | None = None
    document_type: str = "unknown"
    is_full_paper: bool = False
    is_conference_abstract: bool = False

    @property
    def verified(self) -> bool:
        return (
            self.status == "verified_pdf"
            and self.is_pdf
            and self.direct_access
            and self.verification_status == "verified"
            and self.identity_status in {"match", "not_applicable"}
        )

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
            "verification_status": self.verification_status,
            "identity_status": self.identity_status,
            "identity_reason": self.identity_reason,
            "identity_confidence": self.identity_confidence,
            "identity_score": self.identity_score,
            "identity_evidence": list(self.identity_evidence),
            "identity_basis": self.identity_basis,
            "extracted_doi": self.extracted_doi,
            "extracted_title": self.extracted_title,
            "extracted_authors": list(self.extracted_authors),
            "extracted_year": self.extracted_year,
            "extracted_journal": self.extracted_journal,
            "pdf_text_extracted": self.pdf_text_extracted,
            "text_extraction_status": self.text_extraction_status,
            "doi_match": self.doi_match,
            "title_match": self.title_match,
            "author_match": self.author_match,
            "year_match": self.year_match,
            "source_metadata_match": self.source_metadata_match,
            "verification_evidence": list(self.verification_evidence or self.identity_evidence),
            "page_count": self.page_count,
            "document_type": self.document_type,
            "is_full_paper": self.is_full_paper,
            "is_conference_abstract": self.is_conference_abstract,
            "file_size": self.file_size,
            "structure_checked": self.structure_checked,
            "has_eof": self.has_eof,
            "access_restriction": self.access_restriction,
            "header_checked": self.header_checked,
            "eof_checked": self.eof_checked,
            "dangerous_action_found": self.dangerous_action_found,
            "blocked_reason": self.blocked_reason,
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


def _normalize_pdf_payload(raw: bytes) -> bytes:
    """Strip a small MIME/whitespace wrapper around a valid PDF payload.

    A few institutional repositories return a ``multipart/form-data`` body
    with ``Content-Type: application/pdf``.  The PDF itself still starts with
    ``%PDF-`` after a small part header.  We only strip bytes before ``%PDF-``
    when the prefix is clearly whitespace or MIME headers; HTML/error pages
    are never rewritten into a PDF.
    """

    if not raw or raw.startswith(PDF_MAGIC):
        return raw
    index = raw.find(PDF_MAGIC, 0, 16384)
    if index <= 0:
        return raw
    prefix = raw[:index]
    trimmed = prefix.lstrip(b"\r\n\t \xef\xbb\xbf")
    lowered = trimmed[:4096].lower()
    looks_mime = (
        not trimmed
        or trimmed.startswith(b"--")
        or b"content-type:" in lowered
        or b"content-disposition:" in lowered
        or b"content-range:" in lowered
        or b"multipart" in lowered
    )
    if not looks_mime:
        return raw
    if b"<html" in trimmed[:2048].lower() or b"<!doctype html" in trimmed[:2048].lower():
        return raw
    return raw[index:]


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
        if is_probably_internal_host(absolute):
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
        is_pdf_path = looks_like_direct_pdf_url(absolute)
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
    def _cache_key(
        url: str,
        expected_doi: str | None = None,
        expected_title: str | None = None,
        expected_authors: Iterable[str] | None = None,
        expected_year: int | None = None,
        source_metadata_match: bool = False,
        license_info: str | None = None,
    ) -> str:
        has_target = bool(expected_doi or expected_title or expected_authors or expected_year)
        author_scope = "|".join(normalize_title(a)[:60] for a in (expected_authors or []) if a)[:220]
        scope = (
            f"|{normalize_doi(expected_doi) or ''}|{normalize_title(expected_title)[:120]}"
            f"|{author_scope}|{expected_year if expected_year is not None else ''}"
            f"|{int(bool(source_metadata_match))}|{(license_info or '')[:120]}"
            if has_target or license_info or source_metadata_match
            else ""
        )
        digest = hashlib.sha256((canonicalize_url(url) + scope).encode("utf-8")).hexdigest()
        return f"pdf:check:v11:{digest}"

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
        headers = dict(headers)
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
                if response.status_code in (405, 416) and "Range" in headers:
                    # Some repositories/CDNs reject Range on a redirect target
                    # while serving the same PDF normally without Range.
                    headers = {key: value for key, value in headers.items() if key.lower() != "range"}
                    continue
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
        is_pdf: bool | None = None,
        direct_access: bool | None = None,
        verification_status: str | None = None,
        identity_status: str = "unverified",
        identity_reason: str | None = None,
        identity_confidence: str = "none",
        identity_score: float = 0.0,
        identity_evidence: list[str] | None = None,
        identity_basis: str | None = None,
        extracted_doi: str | None = None,
        extracted_title: str | None = None,
        extracted_authors: list[str] | None = None,
        extracted_year: int | None = None,
        extracted_journal: str | None = None,
        pdf_text_extracted: bool = False,
        text_extraction_status: str | None = None,
        file_size: int | None = None,
        structure_checked: bool = False,
        has_eof: bool = False,
        access_restriction: str | None = None,
        header_checked: bool = False,
        eof_checked: bool = False,
        dangerous_action_found: bool = False,
        blocked_reason: str | None = None,
        doi_match: bool = False,
        title_match: bool = False,
        author_match: bool = False,
        year_match: bool = False,
        source_metadata_match: bool = False,
        verification_evidence: list[str] | None = None,
        page_count: int | None = None,
        document_type: str = "unknown",
        is_full_paper: bool = False,
        is_conference_abstract: bool = False,
    ) -> PdfCheckResult:
        pdf_valid = is_pdf if is_pdf is not None else bool(
            verified or status in {"verified_pdf", "unverified_pdf", "restricted", "mismatch"}
        )
        accessible = direct_access if direct_access is not None else bool(verified)
        return PdfCheckResult(
            status=status,
            message=message,
            is_pdf=bool(pdf_valid),
            direct_access=bool(accessible),
            final_url=final_url,
            http_status=http_status,
            content_type=content_type,
            verification_status=verification_status
            or verification_status_from_check(
                status, verified=verified, identity_status=identity_status, restricted=status == "restricted"
            ),
            identity_status=identity_status,
            identity_reason=identity_reason,
            identity_confidence=identity_confidence,
            identity_score=identity_score,
            identity_evidence=list(identity_evidence or []),
            identity_basis=identity_basis,
            extracted_doi=extracted_doi,
            extracted_title=extracted_title,
            extracted_authors=list(extracted_authors or []),
            extracted_year=extracted_year,
            extracted_journal=extracted_journal,
            pdf_text_extracted=pdf_text_extracted,
            text_extraction_status=text_extraction_status,
            file_size=file_size,
            structure_checked=structure_checked,
            has_eof=has_eof,
            access_restriction=access_restriction,
            header_checked=header_checked,
            eof_checked=eof_checked,
            dangerous_action_found=dangerous_action_found,
            blocked_reason=blocked_reason,
            doi_match=doi_match,
            title_match=title_match,
            author_match=author_match,
            year_match=year_match,
            source_metadata_match=source_metadata_match,
            verification_evidence=list(verification_evidence or identity_evidence or []),
            page_count=page_count,
            document_type=document_type,
            is_full_paper=bool(is_full_paper),
            is_conference_abstract=bool(is_conference_abstract),
        )

    @staticmethod
    def _detect_identity(
        head: bytes,
        expected_doi: str | None,
        expected_title: str | None,
    ) -> tuple[str, str | None]:
        """Conservatively check DOI/title evidence visible in the PDF header bytes.

        Never declares a mismatch without positive conflicting evidence.
        """

        target_doi = normalize_doi(expected_doi)
        if not target_doi and not expected_title:
            return "not_applicable", None
        text = head[:4096].decode("latin-1", errors="ignore")
        found_dois = extract_dois(text)
        if target_doi and found_dois:
            if target_doi in found_dois:
                return "match", f"PDF 文件头出现目标 DOI（{target_doi}）"
            return "mismatch", f"PDF 文件头出现不同 DOI：{found_dois[0]}"
        target_norm = normalize_title(expected_title)
        tokens = [token for token in target_norm.split() if len(token) >= 4]
        if tokens:
            lowered = text.lower()
            hits = sum(1 for token in tokens[:12] if token in lowered)
            if hits >= max(2, int(len(tokens[:12]) * 0.6)):
                return "match", "PDF 文件头文本与目标论文标题高度一致"
        return "unverified", "PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配）"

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
            if any(hint in lowered for hint in CAPTCHA_HINTS):
                return self._result(
                    "blocked",
                    "来源返回了人机验证/反爬页面，不是可直接访问的 PDF。",
                    final_url=final_url,
                    http_status=http_status,
                    content_type=content_type,
                    verification_status="blocked",
                )
            if any(hint in lowered for hint in PAYWALL_HINTS):
                return self._result(
                    "blocked",
                    "页面要求登录、订阅或购买，不是可直接访问的 PDF。",
                    final_url=final_url,
                    http_status=http_status,
                    content_type=content_type,
                    verification_status="blocked",
                )
            return self._result(
                "not_pdf",
                "来源返回的是网页，不是 PDF 文件。",
                final_url=final_url,
                http_status=http_status,
                content_type=content_type,
                verification_status="invalid",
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

    async def check_pdf(
        self,
        url: str,
        *,
        expected_doi: str | None = None,
        expected_title: str | None = None,
        expected_authors: Iterable[str] | None = None,
        expected_year: int | None = None,
        expected_journal: str | None = None,
        source_metadata_match: bool = False,
        license_info: str | None = None,
    ) -> PdfCheckResult:
        cleaned = clean_http_url(url)
        if not cleaned:
            return self._result("unreachable", "PDF 链接格式无效。", verification_status="unavailable")

        authors_list = [str(a).strip() for a in (expected_authors or []) if str(a or "").strip()]
        author_scope = "|".join(normalize_title(a)[:60] for a in authors_list)[:220]
        mem_key = (
            cleaned
            + f"|{normalize_doi(expected_doi) or ''}|{normalize_title(expected_title)[:120]}"
            + f"|{author_scope}|{expected_year if expected_year is not None else ''}"
            + f"|{normalize_title(expected_journal)[:80]}|{int(bool(source_metadata_match))}|{(license_info or '')[:80]}"
        )
        cached = self._check_cache.get(mem_key)
        if isinstance(cached, PdfCheckResult):
            return replace(cached, cached=True)

        cache_key = self._cache_key(
            cleaned,
            expected_doi,
            expected_title,
            expected_authors=authors_list,
            expected_year=expected_year,
            source_metadata_match=source_metadata_match,
            license_info=license_info,
        )
        if self.cache is not None:
            cached_data = await self.cache.get_json(cache_key)
            if isinstance(cached_data, dict) and cached_data.get("status"):
                try:
                    cached_evidence = cached_data.get("identity_evidence")
                    cached_authors = cached_data.get("extracted_authors")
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
                        verification_status=str(
                            cached_data.get("verification_status")
                            or verification_status_from_check(
                                str(cached_data.get("status") or ""),
                                verified=bool(cached_data.get("is_pdf")),
                                identity_status=str(cached_data.get("identity_status") or ""),
                            )
                        ),
                        identity_status=str(cached_data.get("identity_status") or "unverified"),
                        identity_reason=cached_data.get("identity_reason"),
                        identity_confidence=str(cached_data.get("identity_confidence") or "none"),
                        identity_score=float(cached_data.get("identity_score") or 0.0),
                        identity_evidence=[str(x) for x in cached_evidence] if isinstance(cached_evidence, list) else [],
                        identity_basis=cached_data.get("identity_basis"),
                        extracted_doi=cached_data.get("extracted_doi"),
                        extracted_title=cached_data.get("extracted_title"),
                        extracted_authors=[str(x) for x in cached_authors] if isinstance(cached_authors, list) else [],
                        extracted_year=cached_data.get("extracted_year"),
                        extracted_journal=cached_data.get("extracted_journal"),
                        pdf_text_extracted=bool(cached_data.get("pdf_text_extracted")),
                        text_extraction_status=cached_data.get("text_extraction_status"),
                        doi_match=bool(cached_data.get("doi_match")),
                        title_match=bool(cached_data.get("title_match")),
                        author_match=bool(cached_data.get("author_match")),
                        year_match=bool(cached_data.get("year_match")),
                        source_metadata_match=bool(cached_data.get("source_metadata_match")),
                        verification_evidence=[
                            str(x)
                            for x in (
                                cached_data.get("verification_evidence")
                                or cached_data.get("identity_evidence")
                                or []
                            )
                        ],
                        file_size=cached_data.get("file_size"),
                        structure_checked=bool(cached_data.get("structure_checked")),
                        has_eof=bool(cached_data.get("has_eof")),
                        access_restriction=cached_data.get("access_restriction"),
                        header_checked=bool(cached_data.get("header_checked")),
                        eof_checked=bool(cached_data.get("eof_checked")),
                        dangerous_action_found=bool(cached_data.get("dangerous_action_found")),
                        blocked_reason=cached_data.get("blocked_reason"),
                        page_count=cached_data.get("page_count"),
                        document_type=str(cached_data.get("document_type") or "unknown"),
                        is_full_paper=bool(cached_data.get("is_full_paper")),
                        is_conference_abstract=bool(cached_data.get("is_conference_abstract")),
                    )
                    self._check_cache.set(mem_key, restored)
                    return restored
                except Exception:
                    pass

        result = await self._check_pdf_uncached(
            cleaned,
            expected_doi=expected_doi,
            expected_title=expected_title,
            expected_authors=authors_list,
            expected_year=expected_year,
            expected_journal=expected_journal,
            source_metadata_match=source_metadata_match,
            license_info=license_info,
        )
        if result.status not in {"timeout"}:
            self._check_cache.set(mem_key, result)
            if self.cache is not None:
                ttl = (
                    self.redis_cache_ttl_seconds
                    if result.verified
                    else self.redis_invalid_cache_ttl_seconds
                )
                await self.cache.set_json(cache_key, result.to_cache_dict(), ttl)
        return result

    async def _fetch_tail_has_eof(self, url: str, final_url: str | None, total_size: int) -> tuple[bool, bool]:
        """Fetch the last bytes of a remote PDF to check %%EOF. Returns (checked, has_eof)."""

        target = final_url or url
        start = max(0, total_size - 2048)
        headers = {"Range": f"bytes={start}-{max(start, total_size - 1)}", "Accept": "application/pdf,*/*;q=0.8"}
        try:
            async with self.http.stream(
                "GET",
                self._auth_url(target),
                headers=headers,
                follow_redirects=True,
                timeout=min(4.0, max(2.0, self.check_timeout / 2)),
            ) as response:
                if response.status_code not in (200, 206):
                    return False, False
                tail = bytearray()
                async for part in response.aiter_bytes():
                    tail.extend(part)
                    if len(tail) > 8192:
                        break
                data = bytes(tail)
                return True, b"%%EOF" in data[-2048:]
        except Exception:  # noqa: BLE001 - tail check is best-effort, never crash verification
            return False, False

    async def _fetch_pdf_identity_bytes(
        self,
        url: str,
        final_url: str | None,
        total_size: int | None,
    ) -> tuple[bytes | None, str]:
        """Download a bounded PDF in memory to extract first-page identity evidence."""

        max_bytes = 32 * 1024 * 1024
        if total_size and total_size > max_bytes:
            return None, f"PDF 文件大小 {total_size} 字节超过身份解析上限（32 MB），未下载正文核验"
        target = final_url or url
        headers = {"Accept": "application/pdf,*/*;q=0.8"}
        try:
            async with _pdf_identity_semaphore():
                async with self._stream_following(
                    target,
                    headers,
                    timeout=max(6.0, min(16.0, self.check_timeout + 8.0)),
                ) as response:
                    if response.status_code not in (200, 206):
                        return None, f"下载 PDF 正文核验身份失败（HTTP {response.status_code}）"
                    raw_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                    if raw_type in HTML_CONTENT_TYPES:
                        return None, "下载 PDF 正文时返回了网页而不是文件"
                    chunks: list[bytes] = []
                    total = 0
                    async for part in response.aiter_bytes(64 * 1024):
                        if not part:
                            continue
                        total += len(part)
                        if total > max_bytes:
                            return None, "PDF 文件超过身份解析上限（32 MB），未完成正文身份核验"
                        chunks.append(part)
        except httpx.TimeoutException:
            return None, "下载 PDF 正文核验身份超时"
        except httpx.HTTPError:
            return None, "下载 PDF 正文核验身份时连接中断"
        except (UnsafeURLError, URLResolutionError, RedirectError) as exc:
            return None, f"无法安全访问 PDF 正文：{exc}"
        except Exception:
            return None, "下载 PDF 正文核验身份失败"
        data = _normalize_pdf_payload(b"".join(chunks))
        if not data.startswith(PDF_MAGIC):
            return None, "下载内容缺少 %PDF- 文件头，无法提取身份证据"
        dangerous = detect_dangerous_pdf_actions(data)
        if dangerous:
            return None, f"{dangerous}，拒绝解析正文"
        return data, ""

    async def _check_pdf_uncached(
        self,
        cleaned: str,
        *,
        expected_doi: str | None = None,
        expected_title: str | None = None,
        expected_authors: list[str] | None = None,
        expected_year: int | None = None,
        expected_journal: str | None = None,
        source_metadata_match: bool = False,
        license_info: str | None = None,
    ) -> PdfCheckResult:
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
                content_range = response.headers.get("content-range") or ""
                content_length = response.headers.get("content-length") or ""
                total_size: int | None = None
                if "/" in content_range:
                    tail = content_range.rsplit("/", 1)[-1].strip()
                    if tail.isdigit():
                        total_size = int(tail)
                elif content_length.isdigit():
                    total_size = int(content_length)

                if http_status in (401, 403):
                    return self._result(
                        "blocked",
                        f"来源站点拒绝访问（HTTP {http_status}），可能需要登录或授权。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="blocked",
                        file_size=total_size,
                        blocked_reason=f"HTTP {http_status} 访问受限",
                    )
                if http_status in (404, 410):
                    return self._result(
                        "unreachable",
                        f"链接已失效（HTTP {http_status}）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="unavailable",
                    )
                if http_status == 429:
                    return self._result(
                        "blocked",
                        "来源站点暂时限制了访问频率（HTTP 429）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="blocked",
                        blocked_reason="HTTP 429 请求频率受限",
                    )
                if http_status not in (200, 206):
                    return self._result(
                        "unreachable",
                        f"来源返回异常状态（HTTP {http_status}）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="unavailable",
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
                        verification_status="unavailable",
                    )
                except httpx.HTTPError:
                    return self._result(
                        "unreachable",
                        "读取 PDF 文件时连接中断。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="unavailable",
                    )

                head = bytes(chunk[:2048])
                if len(head) == 0:
                    return self._result(
                        "unreachable",
                        "来源返回了空内容。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="invalid",
                        file_size=total_size or 0,
                    )
                if PDF_MAGIC not in head[:1024]:
                    classified = self._classify_non_pdf(
                        head,
                        content_type=content_type,
                        final_url=final_url,
                        http_status=http_status,
                    )
                    return replace(
                        classified,
                        header_checked=True,
                        blocked_reason=classified.message if classified.status == "blocked" else None,
                    )
                lowered_head = head.lower()
                if any(marker in lowered_head for marker in DANGEROUS_PDF_MARKERS):
                    return self._result(
                        "invalid_pdf",
                        "PDF 包含 /JavaScript、/Launch 或 /EmbeddedFile 等潜在危险动作标记，已拒绝。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="invalid",
                        file_size=total_size,
                        header_checked=True,
                        dangerous_action_found=True,
                        blocked_reason="PDF 包含潜在危险动作标记",
                    )
                has_eof = b"%%EOF" in head
                eof_checked = bool(has_eof)
                if total_size is None and http_status == 200:
                    total_size = len(head)
                if not has_eof and total_size and total_size > len(head):
                    checked, tail_eof = await self._fetch_tail_has_eof(cleaned, final_url, total_size)
                    if checked:
                        has_eof = tail_eof
                        eof_checked = True
                structural_markers = (b" obj", b"endobj", b"xref", b"/type", b"/catalog", b"trailer")
                structured = has_eof or any(marker in lowered_head for marker in structural_markers)
                if not structured:
                    return self._result(
                        "invalid_pdf",
                        "PDF 文件头存在，但缺少有效对象结构或 %%EOF 结束标记，可能已损坏。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verification_status="invalid",
                        file_size=total_size,
                        header_checked=True,
                        eof_checked=eof_checked,
                    )
                header_identity_status, header_identity_reason = self._detect_identity(head, expected_doi, expected_title)
                license_text = (license_info or "").strip()
                if license_text and any(hint in license_text.lower() for hint in RESTRICTED_LICENSE_HINTS):
                    return self._result(
                        "restricted",
                        "PDF 结构有效，但来源许可明确限制访问或再分发，仅提供原始来源链接。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        is_pdf=True,
                        direct_access=False,
                        verification_status="restricted",
                        identity_status=header_identity_status if header_identity_status in {"match", "mismatch"} else "unverified",
                        identity_reason=header_identity_reason,
                        file_size=total_size,
                        structure_checked=True,
                        has_eof=has_eof,
                        access_restriction=license_text[:300],
                        header_checked=True,
                        eof_checked=eof_checked,
                        blocked_reason=f"许可限制：{license_text[:180]}",
                    )

                has_target_identity = bool(normalize_doi(expected_doi) or normalize_title(expected_title))
                if not has_target_identity:
                    return self._result(
                        "verified_pdf",
                        "已通过 PDF 结构与文件完整性检查（未提供目标论文身份信息）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verified=True,
                        is_pdf=True,
                        direct_access=True,
                        verification_status="verified",
                        identity_status="not_applicable",
                        identity_reason="未提供目标论文 DOI/标题，仅执行文件有效性验证",
                        identity_confidence="none",
                        identity_score=0.0,
                        identity_evidence=["PDF 文件头、对象结构、%%EOF 与危险动作检查通过"],
                        identity_basis="no_target_identity",
                        file_size=total_size,
                        structure_checked=True,
                        has_eof=has_eof,
                        header_checked=True,
                        eof_checked=eof_checked,
                    )

                data, fetch_error = await self._fetch_pdf_identity_bytes(cleaned, final_url, total_size)
                if data is None:
                    extraction_status = "too_large" if "超过" in (fetch_error or "") else "error"
                    extraction = PdfTextExtraction(status=extraction_status, error=fetch_error or "未取得 PDF 正文用于身份核验")
                else:
                    extraction = extract_pdf_first_pages(data, max_pages=3, max_chars=45000)
                first_page_text = extraction.text_pages[0] if extraction.text_pages else ""
                document_type, is_full_paper, is_conference_abstract = classify_pdf_document_type(
                    page_count=extraction.page_count if extraction.status != "error" else None,
                    text=first_page_text,
                    version_type="unknown",
                )
                identity = identify_pdf_identity(
                    extraction=extraction,
                    expected_doi=expected_doi,
                    expected_title=expected_title,
                    expected_authors=expected_authors,
                    expected_year=expected_year,
                    expected_journal=expected_journal,
                    source_metadata_match=source_metadata_match,
                )
                if (
                    identity.status == "unverified"
                    and header_identity_status == "mismatch"
                    and not extraction.text_available
                ):
                    identity = PdfIdentityResult(
                        status="mismatch",
                        confidence="high",
                        score=0.1,
                        reason=header_identity_reason or "PDF 文件头出现与目标不同的 DOI",
                        basis="pdf_header_doi_conflict",
                        evidence=[header_identity_reason or "PDF 文件头出现不同 DOI"],
                        extracted_doi=None,
                        text_extracted=False,
                        text_extraction_status=extraction.status,
                    )
                identity_kwargs = {
                    "identity_confidence": identity.confidence,
                    "identity_score": identity.score,
                    "identity_evidence": identity.evidence,
                    "identity_basis": identity.basis,
                    "extracted_doi": identity.extracted_doi,
                    "extracted_title": identity.extracted_title,
                    "extracted_authors": identity.extracted_authors,
                    "extracted_year": identity.extracted_year,
                    "extracted_journal": identity.extracted_journal,
                    "pdf_text_extracted": identity.text_extracted,
                    "text_extraction_status": identity.text_extraction_status,
                    "doi_match": identity.doi_match,
                    "title_match": identity.title_match,
                    "author_match": identity.author_match,
                    "year_match": identity.year_match,
                    "source_metadata_match": identity.source_metadata_match,
                    "verification_evidence": list(identity.verification_evidence or identity.evidence),
                    "page_count": extraction.page_count if extraction.status != "error" else None,
                    "document_type": document_type,
                    "is_full_paper": is_full_paper,
                    "is_conference_abstract": is_conference_abstract,
                }
                if identity.status == "mismatch":
                    return self._result(
                        "mismatch",
                        f"PDF 与目标论文身份不匹配：{identity.reason or '正文出现冲突证据'}。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        is_pdf=True,
                        direct_access=False,
                        verification_status="mismatch",
                        identity_status="mismatch",
                        identity_reason=identity.reason,
                        file_size=total_size,
                        structure_checked=True,
                        has_eof=has_eof,
                        header_checked=True,
                        eof_checked=eof_checked,
                        **identity_kwargs,
                    )
                if identity.status == "match":
                    return self._result(
                        "verified_pdf",
                        "已通过 PDF 可靠性检查。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verified=True,
                        is_pdf=True,
                        direct_access=True,
                        verification_status="verified",
                        identity_status="match",
                        identity_reason=identity.reason,
                        file_size=total_size,
                        structure_checked=True,
                        has_eof=has_eof,
                        header_checked=True,
                        eof_checked=eof_checked,
                        **identity_kwargs,
                    )
                if identity.status == "not_applicable":
                    return self._result(
                        "verified_pdf",
                        "已通过 PDF 结构检查（未提供目标论文身份信息）。",
                        final_url=final_url,
                        http_status=http_status,
                        content_type=content_type,
                        verified=True,
                        is_pdf=True,
                        direct_access=True,
                        verification_status="verified",
                        identity_status="not_applicable",
                        identity_reason=identity.reason,
                        file_size=total_size,
                        structure_checked=True,
                        has_eof=has_eof,
                        header_checked=True,
                        eof_checked=eof_checked,
                        **identity_kwargs,
                    )
                return self._result(
                    "unverified_pdf",
                    f"PDF 文件有效，但论文身份证据不足，未计为已验证全文：{identity.reason or '无法确认属于目标论文'}。",
                    final_url=final_url,
                    http_status=http_status,
                    content_type=content_type,
                    verified=False,
                    is_pdf=True,
                    direct_access=False,
                    verification_status="unverified",
                    identity_status="unverified",
                    identity_reason=identity.reason,
                    file_size=total_size,
                    structure_checked=True,
                    has_eof=has_eof,
                    header_checked=True,
                    eof_checked=eof_checked,
                    **identity_kwargs,
                )
        except UnsafeURLError as exc:
            return self._result("blocked", f"出于安全考虑，已拒绝访问该地址：{exc}。", verification_status="blocked")
        except URLResolutionError as exc:
            return self._result("unreachable", f"无法访问来源站点：{exc}。", verification_status="unavailable")
        except RedirectError as exc:
            return self._result("unreachable", f"链接跳转异常：{exc}。", verification_status="unavailable")
        except httpx.TimeoutException:
            return self._result("timeout", "检查 PDF 链接超时。", verification_status="unavailable")
        except httpx.HTTPError:
            return self._result("unreachable", "无法连接到 PDF 来源站点。", verification_status="unavailable")
        except OSError:
            return self._result("unreachable", "无法连接到 PDF 来源站点。", verification_status="unavailable")

    async def _resolve_mit_dspace(self, page_url: str) -> list[str]:
        """Resolve official MIT DSpace 7 PDF bitstreams through the public REST API.

        DSpace 7 landing pages are Angular shells protected by human verification
        for some server-side clients, while the public REST API and the official
        bitstream content endpoint remain openly accessible. We only follow links
        returned by dspace.mit.edu itself (no scraping bypass, no auth headers).
        """

        raw = str(page_url or "").strip()
        if not raw:
            return []
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        path = parts.path or ""
        handle: str | None = None
        item_uuid: str | None = None
        if host in {"hdl.handle.net", "handle.net", "dspace.mit.edu"}:
            m = re.search(r"/(1721\.1/[0-9.]+)", path)
            if m:
                handle = m.group(1).strip("/")
            m_entity = re.search(r"/entities/publication/([0-9a-fA-F-]{36})", path)
            if m_entity:
                item_uuid = m_entity.group(1)
            m_item = re.search(r"/server/api/core/items/([0-9a-fA-F-]{36})", path)
            if m_item:
                item_uuid = m_item.group(1)
        if not handle and not item_uuid:
            return []

        allowed_host = "dspace.mit.edu"
        api_base = f"https://{allowed_host}/server/api"

        def _safe_api_href(value: str | None) -> str | None:
            if not value:
                return None
            candidate = clean_http_url(str(value))
            if not candidate:
                return None
            p = urlsplit(candidate)
            if p.scheme != "https" or (p.hostname or "").lower() != allowed_host:
                return None
            return candidate

        try:
            if handle:
                pid_url = f"{api_base}/pid/find?id={quote('hdl:' + handle, safe='')}"
            else:
                pid_url = f"{api_base}/core/items/{item_uuid}"
            await ensure_public_url(pid_url, resolve_dns=self.resolve_dns)
            response = await self.http.get(
                pid_url,
                headers={"Accept": "application/hal+json, application/json"},
                timeout=self.check_timeout,
            )
            if response.status_code != 200:
                return []
            item = response.json()
            if not isinstance(item, dict):
                return []
            links = item.get("_links") if isinstance(item.get("_links"), dict) else {}
            bundles_href = _safe_api_href((links.get("bundles") or {}).get("href"))
            if not bundles_href and item.get("uuid"):
                bundles_href = f"{api_base}/core/items/{item['uuid']}/bundles"
            if not bundles_href:
                return []
            bundles_resp = await self.http.get(
                bundles_href,
                headers={"Accept": "application/hal+json, application/json"},
                timeout=self.check_timeout,
            )
            if bundles_resp.status_code != 200:
                return []
            bundles_payload = bundles_resp.json() if isinstance(bundles_resp.json(), dict) else {}
            bundles = ((bundles_payload.get("_embedded") or {}).get("bundles") or [])
            ordered_bundles = sorted(
                [b for b in bundles if isinstance(b, dict)],
                key=lambda b: 0 if str(b.get("name") or "").upper() == "ORIGINAL" else 1,
            )
            found_pdf: list[str] = []
            found_other: list[str] = []
            for bundle in ordered_bundles[:4]:
                if found_pdf:
                    break
                bundle_name = str(bundle.get("name") or "").upper()
                blinks = bundle.get("_links") if isinstance(bundle.get("_links"), dict) else {}
                bitstreams_href = _safe_api_href((blinks.get("bitstreams") or {}).get("href"))
                if not bitstreams_href:
                    continue
                bs_resp = await self.http.get(
                    bitstreams_href,
                    headers={"Accept": "application/hal+json, application/json"},
                    timeout=self.check_timeout,
                )
                if bs_resp.status_code != 200:
                    continue
                try:
                    bs_payload = bs_resp.json()
                except Exception:
                    continue
                bitstreams = ((bs_payload.get("_embedded") or {}).get("bitstreams") or []) if isinstance(bs_payload, dict) else []
                for bitstream in bitstreams:
                    if not isinstance(bitstream, dict):
                        continue
                    b_links = bitstream.get("_links") if isinstance(bitstream.get("_links"), dict) else {}
                    content_href = _safe_api_href((b_links.get("content") or {}).get("href"))
                    if not content_href and bitstream.get("uuid"):
                        content_href = f"{api_base}/core/bitstreams/{bitstream['uuid']}/content"
                    if not content_href:
                        continue
                    name = str(bitstream.get("name") or "").lower()
                    if name.endswith(".pdf") or "pdf" in str(bitstream.get("mimeType") or "").lower():
                        if content_href not in found_pdf:
                            found_pdf.append(content_href)
                    elif content_href not in found_other:
                        found_other.append(content_href)
                if bundle_name == "ORIGINAL" and found_pdf:
                    break
            if found_pdf:
                return found_pdf[:4]
            # Only return non-.pdf-named bitstreams when no PDF-named object exists; the
            # verifier still checks %PDF- header, structure and identity before acceptance.
            return found_other[:2]
        except Exception:  # noqa: BLE001 - official API fallback must never break discovery
            return []

    async def resolve_pdf_candidates(self, landing_url: str) -> list[str]:
        """Try to discover an explicitly exposed PDF link from a public OA landing page."""

        cleaned = clean_http_url(landing_url)
        if not cleaned:
            return []

        dspace_candidates = await self._resolve_mit_dspace(cleaned)
        if dspace_candidates:
            return dspace_candidates

        headers = {
            "Range": "bytes=0-524287",
            "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.5",
        }
        try:
            fallback_url: str | None = None
            async with self._stream_following(
                cleaned,
                headers,
                timeout=max(self.check_timeout, 12.0),
                max_redirects=min(4, self.max_redirects),
            ) as response:
                if response.status_code not in (200, 206):
                    fallback_url = str(response.url)
                else:
                    fallback_url = None
                    raw_content_type = response.headers.get("content-type") or ""
                    content_type = raw_content_type.split(";", 1)[0].strip().lower() or None
                    final_url = str(response.url)

                    body = bytearray()
                    parser: _PdfLinkParser | None = None
                    last_parsed = 0
                    try:
                        async for part in response.aiter_bytes():
                            body.extend(part)
                            # Parse incrementally: most repository pages expose
                            # their PDF link in the first 64 KB. Stopping early
                            # avoids waiting for large Angular/DSpace pages.
                            if len(body) - last_parsed >= 65536 or len(body) >= 524288:
                                raw_part = bytes(body[:524288])
                                if PDF_MAGIC in raw_part[:1024] or content_type == "application/pdf":
                                    return [final_url]
                                parser = _PdfLinkParser(final_url)
                                parser.feed(_decode_html(raw_part, response.headers.get("content-type")))
                                found = parser.candidates()
                                if found:
                                    return found[:4]
                                last_parsed = len(body)
                                if len(body) >= 524288:
                                    break
                    except httpx.HTTPError:
                        return []

                    raw = bytes(body[:524288])
                    if PDF_MAGIC in raw[:1024] or content_type == "application/pdf":
                        return [final_url]
                    if content_type and content_type not in HTML_CONTENT_TYPES and content_type != "":
                        if b"<html" not in raw[:512].lower() and b"<!doctype html" not in raw[:512].lower():
                            return []

                    parser = _PdfLinkParser(final_url)
                    parser.feed(_decode_html(raw, response.headers.get("content-type")))
                    found = parser.candidates()[:4]
                    if found:
                        return found
                    fallback_url = final_url

            if fallback_url:
                dspace_candidates = await self._resolve_mit_dspace(fallback_url)
                if dspace_candidates:
                    return dspace_candidates
                return await self._resolve_elifesciences(fallback_url)
            return []
        except (UnsafeURLError, URLResolutionError, RedirectError, httpx.HTTPError, OSError):
            return []

    async def _resolve_elifesciences(self, page_url: str) -> list[str]:
        """Use the official eLife API when the article page blocks HTML fetches."""

        match = re.search(r"elifesciences\.org/(?:articles|reviewed-preprints)/(\d+)", page_url or "", re.IGNORECASE)
        if not match:
            return []
        article_id = match.group(1)
        try:
            response = await self.http.get(
                f"https://api.elifesciences.org/articles/{article_id}",
                headers={"Accept": "*/*"},
                timeout=self.check_timeout,
            )
            if response.status_code != 200:
                return []
            payload = response.json()
            version = payload.get("version") if isinstance(payload, dict) else None
            version = int(version) if isinstance(version, int) and version >= 1 else 1
            pdf_url = clean_http_url(
                f"https://cdn.elifesciences.org/articles/{article_id}/elife-{article_id}-v{version}.pdf"
            )
            return [pdf_url] if pdf_url else []
        except Exception:  # noqa: BLE001 - fallback must never break discovery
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
        data = _normalize_pdf_payload(b"".join(chunks))
        if not data.startswith(b"%PDF-"):
            raise PDFUnavailableError("下载内容不是有效 PDF（缺少 %PDF- 文件头）。")
        if b"%%EOF" not in data[-4096:]:
            raise PDFUnavailableError("下载的 PDF 不完整（缺少 %%EOF 结束标记）。")
        lowered = data[:65536].lower()
        if any(marker in lowered for marker in DANGEROUS_PDF_MARKERS):
            raise PDFUnavailableError("PDF 包含潜在危险标记，已拒绝解析。")
        return data