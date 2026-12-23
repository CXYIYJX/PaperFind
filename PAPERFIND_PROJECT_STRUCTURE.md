# PaperFind 项目结构与技术地图（第八阶段封版）

- 依据：本地仓库实际文件（Commit `faa05d5` + 封版摘要 `05cd5ca` 文档提交）与线上 `/api/system/status`、`/api/sources/status` 检查。
- 不开发、不修改业务代码；只记录真实存在的模块、接口、表与配置。

## 1. 项目目录树（摘要，省略 `vendor/pdfjs/cmaps` 内单文件）

```text
PaperFind/
├─ app/
│  ├─ __init__.py
│  ├─ config.py                 # Settings 环境变量解析
│  ├─ database.py               # SQLAlchemy 2.x 引擎/会话 + 45 个 ORM 模型
│  ├─ dependencies.py           # 依赖装配（服务/缓存/数据库/AI/队列）
│  ├─ errors.py                 # 统一错误类型
│  ├─ main.py                   # FastAPI 应用工厂、lifespan、静态挂载、安全头
│  ├─ schemas.py                # Pydantic 请求/响应模型
│  ├─ security.py               # 密码/会话/签名 token 等安全工具
│  ├─ routers/
│  │  ├─ admin.py               # 管理后台 API（RBAC）
│  │  ├─ api.py                 # 检索、来源诊断、PDF 验证/代理、全文发现
│  │  ├─ auth.py                # 注册/登录/退出/资料/密码
│  │  ├─ common.py              # 依赖获取、统一限流、鉴权与审计辅助
│  │  ├─ files.py               # 私有 PDF 上传/访问/删除
│  │  ├─ invitations.py         # 邀请码管理
│  │  ├─ library.py             # 个人文献库（收藏/分类/笔记/历史/导入导出）
│  │  ├─ pages.py               # 21 个 HTML 页面路由
│  │  ├─ phase5.py              # 阅读器/全文队列/全文检索/AI 接口
│  │  ├─ shared_library.py      # 共享文献库/申请/审核/文件访问
│  │  └─ system.py              # 公开运行状态
│  ├─ services/
│  │  ├─ access_assistant.py    # 联系作者/文献传递/出版社获取助手
│  │  ├─ access_control.py      # RBAC 权限映射/校验
│  │  ├─ advanced_search.py     # 多条件高级检索、筛选、排序、诊断
│  │  ├─ ai_service.py          # 可追溯抽取式/可选 OpenAI 兼容 AI 服务
│  │  ├─ arxiv.py / crossref.py / openalex.py / pubmed.py / unpaywall.py
│  │  ├─ metadata_sources.py    # Semantic Scholar/OpenAIRE/Europe PMC/DOAJ/CORE 元数据适配器
│  │  ├─ multi_search.py        # 综合检索（title/keywords/author/pmid/arxiv/orcid/issn）
│  │  ├─ author_service.py / author_profile.py / citation_service.py
│  │  ├─ cache.py / redis_cache.py / rate_limit.py / source_throttle.py
│  │  ├─ pdf_service.py         # PDF 下载/验证/解析/镜像与官方回退/身份校验
│  │  ├─ pdf_identity.py        # PDF 文本与标题/DOI/作者/年份身份证据
│  │  ├─ pdf_extractor.py       # PyMuPDF 全文提取/结构化解析
│  │  ├─ fulltext_check.py      # 按需全文检查
│  │  ├─ fulltext/              # 统一全文来源适配器 + 聚合器 + 身份发现
│  │  │  ├─ aggregator.py / base.py / matching.py / identity_discovery.py
│  │  │  ├─ openalex_source.py / openalex_content_source.py / unpaywall_source.py
│  │  │  ├─ europepmc_source.py / pmc_source.py / doaj_source.py / core_source.py
│  │  │  ├─ arxiv_source.py / biorxiv_source.py / openaire_source.py / openaire_graph_source.py
│  │  │  ├─ semantic_scholar_source.py / hal_source.py / zenodo_source.py
│  │  │  └─ figshare_source.py / osf_preprints_source.py
│  │  ├─ fulltext_search.py / fulltext_queue.py
│  │  ├─ repository_discovery.py # 机构知识库与全文来源注册/诊断
│  │  ├─ discovery_store.py     # 全文发现、验证、来源指标的 PostgreSQL 持久化
│  │  ├─ persistence.py / library_service.py / records.py
│  │  ├─ auth_service.py / collaboration_store.py / access_control.py
│  │  ├─ private_files.py / shared_library.py
│  │  ├─ phase5_store.py / reader_service.py / urls.py / labels.py
│  │  └─ stats.py / clock.py / http_client.py / doi.py
│  ├─ static/
│  │  ├─ css/{style,phase3,phase4,phase5,phase6,phase7,phase8}.css
│  │  ├─ js/{main,advanced,authors,author_detail,citations,library,reader,fulltext,analysis,ai,sources}.js
│  │  ├─ js/{phase6,phase6-auth,phase6-profile,phase6-library,phase6-shared,phase6-admin}.js
│  │  ├─ vendor/pdfjs/{pdf.min.js,pdf.worker.min.js,cmaps/,standard_fonts/,LICENSE}
│  │  └─ favicon.svg
│  └─ templates/ (20 个 Jinja2 模板)
│     admin/advanced/ai/analysis/author_detail/authors/base/citations/forbidden/fulltext/index/library/login/profile/reader/register/shared_library/sources.html
├─ alembic/ + alembic.ini     # 5 个迁移：0001_phase4_initial → 0005_phase8_discovery
├─ database/                  # 历史阶段参考 SQL（非运行时迁移入口）
├─ scripts/start.py           # 启动前 alembic upgrade head，再 exec uvicorn $PORT
├─ tests/                     # 20 个 test_*.py + 辅助/历史阶段 UI/质量脚本
├─ Dockerfile / requirements.txt / requirements-dev.txt / render.yaml
├─ .env.example / .gitignore
└─ 各阶段报告与原始 JSON/CSV 证据（phase2..phase8_round4_final_*）
```

## 2. 技术架构（代码与线上配置核对）

| 层次 | 真实技术/位置 | 说明 |
|---|---|---|
| 后端框架 | Python 3.13 + FastAPI 0.168.3 + Uvicorn 0.58.0 | `Dockerfile` 使用 `python:3.13-slim`；`app/main.py` 应用工厂；禁用 `/docs`/`/openapi.json` |
| 模板/前端 | Jinja2 3.1.6 + 原生 HTML/CSS/JavaScript | 18 个模板、17 个业务 JS 模块；无前端构建工具链；响应式 CSS |
| PDF 阅读器 | Mozilla PDF.js 3.11.174 自托管 | `app/static/vendor/pdfjs/`（pdf.min.js/worker/cmaps/standard_fonts） |
| 全文提取 | PyMuPDF 1.26.7 | `pdf_extractor.py`；逐页/章节/分块；扫描版标 `needs_ocr`；后台队列 `fulltext_jobs` |
| 数据库 | PostgreSQL（Railway）+ SQLAlchemy 2.1.10 + psycopg 3.3.10 | 线上 `/api/system/status`：`dialect=postgresql`、`connected=true` |
| 迁移 | Alembic 1.20.1 | 5 个增量迁移；线上 `migration_revision=0005_phase8`；`scripts/start.py` 启动前 `upgrade head` |
| 缓存 | Redis 5.3.1 + 进程内 TTL 降级 | `redis_cache.py`；线上 Redis `configured=true, connected=true`；失效自动降级 |
| HTTP/外部访问 | httpx 0.29.0 | `http_client.py` 统一超时/重试/并发上限；来源独立失败隔离 |
| 认证安全 | Argon2id（argon2-cffi）+ HMAC-SHA256 HttpOnly Cookie | `security.py`/`auth_service.py`；生产 `SESSION_COOKIE_SECURE`；私有 PDF 短时 HMAC token |
| 文档/上传 | Jinja2 + python-multipart 0.0.20 | 表单上传私有 PDF |
| 部署 | Railway（Dockerfile 构建） | `python scripts/start.py`；`PORT=8080`；健康检查 `/health`；`render.yaml` 仅保留旧 Render 配置参考 |

## 3. 后端主要模块职责

- **入口与装配**：`app/main.py`（lifespan 检查数据库连接、Redis 启动/降级、全文队列、异常处理、安全头）；`app/dependencies.py`（单例依赖构造）；`app/config.py`（Settings 环境变量）。
- **路由层**：`routers/*.py` 仅处理参数/鉴权/响应；详细接口见 `PAPERFIND_API_CATALOG.md`。
- **检索**：`search_service.py`（DOI 单篇）、`multi_search.py`（多方式综合检索）、`advanced_search.py`（高级检索）、`citation_service.py`、`author_service.py`；各上游适配器独立超时/隔离。
- **全文发现**：`fulltext/base.py` 定义 `RawLocation`；`fulltext/aggregator.py` 并发调用各来源、去重、排序、PDF 验证；`fulltext/matching.py` 规范化/匹配；`fulltext/identity_discovery.py` 非 DOI 身份发现。
- **PDF 安全/验证**：`pdf_service.py`（SSRF guard、重定向、Range、内容类型、`%PDF-`、EOF/结构、危险动作、登录/付费/验证码页面、最大 32 MiB、MIT DSpace/eLife/HTML 回退、缓存）；`pdf_identity.py`（PDF 文本标题/DOI/作者/年份证据链）；`pdf_extractor.py`。
- **持久化/缓存**：`database.py`、`persistence.py`、`collaboration_store.py`、`discovery_store.py`、`phase5_store.py`、`records.py`、`cache.py`、`redis_cache.py`、`stats.py`。
- **协作/权限**：`auth_service.py`、`access_control.py`、`private_files.py`、`shared_library.py`、`library_service.py`。
- **第五阶段**：`fulltext_queue.py`（PostgreSQL `FOR UPDATE SKIP LOCKED` 队列 + 进程内 worker）、`fulltext_search.py`、`reader_service.py`、`ai_service.py`。

## 4. 前端页面与 JS 模块

| 页面路由 | 模板 | 主要 JS/说明 |
|---|---|---|
| `/` | `index.html` | `main.js`：DOI/标题/关键词/作者综合检索、DOI 详情、全文来源/版本/PDF 状态、获取助手、收藏 |
| `/advanced` | `advanced.html` | `advanced.js`：多条件高级检索、筛选/排序/分页/导出 |
| `/authors`, `/authors/{id}` | `authors.html`, `author_detail.html` | `authors.js`, `author_detail.js` |
| `/citations` | `citations.html` | `citations.js`：引文网络/图表 |
| `/library` | `library.html` | `library.js` + `phase6-library.js`：个人收藏/分类/笔记/历史/导出 |
| `/shared-library` | `shared_library.html` | `phase6-shared.js`：共享文献浏览/收藏/申请/举报 |
| `/login`, `/register`, `/profile` | `login.html`, `register.html`, `profile.html` | `phase6-auth.js`, `phase6-profile.js` |
| `/admin`, `/admin/users`, `/admin/invitations`, `/admin/sharing`, `/admin/audit-logs` | `admin.html` | `phase6-admin.js`：用户/邀请码/共享审核/日志/统计 |
| `/reader/{paper_id}`, `/reader/doi/{doi}` | `reader.html` | `reader.js` + PDF.js：预览、进度、全文/AI 面板 |
| `/fulltext` | `fulltext.html` | `fulltext.js`：全文/元数据范围检索 |
| `/paper/{paper_id}/analysis` | `analysis.html` | `analysis.js`：结构化解析/总结 |
| `/ai` | `ai.html` | `ai.js`：多篇对比/问答/综述 |
| `/sources` | `sources.html` | `sources.js`：来源诊断展示 |
| 403 | `forbidden.html` | 无 JS |

## 5. 数据库、API 与数据源（详见独立文档）

- 数据库：45 张 ORM 模型表、5 个迁移版本，详见 `PAPERFIND_DATABASE_SCHEMA.md`。
- API：103 个 API/健康检查端点（102 个 /api 端点 + /health）+ 21 个页面路由（合计 124 条路由），详见 `PAPERFIND_API_CATALOG.md`。
- 数据源：Crossref/OpenAlex/PubMed/arXiv/Semantic Scholar/OpenAIRE/Europe PMC/DOAJ/CORE 元数据与 16+ 全文适配器/官方解析，详见 `PAPERFIND_DATA_SOURCE_CATALOG.md`。

## 6. PDF 验证完整流程（真实代码）

1. `clean_http_url` 规范化并拒绝非 http(s)/带凭据 URL；`ensure_public_url` 拒绝 localhost/私网/非公网 IP，并按 `ENABLE_DNS_GUARD` 解析 DNS 检查所有地址；重定向每跳复验。
2. 分流直链/落地页：直链命中流式检查；落地页/机构页尝试公开 HTML 解析 `citation_pdf_url`/PDF 链接、MIT DSpace 官方 REST API bitstream、eLife 官方文章 API；不绕过验证码/登录/付费墙。
3. 下载限制：默认 `PDF_CHECK_TIMEOUT_SECONDS=8`，总大小上限 32 MiB，支持 Range（0-2047 文件头/尾部读取），对 405/416 做非绕过式回退（去掉 Range 正常 GET），记录重定向链。
4. 文件真实性：HTTP 状态、Content-Type、`%PDF-` 文件头、EOF/结构检查、PyMuPDF 可解析、危险动作/JavaScript/Launch 等检查；识别登录/验证码/HTML 错误/付费页。
5. 身份验证 `pdf_identity.py`：提取首页/尾部文本，尝试 DOI 精确匹配、标题独立/连续行/嵌入分析、标题相似度、作者/年份/期刊证据；DOI 精确优先；禁止仅凭标题子串+年份或标题+年份无作者判 verified；作者冲突且标题嵌入更长标题直接 `mismatch`；证据不足保持 `unverified`。
6. 内容类型与许可证：1 页含会议摘要特征 → `conference_abstract`（不冒充完整论文）；其他按版本/页数映射 `accepted_manuscript`/`preprint`/`published_version`/`full_paper`/`unknown`；许可证状态区分 `license_confirmed` / `open_access_status_known` / `license_unknown` / `restricted` / `unknown`。
7. 结果缓存：内存 TTL + Redis（`pdf:check:v11`；成功默认 24h、无效 1h；`PDF_CHECK_CACHE_TTL_SECONDS=300` 内存默认）。
8. 输出：`/api/search` 返回 `pdf_sources`、`versions`、`version_groups`、`fulltext_discovery`、`result_state`；`/api/pdf/view|download` 仅代理 `verified_pdf && direct_access` 的候选并使用短时 HMAC token。

## 7. 缓存与限流机制

- **Redis 缓存**（配置 `REDIS_URL`；不可用自动降级进程内缓存）：DOI 结果 `search:doi:v11`（7 天）、综合检索 `search:multi:v11`（12h）、OpenAlex `openalex:search:v1:{mode}:{per_page}:{page}:{query}`（12h）、PDF 验证 `pdf:check:v11`（24h/1h）、来源状态 `sources:status:v13`（5min）、作者/引文 TTL 12h/24h、Semantic Scholar 缓存 6h。
- **入站滑动窗口**：`SlidingWindowRateLimiter`（进程内）：search 20/min（`RATE_LIMIT_PER_MINUTE`）、pdf 30/min、auth 10/min、library 120/min、AI 20/min；超过返回 429 + `Retry-After`。
- **出站来源节流**：`SourceThrottle`（进程内按来源间隔/冷却）；arXiv 默认 3s（`ARXIV_MIN_INTERVAL_SECONDS`）；Semantic Scholar 支持 `min_interval/max_retries/backoff`；来源失败/超时隔离不阻断其他来源。
- **全文队列**：PostgreSQL 持久化 `fulltext_jobs`，`FOR UPDATE SKIP LOCKED`，最大 3 次重试，单任务 120s 超时，worker 每 2s 轮询，启动恢复超时任务。

## 8. Railway 环境变量名称清单

> 仅列变量名与用途/配置状态，不列值；`/api/sources/status` 仅返回布尔值。实际上线配置：`DATABASE_URL`、`REDIS_URL` 已配置且连接成功；`UNPAYWALL_EMAIL` 已配置；CORE/OpenAlex/Semantic Scholar Key 未配置；`AI_API_KEY` 未配置（extractive fallback）。

**基础/安全/限流**：`APP_ENV`, `APP_SECRET_KEY`, `ENABLE_DNS_GUARD`, `REQUEST_TIMEOUT_SECONDS`, `PDF_CHECK_TIMEOUT_SECONDS`, `UPSTREAM_MAX_RETRIES`, `RATE_LIMIT_PER_MINUTE`, `PDF_RATE_LIMIT_PER_MINUTE`, `PDF_TOKEN_TTL_SECONDS`, `STATS_FILE`, `SOURCE_CACHE_TTL_SECONDS`, `PDF_CHECK_CACHE_TTL_SECONDS`, `LOGIN_MAX_FAILED_ATTEMPTS`, `SESSION_TTL_SECONDS`, `SESSION_COOKIE_SECURE`, `PORT`（启动脚本）, `PYTHON_VERSION`（仅 `render.yaml`）。

**数据源/联系邮箱/Key**：`UNPAYWALL_EMAIL`, `CROSSREF_MAILTO`, `OPENALEX_MAILTO`, `OPENALEX_API_KEY`, `CORE_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY`, `AI_API_KEY`。

**数据库/Redis/缓存 TTL**：`DATABASE_URL`, `REDIS_URL`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `DB_CONNECT_TIMEOUT_SECONDS`, `CACHE_TTL_DOI_SECONDS`, `CACHE_TTL_TITLE_SEARCH_SECONDS`, `CACHE_TTL_AUTHOR_SEARCH_SECONDS`, `CACHE_TTL_AUTHOR_DETAIL_SECONDS`, `CACHE_TTL_CITATION_SECONDS`, `CACHE_TTL_PDF_RESULT_SECONDS`, `CACHE_TTL_PDF_INVALID_SECONDS`, `CACHE_TTL_SOURCE_STATUS_SECONDS`, `OPENALEX_CACHE_TTL_SECONDS`, `SEMANTIC_SCHOLAR_CACHE_TTL_SECONDS`。

**入站限流**：`AUTH_RATE_LIMIT_PER_MINUTE`, `LIBRARY_RATE_LIMIT_PER_MINUTE`, `AI_RATE_LIMIT_PER_MINUTE`。

**全文/AI**：`FULLTEXT_WORKER_ENABLED`, `FULLTEXT_WORKER_POLL_SECONDS`, `FULLTEXT_JOB_MAX_ATTEMPTS`, `FULLTEXT_JOB_TIMEOUT_SECONDS`, `FULLTEXT_MAX_PDF_BYTES`, `FULLTEXT_MAX_PAGES`, `FULLTEXT_SEARCH_CANDIDATE_LIMIT`, `AI_BASE_URL`, `AI_MODEL`, `AI_TIMEOUT_SECONDS`, `AI_MAX_OUTPUT_TOKENS`, `AI_CONTEXT_CHARS`。

**第六阶段协作**：`BOOTSTRAP_SUPER_ADMIN_EMAIL`, `BOOTSTRAP_SUPER_ADMIN_USERNAME`, `BOOTSTRAP_SUPER_ADMIN_PASSWORD`, `BOOTSTRAP_SUPER_ADMIN_NAME`, `PRIVATE_PDF_MAX_BYTES`, `PRIVATE_FILE_TOKEN_TTL_SECONDS`。

**第七/八阶段发现与来源开关**：`SEMANTIC_SCHOLAR_ENABLED`, `SEMANTIC_SCHOLAR_MIN_INTERVAL_SECONDS`, `SEMANTIC_SCHOLAR_MAX_RETRIES`, `SEMANTIC_SCHOLAR_BACKOFF_SECONDS`, `SEMANTIC_SCHOLAR_TIMEOUT_SECONDS`, `HAL_ENABLED`, `ZENODO_ENABLED`, `FIGSHARE_ENABLED`, `OSF_PREPRINTS_ENABLED`, `OPENAIRE_ENABLED`, `OPENAIRE_GRAPH_ENABLED`, `OPENAIRE_SEARCH_ENABLED`, `EUROPEPMC_SEARCH_ENABLED`, `DOAJ_ENABLED`, `REPOSITORY_DISCOVERY_ENABLED`, `AUTHOR_PROFILE_DISCOVERY_ENABLED`, `FULLTEXT_MAX_CANDIDATES`, `FULLTEXT_SYNC_VERIFY_LIMIT`, `FULLTEXT_CANDIDATE_TIMEOUT_SECONDS`, `METADATA_SEARCH_CANDIDATE_CAP`, `ARXIV_MIN_INTERVAL_SECONDS`（`source_throttle.py` 直接读取）。

## 9. 当前测试文件与覆盖范围

| 测试文件 | test 函数数 | 覆盖范围 |
|---|---:|---|
| `test_advanced_search.py` | 8 | 高级检索条件、过滤、排序、来源诊断 |
| `test_doi.py` | 6 | DOI 解析/规范化/元数据 |
| `test_fulltext_sources.py` | 12 | 全文来源适配器、OpenAlex Content Key、聚合去重/排序/失败隔离 |
| `test_fulltext.py` | 5 | 全文聚合、落地页解析、缓存 |
| `test_multi_search.py` | 7 | 综合检索（title/keywords/author/pmid/arxiv/orcid/issn）、去重/分页/来源诊断 |
| `test_pdf_service.py` | 10 | PDF HTTP/头/EOF/危险动作/重定向/身份/缓存/SSRF |
| `test_phase3.py` | 13 | 作者/引文/高级/多检索/全文来源基础 |
| `test_phase4.py` | 14 | 认证/个人库/持久化/Redis 降级/PDF 验证策略 |
| `test_phase5.py` | 8 | 阅读器/全文提取队列/全文搜索/AI 契约 |
| `test_phase6.py` | 12 | RBAC/邀请码/私有 PDF/共享文献/审计 |
| `test_phase7.py` | 8 | 统一全文模型/版本/获取助手/机构库/诊断 |
| `test_phase8.py` | 6 | 元数据扩展/分页/缓存/来源诊断 |
| `test_phase8_followup.py` | 5 | 来源统计口径/Semantic Scholar 限流/元数据来源矩阵 |
| `test_phase8_round2.py` | 11 | PDF 身份证据/OSF/OpenAIRE Graph/聚合 |
| `test_phase8_round4.py` | 10 | 第四轮优化、聚合/排序/身份/缓存 |
| `test_phase8_round4_final_fixes.py` | 8 | R3-035 mismatch、标题+年份无作者、MIT DSpace、会议摘要、许可证状态、503/unavailable |
| `test_quality_error_handling.py` | 5 | 错误处理/上游失败 |
| `test_quality_upgrade.py` | 8 | 搜索质量/精度/鲁棒性 |
| `test_routes.py` | 10 | 页面/路由与基础渲染 |
| `test_services.py` | 7 | 基础服务/安全/缓存 |

- 完整 pytest（本地实测）：**208 passed, 321 warnings**（133.23s，0 skipped，0 xfailed；参数化测试展开后 208 项，日志 `data/phase8_round4_final_pytest.txt`）。
- 真实网络/Playwright/线上测试脚本：历史阶段脚本（`tests/phase*_quality.py`, `tests/phase6_ui_check.py`, `tests/phase7_ui_check.py`, `tests/phase8_ui_check.py`）及 `.tools/phase8_*.py`（`.tools/` 被 `.gitignore` 排除，不随仓库分发）；真实 200 篇线上回归原始结果见 `phase8_round4_final_*.json/csv`。
- 缺口：pytest 主体使用 `httpx.MockTransport`，不覆盖真实外网；无 CI 配置；无覆盖率门槛；真实网络质量脚本依赖人工运行。

## 10. 已知技术债务

详见 `PAPERFIND_TECHNICAL_DEBT.md`。归档检查主要结论：
- 部署元数据漂移：Railway 最新部署已因 `05cd5ca`（仅新增封版摘要文档）自动部署为 `aaa1242c-8056-49f3-bc50-6267794ce432`，原封版部署 `f8262fd1-6c5b-47de-a2ea-8224c13f30c5` 为 `REMOVED`；业务代码与 `faa05d5` 完全一致。
- 公开诊断端点（`/api/system/status`、`/api/stats`、`/api/sources/status`）暴露运行元数据；无密钥原文，但生产信息暴露面需评估。
- 速率限制/来源节流/熔断均为进程内状态，依赖单 uvicorn worker；多实例前需迁移到 Redis。
- SSRF 为 DNS 解析后校验，存在 TOCTOU/DNS rebinding 理论窗口；未固定解析 IP。
- CORE/OpenAlex/Semantic Scholar Key 未配置；关键词前10命中率 45%；部分机构来源 429/超时。
- 测试集结果不代表全球总体覆盖率；README 中旧测试数字（149 passed）落后于当前 208 passed。
