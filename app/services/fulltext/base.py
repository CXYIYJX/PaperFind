from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class RawLocation:
    """Provider-neutral open-access location before reliability checks."""

    provider: str
    provider_label: str
    host_name: str | None = None
    host_type: str = "unknown"
    version: str | None = None
    license: str | None = None
    pdf_url: str | None = None
    landing_page_url: str | None = None
    is_best: bool = False
    published_date: str | None = None
    is_cached: bool = False
    has_tei: bool = False


class FullTextSource(Protocol):
    name: str
    provider_label: str

    async def collect(self, doi: str) -> list[RawLocation]:
        ...