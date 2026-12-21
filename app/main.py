from __future__ import annotations

import html
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings
from app.dependencies import build_dependencies
from app.errors import PaperFindError, RateLimitExceededError
from app.routers import (
    admin as admin_router,
    api,
    auth as auth_router,
    files as files_router,
    invitations as invitations_router,
    library as library_router,
    ops_backup as ops_backup_router,
    pages,
    phase5 as phase5_router,
    shared_library as shared_library_router,
    system as system_router,
)
from app.services.http_client import HttpClient

logger = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
APP_VERSION = "1.0.0"


def _pdf_error_page(message: str, status_code: int) -> str:
    safe_message = html.escape(message)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>PDF 暂时无法预览</title>
  <style>
    body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #f5f1e8; color: #17231f; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; }}
    main {{ max-width: 520px; margin: 24px; padding: 32px; border: 1px solid #d9d2c3; border-radius: 18px; background: #fffdf8; box-shadow: 0 18px 50px rgba(23, 35, 31, .08); }}
    .code {{ font-size: 12px; letter-spacing: .12em; text-transform: uppercase; color: #8b5e34; font-weight: 700; }}
    h1 {{ margin: 10px 0 12px; font-size: 24px; }}
    p {{ margin: 0 0 10px; line-height: 1.75; color: #4e5d57; }}
    small {{ color: #7b8782; }}
  </style>
</head>
<body>
  <main>
    <div class="code">PaperFind · HTTP {status_code}</div>
    <h1>这份 PDF 暂时无法直接打开</h1>
    <p>{safe_message}</p>
    <p><small>请关闭此窗口，回到检索页重新检索，或通过出版社页面等正规渠道获取。</small></p>
  </main>
</body>
</html>"""


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(PaperFindError)
    async def handle_paperfind_error(request: Request, exc: PaperFindError) -> Response:
        accepts_html = "text/html" in request.headers.get("accept", "").lower()
        if request.url.path.startswith("/api/pdf/") and accepts_html:
            return HTMLResponse(
                _pdf_error_page(exc.message, exc.status_code),
                status_code=exc.status_code,
                headers={"Cache-Control": "no-store"},
            )

        payload: dict[str, object] = {"error": {"code": exc.code, "message": exc.message}}
        if exc.details is not None:
            payload["error"]["details"] = exc.details  # type: ignore[index]
        headers: dict[str, str] = {}
        if isinstance(exc, RateLimitExceededError):
            headers["Retry-After"] = str(exc.retry_after)
        return JSONResponse(status_code=exc.status_code, content=payload, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        logger.info("Request validation failed: %s", exc.errors())
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": "invalid_request",
                    "message": "请求参数缺失或格式不正确，请检查输入后重试。",
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> Response:
        if request.url.path.startswith("/api/"):
            message = "请求的内容不存在。" if exc.status_code == 404 else str(exc.detail)
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": {"code": "http_error", "message": message}},
                headers=getattr(exc, "headers", None),
            )
        return await http_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> Response:
        logger.exception("Unhandled error on %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "服务器开小差了，请稍后重试。",
                }
            },
        )


def create_app(
    settings: Settings | None = None,
    http_client: HttpClient | None = None,
    *,
    redis_client: object | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        contact = settings.contact_email
        user_agent = f"PaperFind/{APP_VERSION}"
        if contact:
            user_agent = f"{user_agent} (mailto:{contact})"
        client = http_client or HttpClient(
            timeout=settings.http_timeout,
            user_agent=user_agent,
            max_retries=settings.upstream_max_retries,
        )
        deps = build_dependencies(settings, client, redis_client=redis_client)
        app.state.deps = deps
        try:
            if deps.database.configured:
                try:
                    await run_in_threadpool(deps.database.check_connection)
                    logger.info(
                        "Database connection verified (dialect=%s, migration=%s)",
                        deps.database.dialect_name(),
                        deps.database.migration_revision(),
                    )
                    await run_in_threadpool(deps.collaboration.ensure_ready_sync)
                    bootstrapped = await deps.auth.bootstrap_super_admin_from_env()
                    if bootstrapped:
                        logger.info("Initial super admin ensured from controlled environment variables.")
                except Exception as exc:
                    logger.error("Database configured via DATABASE_URL but connection failed: %s", type(exc).__name__)
                    raise RuntimeError(
                        "数据库连接失败：应用配置了 DATABASE_URL，但启动时无法连接数据库。"
                        "请检查 Railway PostgreSQL 服务状态与 DATABASE_URL 环境变量；"
                        "在数据库恢复前不会静默假装持久化成功。"
                    ) from exc
            await deps.cache.startup()
            if deps.cache.configured and not deps.cache.connected:
                logger.warning("Redis 未连接，已自动降级为进程内缓存；检索仍可用。")
            try:
                await deps.fulltext_queue.startup()
            except Exception:  # noqa: BLE001
                logger.exception("Fulltext queue startup failed; extraction jobs remain queued in database.")
            yield
        finally:
            try:
                await deps.fulltext_queue.shutdown()
            except Exception:
                pass
            try:
                await deps.cache.close()
            except Exception:
                pass
            try:
                deps.database.dispose()
            except Exception:
                pass
            await client.aclose()

    app = FastAPI(
        title="PaperFind",
        description="免费学术文献检索与合法开放获取 PDF 下载平台",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(pages.router)
    app.include_router(api.router)
    app.include_router(phase5_router.router)
    app.include_router(auth_router.router)
    app.include_router(invitations_router.router)
    app.include_router(admin_router.router)
    app.include_router(files_router.router)
    app.include_router(shared_library_router.router)
    app.include_router(library_router.router)
    app.include_router(ops_backup_router.router)
    app.include_router(system_router.router)

    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "paperfind", "version": APP_VERSION}

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; frame-src 'self'; object-src 'self'; "
            "base-uri 'self'; form-action 'self'",
        )
        return response

    _register_exception_handlers(app)
    return app


app = create_app()