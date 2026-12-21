# PaperFind 第八阶段测试报告（本地与线上分开记录）

测试日期：2026-12-21（UTC+8）
线上地址：https://paperfind-production.up.railway.app/
线上功能版本：`2fab7ff`（Deployment `a2338e22-ca9a-439e-acd4-8741b3fb0cb3`）

> 本报告所有数字均来自实际运行输出文件；本地真实 API 测试与线上真实 API/浏览器测试分开统计，未将本地结果写成线上结果，也未伪造来源命中或 PDF 验证成功。

## 一、本地测试结果

### 1.1 自动化测试套件（pytest）

- 命令：`.\.venv\Scripts\python.exe -m pytest -q --tb=short`
- 结果：**163 passed, 193 warnings in 103.56s**
- 构成：原第一至第七阶段回归测试 157 项全部保留并通过 + 新增 `tests/test_phase8.py` 6 项全部通过。
- 新增覆盖：
  - 许可归一化与再分发标志；
  - Semantic Scholar / OpenAIRE / Europe PMC / DOAJ / CORE 解析与 CORE 未配置报错；
  - `/api/search/multi` 分页抓取量增长（page 1 = 30/来源、page 2 = 60/来源）、上游总数、筛选/排序、来源诊断字段、CORE `not_configured`；
  - 非 DOI 标题匹配到 DOI 后复用现有全文发现；
  - 聚合器最多 28 候选、同步验证前 20 候选的未验证候选显式标注与许可分类；
  - `/api/pdf/verify` 新增证据字段；
  - `source_metric_events` 持久化与 429/timeout/skipped 分项统计。
- Alembic 迁移测试：`0005_phase8` 在全新 SQLite 数据库可重复升级两次；旧数据与既有表保留（`tests/test_phase5.py`、`tests/test_phase6.py` 已更新 head 断言并通过）。
- 编译与 JS 语法：`python -m compileall app alembic` 通过；`node --check app/static/js/main.js` 通过（Node 可用时）。

### 1.2 本地真实 API 200 篇全文发现基准

证据文件：`phase8_local_results.json`、`phase8_papers_200.json`
运行方式：`.tools/phase8_run_benchmark.py` 直接调用本地 `SearchService.search(doi, use_cache=False)`，使用真实外部 API 与真实 PDF 验证；关闭数据库/Redis/作者主页发现（与 Phase 7 基准一致）。**本地真实 API，不是线上结果。**

**数据集**：200 篇真实论文（OpenAlex Works API 元数据，类别 40/40/30/30/20/20/10/10，无编造）：

| 类别 | 篇数 | 元数据找到 | 有全文候选 | 有已验证 PDF 论文 | 验证命中率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 国外正式开放获取 `intl_oa_published` | 40 | 40 | 40 | 31 | 77.5% |
| 国外收费但存在公开版本 `intl_toll_with_public_version` | 40 | 40 | 40 | 29 | 72.5% |
| 国外预印本 `intl_preprint` | 30 | 30 | 30 | 30 | 100.0% |
| 国外仅收费/难获取 `intl_hard_closed` | 30 | 30 | 30 | 1 | 3.33% |
| 医学/生命科学 `medicine_life_sciences` | 20 | 20 | 20 | 6 | 30.0% |
| 计算机/AI/信息安全 `cs_ai_security` | 20 | 20 | 19 | 13 | 65.0% |
| 工程/经济/社科 `engineering_econ_social` | 10 | 10 | 10 | 8 | 80.0% |
| 中文论文 `chinese_papers` | 10 | 10 | 8 | 1 | 10.0% |
| **合计** | **200** | **200** | **197** | **119** | **59.5%** |

**总览**：

- 元数据找到：**200/200（100%）**；有全文候选：**197/200（98.5%）**；有已验证 PDF：**119/200（59.5%）**。
- 合并后全文候选：**1,074** 条（原始 2,584 条，URL/来源去重比例 **58.44%**）。
- 验证分布：verified **354**、unverified **378**、unavailable **197**、blocked **80**、invalid **60**、mismatch **5**；invalid/blocked/mismatch/unavailable/restricted 合计占候选 **31.84%**。
- 身份匹配依据分布：`unverified 466`、`source_unverified 266`、`source_match 293`、`mismatch 5`、`match 44`（保守标记，不把来源页面等同身份已确认）。
- 许可类别分布：`cc_by 273`、`unknown 661`、`open_license_other 76`、`cc_by_nc_sa 14`、`cc_by_nd 2`、`cc_by_nc_nd 19`、`cc_by_nc 26`、`cc_by_sa 3`。
- 版本分布（所有候选 vs 已验证）：候选 published_pdf 71 / version_of_record 222 / accepted_manuscript 34 / preprint 362 / unknown 385；已验证 published_pdf 27 / version_of_record 31 / accepted_manuscript 8 / preprint 224 / unknown 64。
- 耗时：平均 **46,001.8 ms**、中位 42,476 ms、P95 64,294 ms（高并发压测环境，仅供基准参考，不代表线上单用户延迟）。

**高并发超时披露与重试**：

- 初次在并发 18、单篇 65 秒等待下运行 703.9 秒，134/200 篇触发客户端 `benchmark_timeout`，仅 66 篇完成元数据；详细保存在 `phase8_local_results.json → summary.initial_run_summary`。
- 对全部 134 篇失败记录以并发 8、单篇 120 秒等待重跑 701.7 秒：**134/134 恢复元数据**，最终合并为 200/200 元数据、119/200 已验证 PDF；重试摘要保存在 `summary.retry_summary`。未隐藏初次超时。

**各来源贡献（本地 200 次 DOI 全文发现，去重前原始来源计数）**：

| 来源 | 状态分布（200 次） | 合并后候选 | 已验证 PDF 数 | 有已验证 PDF 论文数 | 唯一验证来源论文数 | 超时 | 429 | 403 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| OpenAlex | ok 159 / empty 41 | 508 | 145 | 105 | 19 | 0 | 0 | 0 |
| OpenAIRE | ok 158 / empty 42 | 341 | 116 | 86 | 4 | 0 | 0 | 0 |
| arXiv | ok 65 / empty 135 | 85 | 80 | 64 | 6 | 0 | 0 | 0 |
| DOAJ | ok 20 / empty 177 / timeout 3 | 18 | 5 | 5 | 0 | 3 | 0 | 0 |
| Europe PMC | ok 45 / empty 155 | 36 | 4 | 4 | 3 | 0 | 0 | 0 |
| Unpaywall | ok 127 / empty 41（168 次补查） | 11 | 4 | 2 | 0 | 0 | 0 | 0 |
| Semantic Scholar | ok 167 / empty 22 / error 11 | 74 | 0 | 0 | 0 | 0 | 11 | 0 |
| PubMed Central | ok 53 / empty 144 / error 3 | 1 | 0 | 0 | 0 | 0 | 3 | 0 |
| bioRxiv/medRxiv | empty 200 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| CORE | skipped 200（`not_configured`） | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| OpenAlex 全文存档 | skipped 200（`not_configured`） | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Figshare | error 200（HTTP 403/401） | 0 | 0 | 0 | 0 | 0 | 0 | 200 |
| HAL | timeout 200 | 0 | 0 | 0 | 0 | 200 | 0 | 0 |
| Zenodo | ok 1 / empty 176 / timeout 23 | 0 | 0 | 0 | 0 | 23 | 0 | 0 |

说明：同一篇论文可在多个来源同时发现相同/不同版本，所以“已验证 PDF 数”按来源出现次数统计，可能超过“有已验证 PDF 论文数”；论文级结果已去重统计（119 篇）。

### 1.3 本地真实 API 200 篇标题检索元数据基准

证据文件：`phase8_metadata_results.json`
运行方式：`.tools/phase8_metadata_benchmark.py --concurrency 12 --page-size 15 --disable-semantic-scholar`，直接调用真实 `/api/search/multi` 标题模式逻辑（Crossref、OpenAlex、NCBI PubMed、arXiv、OpenAIRE、Europe PMC、DOAJ；CORE 未配置跳过；Semantic Scholar 因匿名限流与串行 1.15 秒节流会显著拖慢 200 篇批量，单篇批量禁用，另行真实探测记录 429）。每篇检查返回页是否包含目标 DOI 或标准化精确标题。

- 总查询 200；成功完成 **198**（2 篇查询超时：P8-046、P8-175）；目标命中 **192/200（计入超时为 96.0%；成功查询中 96.97%）**，且 **192 篇命中全部排在第 1 位（Top-1 率 96.97%）**。
- 平均耗时 33,412.1 ms，中位数 31,651.5 ms（并发 12 本地压测，来源限流导致偏高）。
- 分类命中（成功查询内）：国外 OA 40/40、国外收费有公开版本 39/39、预印本 26/30、国外难获取 30/30、医学 19/20、CS/AI 18/19、工程/经济/社科 10/10、中文 10/10。
- 来源状态（200 次批量中的真实状态，非零命中不冒充正常）：
  - OpenAIRE：ok 197 / empty 1，返回 1,980 条记录；166 篇命中结果含 OpenAIRE 来源。
  - Crossref：ok 166 / 429 **28** / timeout 4，返回 7,470 条记录；137 篇命中结果含 Crossref。
  - OpenAlex：ok 31 / 429 **157** / timeout 10，返回 1,395 条记录；31 篇命中结果含 OpenAlex（高并发下匿名共享池明显 429，已如实统计）。
  - PubMed：ok 125 / empty 73，返回 1,377 条；72 篇命中结果含 PubMed。
  - Europe PMC：ok 100 / empty 89 / timeout 9，返回 449 条；73 篇命中结果含 Europe PMC。
  - DOAJ：ok 44 / empty 150 / error 4，返回 301 条；23 篇命中结果含 DOAJ。
  - arXiv：ok 18 / empty 31 / 429 **142** / timeout 7，返回 64 条；9 篇命中结果含 arXiv。
  - CORE：`not_configured` 198 次，未发起请求。
- 额外真实探测：Semantic Scholar 匿名 `paper/search` 实测 HTTP 429（`rate_limit_count` 在线记录 6/6 次 429）；未将 Semantic Scholar 写成正常。

### 1.4 本地 Playwright 浏览器测试

- 证据：`phase8_local_ui_results.json`，截图在 `phase8_evidence/local_*.png`。
- 结果：**11 passed / 0 failed**；浏览器控制台错误 0，页面错误 0。
- 检查项：8 种模式按钮存在、多结果卡片渲染、筛选面板字段（已验证 PDF/排序/PDF 版本）、上游总数 chips、筛选真实传到后端（`year_from=2020&sort=year` 请求 HTTP 200）、筛选面板状态回显、手机端 390px 无横向溢出、原 DOI 结果页仍渲染、`/sources` 诊断表 16 行、未配置来源不显示正常、无控制台错误。

## 二、线上测试结果（Railway 真实环境）

线上测试与本地测试分开执行；线上部署为功能提交 `2fab7ff`，Deployment `a2338e22-ca9a-439e-acd4-8741b3fb0cb3`，状态 `SUCCESS`。

### 2.1 线上接口与浏览器验收总览

- 线上真实 API 核验脚本 `.tools/phase8_online_verify.py`：**16/16 检查通过**。
- 线上 Playwright `tests/phase8_ui_check.py`：**11 passed / 0 failed**，控制台错误 0，页面错误 0；证据 `phase8_online_ui_results.json`、`phase8_evidence/online_*.png`。
- `/health`：HTTP 200，`{"status":"ok","service":"paperfind","version":"1.0.0"}`。
- `/api/sources/status`（迁移后、真实检索前）：HTTP 200；包含 OpenAIRE、Semantic Scholar、HAL、Zenodo、Figshare、CORE、OpenAlex 全文存档全部 7 个字段组；CORE 与 OpenAlex 全文存档为 `not_configured`，其余为 `configured_untested`（当时尚未执行搜索，未伪造 normal）。
- `/api/sources/status`（真实搜索后、缓存过期重新拉取）：
  - `metrics_persistence.source = postgresql:source_metric_events`，持久化 14 个全文来源 + 13 个元数据来源指标；
  - `discovery_store.source_metric_events = 126`，`paper_fulltext_sources = 55`，`fulltext_verification_records = 39`，`repository_sources = 16`；
  - 线上全文诊断示例：OpenAlex 正常（4 次尝试，2 候选）；Semantic Scholar 正常返回（4 次，2 候选）但无已验证 PDF；PMC 降级（4 次尝试，1 次 429）；Zenodo 降级（4 次，1 次超时）；CORE 与 OpenAlex 全文存档 `not_configured`；Figshare 0 候选；HAL 0 候选；未把跳过计为零命中。
  - 线上元数据诊断：Semantic Scholar `request_failed`（6/6 次 429），Crossref/OpenAlex/PubMed/OpenAIRE/Europe PMC/DOAJ/arXiv 正常；`metadata_source_diagnostics` 中混入了高级检索返回的全文诊断项（见“已知问题”）。

### 2.2 线上 5 篇分层真实 DOI 全文发现

证据：`phase8_online_results.json`（5/5 HTTP 200，元数据 5/5，找到已验证 PDF 1/5）。

| # | 类别 | DOI | 请求状态 | result_state | 候选数 | 已验证 PDF | 耗时 | 说明 |
| ---: | --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| 1 | 国外 OA | 10.1186/s13059-014-0550-8 | 200 | landing_only | 11 | 0 | 6,833 ms | 找到候选但未通过 PDF 直链验证，未伪装成功 |
| 2 | 国外收费/公开版本 | 10.2307/3178066 | 200 | landing_only | 1 | 0 | 4,999 ms | OpenAlex 候选 HTTP 403 blocked |
| 3 | 预印本 | 10.48550/arxiv.1412.6980 | 200 | free_pdf | 8 | 7 | 4,350 ms | arXiv/OpenAIRE/OpenAlex 多来源已验证 PDF |
| 4 | 中文论文 | 10.4060/cc6550zh | 200 | no_free_fulltext | 0 | 0 | 2,231 ms | 未找到合法免费全文，如实返回 |
| 5 | 国外仅收费 | 10.1002/jcc.22885 | 200 | landing_only | 1 | 0 | 3,280 ms | 仅来源页面（Semantic Scholar），未验证 |

### 2.3 线上多方式检索与筛选排序

证据：`phase8_online_multi_results.json`

| 用例 | HTTP | total（当前候选集） | 查询来源 | source_totals 字段数 | 备注 |
| --- | ---: | ---: | --- | ---: | --- |
| 标题（完整样本标题） | 200 | 58 | 8 个来源（Crossref、OpenAlex、PubMed、arXiv、Semantic Scholar、OpenAIRE、Europe PMC、DOAJ） | 8 | 首条为精确标题匹配 |
| 关键词 + year_from=2020 + is_oa=true + sort=cited_by | 200 | 74 | 同上 8 个来源 | 8 | 筛选与排序参数真实参与 |
| 作者 `Hongyan Wan` | 200 | 33 | 同上 8 个来源 | 8 | 真实返回 |
| ORCID（样本论文作者真实 ORCID） | 200 | 30 | OpenAlex、NCBI PubMed | 2 | 新增模式可用 |
| ISSN `0020-0255` | 200 | 90 | Crossref、OpenAlex、NCBI PubMed | 3 | 新增模式可用 |
| 高级检索（topic=artificial intelligence AND，year_from=2020，is_oa=true，sort=free_pdf_first） | 200 | 36 | 既有高级来源 | 0 | 新排序 free_pdf_first 生效 |

### 2.4 线上非 DOI 全文发现（标题 → 匹配 DOI → 复用全文发现）

证据：`phase8_online_identity_discovery.json`

- 请求：`POST /api/fulltext/discover`，`title="A novel webpage layout aesthetic evaluation model for quantifying webpage layout design"`、`authors=["Hongyan Wan"]`、`year=2021`。
- 结果：HTTP 200，耗时 10,308 ms，`mode=doi_full_discovery`，`matched_doi=10.1016/j.ins.2021.06.071`，`matched_by=Crossref`，`identity_basis=title_exact+author_year`；候选 1 条（Semantic Scholar landing-only，未验证）；`verified_pdf_count=0`（该论文线上未找到合法免费 PDF，如实返回）；warning 含 `Zenodo 响应超时`。
- 证明标题可匹配并复用 14 来源全文发现；未伪造 PDF。

### 2.5 线上 PDF 深度验证证据

证据：`phase8_online_pdf_verify.json` + `phase8_online_results.json` 中预印本已验证候选。

- `POST /api/pdf/verify` 返回 HTTP 200：`verified=true`，`verification_status=verified`，`http_status=206`，`content_type=application/pdf`，`file_size=584,641`，`structure_checked=true`，`has_eof=true`，`header_checked=true`，`eof_checked=true`，`dangerous_action_found=false`，`identity_status=unverified`（PDF 头部未见 DOI/标题证据，非不匹配），`license_category=unknown`、`is_redistributable=false`。
- 证明返回 HTTP 状态、Content-Type、文件头、EOF、结构、危险动作、身份与许可字段，且未仅凭 200 判定成功（本次真实为 206 + 本地结构检查）。

### 2.6 线上/本地一致性、用户数据与限制

- 部署后真实数据持久化验证：`source_metric_events` 新表写入 126 条；`repository_search_logs` 209 条；`paper_fulltext_sources` 55 条；既有 `users=23`、`user_favorites=9`、`user_notes=8`、`user_pdfs=4`、`shared_papers=4` 已包含在迁移前备份中，迁移未删除旧表。
- **未执行线上 200 篇全量**：公开实例限流 20 次/分钟/IP，线上执行的是上述 5 篇分层真实样本 + 5 种检索方式 + 高级检索 + 非 DOI 全文发现 + PDF 深度验证 + Playwright 验收；本地 200 篇真实 API 结果不冒充线上结果。
- **已知线上问题/限制**：
  1. `CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 未配置，相关来源按未配置/429 如实记录；
  2. 线上 5 篇样本中 4 篇未找到已验证 PDF（仅来源页面/无全文），未伪造成功率；
  3. 线上 `/api/sources/status` 的 `metadata_source_diagnostics` 因高级检索 `source_diagnostics` 同时包含全文来源诊断，混入少量全文来源键（`metadata_source_diagnostics` 不是纯元数据来源列表）；不影响全文诊断与持久化主数据，后续可将高级检索响应拆分 `metadata_source_diagnostics`/`fulltext_source_diagnostics`。
  4. `/sources` 页面诊断表新增超时/429/403 计数展示在说明列，但表头列数未扩展（保持旧布局兼容）；API 字段已完整返回。
  5. 线上 UI 首次打开 `/sources` 在 300 秒缓存有效期内可能显示 `configured_untested`（缓存来自搜索前），缓存过期后反映真实持久化指标。

## 三、测试证据文件索引

| 文件 | 说明 |
| --- | --- |
| `data/phase8_pytest_baseline.log` | 阶段 0 基线 157 passed |
| `data/phase8_pytest_final.log` | 最终本地回归 163 passed |
| `phase8_papers_200.json` | 200 篇真实分层论文数据集 |
| `phase8_local_results.json` | 本地 200 篇真实 API 全文发现结果（含初次超时/重试披露） |
| `phase8_metadata_results.json` | 本地 200 篇标题检索元数据基准 |
| `phase8_source_performance.json` | 来源贡献/诊断汇总 |
| `phase8_online_results.json` | 线上 5 篇分层样本真实结果 |
| `phase8_online_multi_results.json` | 线上多模式/高级/检查清单（16/16） |
| `phase8_online_identity_discovery.json` | 线上非 DOI 全文发现 |
| `phase8_online_pdf_verify.json` | 线上 PDF 深度验证证据 |
| `phase8_online_sources_status.json` / `_after.json` | 线上来源诊断前后快照 |
| `phase8_online_health.json` | 线上健康检查 |
| `phase8_railway_deployments.json` | Railway 部署记录 |
| `phase8_local_ui_results.json` / `phase8_online_ui_results.json` | Playwright 本地/线上 11/11 |
| `phase8_evidence/` | 本地/线上截图（multi_results、filters、filtered_results、mobile_multi、doi_result、sources 等） |