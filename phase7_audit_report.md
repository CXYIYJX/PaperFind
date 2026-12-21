# PaperFind 第七阶段「全球论文免费全文深度发现系统」现有全文引擎审计报告

- 审计时间：2026-12-21（UTC+8）
- 基线版本：`e54a492`（第六阶段完成版，`main`）
- 线上地址：<https://paperfind-production.up.railway.app>
- Git 备份：分支与标签 `backup-before-phase7` 均指向 `e54a492`
- 生产数据库备份：`data/backups/production_pre_phase7_20261221-051834.json.gz`（154,682 字节，SHA-256 `c8a8c24cf4656b7a4a7fd89863e8d6ba180d2c0dafe2354647a919d613c888e9`，38 张表；使用临时受控只读接口导出并校验响应头 SHA-256，备份后接口已从代码移除，将在下一次部署后线上返回 404）
- 审计方式：逐文件阅读 `app/services/search_service.py`、`app/services/fulltext/*`、`app/services/pdf_service.py`、`app/services/advanced_search.py`、`app/services/fulltext_check.py`、`app/services/access_assistant.py`、`app/routers/api.py`、`app/schemas.py`、`app/database.py`、`app/config.py`、`app/main.js` 并核对 Railway 变量名与线上运行状态；本报告阶段未修改任何业务逻辑。

---

## 一、当前已接入的数据源与真实状态

| 来源 | 代码是否接入 | 当前使用方式 | 线上配置/真实状态 | 审计结论 |
| --- | --- | --- | --- | --- |
| Crossref | 是 | 元数据（标题/作者/期刊/年份），`/api/search` 与多方式/高级检索 | 无需 Key，已真实工作 | 正常 |
| OpenAlex | 是 | 元数据 + OA 位置（`OpenAlexSource`）+ 全文存档（`OpenAlexContentSource`，按次计费） | `OPENALEX_API_KEY` 未配置，全文存档被跳过（`skipped`，不冒充零命中） | 元数据正常；全文存档未启用 |
| Unpaywall | 是 | DOI → OA 位置（`UnpaywallSource`），支持 `best_oa_location` 与 `oa_locations` | 线上已配置 `UNPAYWALL_EMAIL` | 正常 |
| NCBI PubMed / PMC | 是 | PubMed E-utilities 元数据；PMC 全文链接 | 无需 Key | 正常 |
| Europe PMC | 是 | REST search，按 DOI 查 `fullTextUrlList` 中 OA PDF | 无需 Key | 正常 |
| DOAJ | 是 | 按 DOI 查期刊文章 OA 链接 | 无需 Key | 正常 |
| CORE | 是（`core_source.py`） | 按 `doi:"..."` 查 CORE v3，读 `downloadUrl`/`sourceFulltextUrls`/`links` | **线上未配置 `CORE_API_KEY`**，状态为 `skipped` | 代码已接入但当前无法真实返回 CORE 结果；必须如实显示“未配置” |
| arXiv | 是（`arxiv_source.py`） | arXiv DOI 精确 ID 查询，或标题 `ti:` 查询（最多 5 条并做标题包含匹配） | 无需 Key；进程内 0.1s 间隔锁 | 可用；标题匹配规则过宽（`target in entry` 双向包含），存在误匹配风险 |
| bioRxiv / medRxiv | 是（`biorxiv_source.py`） | 仅 `10.1101/*` DOI 查询 details API，构造 `.full.pdf` | 无需 Key | 可用；仅覆盖 bioRxiv 托管 DOI |
| OpenAIRE | **否** | 无 | — | 待新增 |
| Semantic Scholar | **否** | 无 | — | 待新增（可选 `S2_API_KEY`，未配置时遵守公开限流） |
| BASE | **否** | 无 | — | BASE 官方学术搜索不提供开放公开 API，需要机构申请/白名单；不得绕过抓取，只能提供官方检索入口与说明 |
| Zenodo / Figshare / OSF / HAL / SSRN | **否** | 无 | — | 待评估并接入有稳定公开 API 的来源（优先 Zenodo、HAL、Figshare）；SSRN 无稳定公开 API，仅给官方入口 |
| 机构知识库（专门模块） | **部分**（仅通过 OpenAlex/Unpaywall/CORE/DOAJ 间接覆盖） | 无独立 OAI-PMH/机构知识库检索模块、无 `repository_sources` 表 | — | 待新增机构知识库检索模块与诊断 |
| 作者主页/自存档 | **否** | 无 | — | 待新增 ORCID/OpenAlex 线索与受控公开页面发现 |

### Railway 环境变量核对（只列名称）

- 线上已有：`APP_ENV`、`APP_SECRET_KEY`、`DATABASE_URL`、`REDIS_URL`、`UNPAYWALL_EMAIL`、`SESSION_COOKIE_SECURE`、限流/连接池参数、`BOOTSTRAP_SUPER_ADMIN_*`。
- **未配置**：`CORE_API_KEY`、`OPENALEX_API_KEY`、`AI_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY`（待新增）、`OPENAIRE_EMAIL`/联系邮箱可选、`UNPAYWALL_EMAIL` 可复用作为 polite pool 邮箱。
- 线上 `/api/system/status`（审计时）：PostgreSQL `connected=true`、迁移版本 `0003_phase6`；Redis `connected=true`、`backend=redis`；全文提取 worker 运行中；AI 为 `extractive_fallback`（未配置 `AI_API_KEY`）。

---

## 二、当前全文发现流程（现状）

1. `SearchService.search(doi)` 并发调用 Crossref、OpenAlex、Unpaywall 获取元数据与 OA 位置。
2. 组装 `FullTextSource` 列表：`OpenAlexSource`、`OpenAlexContentSource(enabled=bool(openalex_api_key))`、`UnpaywallSource`、`EuropePmcSource`、`PmcSource`、`DoajSource`、`CoreSource(api_key)`、`ArxivSource(title=...)`、`BiorxivSource`。
3. `FullTextAggregator.search()` 并发 `collect()`，每个来源有进程内 TTL 缓存（默认 300s）；异常隔离为 `SourceStatus(status=error/timeout)`；`skipped` 不当作零命中。
4. `_deduplicate()` 按 `RawLocation` 的规范化 `pdf_url`/`landing_page_url` 精确 key 合并（同一 URL 只留一条，按 `_raw_score` 优先保留并补全字段）；**按 URL 去重，不按论文 ID/版本语义合并**。
5. 仅取去重后前 `max_candidates=10` 条候选；并发 6 检查；单候选 6s 超时；`PdfService.check_pdf()` 发 `Range: bytes=0-2047` 请求；失败时尝试从 landing page 解析最多 3 个 PDF 链接再检查。
6. 生成 `PdfSource`（含 provider、host、version、license、check_status、direct_access、last_checked_at 等），`version_groups` 按 `publishedVersion / acceptedVersion / submittedVersion / unknown` 聚合数量与来源；结果写入 `data/stats.jsonl` 和 Redis（DOI 结果 TTL 7 天）。
7. `/api/search` 返回 `SearchResponse`；`/api/fulltext/check` 支持强制刷新并输出 A–E 状态；`/api/sources/status` 由 `AdvancedSearchService.source_status()` 输出元数据来源与全文来源诊断（基于历史统计）。

### 已实现的优点

- 已有统一 `RawLocation` 内部模型和聚合器/来源插件结构，扩展新来源成本可控。
- 并发、超时、异常隔离、内存/Redis 双缓存、来源跳过语义、A–E 状态、SSRF 基础防护（仅公网 HTTP(S)、DNS 校验）、`%PDF-` 检查、登录/付费 HTML 识别、PDF 代理签名均已有基础。
- 版本标签与 `version_groups` 已能初步区分正式版/作者接受稿/预印本/未知。

---

## 三、逐项差距（相对第七阶段任务书）

### 1. 统一全文数据结构与版本模型

| 任务书要求 | 现状 | 差距 |
| --- | --- | --- |
| `paper_id`、`source_name`、`source_url`、`pdf_url`、`version_type`、`license`、`is_open_access`、`is_downloadable`、`is_verified_pdf`、`verification_status`、`last_checked_at` | `RawLocation`/`PdfSource` 只有部分字段；无 `paper_id`、`source_url` 语义分离、`is_downloadable`、`verification_status`（用 `check_status`）、无禁发期/embargo | 需扩展统一模型并映射到 API，新增持久化表 |
| 版本类型：Preprint / Accepted Manuscript / Version of Record / Published PDF / Unknown Version | 仅 OpenAlex 三值 + unknown；标签“出版社正式版/作者接受稿/预印本/其他公开版本” | 需增加 `published_pdf` 区分正式出版版与出版社 PDF，增加版本识别依据 `version_evidence`，合并 `publishedVersion`→Version of Record 语义映射 |
| 同一论文多版本合并到同一详情页 | 前端只有 `version_groups` 聚合统计；候选仍平铺；无数据库版本表 | 需新增 `paper_versions`、`paper_version_files`、`paper_fulltext_sources`，API 返回 discovery 汇总与版本列表 |
| 论文匹配规则（DOI > PMID/arXiv > 标题精确 > 标题相似+作者年份期刊辅助；不同 DOI 不合并） | 去重仅按 URL；arXiv 标题包含匹配过宽；预印本无 DOI 时无结构化依据 | 需实现 `matching.py`：标准化标题、DOI 严格匹配、标题+作者/年份/期刊验证、匹配依据字段，禁止不同 DOI 合并 |

### 2. 数据源

- **缺失**：OpenAIRE、Semantic Scholar、BASE（需评估，无公开 API 时只给官方入口）、Zenodo、Figshare、HAL、OSF、SSRN（无公开 API，仅入口）、独立机构知识库检索、作者主页/自存档发现。
- **CORE**：代码存在但线上 Key 缺失，当前真实贡献为 0，来源状态为 `skipped`；诊断页需明确显示“未配置”而不是正常。
- **OpenAlex 全文存档**：同样因 `OPENALEX_API_KEY` 未配置而跳过。
- **arXiv**：仅标题匹配且无作者/年份核验，误匹配风险高；需要收紧并保留匹配依据。
- **biorxiv/medRxiv**：只匹配 `10.1101/*`，不能通过标题找预印本。
- **机构知识库**：没有 `repository_sources` 表、没有 OAI-PMH/OAI 列表、没有机构名/原始记录地址/版本/许可/验证状态的结构化结果；OpenAlex/Unpaywall/CORE 只是间接覆盖。
- **作者主页**：没有 ORCID/OpenAlex ID → 公开主页/机构主页/实验室主页发现，也没有受控页面核验逻辑。

### 3. PDF 深度验证

现状 `PdfService.check_pdf()` 只检查：
- 重定向前 5 跳 + SSRF 公网校验；
- HTTP 401/403→`blocked`、404/410→`unreachable`、429→`blocked`、其他非 200/206→`unreachable`；
- 读取前 2048 字节；Content-Type/HTML 关键字识别登录/订阅页；`%PDF-` 位于前 1024 字节即判 `verified_pdf`。

**缺失**：
- 文件大小、空文件、尾部 `%%EOF`、PyMuPDF 结构解析/损坏/加密/0 页检查；
- 相对目标论文的 DOI/标题/作者身份匹配（现在无法产出 `mismatch`）；
- `unverified` / `blocked` / `invalid` / `mismatch` / `unavailable` / `restricted` 语义统一（现有状态为 `verified_pdf/landing_page_only/not_pdf/blocked/unreachable/timeout/unchecked`，需映射兼容）；
- 许可证访问限制（`restricted`）标识；
- 验证历史持久化 `fulltext_verification_records`；
- 对无法下载的 PDF 仅展示原始来源链接但不得标记已验证（现有部分做到，但需要记录级保障）。

### 4. 来源评分与排序

- 现状 `_raw_score()` 给 provider 固定分 + `is_best` + host_type + version + pdf_url；**不是**任务书要求的按“已验证正式版 > 已验证接收稿 > 已验证预印本 > 未验证直链 > 仅元数据/网页”的统一排序；provider 固定分可能压过验证状态。
- 需重写评分：先按可访问/验证/版本/许可/身份匹配/来源官方性/稳定性/是否需登录排序，provider 名称仅作极小 tie-breaker；每条结果必须展示来源。

### 5. 获取助手

- 现状 `access_assistant.py` 只生成科研通入口与复制文本（标题/作者/期刊/年份/DOI/出版商链接）。
- 缺失：联系作者英文邮件模板（复制、不自动发送）、图书馆文献传递资料与官方入口（高校图书馆/CALIS/BALIS）、出版社原文页面与付费状态明确提示、机构订阅访问指引、作者主页/联系入口；前端缺少“联系作者/图书馆文献传递/查看作者主页/重新搜索全文/搜索其他版本/添加到个人文献库”等操作整合。

### 6. 前端

- 现有结果页（`app/static/js/main.js`）展示 `pdf_sources` 与 `version_groups`，有下载/预览/科研通复制；但缺少：
  - 全文发现汇总：已发现版本数、已验证 PDF 数、可访问全文来源数、受限来源数、最近更新时间；
  - 版本卡片字段：验证状态（新语义）、许可证、访问限制、版本识别依据、原始页面链接、作者主页；
  - 按钮：重新搜索全文、搜索其他版本、查看作者主页、联系作者、图书馆文献传递、添加到个人文献库；
  - 新来源诊断展示；
  - 收藏/笔记对未登录用户的引导（既有 `/library` 有登录门，需保持用户隔离）。
- 第六阶段私人协作功能（邀请码、管理员、私有 PDF、共享审核）与公开全文发现结果尚未在 UI 上显式区分“公开来源元数据”与“个人/共享文件”。

### 7. 数据源诊断页面 `/api/sources/status`

- 现状 `AdvancedSearchService.source_status()` 返回 `SourceDiagnostic`（provider、label、role、enabled、configured、status、message、fetched、matched、hits、attempts、errors、average_duration_ms、duration_ms、skip_reason 等），全文来源列表含历史尝试/错误/平均耗时和 `skipped`。
- 缺失任务书要求：API Key 是否配置的逐来源显式字段、候选数量（candidates）与验证 PDF 数（verified_pdf_count）、最近成功时间、最近失败时间、响应状态细分（未配置/已配置未测试/正常/请求失败/访问受限/暂时不可用）、机构知识库与作者主页发现诊断；当前诊断页不是专门页面（仅 API，前端没有独立诊断展示）。

### 8. 数据库与迁移

现有 38 张表（含 `papers`、`authors`、`paper_authors`、`user_*`、`pdf_blobs`、`shared_*`、`admin_audit_logs` 等）。

**全部缺失**（任务书建议的 7 张表）：
- `paper_fulltext_sources`
- `paper_versions`
- `paper_version_files`
- `fulltext_verification_records`
- `repository_sources`
- `repository_search_logs`
- `author_public_profiles`

现有迁移版本链：`0001_phase4` → `0002_phase5` → `0003_phase6`；需新增 `0004_phase7_discovery.py`，不得清空用户/收藏/笔记/论文数据。

### 9. 测试与统计

- 现有 `tests`：阶段 1–6 共 149 项通过；无 100 篇真实论文数据集，无全文发现成功率/验证成功率/来源贡献/重复率/新增命中统计，无本地/真实 API/线上分层测试。
- 现有 `data/stats.jsonl` 仅记录旧字段（`source_verified_hits` 等），无版本覆盖、验证状态分布、来源耗时分层统计。

---

## 四、第七阶段分阶段实施计划（审计后执行）

| 阶段 | 内容 | 主要文件（计划） | 验收 |
| --- | --- | --- | --- |
| S0 审计与备份 | 本报告、Git 标签、生产库逻辑备份、记录线上 commit/Redis/env | `phase7_audit_report.md`、`data/backups/*` | 备份 SHA 校验一致；临时接口移除 |
| S1 统一模型与去重 | 扩展 `RawLocation`/`PdfSource`/`SearchResponse`；新增匹配与版本识别模块；统一 discovery 字段；兼容旧 API 字段 | `app/services/fulltext/base.py`、`matching.py`、`aggregator.py`、`schemas.py`、`labels.py` | 单元测试：同 URL 去重、不同 DOI 不合并、标题+作者年份核验、版本映射 |
| S2 新增来源 | OpenAIRE、Semantic Scholar、HAL、Zenodo、Figshare（官方公开 API；BASE/SSRN 仅官方入口说明）；集成到 `SearchService`；CORE Key 状态透明 | `app/services/fulltext/{openaire_source,semantic_scholar_source,hal_source,zenodo_source,figshare_source}.py`、`search_service.py`、`config.py`、`.env.example` | 真实 API 冒烟（无 Key 来源）；单元测试错误隔离/跳过语义；新来源诊断 |
| S3 机构知识库与作者主页 | 机构知识库检索模块（OpenAlex 机构/仓储线索 + 官方 API/OAI-PMH 入口登记）、作者公开主页发现（OpenAlex/ORCID 线索 + 受控公开页核验）、`repository_sources`/`repository_search_logs`/`author_public_profiles` | 新服务 `repository_discovery.py`、`author_profile_discovery.py`、迁移、API | 单元测试；真实 API 有限查询；禁止绕过访问控制 |
| S4 版本列表与深度 PDF 验证 | 扩展 `PdfService`：大小/空文件/EOF/结构解析/身份匹配/状态语义；验证记录表；版本列表 API 与聚合 | `pdf_service.py`、`fulltext_verification.py`、`schemas.py`、`aggregator.py`、迁移 | 单元测试：HTML 登录页、损坏 PDF、空文件、mismatch、restricted；真实 PDF 验证 |
| S5 获取助手与统计/诊断 | 作者邮件模板、图书馆传递资料（CALIS/BALIS/高校图书馆）、出版社链接；`/api/sources/status` 扩展字段；`/api/fulltext/discover` 等；统计 | `access_assistant.py`、`advanced_search.py`、`api.py`、诊断页面/JS | API 测试、诊断字段测试 |
| S6 前端整合 | 结果页全文发现汇总、版本卡片、重新搜索/其他版本/作者主页/联系作者/图书馆/收藏按钮；诊断展示；保持第六阶段功能 | `main.js`、模板/CSS、新增诊断页 | Playwright 本地/线上截图；无控制台错误 |
| S7 100 篇专项测试 | 构建 100 篇真实 DOI 数据集（5 类×20），本地自动化 + 本地真实 API + 线上真实测试分层；输出 JSON/报告 | `tests/phase7_*.py`、`data/*`、报告 | 真实统计，不把候选/重复计为成功；每项记录证据 |
| S8 部署与交付 | 本地全量测试、Git 推送、Railway 迁移、线上验证、交付报告与回滚说明 | `phase7_test_report.md`、截图/JSON | `/health`、`/api/system/status`、线上回归 |

---

## 五、审计结论与风险清单

1. **已有基础可复用**：统一 `RawLocation`、聚合器、PDF 检查、缓存、诊断骨架、来源跳过语义、A–E 状态与前端版本卡片都可扩展，不需要重写。
2. **本阶段最大真实增量空间**：新增 OpenAIRE、Semantic Scholar、HAL、Zenodo、Figshare 等来源 + 深度 PDF 身份/结构验证 + 更严谨去重与版本识别；仅新增来源名称而不验证 PDF 不应计入成功。
3. **外部约束（如实风险）**：
   - `CORE_API_KEY`、`OPENALEX_API_KEY` 线上未配置，CORE/OpenAlex 存档将保持“未配置”并跳过；除非用户在 Railway 配置 Key，否则不能声称 CORE 命中。
   - BASE 无开放公开 API（需申请/白名单），不抓取；只提供官方入口和说明。
   - SSRN、部分高校机构库无公开 API 或禁止自动抓取，只能提供官方入口或使用公开 OAI-PMH（若可用），不得绕过。
   - Semantic Scholar 无 Key 时共享池限流严格（约 1 req/s，可能 429）；OpenAIRE 公开 API 需控制频率；需逐来源限速/超时/失败隔离。
   - 20 篇中文论文在 OpenAlex/Crossref/Unpaywall 覆盖通常偏低，真实测试可能命中率较低，须如实报告，不伪造结果。
   - 100 篇真实 API 测试耗时较长，需并发/缓存与合理筛选，测试脚本不得用 Mock 结果冒充真实线上结果。
4. **迁移风险低**：只新增表/列与索引，不修改既有用户、收藏、笔记、共享表结构；Alembic 0004 可重复执行。
5. **回滚**：代码回退至 `backup-before-phase7`；数据库执行 `alembic downgrade 0003_phase6` 仅移除 0004 新增表（先确认无生产数据依赖）；完整逻辑备份文件与元数据见 `data/backups/production_pre_phase7_backup_meta.json`。

下一步将按 S1 → S8 顺序增量实施，每阶段先测试再提交 Git。