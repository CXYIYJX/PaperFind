from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import os
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text

from app.routers.common import get_deps

router = APIRouter(prefix="/api/internal", include_in_schema=False)

BACKUP_PURPOSE = b"phase7-pre-migration-backup"


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__base64__": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return str(value)


@router.post("/phase7-backup")
async def phase6_backup(request: Request) -> Response:
    """Temporary controlled backup endpoint; removed in the first Phase 7 commit."""

    deps = get_deps(request)
    secret = (deps.settings.app_secret_key or "").encode("utf-8")
    token = request.headers.get("x-paperfind-backup-token", "")
    expected = hmac.new(secret, BACKUP_PURPOSE, hashlib.sha256).hexdigest() if secret else ""
    if not expected or not token or not hmac.compare_digest(token, expected):
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": "请求的内容不存在。"}})
    if not deps.database.configured or deps.database.engine is None:
        return JSONResponse(status_code=503, content={"error": {"code": "database_unavailable", "message": "数据库未配置。"}})

    engine = deps.database.engine
    inspector = inspect(engine)
    tables: dict[str, Any] = {}
    row_counts: dict[str, int] = {}

    def dump() -> dict[str, Any]:
        payload: dict[str, Any] = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "dialect": engine.dialect.name,
            "tables": {},
            "row_counts": {},
        }
        with engine.connect() as conn:
            names = sorted(inspector.get_table_names())
            for table_name in names:
                quoted = '"' + table_name.replace('"', '""') + '"'
                result = conn.execute(text(f"SELECT * FROM {quoted}"))
                rows = [dict(row) for row in result.mappings().all()]
                payload["tables"][table_name] = rows
                payload["row_counts"][table_name] = len(rows)
        return payload

    from starlette.concurrency import run_in_threadpool

    payload = await run_in_threadpool(dump)
    raw = gzip.compress(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"), compresslevel=6)
    filename = "paperfind_phase7_pre_migration_backup.json.gz"
    return Response(
        content=raw,
        media_type="application/gzip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-PaperFind-Backup-Sha256": hashlib.sha256(raw).hexdigest(),
        },
    )
