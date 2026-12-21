# PaperFind · 免费文献检索与开放获取平台

输入 DOI，查询论文元数据与开放获取状态，跨来源寻找**合法开放获取** PDF，并对每个候选链接做 PDF 可靠性检查。通过检查的全文支持在线预览与下载；找不到时明确说明原因，并给出出版社页面等正规获取入口。

> 仅检索公开的开放获取来源，不绕过付费墙、不规避登录或访问控制、不伪造下载链接。

## 线上访问

当前线上地址：<https://paperfind-production.up.railway.app>

线上部署在 Railway 免费计划（Dockerfile 构建、8080 端口、健康检查 `/health`）。

## 核心功能

- PDF.js 在线阅读器 `/reader/{paper_id}` 与 `/reader/doi/{doi}`（第五阶段）：使用 Mozilla 官方 PDF.js 3.11.174（本地自托管 `pdf.min.js` / `pdf.worker.min.js` / cmaps / standard_fonts）；支持按 Range 代理加载、上一页/下一页、页码跳转、缩放、适宽/适高、旋转、全屏、键盘翻页、页面缩略图、目录大纲、文内搜索高亮与定位、文本层选择、阅读进度保存与恢复、移动端面板切换；右侧显示论文信息、PDF 来源/版本/许可、全文提取与结构化解析状态、个人笔记、收藏状态与 AI 总结入口。
- PDF 全文提取与持久化后台队列（第五阶段）：`pymupdf==1.26.7` 保留逐页原文与页码，识别标题/作者/摘要/章节/参考文献；数据库持久化 `fulltext_jobs` 队列（PostgreSQL `FOR UPDATE SKIP LOCKED`，排队、去重、最大重试、执行超时、进度与日志、启动恢复超时任务）；扫描版/无文本层 PDF 标记为 `needs_ocr`，不把空文本当作成功提取；不保存或公开再分发原始 PDF 文件。
- 全文搜索 `/fulltext`（第五阶段）：只搜索 `paper_fulltexts.status='ready'` 的论文页面，返回命中的正文片段、页码、章节、来源与阅读器定位链接；PostgreSQL 使用 `to_tsvector('simple', text) @@ plainto_tsquery` + GIN 索引并按需 LIKE fallback，中文使用 CJK bigram 分词 + LIKE fallback；支持 DOI/标题/作者/章节/年份/文献类型/仅收藏筛选与分页；`scope=metadata` 明确标注为仅元数据范围，不把未提取全文论文伪装成支持全文搜索。
- 论文结构化解析与 AI 研究辅助（第五阶段）：识别摘要/关键词/研究背景/研究问题/方法/实验设计/数据集/结果/讨论/结论/局限/未来方向/参考文献，未识别字段显示“未识别”；独立页面 `/paper/{paper_id}/analysis` 生成带页码引用的单篇总结；`/ai` 支持 2–6 篇多篇对比、基于已提取全文片段的文献问答（无依据时明确说明证据不足）与 2–10 篇文献综述辅助；未配置 `AI_API_KEY` 时使用可追溯抽取式引擎并标注 `generated_by=extractive`，所有输出均来源于真实 PDF 提取文本并附页码引用，不凭空编造论文内容。
- 第六阶段私人协作版：邀请码注册（`/register`，邀请码仅保存 SHA-256 摘要并以数据库条件更新原子占用次数）、RBAC 三角色（`super_admin` / `admin` / `user`，后端统一 `require_permission` 校验并记录拒绝审计）、多管理员后台（`/admin`、`/admin/users`、`/admin/invitations`、`/admin/sharing`、`/admin/audit-logs`）、个人私有 PDF 上传（PostgreSQL `pdf_blobs` 内容寻址存储，SHA-256/文件头/`%%EOF`/危险标记/PyMuPDF 解析校验，仅本人可访问）、经审核的共享文献库（`/shared-library`，申请→审核→通过/驳回→撤回/暂停/恢复/举报）、短时 HMAC 文件令牌（仍每次校验登录与当前归属/共享状态）、文件访问日志与管理员操作审计。初始超级管理员仅通过 `BOOTSTRAP_SUPER_ADMIN_*` 环境变量在无超管时创建，不提供公开默认密码；详情见 `phase6_test_report.md`。
- 个人文献管理页面 `/library`（第四阶段）：邮箱注册/登录/退出登录（Argon2id 密码哈希 + HMAC-SHA256 签名 HttpOnly Cookie）、我的收藏、文献分类、阅读状态（未阅读/阅读中/已读/重点文献）、私人阅读笔记、检索历史、通过 DOI 添加、批量 DOI 导入（逐条结果，最多 20 个/次）、BibTeX / RIS / JSON 导出、删除收藏（不删除公共论文元数据）；所有个人数据严格按登录用户隔离，未登录返回 401。
- PostgreSQL 持久化（第四阶段）：SQLAlchemy 2.x + Alembic；表 `papers / authors / author_affiliations / paper_authors / references / citations / paper_citation_metrics / users / user_collections / user_favorites / user_notes / search_history / source_records`；`authors.display_name` 不唯一，作者以 OpenAlex ID/ORCID 标识避免同名合并；DOI 小写唯一索引、PMID/arXiv 条件唯一索引、引用与来源记录防重复；`scripts/start.py` 在启动 Web 服务前执行 `alembic upgrade head`；配置了 `DATABASE_URL` 但连接失败时明确启动失败，不静默假装持久化。
- Redis 缓存与降级（第四阶段）：DOI 元数据 7 天、标题/作者检索 12 小时、作者详情/引文/PDF 验证结果 24 小时、PDF 失效结果 1 小时、来源状态 5 分钟；缓存键包含查询条件与分页/筛选参数；Redis 不可用时自动降级为进程内 TTL 缓存；`GET /api/system/status` 可查看数据库迁移版本、Redis 命中与降级状态（不返回任何密码）。
- PDF 全文发现升级（第四阶段）：高级检索不再固定只检查前 20 条；普通检索检查当前展示页并在后台异步预热下一页（PDF 验证结果缓存复用）；`has_pdf` 筛选对命中候选逐一验证；用户可在检索结果或“我的文献”点击“检查全文”按需重新验证（`POST /api/fulltext/check`），返回 A–E 状态；仍严格检查 HTTP 状态、Content-Type 与 `%PDF-` 文件头，识别 HTML 登录/错误页。
- 作者检索页面 `/authors`（第三阶段）：支持作者姓名、ORCID、所属机构、研究领域检索；优先调用 OpenAlex Authors API 与 ORCID 公共检索 API；按 OpenAlex Author ID / ORCID 区分作者，**不按姓名合并同名作者**；ORCID-only 记录单独展示并标注风险；响应包含同名作者消歧说明、覆盖说明与逐来源状态。
- 作者详情页 `/authors/{OpenAlex ID 或 ORCID}`（第三阶段）：展示姓名、ORCID、所属机构、研究领域、关键词、公开主页、论文数、被引次数（标注来源）、h-index/i10-index、代表论文（前 20 篇）、共同作者（前 20 位，基于作品作者列表聚合）与数据更新时间；缺失字段明确显示“暂无数据”，不伪造。
- 引文检索页面 `/citations`（第三阶段）：输入 DOI 查看论文元数据、OpenAlex 与 Crossref 分别统计的被引次数与更新时间（口径不同、不可相加）、参考文献（OpenAlex 最多解析 20 条 + Crossref 最多解析 30 条，分来源展示）、被引论文（分页 + 年份筛选）、相似论文（OpenAlex related_works，最多 10 条）、共同作者、引用趋势（OpenAlex 按发表年份分组）与基于真实节点/边的引文关系图；同时展示逐来源状态与数据口径说明。
- 论文关系入口：DOI 检索结果页与多方式/高级检索结果卡片中的作者名在存在 OpenAlex ID / ORCID 时直接跳转作者详情，否则跳转作者姓名检索；DOI 结果页提供“引文网络 / 参考文献 / 被引论文 / 相似论文”快捷入口。
- 数据库设计增量：`database/phase3_schema.sql` 提供第三阶段 PostgreSQL 参考 DDL；第四阶段已由 SQLAlchemy 模型 `app/database.py` 与 Alembic 迁移 `alembic/versions/0001_phase4_initial.py` 实际建表，Railway 线上已配置真实 PostgreSQL 与 Redis 服务。
- 多种检索方式：支持 DOI、论文标题（完整/部分匹配）、多个关键词、作者姓名、PMID、arXiv ID（支持 `1706.03762`、`arXiv:1706.03762` 与 arxiv.org 链接）。
- 高级检索页面 `/advanced`：支持动态多个检索条件（主题、篇名、关键词、作者、第一作者、通讯作者、作者单位、摘要、期刊名称、DOI），条件支持 AND / OR / NOT 与包含/精确/模糊匹配；支持年份、作者、期刊、机构、学科、文献类型、中英文、开放获取状态、可验证 PDF 筛选；支持相关度/发表时间/被引次数排序、分页、每页数量选择、二次检索、批量选择与 BibTeX / RIS / GB/T 7714 导出。
- 来源与覆盖透明：高级检索响应返回逐来源诊断（启用、配置、响应状态、抓取/命中数量、耗时、错误、跳过原因）；候选总数明确标注为有限候选集结果，不是全球数据库全部命中数。被跳过来源命中为 null，不计为零命中。
- DOI 单篇检索：支持裸 DOI、`doi:` 前缀与 `https://doi.org/...` 链接。
- 元数据聚合：Crossref + OpenAlex 交叉补全标题、作者、期刊、年份、卷期页码、摘要、出版商。
- 医学文献检索：接入 NCBI PubMed E-utilities，支持 PMID 精确查询以及标题/关键词/作者检索中的医学文献补充。
- 多方式检索结果：Crossref、OpenAlex、NCBI PubMed、arXiv 合并去重（DOI/PMID/arXiv ID 优先，标题相似度需通过作者与年份兼容校验），按相关度排序并分页；每条结果展示标题、作者、期刊、年份、DOI/PMID/arXiv ID、摘要、数据来源、开放获取状态、免费 PDF 状态、PDF 来源与论文版本。
- 结果状态分级：区分 A 已找到免费 PDF、B 找到免费全文页面但暂未验证 PDF、C 有论文信息但暂未找到免费全文、D 未找到匹配论文、E 数据源请求失败暂时无法判断。
- 选中论文后：继续复用原有 DOI 检索流程，多来源寻找并验证合法开放获取 PDF。
- 多来源全文检索：OpenAlex OA 位置、Unpaywall、Europe PMC、PubMed Central、DOAJ、CORE、OpenAlex 全文存档（需 Key）、arXiv、bioRxiv / medRxiv；统一转换为 `RawLocation`，并发查询、超时隔离、缓存、去重与排序。
- 全文版本管理：区分出版社正式版、作者接受稿、预印本、其他公开版本，展示来源、许可、发布日期与验证状态。
- 科研通正规获取助手：无可用免费全文时自动生成包含标题、作者、期刊、年份、DOI 与出版商链接的求助文本，支持一键复制并跳转科研通官网；不爬取科研通数据。
- PDF 可靠性检查：检查 HTTP 状态、重定向链、`Content-Type`、`%PDF-` 文件头，识别登录/付费页、普通 HTML 与失效链接；仅有来源页面时尝试从公开落地页发现明确暴露的 PDF 直链。
- 在线预览与下载：通过 HMAC 签名令牌代理已验证 PDF，防止开放代理；OpenAlex API Key 仅在服务端按需附加，不会暴露给前端；非 PDF 内容不会进入下载。
- 检索统计：`data/stats.jsonl` 记录总检索次数、来源命中情况、各来源成功率/失败原因/耗时与失效链接数量，`GET /api/stats` 查看汇总。
- 健壮性：统一超时、重试、并发上限、缓存、入站限流、安全响应头与清晰的错误提示。

## 技术栈

Python 3.13 · FastAPI · Jinja2 · 原生 HTML / CSS / JavaScript · SQLAlchemy 2.x · Alembic · PostgreSQL · Redis · Argon2id · Crossref API · OpenAlex API · ORCID 公共 API · Unpaywall API · Europe PMC API · PubMed Central API · DOAJ API · CORE API · arXiv API · bioRxiv / medRxiv API · pytest · Playwright

## 本地运行

```powershell
# 在 PaperFind 目录下
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 可选：准备本地环境变量
Copy-Item .env.example .env
# 编辑 .env，至少填写 UNPAYWALL_EMAIL（真实有效邮箱）

.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000>。

本地体验第四阶段账户与个人文献管理（SQLite 本地库 + 自动迁移，可选启动 Redis；不配置 Redis 时自动降级为进程内缓存）：

```powershell
$env:DATABASE_URL = "sqlite:///data/paperfind_local.db"
$env:APP_ENV = "development"
$env:SESSION_COOKIE_SECURE = "false"
.\.venv\Scripts\python.exe scripts\start.py
```

启动后访问 <http://127.0.0.1:8080/library> 注册/登录并管理个人文献；`GET /api/system/status` 查看数据库与缓存状态。本地 HTTP 调试需设置 `SESSION_COOKIE_SECURE=false`；线上 HTTPS 生产环境保持 `true`。

如果未设置 `UNPAYWALL_EMAIL`，应用仍可运行，但只会使用 OpenAlex 的开放获取数据，并在结果中显示提示。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

测试使用 `httpx.MockTransport` 模拟外部数据源与 PDF 站点，不依赖外部网络。

第三阶段真实 API + Playwright 测试脚本（本地与线上分开记录）：

```powershell
# 先启动本地服务（另一个终端）
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765
# 本地真实测试
.\.venv\Scripts\python.exe tests\phase3_quality.py --base-url http://127.0.0.1:8765 --label local --output phase3_local_results.json
# 线上真实测试
.\.venv\Scripts\python.exe tests\phase3_quality.py --base-url https://paperfind-production.up.railway.app --label online --output phase3_online_results.json
```

最新结果：`149 passed`（本地完整回归，含原有 115 项、第四/五阶段测试与阶段 6 测试 `tests/test_phase6.py`）；第六阶段本地与线上真实测试、截图及交付报告见 `phase6_test_report.md`、`phase6_local_ui_results.json`、`phase6_online_ui_results.json`、`phase6_online_restart_check.json`、`phase6_online_regression.json`；第五阶段记录见 `phase5_test_report.md`，第四/三阶段见 `phase4_test_report.md`、`phase3_test_report.md`。

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `UNPAYWALL_EMAIL` | Unpaywall 必填的有效联系邮箱；只放环境变量，不写进代码或仓库 |
| `CROSSREF_MAILTO` / `OPENALEX_MAILTO` | 可选 polite pool 邮箱，默认复用 `UNPAYWALL_EMAIL` |
| `OPENALEX_API_KEY` | 可选；配置后启用 OpenAlex 全文存档（PDF / TEI XML）按需下载与验证；未配置时跳过该来源 |
| `CORE_API_KEY` | 可选；配置后启用 CORE 来源；未配置时跳过该来源 |
| `SOURCE_CACHE_TTL_SECONDS` / `PDF_CHECK_CACHE_TTL_SECONDS` | 来源结果与 PDF 检查缓存秒数，默认 300 |
| `APP_SECRET_KEY` | 签名 PDF 预览/下载链接的密钥；生产环境务必设置 |
| `REQUEST_TIMEOUT_SECONDS` | 一般上游请求超时，默认 10 秒 |
| `PDF_CHECK_TIMEOUT_SECONDS` | PDF 检查/流式连接超时，默认 8 秒 |
| `UPSTREAM_MAX_RETRIES` | 上游 429/5xx/网络错误重试次数，默认 1 |
| `RATE_LIMIT_PER_MINUTE` / `PDF_RATE_LIMIT_PER_MINUTE` | 单 IP 每分钟检索/PDF 请求上限，默认 20 / 30 |
| `ENABLE_DNS_GUARD` | 是否阻止代理访问本机/私网地址，默认 true |
| `STATS_FILE` | 统计 JSONL 路径，默认 `data/stats.jsonl` |
| `DATABASE_URL` | 第四阶段 PostgreSQL 连接串（Railway 使用 `${{postgres.POSTGRES_PASSWORD}}` 与 `${{postgres.RAILWAY_PRIVATE_DOMAIN}}` 引用变量）；本地可设 SQLite URL；留空保持旧无状态模式 |
| `REDIS_URL` | 第四阶段 Redis 连接串（Railway 使用 `${{redis.REDIS_PASSWORD}}` 与 `${{redis.RAILWAY_PRIVATE_DOMAIN}}` 引用变量）；留空或连接失败自动降级进程内缓存 |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT_SECONDS` / `DB_CONNECT_TIMEOUT_SECONDS` | SQLAlchemy 连接池与超时配置（默认 5 / 5 / 10 / 5） |
| `CACHE_TTL_*_SECONDS` | 第四阶段缓存 TTL：DOI 7 天、标题/作者检索 12 小时、作者详情/引文/PDF 有效结果 24 小时、PDF 失效 1 小时、来源状态 5 分钟 |
| `FULLTEXT_WORKER_ENABLED` / `FULLTEXT_WORKER_POLL_SECONDS` | 第五阶段全文提取后台 worker 开关与轮询间隔（默认开启、2 秒） |
| `FULLTEXT_JOB_MAX_ATTEMPTS` / `FULLTEXT_JOB_TIMEOUT_SECONDS` | 全文提取任务最大尝试次数（默认 3）与单任务超时（默认 120 秒） |
| `FULLTEXT_MAX_PDF_BYTES` / `FULLTEXT_MAX_PAGES` / `FULLTEXT_SEARCH_CANDIDATE_LIMIT` | 全文提取 PDF 大小上限（30 MiB）、最大页数（300）、全文搜索候选上限（500） |
| `AI_API_KEY` / `AI_BASE_URL` / `AI_MODEL` | 第五阶段可选 OpenAI 兼容 Chat Completions 配置；留空自动使用可追溯抽取式引擎（`generated_by=extractive`），不得把 Key 提交到 GitHub |
| `AI_TIMEOUT_SECONDS` / `AI_MAX_OUTPUT_TOKENS` / `AI_RATE_LIMIT_PER_MINUTE` / `AI_CONTEXT_CHARS` | AI 请求超时、输出 token、每分钟限流与上下文截断长度 |
| `AUTH_RATE_LIMIT_PER_MINUTE` / `LIBRARY_RATE_LIMIT_PER_MINUTE` / `SESSION_TTL_SECONDS` | 登录注册限流（默认 10 次/分钟）、个人文献接口限流（默认 120 次/分钟）与会话有效期（默认 7 天） |
| `SESSION_COOKIE_SECURE` | 生产环境默认 `true`（仅 HTTPS 发送 Cookie）；本地 HTTP 调试可设 `false` |
| `BOOTSTRAP_SUPER_ADMIN_EMAIL` / `BOOTSTRAP_SUPER_ADMIN_USERNAME` / `BOOTSTRAP_SUPER_ADMIN_PASSWORD` / `BOOTSTRAP_SUPER_ADMIN_NAME` | 第六阶段初始超级管理员引导变量；仅当数据库无任何 `super_admin` 且变量齐全时在启动阶段创建一次，密码不写入代码/仓库/日志 |
| `BOOTSTRAP_SUPER_ADMIN_MIN_PASSWORD_LENGTH` | 引导超管密码最小长度，默认 12 |
| `PRIVATE_PDF_MAX_BYTES` / `PRIVATE_FILE_TOKEN_TTL_SECONDS` | 第六阶段私有 PDF 上传大小上限（默认 20 MiB）与短时文件 token 有效期（默认 900 秒） |

## API

| 路径 | 说明 |
| --- | --- |
| `GET /` | 网站首页与检索界面（支持 `/?doi=...` 深链） |
| `GET /advanced` | 独立高级检索页面 |
| `GET /authors` | 独立作者检索页面（姓名 / ORCID / 机构 / 研究领域） |
| `GET /authors/{author_id}` | 作者详情页面（支持 OpenAlex Author ID 或 ORCID） |
| `GET /citations` | 引文检索页面（支持 `?doi=...&tab=references|cited_by|similar|coauthors|graph`） |
| `GET /library` | 第四阶段个人文献管理页面（登录/注册、收藏、分类、阅读状态、笔记、检索历史、导入导出） |
| `GET /health` | 健康检查（响应格式保持不变） |
| `GET /api/system/status` | 第四阶段运行状态：数据库连接/方言/迁移版本、Redis 缓存状态与 TTL（不含任何密码） |
| `POST /api/auth/register` | 注册并设置会话 Cookie（邮箱、密码≥8 位、可选昵称；认证接口限流） |
| `POST /api/auth/login` / `POST /api/auth/logout` | 登录 / 退出登录 |
| `GET /api/auth/me` / `PATCH /api/auth/profile` | 当前登录用户信息 / 修改昵称 |
| `GET /api/library/overview` | 当前用户的收藏、分类、笔记、历史数量概览 |
| `GET/POST /api/library/favorites`、`PATCH/DELETE /api/library/favorites/{id}` | 收藏列表/筛选、通过 DOI 添加收藏、修改阅读状态/分类、删除收藏（需登录） |
| `GET /api/library/favorite-dois` | 当前用户已收藏的 DOI 列表 |
| `GET/POST /api/library/collections`、`PATCH/DELETE /api/library/collections/{id}` | 文献分类管理 |
| `GET/POST /api/library/notes`、`PATCH/DELETE /api/library/notes/{id}` | 私人阅读笔记管理 |
| `GET/DELETE /api/library/history`、`DELETE /api/library/history/{id}` | 检索历史查询、清空与单条删除 |
| `POST /api/library/import` | 批量导入 DOI（每行一个，最多 20 个，逐条返回成功/失败原因） |
| `GET /api/library/export?format=bibtex\|ris\|json&collection_id=` | 导出收藏文献 |
| `POST /api/fulltext/check` | 按需检查论文全文状态（A–E）并返回已验证 PDF 的预览/下载链接；可传 `force_refresh: true` |
| `GET /api/authors/search?q=&orcid=&affiliation=&field=&page=1&page_size=10` | 作者检索：OpenAlex Authors + ORCID 公共检索；按 ID/ORCID 区分同名作者；`page_size` 1–25 |
| `GET /api/authors/{author_id}` | 作者详情：支持 `A...` 或 ORCID；返回机构、领域、论文、共同作者、被引与来源状态；无效标识 400，不存在 404 `author_not_found` |
| `GET /api/citations/paper?doi=...&year_from=&year_to=&page=1&page_size=10` | 引文网络：OpenAlex + Crossref 分来源引用计数、参考文献、被引论文分页/年份筛选、相似论文、共同作者、趋势与真实关系图；无效 DOI 400，不存在 404 `doi_not_found` |
| `GET /api/search?doi=...` | 检索论文信息与免费全文 |
| `GET /api/search/multi?mode=...&q=...&page=1&page_size=10` | 多方式检索：`title` / `keywords` / `author` / `pmid` / `arxiv`，返回分页结果列表与结果状态 |
| `POST /api/search/advanced` | 高级检索：动态条件 AND/OR/NOT、真实筛选、排序、分页、二次检索与来源诊断 |
| `GET /api/sources/status` | 数据源启用/配置/跳过原因与历史统计（跳过来源不计为零命中） |
| `GET /api/pdf/view?token=...` | 在线预览已验证 PDF（inline） |
| `GET /api/pdf/download?token=...&name=...` | 下载已验证 PDF（attachment） |
| `GET /api/stats` | 免费全文命中率统计汇总 |
| `GET /reader/{paper_id}`、`GET /reader/doi/{doi}` | 第五阶段 PDF.js 在线阅读器页面（支持 DOI 跳转、深链定位页码与文内搜索参数） |
| `GET /fulltext` | 第五阶段全文检索页面（已提取全文页面搜索 + 元数据范围搜索） |
| `GET /paper/{paper_id}/analysis`、`GET /ai` | 第五阶段论文结构化解析/AI 总结页与 AI 多篇对比/问答/综述工作台 |
| `GET /api/reader/bootstrap?paper_id=&doi=&token=&page=&q=` | 阅读器初始化：论文、已验证 PDF 令牌、全文/任务状态、当前用户收藏/笔记/进度 |
| `GET/POST /api/reader/{paper_id}/progress` | 获取/保存当前用户阅读进度（需登录，按用户隔离） |
| `POST /api/papers/{paper_id}/fulltext/process` | 将论文加入全文提取持久化队列（可传已验证 PDF token；重新提取用 `force: true`） |
| `GET /api/papers/{paper_id}/fulltext/status`、`GET /api/fulltext/jobs/{job_id}`、`GET /api/fulltext/status` | 论文全文/OCR 状态、任务进度与日志、索引统计与 worker 状态 |
| `GET /api/papers/{paper_id}/fulltext` | 返回章节、结构化字段、分块与最近任务（需登录，不返回需授权 PDF 字节） |
| `GET /api/fulltext/search?q=&scope=fulltext\|metadata&...` | 全文页面片段检索（返回命中片段/页码/章节/来源/阅读器定位链接）或元数据范围检索 |
| `GET/POST /api/papers/{paper_id}/analysis` | 读取/生成单篇结构化解析与带页码引用的 AI 总结（需登录；未配置 AI Key 时抽取式） |
| `POST /api/ai/compare`、`POST /api/ai/qa`、`POST /api/ai/review` | 2–6 篇对比 / 1–10 篇（或收藏分类）文献问答 / 2–10 篇文献综述辅助；仅使用已提取全文并带页码引用，缺全文返回 409 |

错误响应统一为：

```json
{"error": {"code": "invalid_doi", "message": "中文错误提示"}}
```

## 目录结构

```text
PaperFind/
├─ app/
│  ├─ main.py                  # FastAPI 应用工厂、启动数据库检查、异常处理与安全响应头
│  ├─ config.py                # 环境变量配置（含数据库/Redis/缓存 TTL/认证）
│  ├─ database.py              # 第四阶段 SQLAlchemy 2.x 模型与 Database 封装
│  ├─ dependencies.py          # 服务装配
│  ├─ errors.py                # 统一业务错误
│  ├─ schemas.py               # API 数据结构
│  ├─ security.py              # PDF 访问令牌签名与校验
│  ├─ routers/
│  │  ├─ pages.py              # 首页、高级检索、作者、引文、我的文献页面
│  │  ├─ api.py                # 检索、PDF 预览/下载、来源状态、按需全文检查接口
│  │  ├─ auth.py               # 第四阶段注册/登录/退出/会话接口
│  │  ├─ library.py            # 第四阶段个人文献管理接口（按用户隔离）
│  │  ├─ system.py             # 第四阶段 /api/system/status
│  │  └─ common.py             # 登录鉴权、限流与客户端标识辅助
│  ├─ services/
│  │  ├─ persistence.py        # 第四阶段 PostgreSQL 持久化服务
│  │  ├─ redis_cache.py        # 第四阶段 Redis JSON 缓存与内存降级
│  │  ├─ auth_service.py       # 第四阶段 Argon2id 密码哈希与会话签名
│  │  ├─ library_service.py    # 第四阶段收藏/笔记/导入导出业务
│  │  ├─ fulltext_check.py     # 第四阶段按需全文检查 A–E 状态
│  │  ├─ doi.py                # DOI 清洗与校验
│  │  ├─ http_client.py        # 统一超时、重试、并发限制
│  │  ├─ crossref.py           # Crossref 元数据
│  │  ├─ openalex.py           # OpenAlex 元数据与 OA 信息
│  │  ├─ unpaywall.py          # Unpaywall 开放获取位置
│  │  ├─ pdf_service.py        # PDF 可靠性检查、落地页解析与流式校验
│  │  ├─ pubmed.py             # NCBI PubMed E-utilities（PMID / 医学文献）
│  │  ├─ arxiv.py              # arXiv 官方 API（arXiv ID / 标题 / 关键词 / 作者）
│  │  ├─ advanced_search.py    # 高级检索：布尔条件、筛选、排序、PDF 筛选、来源诊断
│  │  ├─ author_service.py     # 第三阶段：OpenAlex + ORCID 作者检索、消歧、作者详情
│  │  ├─ citation_service.py   # 第三阶段：OpenAlex + Crossref 引文网络、分来源计数、真实关系图
│  │  ├─ search_service.py     # DOI 单篇检索流程编排
│  │  ├─ multi_search.py       # 标题/关键词/作者/PMID/arXiv 多方式检索、合并去重、分页
│  │  ├─ stats.py              # 命中率统计
│  │  ├─ rate_limit.py         # 入站滑动窗口限流
│  │  ├─ urls.py / labels.py / records.py / clock.py
│  │  └─ fulltext/
│  │     ├─ base.py            # 统一全文来源协议
│  │     ├─ aggregator.py      # 汇总、去重、PDF 检查与排序
│  │     ├─ openalex_source.py
│  │     └─ unpaywall_source.py
│  ├─ templates/
│  │  ├─ base.html
│  │  ├─ index.html
│  │  ├─ advanced.html
│  │  ├─ authors.html          # 第三阶段作者检索页
│  │  ├─ author_detail.html    # 第三阶段作者详情页
│  │  ├─ citations.html        # 第三阶段引文检索页
│  │  └─ library.html          # 第四阶段个人文献管理页
│  └─ static/
│     ├─ favicon.svg
│     ├─ css/style.css
│     ├─ css/phase3.css        # 第三阶段样式
│     ├─ css/phase4.css        # 第四阶段样式
│     └─ js/
│        ├─ main.js
│        ├─ advanced.js
│        ├─ authors.js
│        ├─ author_detail.js
│        ├─ citations.js
│        └─ library.js         # 第四阶段登录、收藏、分类、笔记、检查全文交互
├─ alembic.ini                 # 第四阶段 Alembic 配置
├─ alembic/                    # 第四阶段数据库迁移（0001_phase4）
├─ scripts/
│  └─ start.py                 # 启动前执行 alembic upgrade head 再启动 uvicorn
├─ database/
│  └─ phase3_schema.sql        # 第三阶段 PostgreSQL 增量 DDL（作者/论文作者/机构/参考文献/引文）
├─ tests/
│  └─ test_phase4.py           # 第四阶段数据库/缓存/账户隔离/收藏/PDF 缓存测试
├─ phase3_local_results.json   # 本地真实 API + Playwright 结果
├─ phase3_online_results.json  # 线上真实 API + Playwright 结果
├─ phase3_evidence/            # 截图证据
├─ phase3_test_report.md       # 第三阶段真实测试报告
├─ PHASE3_PLAN.md              # 第三阶段开发计划与完成状态
├─ data/                       # 本地统计文件（不提交）
├─ .env.example
├─ .gitignore
├─ .python-version
├─ Dockerfile                  # Railway / 容器部署
├─ .dockerignore
├─ requirements.txt
├─ requirements-dev.txt
├─ render.yaml                 # Render 蓝图（备用，需绑卡时未启用）
└─ README.md
```

## 部署到 Railway（当前线上方案）

1. 将代码推送到 GitHub 仓库（`.env`、`.venv`、`data/`、`.tools/` 已被忽略，禁止提交密码/邮箱/令牌）。
2. Railway 项目 `profound-adventure` 已包含 `paperfind`、`postgres`（PostgreSQL 16 + 持久卷）与 `redis`（Redis 7 + AOF 持久卷）三个服务，均在同一私有网络。
3. `paperfind` 服务使用 Dockerfile 构建，Start Command 设为 `python scripts/start.py`（启动前自动执行 `alembic upgrade head`，可重复部署不覆盖已有数据）；Public Networking 域名端口 `8080`，Healthcheck Path `/health`。
4. 在 `paperfind` Variables 中配置引用变量（不要把真实密码写进仓库）：
   - `DATABASE_URL=postgresql+psycopg://paperfind:${{postgres.POSTGRES_PASSWORD}}@${{postgres.RAILWAY_PRIVATE_DOMAIN}}:5432/paperfind`
   - `REDIS_URL=redis://:${{redis.REDIS_PASSWORD}}@${{redis.RAILWAY_PRIVATE_DOMAIN}}:6379/0`
   - 既有变量保持：`UNPAYWALL_EMAIL`、`APP_SECRET_KEY`、`APP_ENV=production`、`SESSION_COOKIE_SECURE=true`、`RATE_LIMIT_PER_MINUTE=20`、`PDF_RATE_LIMIT_PER_MINUTE=30`、`AUTH_RATE_LIMIT_PER_MINUTE=10`、`ENABLE_DNS_GUARD=true`、`PYTHON_VERSION=3.13.17`。
5. `redis` 服务启动命令：`sh -c 'exec redis-server --appendonly yes --save 60 1 --requirepass "$REDIS_PASSWORD"'`，并挂载 `/data` 持久卷；`postgres` 挂载 `/var/lib/postgresql/data` 持久卷。
6. 部署后访问 `/health` 与 `/api/system/status` 确认 `database.connected=true`、`migration_revision=0001_phase4`、`redis.backend=redis`，再进行线上验收。

> Railway 免费计划：无需绑卡，每月含 $5 使用额度；服务闲置 5–10 分钟后会休眠，下一次请求会自动唤醒（首次访问可能慢一些）。免费实例的文件系统是临时的，`data/stats.jsonl` 可能在重启或重新部署后重置。

## 部署到 Render（备用）

1. 将代码推送到 GitHub 仓库（`.env`、`.venv`、`data/*.jsonl` 已被忽略）。
2. Render 新建 Web Service 并关联该仓库，或使用仓库中的 `render.yaml` 创建 Blueprint。
3. Build Command：`pip install -r requirements.txt`
4. Start Command：`uvicorn app.main:app --host 0.0.0.0 --port $PORT`
5. 在 Environment Variables 中配置 `UNPAYWALL_EMAIL`（真实有效邮箱）、`APP_SECRET_KEY`（随机长字符串），建议设置 `APP_ENV=production` 与 `PYTHON_VERSION=3.13.17`。
6. 部署完成后访问 `/health` 确认，再用测试 DOI 做线上验收。

> Render 免费实例的文件系统是临时的，`data/stats.jsonl` 可能在重启或重新部署后重置；本地和单次运行期间统计有效，长期持久化可在后续接入数据库或持久磁盘。

## 合法与合规说明

- 只读取公开的开放获取元数据与 PDF 链接，不绕过出版社付费墙或访问控制。
- 预览/下载接口只代理经签名令牌确认、且通过 PDF 校验的公开链接。
- 预览和下载前会再次检查链接；如来源链接失效，会返回明确的错误说明。