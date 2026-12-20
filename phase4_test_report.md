# PaperFind 第四阶段测试报告

- 测试日期：2026-12-20（UTC；本地时间为 2026-12-21 凌晨）
- 线上地址：<https://paperfind-production.up.railway.app>
- 测试版本：`49fb219`（业务代码）；`457cca4` 为同一业务代码上的测试脚本修复与线上证据提交
- 备份标签：`backup-before-phase4`
- 原则：本地测试与线上测试分开记录；线上结果全部来自真实 Railway 服务、真实 PostgreSQL、真实 Redis 与真实外部学术数据源；不使用本地通过结果替代线上测试结果。

## 一、本地测试

### 1.1 本地单元测试（pytest）

环境：Windows 11、Python 3.13.17、`.venv`；数据库使用临时 SQLite 文件执行真实 SQLAlchemy 模型与 Alembic 迁移；Redis 使用 `fakeredis`（用于单元测试可重复执行）；外部 API 使用 `httpx.MockTransport`。

命令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

实际结果：`129 passed, 1 warning in 24.77s`（1 warning 为 Starlette TestClient 的 httpx 弃用提示，与业务功能无关）。

- 原有第一至第三阶段测试：115 项全部保留并通过；
- 第四阶段新增 `tests/test_phase4.py`：14 项全部通过。

| 新增测试 | 验证内容 | 结果 |
| --- | --- | --- |
| `test_alembic_initial_migration_is_repeatable_and_creates_schema` | Alembic `0001_phase4` 连续 upgrade 两次幂等；13 张表、`ux_papers_doi_lower`、`ux_users_email_lower` 索引存在 | PASS |
| `test_database_persists_doi_search_and_sources_without_duplicates` | DOI 检索持久化论文、`paper_authors`、`source_records`；重复检索不重复插入；Redis 缓存命中 | PASS |
| `test_authors_display_name_is_not_unique_but_identity_is` | 两个同名作者（OpenAlex ID / ORCID）可共存；重复 ORCID 被拒绝 | PASS |
| `test_configured_database_failure_aborts_startup_loudly` | 配置 `DATABASE_URL` 但连接失败时应用启动明确抛 `RuntimeError` | PASS |
| `test_redis_cache_works_and_degrades_to_memory` | fakeredis 正常读写；Redis 故障时降级内存缓存并记录 `errors` / `last_error` | PASS |
| `test_auth_register_login_logout_password_hashing_and_limits` | 注册/登录/退出、Argon2id 哈希（`$argon2id$`，不含明文）、Cookie HttpOnly、重复邮箱 409、错误密码 401、认证 429 限流 | PASS |
| `test_user_data_isolation_between_accounts` | 用户 B 无法读取/修改/删除用户 A 的收藏、笔记、分类 | PASS |
| `test_library_favorites_collections_notes_export_import_history` | 收藏、阅读状态、分类 CRUD、笔记 CRUD、概览、BibTeX/RIS/JSON 导出、批量导入 1 成功 1 失败、历史；删除收藏不删公共论文 | PASS |
| `test_fulltext_check_endpoint_returns_verified_pdf_and_preview_download` | `/api/fulltext/check` 返回 A 状态；预览返回 `%PDF-`；下载带 attachment；二次检查命中缓存；强制刷新成功 | PASS |
| `test_html_error_page_is_not_treated_as_pdf` | HTML 登录/错误页不会被识别为 PDF，`verified_pdf_count=0` | PASS |
| `test_pdf_service_redis_cache_ttl_and_timeout_not_cached` | 新 PdfService 实例从 Redis 复用验证结果；有效 PDF 缓存 TTL≈86400s，无效结果 TTL≈3600s；跨实例不再请求远端 | PASS |
| `test_fulltext_status_classification_a_to_e` | A/B/C/D/E 五类全文状态分类逻辑 | PASS |
| `test_advanced_has_pdf_checks_beyond_first_20_candidates` | 25 条候选中第 22 条有 PDF 时，`has_pdf=true` 能筛出并验证（不再限制前 20 条） | PASS |
| `test_legacy_stateless_mode_system_status_and_library_route` | 无数据库旧模式仍可运行；`/library` 页面与导航存在；`/api/auth/me` 标记数据库未配置；`/api/library/*` 返回 503；系统状态不泄露密码 | PASS |

### 1.2 本地真实服务测试（SQLite + 自动迁移 + 内存缓存降级）

本地使用 `scripts/start.py` 启动 `http://127.0.0.1:8765`，执行 Alembic 迁移到 `data/phase4_local_ui.db`；未配置 `REDIS_URL`，用于顺带验证 Redis 缺失时的降级路径；外部学术 API 与 PDF 站点为真实网络请求。

命令：

```powershell
.\.venv\Scripts\python.exe tests\phase4_quality.py --base-url http://127.0.0.1:8765 --label local --output phase4_local_results.json
```

结果：**51 项全部通过，0 失败**（详见 `phase4_local_results.json`）。

- 系统状态：`database.dialect=sqlite`、`connected=true`、`migration_revision=0001_phase4`；`redis.configured=false`、`backend=memory_fallback`。
- 原有功能回归：真实 DOI 检索（PLOS ONE OA 论文，`result_state=free_pdf`，1 个已验证 PDF）、PDF 预览（`application/pdf`，717,584 字节，`%PDF-` 开头）、PDF 下载（`attachment; filename="paperfind-preview.pdf"`）、标题多方式检索、高级检索、作者检索与作者详情、引文检索均通过。
- 全文检查：OA 论文状态 A（缓存命中）；闭源样本 `10.1016/j.ins.2021.06.071` 状态 C，明确显示未发现可用开放全文且无伪造链接。
- 账户与个人文献：注册/登录/退出、分类创建与重名拒绝、DOI 收藏、阅读状态与分类修改、笔记保存与修改、概览、筛选、BibTeX/RIS 导出、DOI 批量导入（1 成功 + 1 错误逐条返回）、检索历史均通过。
- 用户隔离：用户 B 收藏/笔记为空，对用户 A 的收藏、笔记、分类执行 PATCH/DELETE 全部返回 404，用户 A 数据保持完整。
- Playwright 浏览器：注册进入工作台、创建“待阅读”分类、通过 DOI 添加收藏、修改为“重点文献”、保存私人笔记、刷新后收藏与笔记仍在、退出后重新登录、首页 DOI 结果点击“收藏”按钮后变为“已收藏 ✓”；无页面级 JS 错误。
- 截图证据：`phase4_evidence/local_library.png`、`phase4_evidence/local_home_favorite.png`、`phase4_evidence/local_library_auth.png`、`phase4_evidence/local_library_dashboard.png`。

## 二、线上测试（Railway 真实环境）

### 2.1 部署与基础设施

| 项目 | 实际结果 |
| --- | --- |
| Railway 项目 | `profound-adventure`（project id `d2b633a2-7291-4e23-90b8-ed0f52c74190`，production 环境） |
| PaperFind 服务 | `paperfind`，Dockerfile 构建，Start Command `python scripts/start.py`，健康检查 `/health` |
| PostgreSQL | 服务 `postgres`（`postgres:16-alpine`），持久卷挂载 `/var/lib/postgresql/data`，环境变量 `PGDATA=/var/lib/postgresql/data/pgdata`；启动日志 `database system is ready to accept connections` |
| Redis | 服务 `redis`（`redis:7-alpine`），持久卷挂载 `/data`，启动命令 `sh -c 'exec redis-server --appendonly yes --save 60 1 --requirepass "$REDIS_PASSWORD"'`；日志 `Ready to accept connections tcp` |
| 环境变量引用 | `DATABASE_URL=postgresql+psycopg://paperfind:${{postgres.POSTGRES_PASSWORD}}@${{postgres.RAILWAY_PRIVATE_DOMAIN}}:5432/paperfind`；`REDIS_URL=redis://:${{redis.REDIS_PASSWORD}}@${{redis.RAILWAY_PRIVATE_DOMAIN}}:6379/0`；已渲染为 `postgres.railway.internal:5432` 与 `redis.railway.internal:6379` |
| 首次失败与修复 | 首次部署发现 PostgreSQL 因挂载点 `lost+found` 导致 `initdb` 失败；增加 `PGDATA` 子目录并重新部署后成功。随后为 Alembic 增加 PostgreSQL 连接超时，迁移在约 1 秒内完成。 |
| 部署日志（最终） | `Running upgrade -> 0001_phase4, Phase 4 initial persistent schema.`；`Application startup complete.`；`Uvicorn running on http://0.0.0.0:8080`；`healthcheck succeeded` |

### 2.2 线上系统状态（真实响应）

`GET https://paperfind-production.up.railway.app/api/system/status`：

```json
{
  "service": "paperfind",
  "version": "1.0.0",
  "environment": "production",
  "database": {
    "configured": true,
    "connected": true,
    "dialect": "postgresql",
    "migration_revision": "0001_phase4",
    "persistence_enabled": true,
    "error": null
  },
  "redis": {
    "configured": true,
    "connected": true,
    "backend": "redis",
    "fallback": false,
    "hits": 10,
    "misses": 0,
    "sets": 0,
    "deletes": 0,
    "errors": 0,
    "last_error": null
  },
  "cache_ttls": {
    "doi_seconds": 604800,
    "title_search_seconds": 43200,
    "author_search_seconds": 43200,
    "author_detail_seconds": 86400,
    "citation_seconds": 86400,
    "pdf_verified_seconds": 86400,
    "pdf_invalid_seconds": 3600,
    "source_status_seconds": 300
  }
}
```

说明：上表 `hits=10, sets=0` 是线上测试执行时的实际返回；`hits/sets` 是每个 Web 进程启动后的进程内计数，本次运行主要命中了此前部署/重启期间已写入 Redis 的缓存键，因此 `sets=0` 而 `hits=10`；`deploymentRestart` 后 Redis 仍显示 `connected=true`、`backend=redis`。`/health` 保持原有响应 `{"status":"ok","service":"paperfind","version":"1.0.0"}`，未破坏既有健康检查格式。

### 2.3 最终部署后的 Redis 写入/缓存命中补充验证

在文档提交部署完成后（线上最新部署 `9a2bc9b0-3d33-476a-a0ef-a2d2affceef3`，commit `3f92e56`，业务代码与 `49fb219` 一致），使用一个全新的标题检索查询连续请求两次 `/api/search/multi?mode=title&page=1&page_size=1`：

- 第一次请求：HTTP 200（未命中缓存，写入 Redis，`sets=1`、`misses=1`）；
- 第二次相同请求：HTTP 200（命中 Redis 缓存，`hits=1`）；
- `GET /api/system/status` 返回：`backend=redis`、`connected=true`、`hits=1`、`misses=1`、`sets=1`、`errors=0`。

该补充验证证明当前线上服务能够向带密码的真实 Railway Redis 写入缓存并命中。

### 2.4 线上真实 API + Playwright 测试结果

命令：

```powershell
.\.venv\Scripts\python.exe tests\phase4_quality.py --base-url https://paperfind-production.up.railway.app --label online --output phase4_online_results.json --railway-restart
```

结果：**53 项全部通过，0 失败**（详见 `phase4_online_results.json`）。

关键实际结果：

| 类别 | 用例 | 实际结果 |
| --- | --- | --- |
| 原有 DOI 检索 | `GET /api/search?doi=10.1371/journal.pone.0261234` | HTTP 200，标题 `Expanding the utility of the ROX index among patients with acute hypoxemic respiratory failure`，`result_state=free_pdf`，`verified_pdf_count=1`，候选 2 个 |
| PDF 预览 | `GET` 返回的 `preview_path` | HTTP 200，`content-type: application/pdf`，717,584 字节，内容以 `%PDF-` 开头 |
| PDF 下载 | `GET` 返回的 `download_path` | HTTP 200，`content-disposition: attachment; filename="paperfind-preview.pdf"`，717,584 字节，`%PDF-` 开头 |
| 标题检索 | `GET /api/search/multi?mode=title&q=webpage layout aesthetic evaluation` | HTTP 200，返回真实结果列表 |
| 高级检索 | `POST /api/search/advanced`（篇名包含 `Artificial Intelligence`） | HTTP 200，返回真实候选与覆盖说明 |
| 作者检索/详情 | `GET /api/authors/search?q=Geoffrey Hinton` 及详情 | HTTP 200，返回真实作者列表与详情 |
| 引文检索 | `GET /api/citations/paper?doi=10.1016/j.ins.2021.06.071` | HTTP 200，返回论文元数据、参考文献与引用统计 |
| 全文按需检查 | OA 样本 / 闭源样本 | OA 状态 A、`verified_pdf_count=1`、`cached=true`；闭源样本状态 C、`verified_pdf_count=0` |
| 账户体系 | 注册、`/api/auth/me`、退出、401、重新登录 | 全部通过；`/api/library/favorites` 匿名访问返回 401 |
| 个人文献管理 | 创建分类、重名 400、收藏、修改阅读状态/分类、保存/修改笔记、概览、筛选、BibTeX/RIS 导出、混合导入、历史 | 全部 HTTP 200（重名分类按预期 400） |
| 用户隔离 | 用户 B 收藏/笔记为空；B 修改/删除 A 的收藏、笔记、分类 | 全部返回 404；用户 A 数据完整 |
| Redis 命中 | `/api/system/status` | `backend=redis`、`connected=true`、`hits=10`、`errors=0` |
| **Railway 重启持久化** | 调用 Railway `deploymentRestart` 重启当前部署 `ae3f89cb-e47a-4dd4-a862-8a0c70e3b001`，等待健康后重新登录 | 重启请求时间 `2026-12-20T16:37:22+00:00`；健康检查第 4 次成功；重新登录成功；收藏保留、笔记保留、分类保留；`database.connected=true`、`dialect=postgresql`、`migration_revision=0001_phase4`、`redis.backend=redis`、`favorites_total=1`、`notes_total=1` |
| 浏览器 `/library` | 注册、建“待阅读”分类、DOI 收藏、改为重点文献、保存笔记、刷新后仍在、退出再登录 | 全部通过；无控制台 pageerror；截图 `phase4_evidence/online_library.png` |
| 浏览器首页收藏 | `/?doi=10.1371/journal.pone.0261234` 点击 `.js-favorite-btn` | 按钮变为“已收藏 ✓”；截图 `phase4_evidence/online_home_favorite.png` |

## 三、对照验收标准

| 验收项 | 本地结果 | 线上结果 |
| --- | --- | --- |
| 原有前三阶段功能全部正常 | 115 项既有测试通过；本地真实 DOI/标题/高级/作者/引文/PDF 全通过 | 线上全部通过 |
| PostgreSQL 真正接入并保存数据 | SQLite 替代验证模型/迁移/持久化；`/api/system/status` 显示 sqlite 已连接 | 真实 Railway PostgreSQL 已连接，迁移 `0001_phase4`，重启后数据保留 |
| Redis 真正接入并缓存 | fakeredis 单元测试 + 本地无 Redis 降级验证 | 真实 Railway Redis `backend=redis`、`connected=true`、`errors=0`；最终部署后补测首次请求 `sets=1`、相同请求 `hits=1`、`misses=1` |
| Railway 重启后收藏和笔记仍存在 | 本地未模拟 Railway 重启（以 SQLite 持久化测试、浏览器刷新与重新登录验证数据持久化） | `deploymentRestart` 后重新登录，收藏/笔记/分类全部保留 |
| 用户数据隔离 | 单元测试 + 本地 API 隔离 9 项通过 | 线上隔离 9 项通过 |
| PDF 验证支持分页和按需检查 | 25 条候选第 22 条 PDF 可被 `has_pdf` 验证；`/api/fulltext/check` A/C 状态 | 线上 OA 状态 A、闭源状态 C；HTML 错误页识别单元测试通过 |
| 个人文献管理可用 | 本地 API + Playwright 全流程通过 | 线上 API + Playwright 全流程通过 |
| 前端控制台错误 | 无 pageerror | 无 pageerror |
| 未处理关键 API 异常 | 既有错误处理测试 + 新增启动失败测试通过 | 线上关键接口均返回预期状态码 |
| 原有 API 无破坏性变化 | `/health` 格式不变；旧接口 115 项测试通过 | `/health` 原格式、旧检索/PDF/作者/引文接口全部通过 |

## 四、证据文件

- 本地结果 JSON：`phase4_local_results.json`
- 线上结果 JSON：`phase4_online_results.json`
- 本地截图：`phase4_evidence/local_library.png`、`local_home_favorite.png`、`local_library_auth.png`、`local_library_dashboard.png`
- 线上截图：`phase4_evidence/online_library.png`、`online_home_favorite.png`

## 五、已知问题与未完成事项

1. **本地真实 PostgreSQL / Redis 未直连**：Railway 的 PostgreSQL / Redis 是私有网络服务，没有公网 TCP 代理，无法从本机直连；本地用 SQLite + Alembic + fakeredis 覆盖相同代码路径，线上用真实 Railway PostgreSQL 16 与 Redis 7 完成验收。报告中已分别记录，不混写。
2. **`authors` 表只保存具备可验证标识的作者**：仅有姓名（无 OpenAlex ID/ORCID）的作者不会被写入 `authors`，而是保留在 `paper_authors.raw_author_name`，这是为了避免同名作者被错误合并；因此部分仅来自 Crossref 的论文 `authors` 表计数为 0，但 `paper_authors` 仍有记录。
3. **后台 PDF 预热是进程内异步任务**：单实例 Railway 正常；若未来扩展多副本或重启，预热任务会丢失，下一次请求会按缓存重新计算。
4. **首次线上部署曾出现 PostgreSQL `initdb` 失败**：原因是 Railway 持久卷挂载点包含 `lost+found`；已通过 `PGDATA=/var/lib/postgresql/data/pgdata` 修复并重新部署成功，保留此记录供后续部署参考。
5. **既有第三阶段文档未回溯修改**：`phase2_test_report.md` / `phase3_test_report.md` 仍描述当时的无状态部署状态，以本报告与最新 `README.md` 为准。
6. **后续阶段能力未在本阶段实现**：期刊检索页面、PDF.js 深度阅读器/全文文本检索、引用来源逐次请求耗时持久化报表等已在 `PHASE4_PLAN.md` 列为后续事项。
7. **Railway 项目令牌**：部署期间在本地 `.tools/railway_token.txt` 保存了临时项目令牌（已被 `.gitignore` 忽略，未提交到 GitHub）；如不再需要，建议在 Railway 项目设置中撤销该令牌。