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

    No IP addresses or personal data are stored. On Render's ephemeral filesystem
    this file may be reset after a restart/redeploy; the store interface keeps
    the door open for a persistent backend later.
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
        for item in events:
            hits = item.get("source_verified_hits")
            if not isinstance(hits, dict):
                continue
            for source, count in hits.items():
                try:
                    numeric = int(count)
                except (TypeError, ValueError):
                    continue
                if numeric > 0:
                    source_hits[str(source)] += numeric
                    source_hit_searches[str(source)] += 1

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
            "last_search_at": events[-1].get("timestamp") if events else None,
            "storage_note": "本地 JSONL 文件；Render 免费实例重启或重新部署后可能重置。",
        }