# PaperFind 第八阶段开发报告：全球学术论文检索与合法免费全文获取引擎

## 一、基线与部署概览

| 项目 | 值 |
| --- | --- |
| 线上地址 | https://paperfind-production.up.railway.app/ |
| GitHub | https://github.com/CXYIYJX/PaperFind |
| 第八阶段起点 | `951a463`（备份分支/标签 `backup-before-phase8`） |
| 功能代码提交 | `0b8335d`（`feat(phase8): global metadata search, identity fulltext discovery, persistent diagnostics and filters`） |
| 当前功能部署提交 | `2fab7ff`（移除迁移前临时备份接口后的最终功能版本） |
| Railway Deployment ID | `a2338e22-ca9a-439e-acd4-8741b3fb0cb3`（SUCCESS） |
| 迁移前数据库备份 | `data/backups/production_pre_phase8_20261221-104608.json.gz`（45 张表，209,460 bytes，SHA-256 `589d3af18b5adf140af4cb5b3b11f01921b9d9582b5d156b31a4e6e7b146d073`，备份响应 SHA-256 校验通过） |
| 数据库迁移 | Alembic `0005_phase8`（新增 `source_metric_events`，为 `repository_sources` 增量增加国家/机构/统计/错误原因字段） |
| 本地完整测试 | `163 passed`（原 157 项回归 + 6 项 Phase 8 新测试） |

第八阶段采用**增量开发**：保留原有 FastAPI 应用、路由、模板、用户/私人库/共享库、PDF.js 阅读器、引文与作者模块以及既有数据；没有删除任何原有表或功能。部署前先推送了一个仅用于导出生产库备份的临时受控接口提交 `37d5515`，完成备份后立即在最终功能提交中移除该接口（`app/routers/ops_backup.py` 已删除）。

## 二、已实现功能

### 1. 全球论文元数据检索升级

- 综合检索 `/api/search/multi` 现在真实并发查询：
  - Crossref
  - OpenAlex（支持可选 `OPENALEX_API_KEY`，并支持 ORCID / ISSN / 机构过滤参数）
  - NCBI PubMed（支持 `retstart` 真实分页参数）
  - arXiv（支持 `start` 真实分页参数）
  - **Semantic Scholar**（官方 Graph API，匿名或 `SEMANTIC_SCHOLAR_API_KEY`；429 单独记录并隔离）
  - **OpenAIRE**（官方公共 `search/publications` JSON API；实测 Graph `/graph/v1/researchProducts` 返回 405，因此未使用该不可用路径）
  - **Europe PMC**（REST `search`，支持 `cursorMark` 与 `resultType=core`）
  - **DOAJ**（文章检索 API）
  - **CORE**（官方 API v3；配置 `CORE_API_KEY` 后才发起真实请求，未配置明确 `not_configured` 并跳过）
- 新增检索模式：`ORCID`、`ISSN`；原有 DOI、标题、关键词、作者、PMID、arXiv ID 全部保留。
- 分页与候选：每来源抓取上限随页码增长（`max(30, page*page_size*3)`，单来源上限 `metadata_search_candidate_cap=100`，`page_size` 最大 50）；响应同时给出 `total`（当前候选集筛选后数量）与 `source_totals`（各来源上游返回值，可能为 `null`），前端明确标注二者区别。
- 结果诊断：`source_diagnostics` 逐来源返回 `status`、`fetched`、`hits`、`duration_ms`、`error/429/403/timeout` 状态和失败原因；未配置来源单独列出，不计为零命中。
- 新增筛选/排序：`year_from/year_to`、`doc_type`、`language`、`is_oa`、`has_public_fulltext`、`has_verified_pdf`（触发真实 PDF 检查）、`pdf_version`、`country`、`subject`，以及 `relevance / year / cited_by / free_pdf_first / version_of_record_first` 排序。
- 高级检索 `/api/search/advanced` 保留原有 AND/OR/NOT、条件字段与筛选，并新增 `has_public_fulltext`、`pdf_version`、`country`、`orcid` 筛选和 `free_pdf_first`、`version_of_record_first` 排序；未支持的高级检索 ISSN 精确筛选会明确报错并提示使用综合检索 ISSN 模式。
- 新增 ORCID/ISSN 与证据字段缓存键升级（`search:multi:v3`、`sources:status:v5`），包含全部筛选/排序条件，不同条件不会错误共用缓存。

### 2. 非 DOI 全文发现与机构知识库/作者公开版本

- 新增 `POST /api/fulltext/discover`（`app/services/fulltext/identity_discovery.py`）：
  - 接受 `doi / title / authors / year / journal`。
  - 若直接提供 DOI，或通过多来源标题检索匹配到 DOI，则复用现有 14 来源 DOI 全文发现与真实 PDF 验证流程。
  - 匹配逻辑使用 DOI 优先、DOI 冲突绝不合并、标题标准化 + 作者/年份验证；未确认身份返回 `no_match`，不伪造全文。
  - 未找到 DOI 时，仅对通过身份核验的来源公开 PDF/来源页面执行真实检查；landing-only 明确标 `unverified`，不伪装为可下载 PDF。
- 机构知识库/作者主页：扩展 `repository_sources` 登记信息（国家、机构、检索次数、有效 PDF 数、错误原因）；全文发现继续通过 OpenAIRE/CORE/OpenAlex/DOAJ 等官方聚合源覆盖机构库与作者公开版本；作者主页发现沿用既有 `author_public_profiles`。BASE、SSRN 仍仅提供官方入口，不抓取。

### 3. 全文发现与 PDF 深度验证优化

- 全文聚合器候选上限从 14 提升至 28（`FULLTEXT_MAX_CANDIDATES` 可配），同步真实验证前 20 条（`FULLTEXT_SYNC_VERIFY_LIMIT` 可配，高于 Phase 7 的前 14 条深检窗口）；超过同步窗口的候选保留为 `unchecked/unverified` 并说明原因，不冒充已验证。
- PDF 深度验证保留并扩展：HTTP 状态/重定向、Content-Type、`%PDF-` 文件头、文件大小、EOF/结构检查、危险动作（`/JavaScript`、`/JS`、`/Launch`、`/EmbeddedFile`、`/OpenAction`）、登录/验证码/付费 HTML 页面识别、DOI/标题身份（头部证据，`mismatch` 不通过）、许可限制识别。
- `/api/pdf/verify` 新增明确证据字段：`header_checked`、`eof_checked`、`dangerous_action_found`、`blocked_reason`、`license_category`、`license_category_label`、`is_redistributable`。
- 许可归一化（`app/services/labels.py`）：`cc_by / cc_by_sa / cc_by_nc / cc_by_nd / cc_by_nc_sa / cc_by_nc_nd / cc0 / open_license_other / all_rights_reserved / unknown`；仅对明确允许再分发的许可将 `is_redistributable` 设为 true（目前保守设定 CC BY / CC BY-SA / CC0），不把“可访问”当成“可再分发”。
- 版本识别保持并展示：`version_of_record`、`published_pdf`、`accepted_manuscript`、`preprint`、`unknown`。

### 4. 来源诊断持久化与贡献统计

- 新增 PostgreSQL 表 `source_metric_events`（迁移 `0005_phase8`），每次 DOI 全文发现记录每个来源的 role/status/candidates/matched/verified/duration_ms/error_category/error_message；元数据检索诊断通过同一表以 `role=metadata` 持久化。
- `/api/sources/status` 现读取 PostgreSQL 最近 30 天持久化统计（数据库不可用/无持久化记录时降级到 `stats.jsonl` 并在 `metrics_persistence.source` 说明），新增：
  - `timeout_count`、`rate_limit_count`、`forbidden_count`、`error_count`
  - `average_latency`、`last_error`、`skip_reason`、`last_checked_at`、`last_success_at`、`last_failure_at`
  - `country`、`institution_name`
  - 来源效果排行榜 `source_leaderboard`
  - 元数据来源诊断 `metadata_source_diagnostics`
- 运营线上快照确认 `metrics_persistence.source=postgresql:source_metric_events`，已持久化 14 个全文来源与 13 个元数据来源指标。

### 5. 前端体验

- 保留 PaperFind 品牌与现有页面风格；首页新增 ORCID、ISSN 模式按钮。
- 综合检索结果页新增筛选/排序面板（年份、类型、语言、OA、公开全文版本、已验证 PDF、PDF 版本、国家、学科、5 种排序），筛选真实传入 `/api/search/multi`。
- 结果卡片新增：上游总数 chips、PDF 版本/许可/验证状态徽标；无 DOI 记录提供“查找免费全文”按钮并调用 `/api/fulltext/discover` 展示真实匹配与验证结果。
- `/sources` 数据源诊断表补充超时/429/403 计数展示；移动端通过 CSS 适配（本地/线上 Playwright 均无横向溢出）。

## 三、API 变更摘要

| 接口 | 变更 |
| --- | --- |
| `GET /api/search/multi` | 新增 `orcid/issn` 模式；新增筛选/排序参数；响应新增 `sort/filters/source_totals/source_diagnostics/filter_capabilities/has_more/next_page`；`page_size` 最大 50 |
| `POST /api/search/advanced` | 新增 `has_public_fulltext/pdf_version/country/orcid` 与两种排序；ISSN 精确筛选暂不支持并明确报错 |
| `POST /api/fulltext/discover` | **新增**：非 DOI / 标题匹配全文发现入口 |
| `POST /api/pdf/verify` | 响应新增 `header_checked/eof_checked/dangerous_action_found/blocked_reason/license_category/license_category_label/is_redistributable` |
| `GET /api/sources/status` | 缓存键升级 v5；新增持久化来源指标、429/403/超时统计、来源排行榜、元数据诊断、登记表扩展字段 |
| 既有 `/api/search?doi=`、PDF 预览/下载、作者、引文、个人/共享文献库、用户认证 | 保留，前端及 163 项测试回归通过 |

## 四、数据源与官方接口

| 来源 | 官方接口 | 鉴权/配置 | 本阶段实际状态 |
| --- | --- | --- | --- |
| Crossref | `https://api.crossref.org/works` | `CROSSREF_MAILTO`（可选） | 正常（本地压测偶发 429，已隔离记录） |
| OpenAlex | `https://api.openalex.org/works` | `OPENALEX_MAILTO`；`OPENALEX_API_KEY` 可选 | 元数据正常；全文存档因未配置 Key 显示 `not_configured` |
| Unpaywall | `https://api.unpaywall.org/v2/{doi}` | 必须 `UNPAYWALL_EMAIL`（已配置） | 正常 |
| NCBI PubMed / PMC | E-utilities / PMC ID Converter | `UNPAYWALL_EMAIL` 作为联系邮箱 | 正常；PMC 偶发 429 如实记录 |
| arXiv | `https://export.arxiv.org/api/query` | 无需 Key | 正常（压测偶发 429） |
| Europe PMC | `https://www.ebi.ac.uk/europepmc/webservices/rest/search` | 无需 Key | 全文适配正常；元数据标题检索正常 |
| DOAJ | `https://doaj.org/api/search/articles/` | 无需 Key | 全文与元数据正常 |
| OpenAIRE | `https://api.openaire.eu/search/publications`（JSON） | 无需 Key | 全文与元数据正常；Graph `researchProducts` 405 未使用 |
| Semantic Scholar | `https://api.semanticscholar.org/graph/v1/` | `SEMANTIC_SCHOLAR_API_KEY` 可选（当前未配置） | DOI 全文适配局部可用；元数据匿名请求经常 429，单独记录并隔离，不计成功 |
| HAL | `https://api.archives-ouvertes.fr/search/` | 无需 Key | 当前运行环境请求超时（本地/线上如实记录 timeout） |
| Zenodo | `https://zenodo.org/api/records` | 无需 Key | 本地大批量压测偶发超时（23/200），线上单项可用 |
| Figshare | `https://api.figshare.com/v2/articles/search` | 无需 Key | 当前运行环境 403/401 拒绝访问，如实记录为失败 |
| CORE | `https://api.core.ac.uk/v3/search/works` | 必须 `CORE_API_KEY`（当前未配置） | `not_configured`，跳过且不计零命中；配置后元数据检索接入同一接口 |
| BASE / SSRN | 无稳定公开检索 API | 仅官方入口 | 不自动抓取，仅保留官方检索入口 |
| 机构库 OAI-PMH（如 DSpace@MIT） | 公开 OAI-PMH 入口示例 | 无需 Key | 登记为机构库入口；阶段内主要通过 OpenAIRE/CORE/OpenAlex/DOAJ 聚合覆盖，未新增通用逐站 OAI 抓取器 |

说明：`CORE_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY`、`OPENALEX_API_KEY` 当前未在 Railway 配置；`UNPAYWALL_EMAIL`、`APP_SECRET_KEY`、`DATABASE_URL`、`REDIS_URL` 等既有变量已配置。本阶段未启用任何收费 API 或付费基础设施。

## 五、修改文件清单（`37d5515..2fab7ff`）

### 新增

- `alembic/versions/0005_phase8_discovery.py`
- `app/services/metadata_sources.py`
- `app/services/fulltext/identity_discovery.py`
- `app/static/css/phase8.css`
- `tests/test_phase8.py`
- `tests/phase8_ui_check.py`

### 修改

- `app/config.py`、`app/database.py`、`app/dependencies.py`、`app/routers/api.py`、`app/schemas.py`
- `app/services/advanced_search.py`、`app/services/arxiv.py`、`app/services/crossref.py`、`app/services/discovery_store.py`、`app/services/fulltext/aggregator.py`、`app/services/labels.py`、`app/services/multi_search.py`、`app/services/openalex.py`、`app/services/pdf_service.py`、`app/services/pubmed.py`、`app/services/records.py`、`app/services/repository_discovery.py`、`app/services/search_service.py`
- `app/static/js/main.js`、`app/static/js/sources.js`、`app/templates/base.html`、`app/templates/index.html`
- `tests/test_phase5.py`（Alembic head 断言更新为 `0005_phase8`）、`tests/test_phase6.py`（同上）

### 临时文件（备份后已删除）

- `app/routers/ops_backup.py`（仅在 `37d5515` 临时存在，用于受控只读导出生产库备份；`2fab7ff` 已删除），`app/main.py` 的临时挂载已还原。

## 六、全文匹配、版本、许可和 PDF 验证规则

1. **论文身份匹配优先级**：DOI 完全匹配 > PMID/arXiv ID 匹配 > 标题标准化精确匹配（作者/年份佐证）> 标题高相似度 + 作者/年份验证。不同 DOI 绝不合并；未确认身份保持 `unverified/possible`，不伪造全文。
2. **去重**：全文候选按 canonical URL（pdf/landing）合并并提升最佳版本来源；论文级多来源结果按 DOI/PMID/arXiv/标准化标题谨慎合并；多来源共同发现不会重复计为多篇论文。
3. **版本类型**：`version_of_record`（正式出版版）、`published_pdf`（出版社正式 PDF）、`accepted_manuscript`（作者接收稿）、`preprint`（预印本）、`unknown`；同一论文的多个版本保留独立文件记录。
4. **许可**：原始许可文本 + 归一化类别 + 保守 `is_redistributable`；未知许可/保留所有权利不标记可再分发。
5. **PDF 验证状态**：`verified / unverified / blocked / invalid / mismatch / unavailable / restricted`；必须通过 HTTP 状态 + `%PDF-` 文件头 + 结构/EOF + 非危险动作 + 非登录/付费页 + 身份/许可检查才可标 `verified`；HTTP 200 或 Content-Type=application/pdf 单独不能判定成功。
6. **合规边界**：不绕过付费墙、登录、验证码或访问控制，不盗用 Cookie/机构账号，不抓取受权限保护内容；未验证/无许可文件只展示来源入口，不伪造下载链接。

## 七、测试数据与产物

本阶段交付的测试产物：

- `phase8_papers_200.json`：200 篇真实分层数据集（OpenAlex 真实元数据，8 类：40/40/30/30/20/20/10/10）。
- `phase8_local_results.json`：本地真实 API 200 篇全文发现基准合并结果（含初次高并发超时与低并发重试披露）。
- `phase8_metadata_results.json`：本地真实 API 200 篇标题检索元数据覆盖基准结果。
- `phase8_online_results.json`、`phase8_online_sources_status.json`、`phase8_online_sources_status_after.json`、`phase8_online_multi_results.json`、`phase8_online_identity_discovery.json`、`phase8_online_pdf_verify.json`、`phase8_online_ui_results.json`、`phase8_local_ui_results.json`：本地/线上分开的真实测试证据。
- `phase8_source_performance.json`：来源贡献与诊断汇总。
- `phase8_evidence/`：本地/线上 Playwright 截图。
- `phase8_test_report.md`、`phase8_deployment_report.md`：详细测试与部署记录。

## 八、未完成事项与已知限制（如实披露）

1. **API Key 未配置**：`CORE_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY`、`OPENALEX_API_KEY` 尚未由用户在 Railway 配置。CORE 与 OpenAlex 全文存档保持 `not_configured`；Semantic Scholar 匿名访问大量 429，本阶段没有把未配置来源显示为正常或零命中。
2. **高级检索未接入全部新元数据来源**：`/api/search/advanced` 的候选来源仍为 Crossref/OpenAlex/PubMed/arXiv；新增来源已接入 `/api/search/multi`。
3. **本地大批量压测并发超时**：初次 200 篇在并发 18/65 秒等待下 134 篇客户端等待超时；已在并发 8/120 秒下重跑，失败记录全部恢复元数据（134/134），最终统计使用重跑恢复后的记录并在 `phase8_local_results.json` 保留 `initial_run_summary` 与 `retry_summary` 供审计。
4. **线上 200 篇未全量执行**：线上公开实例限流 20 次/分钟/IP；线上执行的是 5 篇分层真实 API 样本 + 5 种元数据模式 + 高级检索 + 非 DOI 全文发现 + PDF 深度验证 + Playwright 浏览器测试（与本地 200 篇分开记录）。线上全量 200 篇未执行，不将本地结果冒充线上结果。
5. **来源环境问题**：当前网络环境 HAL 请求超时、Figshare 返回 403/401、Zenodo 压测偶发超时、Semantic Scholar 匿名 429、Crossref/arXiv 高并发偶发 429；均按来源隔离并如实统计，未用模拟成功填充。
6. **全文适配器净新增**：Phase 8 没有在既有 14 个 DOI 全文适配器之外新增 DOI 全文适配器（CORE/OpenAIRE/Europe PMC/DOAJ/Semantic Scholar 等在 Phase 7 已有 DOI 适配器）；本阶段主要新增它们的**元数据检索能力**、非 DOI 身份发现、验证深度（前 20/候选 28）、许可归一化、持久化诊断和前端筛选展示。因此“新全文适配器净增 PDF”为 0，不能虚报为新增来源贡献。
7. **高级抓取限制**：未实现 BASE/SSRN 自动抓取、通用机构库 OAI-PMH 逐库抓取；未引入付费 API 或新付费基础设施；PDF 身份核验仍以 PDF 头部证据 + 来源匹配为主（保守标记 `unverified`），非全文 OCR/语义比对。
8. **离线/降级**：数据库或 Redis 不可用时允许降级（持久化指标回退 JSONL/统计为空），不会阻断检索；持久化指标聚合窗口为最近 30 天。

## 九、回滚方案

1. 代码回滚：`git revert 2fab7ff 0b8335d` 或部署备份标签 `backup-before-phase8`（`951a463`）对应提交；不要删除历史分支/标签。
2. 数据库：`0005_phase8` 仅新增表/字段，不删除旧数据；如需回滚结构可执行 `alembic downgrade 0004_phase7`（仅移除新增 `source_metric_events` 与 `repository_sources` 新增字段，不影响旧表用户数据）；生产备份文件 `data/backups/production_pre_phase8_20261221-104608.json.gz` 可作为灾难恢复依据。
3. Railway：在 Railway 项目中重新部署 `951a463` 或前一个成功 Deployment `e2621055-d7ed-40bc-8727-6d2b51685d80`。