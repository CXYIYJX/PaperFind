# PaperFind 第四阶段开发计划与完成记录

## 1. 目标与约束

在第三阶段（`facc629`）基础上增量完成第四阶段：

- 真正接入 Railway PostgreSQL，完成论文、作者、引文与用户数据的持久化；
- 接入 Railway Redis，完成检索/作者/引文/PDF 验证缓存与降级；
- 升级 PDF 全文发现、按需检查与分页验证，不再固定只检查前 20 条；
- 建立基础账户体系与用户数据隔离；
- 新增个人文献管理页面 `/library`；
- 本地与线上测试严格分开记录，所有数据来自真实接口，不伪造论文、PDF 或统计结果。

约束：不重写项目、不破坏前三阶段 API 与页面；所有秘密（数据库密码、Redis 密码、用户密码、项目令牌）只存在于 Railway 环境变量或本地被 `.gitignore` 忽略的 `.env` / `.tools/` 中。

## 2. 开发前检查与备份

| 项目 | 结果 |
| --- | --- |
| 备份目录 | `PaperFind_backup_20261220_before_phase4`（114 个文件，排除 `.venv/.git/__pycache__/.pytest_cache/data/.env`） |
| Git 标签 | `backup-before-phase4` |
| 基线测试 | `pytest -q`：115 passed, 1 warning |
| 现有技术栈 | FastAPI + Jinja2 + 原生 HTML/CSS/JS + httpx，Dockerfile 部署到 Railway |
| 现有存储状态 | 第三阶段仅以实时 API 无状态运行，未连接 PostgreSQL / Redis |

## 3. 风险清单与处理结果

| 风险 | 处理方式 | 结果 |
| --- | --- | --- |
| 数据库连接失败被静默忽略 | `main.py` 在 lifespan 中检查数据库连接；配置了 `DATABASE_URL` 但连接失败时抛出 `RuntimeError` 明确失败 | 已实现并有测试 `test_configured_database_failure_aborts_startup_loudly` |
| Redis 故障影响检索 | `RedisCache` 连接/读写失败自动降级进程内 TTL 缓存并记录错误 | 已实现并有测试 `test_redis_cache_works_and_degrades_to_memory` |
| Railway 自定义 Start Command 覆盖 Dockerfile CMD | 把服务 `startCommand` 更新为 `python scripts/start.py`，启动前执行 `alembic upgrade head` | 已修复并线上验证迁移成功 |
| Railway 持久卷含 `lost+found` 导致 PostgreSQL initdb 失败 | 给 `postgres` 服务增加 `PGDATA=/var/lib/postgresql/data/pgdata` 后重新部署 | 线上 PostgreSQL 正常启动并完成建表 |
| 迁移连接数据库无超时导致部署卡住 | `alembic/env.py` 在 PostgreSQL 下设置 `connect_timeout` | 已修复，线上迁移约 1 秒完成 |
| 个人文献接口与检索共用 20 次/分钟限流，正常操作容易触发 429 | 新增独立 `LIBRARY_RATE_LIMIT_PER_MINUTE=120` 限流器 | 已实现并用于全部 `/api/library/*` 路由 |
| 同名作者被错误合并 | `authors.display_name` 不唯一；仅按 OpenAlex ID / ORCID 建 `authors` 记录，纯姓名作者保存在 `paper_authors.raw_author_name` | 已实现并有测试 |
| 用户越权读取他人收藏/笔记 | 所有 `/api/library/*` 路由先 `require_user`，SQL 查询均带 `user_id` 条件；越权修改/删除返回 404 | 已实现并有本地及线上隔离测试 |
| 大模型把 HTML 登录页当作 PDF | `PdfService` 继续检查 HTTP 状态、Content-Type 和 `%PDF-` 文件头，验证结果写入缓存 | 已覆盖测试 |

## 4. 实施顺序与完成状态

| 步骤 | 内容 | 状态 |
| --- | --- | --- |
| 1 | 备份、基线回归、代码审查 | 完成（备份 + 标签 `backup-before-phase4`，115 passed） |
| 2 | PostgreSQL 持久化（SQLAlchemy 2.x + Alembic） | 完成（13 张表、索引、条件唯一索引、迁移可重复执行） |
| 3 | Redis 缓存（DOI/检索/作者/引文/PDF/来源状态 + 降级） | 完成（Railway 真实 Redis 已连接，线上命中可查询） |
| 4 | PDF 发现升级、按需检查、分页缓存 | 完成（当前页同步检查、下一页后台预热、`has_pdf` 全候选验证、`POST /api/fulltext/check`） |
| 5 | 账户体系与用户数据隔离 | 完成（Argon2id 密码哈希、HMAC-SHA256 会话 Cookie、HttpOnly + SameSite=Lax + 生产 Secure、认证限流） |
| 6 | 个人文献管理 `/library` | 完成（收藏/分类/阅读状态/笔记/历史/DOI 导入/导入导出/删除收藏保留公共元数据） |
| 7 | 前端页面与导航 | 完成（启用“我的文献”导航，首页/高级/作者详情/引文/我的文献加入收藏与检查全文按钮，延续 PaperFind 视觉风格） |
| 8 | 本地测试 | 完成（`pytest` 129 passed；本地真实 API + Playwright 51/51） |
| 9 | 部署 Railway | 完成（PostgreSQL 16 + Redis 7 持久卷；线上 `/api/system/status` 显示 PostgreSQL + Redis 已连接） |
| 10 | 线上真实验收与报告 | 完成（线上 53/53，含 Railway 重启后账户/收藏/笔记/分类保留） |

## 5. 数据库模型

迁移入口：`alembic/versions/0001_phase4_initial.py`（revision `0001_phase4`），由 `scripts/start.py` 在服务启动前执行 `alembic upgrade head`。

表清单：

- `papers`：论文基本信息，`doi` 小写唯一索引、`openalex_id` / `pmid` / `arxiv_id` 条件唯一索引、`year` 索引。
- `authors`：作者，`display_name` 不唯一，`openalex_id` / `orcid` 条件唯一，检查约束要求至少一个标识存在。
- `author_affiliations`：作者机构，按作者 + 机构 + 起止年份唯一。
- `paper_authors`：论文-作者关系（支持未识别作者写入 `raw_author_name`），按论文 + 作者顺序唯一。
- `"references"`：参考文献关系（PostgreSQL 保留字表名自动加引号），按来源 + 外部 ID 及来源 + DOI 小写条件唯一防重复。
- `citations`：被引关系，`(citing_paper_id, cited_paper_id, source)` 唯一且禁止自引用。
- `paper_citation_metrics`：按 `(paper_id, source)` 分别记录 OpenAlex/Crossref 被引数，不混合口径。
- `users`：邮箱小写唯一、Argon2id 密码哈希、昵称、激活状态。
- `user_collections`：用户分类，`(user_id, lower(name))` 唯一。
- `user_favorites`：用户收藏，`(user_id, paper_id)` 唯一，阅读状态 `unread/reading/read/key`，分类删除时置空，论文删除受限。
- `user_notes`：私人笔记，`(user_id, paper_id)` 唯一。
- `search_history`：登录用户的检索历史（匿名检索不写入用户历史）。
- `source_records`：按实体类型 + 实体键 + 来源记录数据来源与更新时间。

## 6. API 增量

- 认证：`POST /api/auth/register`、`POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/me`、`PATCH /api/auth/profile`。
- 个人文献：`GET /api/library/overview`、`GET/POST /api/library/favorites`、`GET /api/library/favorite-dois`、`PATCH/DELETE /api/library/favorites/{id}`、`GET/POST /api/library/collections`、`PATCH/DELETE /api/library/collections/{id}`、`GET/POST /api/library/notes`、`PATCH/DELETE /api/library/notes/{id}`、`GET/DELETE /api/library/history`、`DELETE /api/library/history/{id}`、`POST /api/library/import`、`GET /api/library/export`。
- 全文按需检查：`POST /api/fulltext/check`（`{ "doi": "...", "force_refresh": false }`），返回状态 A–E、原因、候选数量与 PDF 来源，已验证 PDF 返回重新签名的预览/下载路径。
- 系统状态：`GET /api/system/status`（数据库连接/方言/迁移版本、Redis 状态与 TTL，不返回密码）。

## 7. 后续可继续改进（未包含在第四阶段）

- 本地真实 PostgreSQL/Redis 集成环境（Railway PG/Redis 无公网 TCP 代理；本轮本地以 SQLite + fakeredis 覆盖逻辑，线上以真实 PG/Redis 验收）。
- 引用数据源逐次请求耗时/成功率的持久化报表（当前部分统计仍来自既有 `data/stats.jsonl` 与内存诊断）。
- 多副本部署时的后台 PDF 预热任务迁移到独立队列（当前为单实例进程内异步任务）。
- PDF.js 深度阅读器、全文文本检索、笔记高亮批注等阅读增强能力。
- 期刊检索页面（导航仍保留“后续阶段开放”标记）。