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