from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.database import (
    AuthorPublicProfile,
    FulltextVerificationRecord,
    PaperFulltextSource,
    PaperVersion,
    PaperVersionFile,
    RepositorySearchLog,
    RepositorySource,
    SourceMetricEvent,
    utcnow,
)
from app.services.fulltext.matching import normalize_doi
from app.services.urls import canonicalize_url

logger = logging.getLogger(__name__)


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _error_category(status: str | None, message: str | None) -> str | None:
    text = f"{status or ''} {message or ''}".lower()
    if (status or "").lower() in {"skipped", "not_configured", "not_queried"}:
        return "skipped"
    if "预算耗尽" in text or "insufficient budget" in text or "budget exhausted" in text or "daily budget" in text:
        return "budget"
    if "429" in text or "rate limit" in text or "too many requests" in text or "限流" in text or "频率受限" in text:
        return "rate_limit"
    if "403" in text or "forbidden" in text or "拒绝访问" in text:
        return "forbidden"
    if (status or "").lower() == "timeout" or "超时" in text or "timed out" in text or "timeout" in text:
        return "timeout"
    if (status or "").lower() in {"error", "failed", "blocked", "unavailable"} or "异常状态" in text or "暂时不可用" in text:
        return "error"
    return None


class DiscoveryStore:
    """Persistence for Phase 7 discovery results (best-effort; never blocks search results)."""

    def __init__(self, database: Any, settings: Any) -> None:
        self.database = database
        self.settings = settings

    def save_discovery_sync(
        self,
        *,
        doi: str,
        title: str | None,
        pdf_sources: list[Any],
        versions: list[dict[str, Any]],
        summary: dict[str, Any],
        repository_logs: list[dict[str, Any]] | None = None,
        author_profiles: list[dict[str, Any]] | None = None,
        source_statuses: list[Any] | None = None,
    ) -> dict[str, Any]:
        if not self.database.configured:
            return {"persisted": False, "reason": "database_not_configured"}
        normalized_doi = normalize_doi(doi)
        paper_id = f"doi:{normalized_doi}" if normalized_doi else (summary.get("paper_id") or doi)
        now = utcnow()
        source_count = 0
        version_count = 0
        file_count = 0
        verification_count = 0
        with self.database.session() as session:
            for candidate in pdf_sources:
                file_identity = canonicalize_url(candidate.pdf_url or candidate.source_url or candidate.landing_page_url or f"{candidate.provider}:{candidate.version_type}")
                file_key = _sha256(file_identity)
                row = session.scalars(
                    select(PaperFulltextSource).where(
                        PaperFulltextSource.paper_id == paper_id,
                        PaperFulltextSource.source_provider == candidate.provider,
                        PaperFulltextSource.file_key == file_key,
                    )
                ).first()
                payload = {
                    "doi": normalized_doi,
                    "title": title,
                    "source_name": candidate.source_name or candidate.provider_label,
                    "source_url": candidate.source_url or candidate.landing_page_url,
                    "pdf_url": candidate.pdf_url,
                    "version_type": candidate.version_type or "unknown",
                    "version_label": candidate.version_type_label or "",
                    "version_evidence": candidate.version_evidence,
                    "license": candidate.license,
                    "embargo": candidate.embargo,
                    "is_open_access": candidate.is_open_access,
                    "is_downloadable": bool(candidate.is_downloadable),
                    "is_verified_pdf": bool(candidate.is_verified_pdf),
                    "verification_status": candidate.verification_status or "unverified",
                    "identity_status": candidate.identity_status or "source_unverified",
                    "identity_match_basis": candidate.identity_match_basis,
                    "last_checked_at": _parse_iso(candidate.last_checked_at),
                }
                if row is None:
                    row = PaperFulltextSource(paper_id=paper_id, source_provider=candidate.provider, file_key=file_key, **payload)
                    session.add(row)
                else:
                    for key, value in payload.items():
                        setattr(row, key, value)
                source_count += 1

                if candidate.pdf_url and candidate.verification_status not in {"unverified"}:
                    session.add(
                        FulltextVerificationRecord(
                            url_hash=_sha256(canonicalize_url(candidate.pdf_url)),
                            url=candidate.pdf_url,
                            check_status=candidate.check_status or "unchecked",
                            verification_status=candidate.verification_status or "unverified",
                            http_status=candidate.http_status,
                            content_type=candidate.content_type,
                            file_size=candidate.file_size,
                            identity_status=candidate.identity_status or "unverified",
                            identity_reason=candidate.identity_match_basis,
                            message=candidate.check_message,
                            checked_at=_parse_iso(candidate.last_checked_at) or now,
                        )
                    )
                    verification_count += 1

            for version in versions:
                vtype = version.get("version_type") or "unknown"
                vrow = session.scalars(
                    select(PaperVersion).where(PaperVersion.paper_id == paper_id, PaperVersion.version_type == vtype)
                ).first()
                licenses = [f.get("license") for f in version.get("files", []) if f.get("license")]
                evidence = next((f.get("version_evidence") for f in version.get("files", []) if f.get("version_evidence")), None)
                if vrow is None:
                    vrow = PaperVersion(
                        paper_id=paper_id,
                        doi=normalized_doi,
                        version_type=vtype,
                        version_label=version.get("version_type_label") or version.get("version_label") or "",
                        version_evidence=evidence,
                        license=licenses[0] if licenses else None,
                        first_seen_at=now,
                        last_seen_at=now,
                    )
                    session.add(vrow)
                    session.flush()
                else:
                    vrow.version_evidence = evidence or vrow.version_evidence
                    vrow.license = licenses[0] if licenses else vrow.license
                    vrow.last_seen_at = now
                version_count += 1
                for file in version.get("files", []):
                    identity = canonicalize_url(file.get("pdf_url") or file.get("source_url") or file.get("source_name") or "unknown")
                    fkey = _sha256(identity)
                    frow = session.scalars(
                        select(PaperVersionFile).where(PaperVersionFile.version_id == vrow.id, PaperVersionFile.file_key == fkey)
                    ).first()
                    f_payload = {
                        "source_name": file.get("source_name") or "",
                        "source_provider": file.get("provider") or "",
                        "source_url": file.get("source_url"),
                        "pdf_url": file.get("pdf_url"),
                        "license": file.get("license"),
                        "verification_status": file.get("verification_status") or "unverified",
                        "identity_status": file.get("identity_status") or "source_unverified",
                        "is_verified_pdf": bool(file.get("is_verified_pdf")),
                        "is_downloadable": bool(file.get("is_downloadable")),
                        "last_checked_at": _parse_iso(file.get("last_checked_at")),
                    }
                    if frow is None:
                        session.add(PaperVersionFile(version_id=vrow.id, file_key=fkey, **f_payload))
                    else:
                        for key, value in f_payload.items():
                            setattr(frow, key, value)
                    file_count += 1

            for log in repository_logs or []:
                session.add(
                    RepositorySearchLog(
                        doi=normalized_doi or doi,
                        repository_name=str(log.get("repository_name") or "unknown")[:120],
                        query=str(log.get("query") or normalized_doi or doi)[:255],
                        candidates=int(log.get("candidates") or 0),
                        matched=int(log.get("matched") or 0),
                        verified=int(log.get("verified") or 0),
                        duration_ms=int(log.get("duration_ms") or 0),
                        status=str(log.get("status") or "ok")[:32],
                        error=(str(log.get("error"))[:2000] if log.get("error") else None),
                    )
                )

            for profile in author_profiles or []:
                source_name = str(profile.get("source_name") or "OpenAlex")
                author_key = str(profile.get("author_key") or profile.get("author_name") or "")
                profile_url = profile.get("homepage_url") or profile.get("profile_url") or ""
                profile_key = _sha256(f"{normalized_doi or paper_id}|{author_key}|{source_name}|{profile_url}")
                prow = session.scalars(select(AuthorPublicProfile).where(AuthorPublicProfile.profile_key == profile_key)).first()
                p_payload = {
                    "paper_id": paper_id,
                    "doi": normalized_doi,
                    "author_key": author_key[:200],
                    "author_name": str(profile.get("author_name") or "")[:200],
                    "openalex_id": profile.get("openalex_id"),
                    "orcid": profile.get("orcid"),
                    "institution": profile.get("institution"),
                    "profile_url": profile.get("profile_url"),
                    "homepage_url": profile.get("homepage_url"),
                    "source_name": source_name[:64],
                    "verified": bool(profile.get("verified")),
                    "contact_note": profile.get("contact_note"),
                    "last_checked_at": _parse_iso(profile.get("last_checked_at")) or now,
                }
                if prow is None:
                    session.add(AuthorPublicProfile(profile_key=profile_key, **p_payload))
                else:
                    for key, value in p_payload.items():
                        setattr(prow, key, value)

            metric_rows: list[SourceMetricEvent] = []
            if source_statuses:
                for raw_status in source_statuses:
                    if isinstance(raw_status, dict):
                        source_key = str(raw_status.get("provider") or raw_status.get("source_key") or "unknown")
                        status_value = str(raw_status.get("status") or "unknown")
                        candidates = int(raw_status.get("candidates") or 0)
                        verified = int(raw_status.get("verified") or 0)
                        duration_ms = int(raw_status.get("duration_ms") or 0)
                        message = raw_status.get("message")
                    else:
                        source_key = str(getattr(raw_status, "provider", "unknown"))
                        status_value = str(getattr(raw_status, "status", "unknown"))
                        candidates = int(getattr(raw_status, "candidates", 0) or 0)
                        verified = int(getattr(raw_status, "verified", 0) or 0)
                        duration_ms = int(getattr(raw_status, "duration_ms", 0) or 0)
                        message = getattr(raw_status, "message", None)
                    category = _error_category(status_value, message)
                    metric_rows.append(
                        SourceMetricEvent(
                            source_key=source_key[:64],
                            role="fulltext",
                            status=status_value[:32],
                            candidates=candidates,
                            matched=1 if candidates > 0 else 0,
                            verified=verified,
                            duration_ms=max(0, duration_ms),
                            error_category=category,
                            error_message=(str(message)[:2000] if message and category else None),
                        )
                    )
            else:
                for log in repository_logs or []:
                    source_key = str(log.get("query") or log.get("repository_name") or "unknown")
                    status_value = str(log.get("status") or "ok")
                    message = log.get("error")
                    category = _error_category(status_value, message)
                    candidates = int(log.get("candidates") or 0)
                    metric_rows.append(
                        SourceMetricEvent(
                            source_key=source_key[:64],
                            role="repository",
                            status=status_value[:32],
                            candidates=candidates,
                            matched=int(log.get("matched") or 0),
                            verified=int(log.get("verified") or 0),
                            duration_ms=max(0, int(log.get("duration_ms") or 0)),
                            error_category=category,
                            error_message=(str(message)[:2000] if message and category else None),
                        )
                    )
            session.add_all(metric_rows)
            repo_by_name = {
                row.name.lower().replace(" ", "").replace("/", "").replace("@", ""): row
                for row in session.scalars(select(RepositorySource)).all()
            }
            for metric in metric_rows:
                normalized_key = metric.source_key.lower().replace("_", "").replace(" ", "").replace("/", "")
                repo_row = repo_by_name.get(normalized_key)
                if repo_row is None:
                    continue
                if metric.status not in {"skipped", "not_configured"}:
                    repo_row.search_count = int(repo_row.search_count or 0) + 1
                    repo_row.valid_pdf_count = int(repo_row.valid_pdf_count or 0) + metric.verified
                if metric.error_category:
                    repo_row.error_reason = metric.error_message or metric.error_category
                repo_row.last_status = metric.status
                repo_row.last_checked_at = now
                if metric.error_category:
                    repo_row.last_failure_at = now
                else:
                    repo_row.last_success_at = now
        return {
            "persisted": True,
            "paper_id": paper_id,
            "sources": source_count,
            "versions": version_count,
            "version_files": file_count,
            "verification_records": verification_count,
            "repository_logs": len(repository_logs or []),
            "author_profiles": len(author_profiles or []),
            "metric_events": len(metric_rows),
        }

    def record_verification_sync(self, *, url: str, result: Any) -> None:
        if not self.database.configured:
            return
        with self.database.session() as session:
            session.add(
                FulltextVerificationRecord(
                    url_hash=_sha256(canonicalize_url(url)),
                    url=url,
                    check_status=getattr(result, "status", "unknown"),
                    verification_status=getattr(result, "verification_status", "") or "unverified",
                    http_status=getattr(result, "http_status", None),
                    content_type=getattr(result, "content_type", None),
                    file_size=getattr(result, "file_size", None),
                    identity_status=getattr(result, "identity_status", "unverified") or "unverified",
                    identity_reason=getattr(result, "identity_reason", None),
                    message=getattr(result, "message", None),
                    checked_at=_parse_iso(getattr(result, "checked_at", None)) or utcnow(),
                )
            )

    def get_paper_discovery_sync(self, doi: str) -> dict[str, Any]:
        if not self.database.configured:
            return {"configured": False, "sources": [], "versions": [], "author_profiles": [], "repository_logs": []}
        normalized = normalize_doi(doi) or doi.lower()
        paper_id = f"doi:{normalized}"
        with self.database.session() as session:
            sources = session.scalars(
                select(PaperFulltextSource).where(PaperFulltextSource.paper_id == paper_id).order_by(PaperFulltextSource.id.desc())
            ).all()
            versions = session.scalars(select(PaperVersion).where(PaperVersion.paper_id == paper_id).order_by(PaperVersion.id)).all()
            files = []
            version_rows = []
            for version in versions:
                vfiles = session.scalars(select(PaperVersionFile).where(PaperVersionFile.version_id == version.id)).all()
                version_rows.append(
                    {
                        "id": version.id,
                        "version_type": version.version_type,
                        "version_label": version.version_label,
                        "version_evidence": version.version_evidence,
                        "license": version.license,
                        "first_seen_at": version.first_seen_at.isoformat() if version.first_seen_at else None,
                        "last_seen_at": version.last_seen_at.isoformat() if version.last_seen_at else None,
                        "files": [
                            {
                                "id": f.id,
                                "source_name": f.source_name,
                                "source_provider": f.source_provider,
                                "source_url": f.source_url,
                                "pdf_url": f.pdf_url,
                                "license": f.license,
                                "verification_status": f.verification_status,
                                "identity_status": f.identity_status,
                                "is_verified_pdf": f.is_verified_pdf,
                                "is_downloadable": f.is_downloadable,
                                "last_checked_at": f.last_checked_at.isoformat() if f.last_checked_at else None,
                            }
                            for f in vfiles
                        ],
                    }
                )
                files.extend(version_rows[-1]["files"])
            profiles = session.scalars(
                select(AuthorPublicProfile).where(AuthorPublicProfile.doi == normalized).order_by(AuthorPublicProfile.id)
            ).all()
            logs = session.scalars(
                select(RepositorySearchLog).where(RepositorySearchLog.doi == normalized).order_by(RepositorySearchLog.id.desc()).limit(50)
            ).all()
            recent_checks = session.scalars(
                select(FulltextVerificationRecord).order_by(FulltextVerificationRecord.id.desc()).limit(20)
            ).all()
            return {
                "configured": True,
                "paper_id": paper_id,
                "doi": normalized,
                "sources": [
                    {
                        "id": s.id,
                        "source_provider": s.source_provider,
                        "source_name": s.source_name,
                        "source_url": s.source_url,
                        "pdf_url": s.pdf_url,
                        "version_type": s.version_type,
                        "version_label": s.version_label,
                        "version_evidence": s.version_evidence,
                        "license": s.license,
                        "embargo": s.embargo,
                        "is_open_access": s.is_open_access,
                        "is_downloadable": s.is_downloadable,
                        "is_verified_pdf": s.is_verified_pdf,
                        "verification_status": s.verification_status,
                        "identity_status": s.identity_status,
                        "last_checked_at": s.last_checked_at.isoformat() if s.last_checked_at else None,
                    }
                    for s in sources
                ],
                "versions": version_rows,
                "author_profiles": [
                    {
                        "author_name": p.author_name,
                        "openalex_id": p.openalex_id,
                        "orcid": p.orcid,
                        "institution": p.institution,
                        "profile_url": p.profile_url,
                        "homepage_url": p.homepage_url,
                        "source_name": p.source_name,
                        "verified": p.verified,
                        "last_checked_at": p.last_checked_at.isoformat() if p.last_checked_at else None,
                    }
                    for p in profiles
                ],
                "repository_logs": [
                    {
                        "repository_name": l.repository_name,
                        "status": l.status,
                        "candidates": l.candidates,
                        "matched": l.matched,
                        "verified": l.verified,
                        "duration_ms": l.duration_ms,
                        "error": l.error,
                        "created_at": l.created_at.isoformat() if l.created_at else None,
                    }
                    for l in logs
                ],
                "stored_verification_records_sample": len(recent_checks),
            }

    def seed_repository_sources_sync(self, entries: list[dict[str, Any]]) -> int:
        if not self.database.configured:
            return 0
        changed = 0
        with self.database.session() as session:
            for entry in entries:
                name = str(entry.get("name") or "").strip()
                if not name:
                    continue
                row = session.scalars(select(RepositorySource).where(RepositorySource.name == name)).first()
                payload = {
                    "source_type": entry.get("source_type") or "api",
                    "base_url": entry.get("base_url") or "",
                    "official_url": entry.get("official_url") or "",
                    "enabled": bool(entry.get("enabled", True)),
                    "requires_key": bool(entry.get("requires_key", False)),
                    "api_key_configured": bool(entry.get("api_key_configured", False)),
                    "coverage_note": entry.get("coverage_note"),
                    "country": entry.get("country"),
                    "institution_name": entry.get("institution_name"),
                }
                if row is None:
                    session.add(RepositorySource(name=name, **payload))
                else:
                    for key, value in payload.items():
                        setattr(row, key, value)
                changed += 1
        return changed

    def update_repository_status_sync(self, *, name: str, status: str, success: bool, when: datetime | None = None) -> None:
        if not self.database.configured:
            return
        now = when or utcnow()
        with self.database.session() as session:
            row = session.scalars(select(RepositorySource).where(RepositorySource.name == name)).first()
            if row is None:
                return
            row.last_status = status[:32]
            row.last_checked_at = now
            if success:
                row.last_success_at = now
            else:
                row.last_failure_at = now

    def list_repository_sources_sync(self) -> list[dict[str, Any]]:
        if not self.database.configured:
            return []
        with self.database.session() as session:
            rows = session.scalars(select(RepositorySource).order_by(RepositorySource.name)).all()
            return [
                {
                    "name": r.name,
                    "source_type": r.source_type,
                    "base_url": r.base_url,
                    "official_url": r.official_url,
                    "enabled": r.enabled,
                    "requires_key": r.requires_key,
                    "api_key_configured": r.api_key_configured,
                    "coverage_note": r.coverage_note,
                    "country": r.country,
                    "institution_name": r.institution_name,
                    "search_count": r.search_count,
                    "valid_pdf_count": r.valid_pdf_count,
                    "error_reason": r.error_reason,
                    "last_status": r.last_status,
                    "last_checked_at": r.last_checked_at.isoformat() if r.last_checked_at else None,
                    "last_success_at": r.last_success_at.isoformat() if r.last_success_at else None,
                    "last_failure_at": r.last_failure_at.isoformat() if r.last_failure_at else None,
                }
                for r in rows
            ]

    def aggregate_source_metrics_sync(self, *, days: int = 30, role: str | None = None) -> dict[str, dict[str, Any]]:
        """Aggregate persisted source_metric_events into diagnostics metrics."""

        if not self.database.configured:
            return {}
        cutoff = utcnow() - timedelta(days=max(1, int(days)))
        metrics: dict[str, dict[str, Any]] = {}
        with self.database.session() as session:
            query = select(SourceMetricEvent).where(SourceMetricEvent.created_at >= cutoff)
            if role:
                query = query.where(SourceMetricEvent.role == role)
            events = session.scalars(query.order_by(SourceMetricEvent.created_at, SourceMetricEvent.id)).all()
        for event in events:
            source_key = event.source_key
            metric = metrics.setdefault(
                source_key,
                {
                    "attempts": 0,
                    "successes": 0,
                    "empties": 0,
                    "skipped": 0,
                    "errors": 0,
                    "timeouts": 0,
                    "timeout_count": 0,
                    "rate_limit_count": 0,
                    "budget_limit_count": 0,
                    "forbidden_count": 0,
                    "error_count": 0,
                    "candidates": 0,
                    "candidate_searches": 0,
                    "matched_total": 0,
                    "verified_hits": 0,
                    "total_duration_ms": 0,
                    "average_duration_ms": 0.0,
                    "last_checked_at": None,
                    "last_success_at": None,
                    "last_failure_at": None,
                    "last_skipped_at": None,
                    "last_error": None,
                    "skip_reason": None,
                },
            )
            created = event.created_at.isoformat() if event.created_at else None
            if event.status in {"skipped", "not_configured", "not_queried"}:
                metric["skipped"] += 1
                metric["skip_reason"] = event.error_message or event.status
                if created and (metric["last_skipped_at"] is None or created > metric["last_skipped_at"]):
                    metric["last_skipped_at"] = created
                continue
            if created and (metric["last_checked_at"] is None or created > metric["last_checked_at"]):
                metric["last_checked_at"] = created
            metric["attempts"] += 1
            metric["candidates"] += int(event.candidates or 0)
            if event.candidates and event.candidates > 0:
                metric["candidate_searches"] += 1
            metric["matched_total"] += int(event.matched or 0)
            metric["verified_hits"] += int(event.verified or 0)
            metric["total_duration_ms"] += max(0, int(event.duration_ms or 0))
            category = event.error_category
            if category in {"timeout", "rate_limit", "budget", "forbidden", "error"}:
                metric["errors"] += 1
                if category == "timeout":
                    metric["timeouts"] += 1
                    metric["timeout_count"] += 1
                elif category == "rate_limit":
                    metric["rate_limit_count"] += 1
                elif category == "budget":
                    metric["budget_limit_count"] += 1
                elif category == "forbidden":
                    metric["forbidden_count"] += 1
                else:
                    metric["error_count"] += 1
                if created and (metric["last_failure_at"] is None or created > metric["last_failure_at"]):
                    metric["last_failure_at"] = created
                metric["last_error"] = event.error_message or category
            else:
                metric["successes"] += 1
                if int(event.candidates or 0) == 0:
                    metric["empties"] += 1
                if created and (metric["last_success_at"] is None or created > metric["last_success_at"]):
                    metric["last_success_at"] = created
        for metric in metrics.values():
            attempts = metric["attempts"]
            metric["average_duration_ms"] = (
                round(metric["total_duration_ms"] / attempts, 1) if attempts else None
            )
            metric["success_rate"] = (
                round(metric["successes"] / attempts, 3) if attempts else None
            )
        return metrics

    def record_metadata_diagnostics_sync(self, diagnostics: list[Any], role: str = "metadata") -> int:
        """Persist metadata search source diagnostics for diagnostics/leaderboard endpoints."""

        if not self.database.configured:
            return 0
        rows: list[SourceMetricEvent] = []
        for diag in diagnostics or []:
            if isinstance(diag, dict):
                diag_role = diag.get("role")
                used_in_search = diag.get("used_in_search", True)
                in_search = bool(diag.get("used_in_search", diag.get("enabled", True)))
                source_key = str(diag.get("provider") or diag.get("source_key") or "unknown")
                status_value = str(diag.get("status") or "unknown")
                fetched = int(diag.get("fetched") or 0)
                matched_count = diag.get("matched")
                matched_count = int(matched_count) if isinstance(matched_count, (int, float)) else 0
                duration_ms = int(diag.get("duration_ms") or 0)
                message = diag.get("message") or diag.get("failure_reason")
            else:
                diag_role = getattr(diag, "role", None)
                used_in_search = getattr(diag, "used_in_search", True)
                in_search = bool(getattr(diag, "used_in_search", True))
                source_key = str(getattr(diag, "provider", "unknown"))
                status_value = str(getattr(diag, "status", "unknown"))
                fetched = int(getattr(diag, "fetched", 0) or 0)
                matched_raw = getattr(diag, "matched", None)
                matched_count = int(matched_raw) if isinstance(matched_raw, (int, float)) else 0
                duration_ms = int(getattr(diag, "duration_ms", 0) or 0)
                message = getattr(diag, "message", None) or getattr(diag, "failure_reason", None)
            if role == "metadata" and diag_role and diag_role != "metadata_search":
                # Never mix full-text configuration diagnostics into metadata search stats.
                continue
            skipped = status_value in {"skipped", "not_configured", "not_queried"}
            if skipped and status_value == "not_queried":
                # A source deliberately not queried for this seed must not look like a skip/attempt.
                continue
            if not in_search and not skipped:
                continue
            category = _error_category(status_value, message)
            rows.append(
                SourceMetricEvent(
                    source_key=source_key[:64],
                    role=role,
                    status=status_value[:32],
                    candidates=0 if skipped else fetched,
                    matched=0 if skipped else max(0, matched_count),
                    verified=0,
                    duration_ms=max(0, duration_ms),
                    error_category=category if not skipped else "skipped",
                    error_message=(str(message)[:2000] if message and (category or skipped) else None),
                )
            )
        if not rows:
            return 0
        with self.database.session() as session:
            session.add_all(rows)
        return len(rows)

    def stats_sync(self) -> dict[str, Any]:
        if not self.database.configured:
            return {}
        from sqlalchemy import func

        with self.database.session() as session:
            return {
                "paper_fulltext_sources": int(session.scalar(select(func.count(PaperFulltextSource.id))) or 0),
                "paper_versions": int(session.scalar(select(func.count(PaperVersion.id))) or 0),
                "paper_version_files": int(session.scalar(select(func.count(PaperVersionFile.id))) or 0),
                "fulltext_verification_records": int(session.scalar(select(func.count(FulltextVerificationRecord.id))) or 0),
                "repository_sources": int(session.scalar(select(func.count(RepositorySource.id))) or 0),
                "repository_search_logs": int(session.scalar(select(func.count(RepositorySearchLog.id))) or 0),
                "author_public_profiles": int(session.scalar(select(func.count(AuthorPublicProfile.id))) or 0),
                "source_metric_events": int(session.scalar(select(func.count(SourceMetricEvent.id))) or 0),
            }