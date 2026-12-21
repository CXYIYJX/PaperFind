# PaperFind 第七阶段「全球论文免费全文深度发现系统」实施与测试报告

- 报告时间：2026-12-21（UTC+8）
- 线上地址：<https://paperfind-production.up.railway.app>
- GitHub：<https://github.com/CXYIYJX/PaperFind>
- 基线版本：`e54a492`（第六阶段完成版，备份分支/标签 `backup-before-phase7`）
- 功能最终提交：`1bb23c7`（功能主体 `091898b` + 前端/诊断/缓存优化 `fabaa8e` + 诊断统计修正 `1c6f52e` + 诊断缓存键 `1bb23c7`）；报告与测试证据提交：`12e93f6`
- Railway 最新部署（含本报告）：`36e574d8`（提交 `12e93f6`），状态 `SUCCESS`；功能部署 `f37ace0b-19bf-4ca7-a066-d038c93f3925`（`1bb23c7`）此前同样 `SUCCESS`；`/api/system/status` 返回迁移 `0004_phase7`，PostgreSQL `connected=true`，Redis `connected=true`
- 重要说明：本报告所有数字均来自实际命令输出；本地 Mock 自动化测试、本地真实 API 100 篇测试、线上真实 API 抽样测试与浏览器测试分开记录，未混用。

---

## 一、原有全文引擎审计结论（摘要）

完整审计报告见 `phase7_audit_report.md`（随 `091898b` 提交）。审计时确认：

| 项目 | 审计前状态 |
| --- | --- |
| 已有来源 | OpenAlex、OpenAlexContent（需 Key）、Unpaywall、Europe PMC、PMC、DOAJ、CORE（需 Key，线上未配置 → skipped）、arXiv、bioRxiv/medRxiv |
| 缺失来源 | OpenAIRE、Semantic Scholar、BASE、Zenodo、Figshare、HAL、OSF、SSRN、独立机构知识库检索、作者主页发现 |
| 统一模型 | 仅有 `RawLocation` 基础字段，缺 `paper_id/source_url/version_type/license/identity_status/verification_status` 等 |
| 版本模型 | 仅 publishedVersion/acceptedVersion/submittedVersion/unknown；无 `published_pdf`、无版本依据、无版本文件表 |
| PDF 验证 | `Range: bytes=0-2047` 检查 `%PDF-`，未检查 EOF/结构/危险动作/身份匹配/许可证限制 |
| 诊断 | `/api/sources/status` 无 API Key 配置状态、最近成功/失败、验证数、候选数；未配置来源可能被误解为零命中 |
| 数据表 | 缺 `paper_fulltext_sources`、`paper_versions`、`paper_version_files`、`fulltext_verification_records`、`repository_sources`、`repository_search_logs`、`author_public_profiles` |
| 测试数据 | 无 100 篇真实分层数据集 |

---

## 二、新增数据源与官方接口

| 来源 | 接入方式（真实官方 API） | Key/认证 | 说明 |
| --- | --- | --- | --- |
| OpenAIRE | `GET https://api.openaire.eu/search/publications?doi=<doi>&format=json&size=5` | 无需 Key | 解析 `response.results.result[].metadata["oaf:entity"]["oaf:result"]` 及 `children.instance`（URL/webresource/hostedby/accessright/dateofacceptance），提取机构、仓库、版本线索 |
| Semantic Scholar | `GET https://api.semanticscholar.org/graph/v1/paper/DOI:<doi>?fields=...` | 可选 `SEMANTIC_SCHOLAR_API_KEY`（通过 `x-api-key` 头） | 无 Key 时遵守公开限流（进程内约 1.1 秒/请求）；解析 openAccessPdf、externalIds、publicationDate |
| HAL | `GET https://api.archives-ouvertes.fr/search/?q=doi:"..."` | 无需 Key | 法国国家开放仓储官方 Solr API；本地网络连接超时，线上服务器可响应 |
| Zenodo | `GET https://zenodo.org/api/records?q=doi:"..."` | 无需 Key | 读取文件列表与 `links.self`/`links.pdf`（如存在） |
| Figshare | `POST https://api.figshare.com/v2/articles/search` + `GET /v2/articles/{id}` + `/files` | 无需 Key | 本地网络返回 HTTP 403，线上服务器可响应；失败按来源隔离 |
| BASE | 仅登记官方检索入口 | 无开放公开 API | 不抓取，不绕过访问限制；`source_type=manual` |
| SSRN | 仅登记官方入口 | 无稳定公开 API | 不抓取；`source_type=manual` |
| DSpace@MIT（OAI-PMH 示例） | 登记官方 OAI-PMH 入口 | 公开协议 | 作为机构知识库接入示例登记；本阶段未做全量机构抓取 |
| CORE | 已有 `core_source.py`，需要 `CORE_API_KEY` | **线上未配置** | 诊断明确显示 `not_configured / 未配置`；跳过次数单独记录，不计零命中 |
| OpenAlexContent | 需要 `OPENALEX_API_KEY` | **线上未配置** | 同上，明确跳过 |

其它来源继续保留并优化：Crossref、OpenAlex、Unpaywall、Europe PMC、PMC、DOAJ、arXiv、bioRxiv/medRxiv。

---

## 三、新增/修改文件清单

### 3.1 后端与数据库（`091898b`）

新增：
- `alembic/versions/0004_phase7_discovery.py`
- `app/services/fulltext/matching.py`
- `app/services/fulltext/openaire_source.py`
- `app/services/fulltext/semantic_scholar_source.py`
- `app/services/fulltext/hal_source.py`
- `app/services/fulltext/zenodo_source.py`
- `app/services/fulltext/figshare_source.py`
- `app/services/author_profile.py`
- `app/services/discovery_store.py`
- `app/services/repository_discovery.py`
- `phase7_audit_report.md`
- `tests/test_phase7.py`

修改：
- `app/config.py`、`app/database.py`、`app/dependencies.py`、`app/schemas.py`、`app/main.py`
- `app/routers/api.py`
- `app/services/search_service.py`
- `app/services/fulltext/base.py`、`aggregator.py`
- `app/services/http_client.py`
- `app/services/labels.py`
- `app/services/pdf_service.py`
- `app/services/access_assistant.py`
- `tests/test_phase5.py`、`tests/test_phase6.py`、`.env.example`

### 3.2 后续提交（`fabaa8e`、`1c6f52e`、`1bb23c7`）

新增：
- `app/static/css/phase7.css`
- `app/templates/sources.html`
- `app/static/js/sources.js`
- `tests/phase7_ui_check.py`
- `phase7_papers_100.json`
- `phase7_evidence/`（本地与线上各 5 张截图）
- `phase7_local_ui_results.json`、`phase7_online_ui_results.json`

修改：
- `app/static/js/main.js`（全文发现概览、操作按钮、版本卡片、作者主页、获取助手邮件/图书馆/出版社入口）
- `app/templates/base.html`（引入 `phase7.css`，新增 mail/library 图标）
- `app/routers/pages.py`（新增 `/sources` 页面路由）
- `app/routers/api.py`（`/api/sources/status` 缓存 key 升级至 `sources:status:v3`）
- `app/services/search_service.py`（DOI 结果缓存 key 升级 `search:doi:v3:`）
- `app/services/author_profile.py`（过滤 twitter/x/facebook/linkedin/instagram/youtube/weibo/github，仅保留机构/学术主页）
- `app/services/fulltext/{openaire,semantic_scholar,hal,zenodo,figshare}_source.py`（`retries=0` + 来源级超时 4.5–6s，避免超时翻倍）
- `app/services/http_client.py`（`get/post` 支持可选 `timeout`）
- `app/services/repository_discovery.py`（跳过不计 attempts/verified；未配置不显示正常）
- `tests/test_phase7.py`（新增作者主页过滤测试）

### 3.3 新增 API 与页面

| 路径 | 说明 |
| --- | --- |
| `GET /sources` | 数据源诊断页面（表格展示 16 个来源 + 16 个登记仓库/入口） |
| `GET /api/sources/status` | 扩展 `fulltext_diagnostics`、`repository_sources`、`discovery_store` |
| `POST /api/pdf/verify` | 单 URL 深度 PDF 验证 |
| `GET /api/fulltext/discovery/{doi:path}` | 查询已持久化的全文发现结果 |
| `GET /api/fulltext/stored/{doi:path}` | 查询存储的统一全文来源记录 |
| `GET /api/repository/sources` | 机构知识库/开放来源登记列表（数据库记录 + registry） |

---

## 四、数据库迁移、统一模型与版本识别

- 迁移文件：`alembic/versions/0004_phase7_discovery.py`，只做增量建表/索引（`checkfirst`），不删除旧表旧数据；部署后 `/api/system/status` 迁移版本为 `0004_phase7`。
- 新增 7 张表：`paper_fulltext_sources`、`paper_versions`、`paper_version_files`、`fulltext_verification_records`、`repository_sources`、`repository_search_logs`、`author_public_profiles`，SQLAlchemy `Base.metadata` 共 44 张表。
- 统一来源模型：`PdfSource` / `FulltextVersionFile` 包含 `paper_id`、`source_name`、`source_url`、`pdf_url`、`version_type`、`license`、`is_open_access`、`is_downloadable`、`is_verified_pdf`、`verification_status`、`identity_status`、`version_evidence`、`embargo`、`access_restriction`、`repository_name`、`institution_name`、`last_checked_at` 等字段。
- 论文匹配（`matching.py`）：DOI 标准化精确匹配优先级最高；不同 DOI 一律 `mismatch`，禁止合并；无 DOI 时按标准化标题相似度 + 作者重合 + 年份/期刊辅助验证，保留匹配依据；标题标准化处理大小写、标点、空白。
- 版本识别：`version_of_record`（出版社正式版）、`published_pdf`、`accepted_manuscript`（作者接收稿）、`preprint`（预印本）、`unknown`；结合 OpenAlex/Unpaywall/OpenAIRE/HAL/Zenodo/Figshare 的版本字段及 URL/host 线索，不把接收稿标成正式出版版。
- 去重：按规范化 URL/DOI/来源合并相同文件；同一论文多个不同版本保留在 `versions[]` 分组中，不丢失来源。候选上限从 10 提升至 14，仍保留上限（避免无限抓取）。
- 前端结果新增：全文发现概览（版本数、已验证 PDF、可访问/受限来源、未验证、失败）、版本卡片（来源/版本/验证状态/许可证/原页面/预览下载）、操作按钮（重新搜索全文、搜索其他版本、查看作者主页、联系作者、图书馆文献传递、添加到个人文献库）。

---

## 五、PDF 深度验证规则

`app/services/pdf_service.py` 升级后的验证状态：

| 状态 | 含义 |
| --- | --- |
| `verified` | HTTP 成功、Content-Type/文件头/结构/EOF 检查通过，未命中危险动作，身份未冲突 |
| `unverified` | 尚未验证或证据不足（**不计为成功**） |
| `blocked` | 返回登录页、验证码、反爬/访问受限 HTML |
| `invalid` | 非 PDF、损坏、空文件、缺结构标记、危险 PDF 动作（`/JavaScript`、`/JS`、`/Launch`、`/EmbeddedFile`、`/OpenAction`）等 |
| `mismatch` | PDF 文件头出现与目标不同的 DOI 或身份冲突 |
| `unavailable` | 超时、HTTP 错误、链接失效 |
| `restricted` | 明确“all rights reserved/禁止传播”等访问/许可限制（不显示可下载） |

验证同时检查：HTTP 状态/重定向、Content-Type、`%PDF-` 文件头、文件大小/空文件、EOF 尾段 Range、结构标记、危险动作、DOI/标题身份证据、许可证限制；保留超时、大小限制、SSRF DNS 检查与缓存（验证缓存 key 包含 expected DOI/title，失效链接 TTL 更短）；不绕过登录/验证码/付费墙。

---

## 六、100 篇真实论文测试数据集

文件：`phase7_papers_100.json`（100 条，DOI 全局唯一；每条包含 `id/category/doi/title/year/journal/authors/target_source/category_note` 等）。

| 类别 | 数量 | 真实来源与筛选方式 |
| --- | --- | --- |
| `paywalled_with_author_version` | 20 | Crossref 检索候选，经 Unpaywall 判定 `oa_status=green`（出版社版本可能收费，存在公开作者/仓储版本） |
| `gold_oa` | 20 | DOAJ 官方 API 收录的正式开放获取论文 |
| `preprints` | 20 | Crossref 收录的真实预印本：bioRxiv/medRxiv 10 篇、Research Square 5 篇、SSRN 5 篇 |
| `chinese_papers` | 20 | Crossref 检索返回的中文题录期刊论文（CJK 标题、真实中文期刊 DOI） |
| `hard_paywalled` | 20 | Crossref 检索候选，经 Unpaywall 判定 `is_oa=false` 与 `oa_status=closed` |

**数据准备中的如实说明**：
- 最初尝试用 OpenAlex 免费 API 选取 5 类，但本机共享 IP 的 OpenAlex 免费日额度在中途返回 429；因此改用 DOAJ/arXiv/Crossref + Unpaywall 官方 API 构建，未伪造任何 DOI/标题。
- 首版预印本 20 篇使用 arXiv DOI（`10.48550/arXiv.*`，DataCite DOI）。本地测试时 OpenAlex 429 导致 Crossref/Unpaywall 无法解析 DataCite arXiv DOI，元数据全部未命中；因此将预印本类别替换为 Crossref 收录的真实预印本（10.1101、10.21203、10.2139 前缀）后重跑该类别。该修改不掩盖真实结果，最终本地结果使用替换后的 20 篇预印本。
- 本地 100 篇测试中 8 篇 hard_paywalled 在原 70 秒基准超时限制下超时，随后用 200 秒超时单独重跑并合并；`P7-037`（`10.18524/1810-4215.2013.26.82276`）重试后仍返回 `DOINotFoundError`，保留为真实失败，不替换、不伪装。

---

## 七、本地测试报告

### 7.1 本地自动化测试（Mock，独立于线上）

- 全量：`pytest -q --tb=short` → **157 passed**（193 warnings，约 60 秒；包含本阶段新增的 8 项 `tests/test_phase7.py`；其余 149 项为既有测试）。
- 前端脚本语法：`node --check app/static/js/main.js`、`node --check app/static/js/sources.js` 均通过。
- 本地 Playwright UI 验收（`tests/phase7_ui_check.py --base-url http://127.0.0.1:8772 --prefix local`）：**13 passed / 0 failed**，无浏览器控制台错误/页面错误；证据 `phase7_local_ui_results.json` 与 `phase7_evidence/local_*.png`。

### 7.2 本地真实 API 100 篇测试（不是 Mock）

运行方式：`.tools/phase7_run_benchmark.py` 直接调用本地 `SearchService.search(doi, use_cache=False)`，真实调用外部 API 与真实 PDF 验证；`database_url/redis_url` 置空、作者主页发现关闭（作者主页发现另在线验证）；并发 8，结果合并见 `phase7_local_real_api_results.json`。

| 指标 | 实际结果 |
| --- | --- |
| 总查询/去重论文 | 100 / 100（每篇只计一次） |
| 找到论文元数据 | 99 / 100（99.0%）；失败 1 篇：P7-037 DOINotFound |
| 至少发现 1 条候选全文来源 | 98 / 99 已找到元数据（99.0%） |
| **Phase 7 当前：至少 1 个已验证 PDF** | **26 / 99（26.26%）**（按全部 100 篇计 26.0%） |
| 基线（仅旧来源在同一轮中已验证的 PDF） | 25 / 99（25.25%） |
| 新增来源带来的新增论文命中 | **+1 篇**（OpenAIRE 提供至少 1 个已验证 PDF；`newly_found_papers_by_phase7_sources=1`） |
| 已验证 PDF 文件总数 | 43 个（分布在 26 篇论文中，同一论文多版本分别计数） |
| 候选记录（去重后） | 289 条；来源原始候选记录跨来源合并后减少 57.81% |
| 验证状态分布（289 条） | verified 43、unverified 108、unavailable 91、blocked 33、invalid 13、mismatch 1 |
| 无效/受限比例（unavailable+blocked+invalid+mismatch） | 138 / 289 = 47.75%（含不可达、受限、非 PDF、身份不匹配；unverified 未计入成功） |
| 身份核验分布（289 条） | source_match 141、match 15、unverified 77、source_unverified 55、mismatch 1（1 条 mismatch 被拒绝为可下载/已验证） |
| 已验证 PDF 版本分布（43 个） | preprint 15、version_of_record 10、published_pdf 10、unknown 8 |
| 候选版本分布（289 条） | unknown 132、version_of_record 62、preprint 61、published_pdf 30、accepted_manuscript 4 |
| 许可证字段（候选中非空，按原字符串统计） | cc-by 60、cc-by-nc 15、cc-by-nc-nd 11、other-oa 15，另有少量其它大小写/连字符变体（平台按原始值保留，不擅自改写） |
| 平均/中位/P95 耗时 | 40,655 ms / 42,739 ms / 53,813 ms（**并发 8 基准压力下的耗时，含 HAL 超时与验证队列竞争，不代表单用户延迟**） |

#### 分类结果（本地真实 API）

| 类别 | 元数据 | 有候选 | Phase 7 已验证 PDF | 基线已验证 PDF | 新增来源新增命中 | 已验证率 |
| --- | --- | --- | --- | --- | --- | --- |
| 出版社收费但有公开版本 | 20/20 | 20 | 8 | 7 | 1（OpenAIRE） | 40.0% |
| 正式 OA（DOAJ） | 19/20 | 19 | 8 | 8 | 0 | 42.11% |
| 预印本（Crossref 收录） | 20/20 | 20 | 5 | 5 | 0 | 25.0% |
| 中文论文 | 20/20 | 19 | 4 | 4 | 0 | 20.0% |
| 仅付费/难找全文 | 20/20 | 20 | 1 | 1 | 0 | 5.0% |

#### 各来源本地真实贡献（同一轮 100 篇中合并后统计）

| 来源 | 调用状态（99–100 次） | 合并后候选数 | 已验证 PDF 数 | 有已验证 PDF 的论文数 | 基线为 0 时新启用的论文数 | 平均耗时 |
| --- | --- | --- | --- | --- | --- | --- |
| OpenAlex | ok 72 / empty 27 | 130 | 23 | 21 | 0 | 0 ms（元数据阶段） |
| OpenAIRE | ok 61 / empty 38 | 81 | 7 | 6 | **1** | 3,911 ms |
| Semantic Scholar | ok 82 / empty 17 | 43 | 1 | 1 | 0 | 3,861 ms |
| DOAJ | ok 16 / empty 83 | 11 | 4 | 3 | 0 | 2,157 ms |
| bioRxiv/medRxiv | ok 10 / empty 89 | 10 | 2 | 2 | 0 | 1,050 ms |
| Europe PMC | ok 7 / empty 92 | 5 | 3 | 3 | 0 | 4,693 ms |
| arXiv | ok 2 / empty 95 / timeout 2 | 4 | 3 | 1 | 0 | 10,933 ms |
| PMC | ok 12 / empty 87 | 3 | 0 | 0 | 0 | 1,815 ms |
| Unpaywall | ok 71 / empty 27 | 2 | 0 | 0 | 0 | 0 ms（元数据阶段） |
| HAL | timeout 99 | 0 | 0 | 0 | 0 | 31,539 ms（本地网络不可达 + 并发竞争排队） |
| Zenodo | empty 71 / timeout 28 | 0 | 0 | 0 | 0 | 4,751 ms |
| Figshare | error 99（HTTP 403） | 0 | 0 | 0 | 0 | 3,188 ms |
| CORE | skipped 99（无 Key） | 0 | 0 | 0 | 0 | 0（跳过不计零命中） |
| OpenAlexContent | skipped 99（无 Key） | 0 | 0 | 0 | 0 | 0（跳过不计零命中） |

**本地真实 API 结论**：在 100 篇去重论文上，Phase 7 当前版本真实验证到 26 篇可用 PDF（基线旧来源在同一轮为 25 篇），新增来源带来 **+1 篇**增量；新来源主要价值体现在候选覆盖、多版本分组、许可证/版本识别、深度验证拦截不可达/受限/伪 PDF，以及诊断与获取助手。HAL/Figshare/Zenodo 在本机网络条件下不可用，本地结果不能外推到线上网络条件。

### 7.3 本地 UI 验收

- 首页 DOI 结果页（`10.1371/journal.pone.0000308`）：全文发现概览、3 个版本卡片、6 个操作按钮、旧版结果区和获取渠道同时存在；邮件模板包含 DOI；图书馆资料包含 CALIS/NSTL；移动端无横向溢出。
- `/sources`：16 行来源诊断 + 16 行登记表；未配置 CORE 不显示正常。
- 结果：13/13 通过，证据目录 `phase7_evidence/local_*.png`。

---

## 八、线上真实测试报告（Railway）

### 8.1 线上部署与接口回归（最终部署 `f37ace0b` / `1bb23c7`）

| 检查 | 结果 |
| --- | --- |
| `/api/system/status` | 200，迁移 `0004_phase7`，PostgreSQL connected=true，Redis connected=true |
| `/health` | 200 |
| 页面：`/`、`/advanced`、`/authors`、`/citations`、`/fulltext`、`/library`、`/shared-library`、`/sources`、`/login`、`/register` | 全部 HTTP 200（共 14 个接口/页面） |
| `/api/sources/status` | 200，`fulltext_diagnostics=16`，`repository_sources=16` |
| `/api/repository/sources` | 200，返回 registry 与 database 字段 |
| 线上真实检索 | `GET /api/search?doi=10.1101/2024.11.14.623570` → 200，`result_state=free_pdf`，`verified_pdf_count=1` |
| 跳过来源诊断 | 检索后 CORE/OpenAlexContent：`request_status=not_configured`，`attempts=None`，`skipped_attempts=1`，`verified_pdf_count=None`，明确“跳过不计为零命中”；OpenAIRE/S2/HAL/Zenodo/Figshare 显示 `normal` 且 attempts=1 |

### 8.2 线上真实 API 五类抽样测试（`phase7_online_api_results.json`）

说明：线上公开接口有每 IP 20 次/分钟限流，本次线上真实 API 抽样为每类 1 篇共 5 篇（不是线上 100 篇）；完整 100 篇真实 API 结果为本地运行，二者分开记录。抽样运行于 `fabaa8e` 部署（最终 `1bb23c7` 仅修正来源诊断统计与缓存键）。

| ID | 类别 | DOI | HTTP | result_state | 已验证 PDF | 候选 | 耗时 | 作者主页/仓库记录 | 版本分组 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P7-001 | 出版社收费但有公开版本 | 10.34755/irok.2022.89.35.006 | 200 | landing_only | 0 | 2 | 8,525 ms | 3 / 2 | unknown:2(0 verified) |
| P7-021 | 正式 OA | 10.9767/bcrec.16.3.10313.588-600 | 200 | free_pdf | 2 | 4 | 8,801 ms | 4 / 2 | published_pdf:1(1)、version_of_record:1(1)、unknown:2(0) |
| P7-041 | 预印本 | 10.1101/2024.09.14.613029 | 200 | free_pdf | 2 | 13 | 16,741 ms | 4 / 12 | version_of_record:3(0)、preprint:4(2)、unknown:6(0) |
| P7-061 | 中文论文 | 10.61654/rgznyj2026.06.001 | 200 | landing_only | 0 | 1 | 3,052 ms | 3 / 1 | unknown:1(0) |
| P7-081 | 仅付费/难找全文 | 10.4172/1948-5956-c9-147 | 200 | landing_only | 0 | 1 | 2,751 ms | 1 / 1 | unknown:1(0) |

- 线上抽样：HTTP 200 5/5，元数据 5/5，找到可验证 PDF 2/5（P7-021、P7-041），平均耗时约 7.97 秒（2.8–16.7 秒）。
- 线上 P7-041 的 13 条候选中包含 OpenAIRE 8 条、Semantic Scholar 1 条、OpenAlex 9 条、Unpaywall 9 条、bioRxiv 1 条；最终 2 个验证 PDF 来自 bioRxiv 与 OpenAlex，其余标为 unverified/restricted/failed，未伪装为成功。
- 线上 P7-001（Unpaywall 标记 green）出现 2 条未验证候选，未找到可验证 PDF，结果为 `landing_only`，并显示获取助手（联系作者/图书馆/出版社），符合“发现链接不等于可用 PDF”。

### 8.3 线上 Playwright UI 验收（最终部署 `1bb23c7`）

运行命令：`tests/phase7_ui_check.py --base-url https://paperfind-production.up.railway.app --prefix online --output phase7_online_ui_results.json`

- 结果：**13 passed / 0 failed**，无浏览器控制台错误、无页面错误。
- 验证项：DOI 结果页加载、全文发现概览、版本卡片、6 个操作按钮及文案、旧版结果区（`.pdf-hero`、`.access-options`、10 张来源卡）仍存在、联系作者邮件模板（827 字符，含 DOI）、图书馆文献传递渠道（CALIS/NSTL）、移动端宽度无横向溢出（391/391）、`/sources` 诊断表 16 行 + 登记表 16 行、未配置来源不显示正常运行。
- 证据：`phase7_evidence/online_discovery_summary.png`、`online_discovery_versions.png`、`online_outreach_assistant.png`、`online_mobile_discovery.png`、`online_sources.png`。

---

## 九、已知问题与未完成事项（如实列出）

1. **CORE 与 OpenAlexContent 未启用**：线上未配置 `CORE_API_KEY`、`OPENALEX_API_KEY`；诊断正确显示“未配置”，不计为零命中，但因此尚未产生真实 CORE/OpenAlex 全文存档命中。需用户在 Railway 环境变量中配置 Key 后启用。
2. **Semantic Scholar 未配置 API Key**：使用公开匿名访问并按约 1.1 秒/请求限速；配置 `SEMANTIC_SCHOLAR_API_KEY` 可提高限额。
3. **网络相关来源差异**：本地网络对 HAL 全部超时、Zenodo 28 次超时、Figshare 99 次 HTTP 403；线上诊断显示这些来源请求正常（attempts 计数增加），但线上 5 篇抽样中未贡献已验证 PDF。未据此推断其全球无结果。
4. **BASE、SSRN 未接入自动抓取**：无开放公开 API 或限制自动访问，仅提供官方入口（manual-only），不抓取、不绕过访问限制。
5. **机构知识库覆盖仍有限**：已建立 `repository_sources` 注册表（16 个来源/入口）与机构知识库记录输出，但尚未对全球各大学 DSpace/EPrints 等逐一接入 OAI-PMH 并做批量采集；当前主要依靠 OpenAlex/OpenAIRE/DOAJ/Unpaywall/New sources 间接覆盖机构版本。
6. **作者主页发现**：基于 OpenAlex 作者记录与 ORCID 公开 researcher-urls，过滤社交站点；不抓取任意个人主页；未发现主页时提供 OpenAlex/ORCID/作者检索入口，不保证找到个人 PDF。
7. **版本识别与 PDF 身份验证为启发式**：版本来自来源元数据 + URL/host/字段线索；PDF 身份匹配只读取 PDF 头部证据（%PDF 前段 DOI/标题），不是全文解析比对；`unknown` 版本保留为未知，不猜测。
8. **候选上限**：仍保留每篇最多 14 条候选的合并上限；未检查完的候选显示 unverified，不计成功。
9. **100 篇线上测试未全量执行**：线上仅执行 5 篇真实 API 抽样 + UI 真实 DOI 测试（另加 1 篇诊断检索），原因是公开实例每分钟 20 次限流及单次多来源查询耗时；完整 100 篇为本地真实 API 测试，已在报告中分开标注。
10. **本地基准耗时偏高**：并发 8 时 HAL 超时与验证队列竞争导致平均 40.7 秒；线上单篇抽样平均约 8 秒。后续可考虑对无响应来源更短熔断/异步预热以降低尾延迟。
11. **增量幅度有限**：本地 100 篇真实 API 中 Phase 7 较基线新增 **1 篇**论文验证 PDF 命中（OpenAIRE 贡献），其余收益主要是版本分组、深度验证过滤与诊断/获取助手；未达到“大幅提升命中率”的预期，需配置 CORE/OpenAlex Key、扩大机构知识库覆盖后继续优化。
12. **中文论文覆盖低**：20 篇中文 DOI 论文中 20/20 找到元数据、19/20 至少有候选全文来源，但仅 4 篇验证到 PDF（20.0%）；部分中文期刊 DOI 在外部来源中缺少可验证 PDF。另有 1 篇 gold_oa 论文 P7-037（`10.18524/1810-4215.2013.26.82276`）在本地真实运行中返回 `DOINotFoundError`（Crossref/OpenAlex/Unpaywall 未提供可用元数据），保留为真实失败。
13. **数据源每日额度**：OpenAlex 免费 API 按 IP 有每日预算；本地测试中途发生 429，导致 arXiv DataCite DOI 类预印本无法从 Crossref/Unpaywall 补充元数据（已改用 Crossref 收录预印本重跑并在报告披露）。生产环境建议配置 `OPENALEX_API_KEY`。

---

## 十、回滚方案

1. **代码回滚**：第六阶段基线在分支/标签 `backup-before-phase7`（`e54a492`，已推送到 GitHub）。回滚方式：`git revert 1bb23c7 1c6f52e fabaa8e 091898b` 或 `git checkout backup-before-phase7` 后重新部署；或在 Railway 将服务回滚到基线提交。
2. **数据库回滚**：`0004_phase7_discovery.py` 为增量建表迁移，不修改/删除原有 38 张表；代码回滚到第六阶段后旧表数据仍可用，新表可保留不读。如确需降级 schema，先备份当前 PostgreSQL，再执行 `alembic downgrade 0003_phase6`（仅在确认新表数据无需保留时执行）。
3. **备份**：`data/backups/production_pre_phase7_20261221-051834.json.gz`（154,682 字节；SHA-256 `c8a8c24cf4656b7a4a7fd89863e8d6ba180d2c0dafe2354647a919d613c888e9`；38 张表）与元数据 `data/backups/production_pre_phase7_backup_meta.json`；Git 分支/标签 `backup-before-phase7`。
4. **环境变量**：本阶段未新增必须的线上环境变量；未配置项 CORE/OPENALEX/S2 Key 不阻塞运行，仅影响对应来源启用状态。

---

## 十一、测试与证据文件索引

| 文件 | 内容 |
| --- | --- |
| `phase7_audit_report.md` | 阶段开发前审计报告（原有代码与数据源） |
| `phase7_papers_100.json` | 100 篇真实 DOI 数据集（5 类 × 20，唯一 DOI） |
| `phase7_local_real_api_results.json` | 本地真实 API 100 篇原始结果 + 汇总（含每篇候选/验证/来源状态） |
| `phase7_online_api_results.json` | 线上真实 API 五类抽样结果（5 篇） |
| `phase7_local_ui_results.json` / `phase7_online_ui_results.json` | 本地/线上 Playwright 结果（各 13/13） |
| `phase7_evidence/` | 本地/线上各 5 张截图 |
| `tests/phase7_ui_check.py` | 可重复运行的 Playwright 验收脚本 |
| `tests/test_phase7.py` | 第七阶段 8 项自动化测试 |
| `data/phase7_pytest_full.log` | 全量 pytest 日志（157 passed） |
| `data/phase7_rerun_preprints.json` / `data/phase7_rerun_hard.json` | 预印本替换后重跑与 9 篇超时/未命中重跑原始记录（合并前） |
| `.tools/phase7_build_dataset.py` / `.tools/phase7_run_benchmark.py` / `.tools/phase7_merge_results.py` / `.tools/phase7_online_sample.py` | 数据构建、真实 API 基准运行、合并与线上抽样脚本（`.tools/` 不入库） |