from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def clean_http_url(value: object) -> str | None:
    """Return a normalized http(s) URL, or None if it is not safe/usable."""

    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    try:
        parts = urlsplit(raw)
        if parts.scheme.lower() not in {"http", "https"}:
            return None
        if not parts.hostname or parts.username or parts.password:
            return None
        # Accessing .port validates it and raises ValueError when malformed.
        _ = parts.port
    except ValueError:
        return None

    scheme = parts.scheme.lower()
    netloc = parts.netloc
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def canonicalize_url(url: str) -> str:
    """Canonical form used only for deduplication and loop detection."""

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    default_port = 443 if scheme == "https" else 80
    netloc = host if port in (None, default_port) else f"{host}:{port}"
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def host_of(url: str | None) -> str | None:
    if not url:
        return None
    try:
        return (urlsplit(url).hostname or "").lower() or None
    except ValueError:
        return None


def is_probably_internal_host(url: str | None) -> bool:
    """Cheap syntactic filter used before full SSRF/DNS checks.

    It never replaces ensure_public_url; it only avoids surfacing obvious
    local/link-local hosts extracted from an HTML page (e.g. ``*.local``).
    """

    host = host_of(url)
    if not host:
        return True
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        return True
    if host in {"127.0.0.1", "::1", "0.0.0.0"}:
        return True
    return False


def looks_like_direct_pdf_url(url: object) -> bool:
    """Return True for URLs that explicitly expose a PDF/document download.

    This is only a routing hint: every candidate is still downloaded and
    verified by PdfService (HTTP status, content type, %PDF- header, EOF,
    dangerous actions and text identity).  It covers common repository and
    publisher direct-PDF URL shapes that do not end in ``.pdf``.
    """

    cleaned = clean_http_url(url)
    if not cleaned:
        return False
    parts = urlsplit(cleaned)
    host = (parts.hostname or "").lower()
    path = parts.path.lower()
    query = parts.query.lower()
    path_and_query = f"{path}?{query}" if query else path

    if path.endswith(".pdf") or path.endswith(".pdf/") or ".pdf?" in path_and_query:
        return True
    if "/articlepdf/" in path or "/article-pdf/" in path:
        return True
    if "/doi/pdf/" in path or "/doi/pdfdirect/" in path or "/doi/epdf/" in path:
        return True
    if "viewcontent.cgi" in path:
        return True
    if host.endswith("jstage.jst.go.jp") and path.rstrip("/").endswith("/_pdf"):
        return True
    if "/bitstream/" in path:
        return True
    if "/bitstreams/" in path and (
        path.endswith("/download")
        or path.endswith("/content")
        or path.endswith(".pdf")
        or ".pdf" in path
    ):
        return True
    if "/article/download/" in path or "/article/download" in path:
        return True
    if "/files/" in path and ("download" in path or ".pdf" in path) and "zenodo.org" not in host:
        return True
    if path.rstrip("/").endswith("/download") and any(
        marker in path for marker in ("/bitstream", "/file/", "/files/", "/article/")
    ):
        return True
    if (
        path.rstrip("/").endswith("/document")
        and (
            host == "hal.science"
            or host.endswith(".hal.science")
            or host.endswith("archives-ouvertes.fr")
            or host.startswith("hal.")
        )
    ):
        return True
    if "pdf=render" in query and "europepmc.org" in host:
        return True
    return False