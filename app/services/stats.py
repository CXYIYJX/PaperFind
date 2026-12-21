from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from pathlib import Path
from typing import Any

from app.services.clock import utc_now_iso

logger = logging.getLogger(__name__)


class StatsStore:
    """Append-only JSONL event store for free-fulltext hit-rate statistics.

    No IP addresses or personal data are stored. On Railway's ephemeral
    filesystem this file may be reset after a restart/redeploy; the store
    interface keeps the door open for a persistent backend later.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = asyncio.Lock()

    def _append_sync(self, line: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    def _read_lines_sync(self) -> list[str]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as handle:
            return handle.readlines()

    async def record(self, event: dict[str, Any]) -> None:
        payload = {"timestamp": utc_now_iso(), **event}
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        async with self._lock:
            await asyncio.to_thread(self._append_sync, line)

    async def summary(self) -> dict[str, Any]:
        async with self._lock:
            lines = await asyncio.to_thread(self._read_lines_sync)

        events: list[dict[str, Any]] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("Skipping malformed stats line")
                continue
            if isinstance(item, dict):
                events.append(item)

        total = len(events)
        found = sum(1 for item in events if item.get("fulltext_found") is True)
        metadata_found = sum(1 for item in events if item.get("metadata_found") is True)
        broken_links = sum(int(item.get("broken_links") or 0) for item in events)
        verified_count = sum(int(item.get("verified_pdf_count") or 0) for item in events)
        candidate_count = sum(int(item.get("candidate_count") or 0) for item in events)

        source_hits: Counter[str] = Counter()
        source_hit_searches: Counter[str] = Counter()
        source_metrics: dict[str, dict[str, Any]] = {}
        for item in events:
            hits = item.get("source_verified_hits")
            if isinstance(hits, dict):
                for source, count in hits.items():
                    try:
                        numeric = int(count)
                    except (TypeError, ValueError):
                        continue
                    if numeric > 0:
                        source_hits[str(source)] += numeric
                        source_hit_searches[str(source)] += 1

            statuses = item.get("source_statuses")
            if isinstance(statuses, list):
                for status in statuses:
                    if not isinstance(status, dict):
                        continue
                    provider = str(status.get("provider") or "").strip()
                    if not provider:
                        continue
                    metric = source_metrics.setdefault(
                        provider,
                        {
                            "provider_label": status.get("provider_label") or provider,
                            "attempts": 0,
                            "successes": 0,
                            "empties": 0,
                            "skipped": 0,
                            "errors": 0,
                            "timeouts": 0,
                            "candidates": 0,
                            "candidate_searches": 0,
                            "verified_hits": 0,
                            "total_duration_ms": 0,
                        },
                    )
                    metric["attempts"] += 1
                    state = str(status.get("status") or "").lower()
                    if state == "ok":
                        metric["successes"] += 1
                    elif state == "empty":
                        metric["empties"] += 1
                    elif state == "skipped":
                        metric["skipped"] += 1
                    elif state == "timeout":
                        metric["timeouts"] += 1
                        metric["errors"] += 1
                    elif state == "error":
                        metric["errors"] += 1
                    source_candidates = int(status.get("candidates") or 0)
                    metric["candidates"] += source_candidates
                    if source_candidates > 0:
                        metric["candidate_searches"] += 1
                    metric["verified_hits"] += int(status.get("verified") or 0)
                    metric["total_duration_ms"] += int(status.get("duration_ms") or 0)

        for metric in source_metrics.values():
            measured = metric["attempts"] - metric["skipped"]
            metric["average_duration_ms"] = (
                round(metric["total_duration_ms"] / measured, 1) if measured > 0 else 0.0
            )
            metric["success_rate"] = (
                round((metric["successes"] + metric["empties"]) / measured * 100, 1)
                if measured > 0
                else 0.0
            )

        return {
            "total_searches": total,
            "metadata_found": metadata_found,
            "found_fulltext": found,
            "not_found_fulltext": total - found,
            "success_rate": round(found / total * 100, 1) if total else 0.0,
            "candidate_count": candidate_count,
            "verified_pdf_count": verified_count,
            "broken_links": broken_links,
            "source_hits": dict(source_hits),
            "source_hit_searches": dict(source_hit_searches),
            "source_metrics": source_metrics,
            "last_search_at": events[-1].get("timestamp") if events else None,
            "storage_note": "本地 JSONL 文件；Railway 实例重启或重新部署后可能重置。",
        }