from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class RawLocation:
    """Provider-neutral open-access location before reliability checks.

    Phase 7 extends the model with unified discovery fields while keeping all
    Phase 1-6 constructor call sites compatible through defaults.
    """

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
    # Phase 7 unified discovery fields
    paper_id: str | None = None
    source_url: str | None = None
    is_open_access: bool | None = True
    embargo: str | None = None
    version_evidence: str | None = None
    repository_name: str | None = None
    institution_name: str | None = None
    match_basis: str | None = None
    identity_status: str = "source_unverified"


class FullTextSource(Protocol):
    name: str
    provider_label: str

    async def collect(self, doi: str) -> list[RawLocation]:
        ...