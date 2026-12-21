# PaperFind 第八阶段第二轮补强测试与交付报告

主题：国外论文全文发现能力与 PDF 身份验证专项提升
完成日期：2026-12-21（Asia/Shanghai）
线上地址：https://paperfind-production.up.railway.app/
固定测试集：`phase8_followup_papers_50.json`（与第一轮 **完全相同的 50 篇**，未更换样本）

---

## 一、结论摘要

| 验收项 | 第一轮线上 | 第二轮线上 | 是否达到目标 |
| --- | ---: | ---: | --- |
| DOI 元数据命中独立论文 | 50/50（100%） | **50/50（100%）** | 达到（≥95%） |
| 标题检索目标进入前 10 | 50/50（100%） | **50/50（100%）** | 达到（≥95%） |
| 关键词检索目标进入前 10（3 词标题派生查询，非完整标题） | 23/50（46%） | **22/50（44%）** | 不适用标题命中目标；已如实列出，不作为 95% 标题达标项 |
| 元数据任一检索命中 | 50/50 | **50/50** | 达到 |
| 全文候选独立论文 | 50/50（100%） | **50/50（100%）** | 达到（≥90%） |
| PDF 候选独立论文 | 44/50（88%） | **45/50（90%）** | 达到 |
| 有效 PDF 文件数（规范化 URL 去重） | 16 | **35** | 提升 |
| 有效 PDF 候选条目数（未按 URL 去重） | 18 | **48** | 提升 |
| **身份确认 PDF 独立论文（严格 `identity_status=match`）** | **2/50** | **20/50** | **明显提升（2→20，10 倍）** |
| 合法免费全文独立论文 | 12/50 | **20/50** | 提升 8 篇 |
| 已验证作者接收稿论文 | 1 | **6** | 提升 |
| 已验证机构库版本论文 | 11 | **18** | 提升 |
| 已验证正式出版版论文 | 5 | **8** | 提升 |
| **新来源净新增（严格：仅靠新增全文来源才验证到的独立论文）** | — | **0/50** | **未达到 >0 目标（如实披露，见第五节）** |
| 错误 PDF 误判为 verified（测试样本中观察） | 存在旧口径瑕疵 | **0 篇观察到** | 达到测试观察目标 |
| 失效链接误判为可下载（测试样本中观察） | — | **0 篇观察到** | 达到测试观察目标 |

**核心问题回答**：与第一轮相比，第二轮将“至少有一个通过严格正文身份核验 PDF 的独立论文”从 **2/50 提升到 20/50**，合法免费全文从 **12/50 提升到 20/50**，新增净增 9 篇已验证论文（12→20，另有 1 篇旧口径假阳性被严格口径剔除）。但新增全文来源 `openaire_graph` / `osf_preprints` 的**严格“仅靠新来源”净新增为 0**：8 篇论文有来自新来源的已验证 PDF，但其中 7 篇净新增论文同时也有基线来源（OpenAlex/OpenAIRE/HAL 等）经正文核验的 PDF；唯一仅由新来源验证的 F50-005 在第一轮已经由基线来源验证。本轮真实增益主要来自 **PDF 正文身份核验修复 + 候选验证覆盖提升 + OpenAIRE Graph v2/OSF 的新增候选**，并非“新来源独占发现”。不修改口径制造“新来源净新增 >0”。

---

## 二、线上部署版本与 Git

| 项目 | 值 |
| --- | --- |
| 基线（第一轮） | `8e2a386`，备份标签 `backup-before-phase8-round2` |
| 第二轮功能提交 | `578bc5e` → `69d841c` → `949bd2c` → `f3f2d6c` → `82a2faa` |
| 最终功能版本 | `82a2faa1249e7162af9ea6864ca28b058ff813a7` |
| 最终 Railway Deployment | `8ce6660a-43d5-45c3-a65c-d923cf14cc13`，**SUCCESS**，2026-12-21T14:52:10Z |
| 中间 Deployment（均已 REMOVED） | `9f0373cb-...`（`949bd2c`）、`54214027-...`（`f3f2d6c`） |
| `/health` | HTTP 200 `{"status":"ok","service":"paperfind","version":"1.0.0"}` |
| `/api/sources/status` | HTTP 200；9 个元数据来源、18 个全文来源；`source_metric_events` 已持久化 |
| 数据库迁移 | **无新增数据库迁移**，Alembic head 仍为 `0005_phase8`；未清空/修改用户、笔记、收藏、论文数据 |
| 历史数据存储 | `paper_fulltext_sources=319`、`paper_versions=196`、`paper_version_files=315`、`fulltext_verification_records=279`、`repository_sources=18`、`source_metric_events=4436`（第二轮 50 篇测试后） |

> 本报告是后续文档提交；文档提交推送后 Railway 会再触发一次纯文档部署，功能代码仍为 `82a2faa`。

---

## 三、修改文件清单与修改说明

相对基线 `8e2a386` 共修改 25 个文件（新增 6 个、修改 19 个，含审计报告与测试）：

| 文件 | 类型 | 修改说明 |
| --- | --- | --- |
| `app/services/pdf_identity.py` | 新增（483 行） | 使用 PyMuPDF 提取 PDF 前 2 页正文和元数据：识别 DOI、标题相似度、作者命中、年份、期刊线索，输出 `identity_status/identity_confidence/identity_score/identity_evidence/extracted_*`；支持 DOI 精确匹配高可信、标题+作者+年份佐证、冲突 DOI mismatch、扫描版/证据不足 unverified；绝不只凭文件头/文件名确认身份。 |
| `app/services/fulltext/openaire_graph_source.py` | 新增（227 行） | 接入 OpenAIRE Graph v2 官方公共 API `https://api.openaire.eu/graph/v2/researchProducts`：按目标 DOI 精确查询 ResearchProduct，只读取 `instances` 中 `OA/OPEN` 且有 PDF/全文链接的记录；解析机构库 host、版本类型、许可证、公开时间，不抓受限内容、不绕过访问控制。 |
| `app/services/fulltext/osf_preprints_source.py` | 新增（218 行） | 接入 OSF Preprints 官方公开 API v2 `https://api.osf.io/v2/preprints/`：按标题筛选，做标题相似度/作者/年份核对，读取主文件下载链接、许可和预印本社区，不凭文件名认定 PDF；支持限流/超时失败隔离。 |
| `app/services/pdf_service.py` | 修改（+345 行） | `PdfCheckResult` 新增身份置信度、证据列表、提取标题/DOI/作者/年份/期刊、正文提取状态；`verified` 仅在结构有效且身份 `match` 时返回 True；`unverified_pdf`/`verification_status=unverified` 不再计入已验证；下载有大小上限与超时，按需解析正文；缓存键升级 v4 且包含作者/年份/许可；新增危险 PDF 动作对象解析与 license/身份字段缓存。 |
| `app/services/fulltext/aggregator.py` | 修改（+123 行） | 向 `check_pdf` 传递目标作者、年份、期刊；传递并复制身份证据字段到 `PdfSource`；仅把身份确认通过的候选计入 verified；排序优先身份确认的合法 PDF→身份待确认 PDF→来源页面；去重与版本判断保留。 |
| `app/services/fulltext/identity_discovery.py` | 修改（+35 行） | 非 DOI 标题身份发现在匹配 DOI 后携带作者/年份给 PDF 身份核验；记录来源诊断。 |
| `app/services/fulltext/semantic_scholar_source.py` | 修改（+36 行） | 全文来源支持 API Key/频率限制/超时隔离，与元数据来源稳定策略一致。 |
| `app/services/openalex.py` | 修改（+107 行） | API Key 改用 `Authorization: Bearer ...` 请求头，不再拼到 URL；识别 401/403、429 中每日预算耗尽（`Insufficient budget` 等）与普通限流，记录 `budget`/`rate_limit` 分类；`fetch_work` DOI 查询与搜索结果增加 Redis/内存缓存，减少额度浪费。 |
| `app/services/metadata_diagnostics.py` | 修改（+1 行） | 透传 OpenAlex 预算限制分类字段到元数据诊断。 |
| `app/services/repository_discovery.py` | 修改（+37 行） | 新增 OpenAIRE Graph v2、OSF Preprints 来源登记与诊断（国家/机构/官方 URL/coverage note）；诊断增加 `budget_limit_count`、`api_key_configuration` 等字段（只显示是否配置，不输出值）。 |
| `app/services/advanced_search.py` | 修改（+16 行） | 完善新增来源与全文配置诊断隔离；保留原高级检索流程，不破坏既有条件。 |
| `app/services/search_service.py` | 修改（+47 行） | 注入 OpenAlex 缓存与 API Key；注册 OpenAIRE Graph v2、OSF Preprints 全文来源；将作者/年份/许可传给 PDF 检查；支持新查询参数与缓存键。 |
| `app/services/discovery_store.py` | 修改（+7 行） | 新来源指标事件持久化与聚合兼容（仅写入新事件，不改旧表结构）。 |
| `app/services/fulltext_check.py` | 修改（+37 行） | 适配 `unverified_pdf`、`restricted`、`not_found`、身份待确认与四类结果状态文案，不把论文页面当 PDF。 |
| `app/services/labels.py` | 修改（+16 行） | 新来源/新状态中文标签与 API Key 配置说明标签。 |
| `app/config.py` | 修改（+12 行） | 新增 `OSF_PREPRINTS_ENABLED`、OpenAIRE Graph 开关、PDF 身份验证超时/大小限制等配置，全部有默认值，可由环境变量覆盖。 |
| `app/dependencies.py` | 修改（+11 行） | 注入 OpenAlex 缓存配置、OSF/OpenAIRE Graph 来源和 PDF 验证配置。 |
| `app/schemas.py` | 修改（+25 行） | `/api/pdf/verify` 及全文候选响应新增身份证据/置信度/提取字段，兼容旧字段。 |
| `app/routers/api.py` | 修改（+52 行） | 接入新来源诊断、`api_key_configuration`、PDF 验证新字段；缓存键升级（DOI/multi/PDF 验证 v4）以避免旧 schema 缓存；`/api/pdf/verify` 返回新验证结果。 |
| `app/static/js/main.js` | 修改（+105 行） | 全文结果区分四类状态 A“已确认论文身份并找到合法免费 PDF”、B“找到 PDF 文件，论文身份待确认”、C“已找到论文来源页面，暂未找到可验证 PDF”、D“暂未找到合法免费全文”；身份待确认 PDF 不显示在线阅读/下载按钮；来源卡片展示身份置信度与证据。保持原页面结构与风格。 |
| `tests/helpers.py` | 修改（+39 行） | 测试 PDF 夹具改为含真实可提取文本/标题/DOI 的 PDF，以验证正文身份逻辑；兼容旧测试。 |
| `tests/test_phase5.py`、`tests/test_phase7.py` | 修改 | 仅更新受严格 PDF 身份口径/新来源数量影响的既有断言；没有降低业务验收标准。 |
| `tests/test_phase8_round2.py` | 新增（448 行，11 个测试） | 覆盖 PDF 正文提取、标题+作者匹配、证据不足 unverified、冲突 DOI mismatch、扫描版 unverified、PDF 服务严格 verified、缓存键版本、聚合器不把身份待确认算 verified、OSF 解析/拒绝错配、OpenAIRE Graph 只取 OPEN 实例、OpenAlex Authorization Header/缓存/预算 429 分类。 |
| `phase8_round2_audit.md` | 新增 | 开发前问题清单、修改方案、预计涉及文件、API Key 说明与回滚方案。 |

---

## 四、数据来源清单与新增价值

### 4.1 新增来源

| 来源 | 官方 API / Key | 检索方式 | 返回元数据 | 提供 PDF | 身份确认 | 合法边界 | 第二轮 50 篇真实贡献 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **OpenAIRE Graph v2**（`openaire_graph`） | `https://api.openaire.eu/graph/v2/researchProducts`；**无需 Key** | DOI 精确查询（Graph v2 `doi=` filter），读取 OPEN 实例 | 标题、作者、年份、机构库 host、版本类型、许可证、公开时间、PDF/落地页 URL | 有（仅 OPEN/OA 实例公开链接） | 由 `PdfService` 下载 PDF 正文，经 `pdf_identity` 核验 DOI/标题+作者后才标 verified | 官方公开 API、仅公开记录；不绕过登录或付费墙 | 54 次尝试，62 候选，39 匹配；已验证候选条目 8 条，覆盖 7 篇独立论文（其中 7 篇为本轮净新增验证论文，但同批也有基线来源验证） |
| **OSF Preprints**（`osf_preprints`） | `https://api.osf.io/v2/preprints/`；**无需 Key** | 标题筛选（`filter[title]`）+ 规范化标题/作者/年份核对 + 主文件解析 | 标题、作者、预印本社区、年份、主文件下载 URL、许可证 | 有（官方主文件链接） | 由 PDF 正文标题/作者核验；不凭文件名；不匹配则不返回候选 | 官方公开 API、开放预印本；不生成或伪造下载 | 55 次尝试，3 候选，3 匹配；已验证条目 1 条（F50-015，`pdf_text_title_exact+author`） |

### 4.2 修复/完善既有来源

| 来源 | 机制与现状 | 第二轮线上真实表现 |
| --- | --- | --- |
| OpenAlex | API Key 支持 `Authorization: Bearer`；缓存 DOI/搜索；区分 429 预算耗尽与限流；失败不影响其他来源 | 当前 **未配置 `OPENALEX_API_KEY`**；50 篇期间元数据 15/50 标题、15/50 关键词 rate_limited；全文来源 openalex 113 次尝试 0 errors（全为已有 API 响应） |
| Semantic Scholar | 支持 `SEMANTIC_SCHOLAR_API_KEY`；匿名/有 Key 节流；429 Retry-After 有界退避与冷却；成功响应缓存；错误隔离 | Key **未配置**；元数据标题 42/50、关键词 47/50 为 rate_limited（匿名池）；全文 Semantic Scholar 113 次尝试 0 errors，97 候选 |
| CORE | 已有 `CoreSearchService` 与 `CoreSource`，读取 `CORE_API_KEY`；未配置明确 `not_configured` 且 attempts/candidates 为 null | Key **未配置**；全文与元数据均为 `not_configured`，不计成功、不计零命中 |
| Unpaywall、Europe PMC、PMC、DOAJ、HAL、Zenodo、Figshare、arXiv、bioRxiv | 既有来源保留；新增统一诊断字段、超时/限流隔离；新增 OpenAIRE Graph v2/OSF 后总全文来源从 14 增至 **16**（不含 manual-only BASE/SSRN） | 见第七节来源成功率/超时率 |

### 4.3 新来源净新增（严格口径）

- **新增元数据来源净新增目标论文（标题前 10）**：`F50-036`，**1 篇**。
- **新增元数据来源净新增目标论文（关键词前 10）**：`F50-044`、`F50-047`，**2 篇**。
- **新增全文来源严格独占验证论文**：**0 篇**（`phase8_round2_comparison.json → strict_only_new_fulltext_source_verified_paper_count = 0`）。
  - 新增来源参与验证的论文有 **8 篇**：F50-005、F50-015、F50-017、F50-035、F50-040、F50-041、F50-046、F50-047（OpenAIRE Graph v2 覆盖 7 篇，OSF 覆盖 F50-015；OpenAIRE Graph 8 条已验证条目 + OSF 1 条 = 9 条）。
  - 但这 8 篇都同时有基线来源（OpenAlex/OpenAIRE/HAL）经正文核验的 PDF；其中 F50-005 第一轮已验证，其余 7 篇属于本轮净新增验证论文，但**不是仅靠新来源找到**。
  - 因此不能宣称“新来源净新增 >0”；本轮 12→20 的净增 9 篇来自严格身份核验 + 候选覆盖共同提升。

---

## 五、同一 50 篇国外论文线上对比测试

### 5.1 测试方法

- 固定数据集：`phase8_followup_papers_50.json`，国家分布：美国 16、英国 10、德国 8、法国 6、其他欧洲 10；学科：计算机与 AI 12、信息安全 6、医学 11、工程 10、经济与社会科学 11。
- 每篇 4 个真实线上请求：DOI 全文发现、完整标题综合检索、关键词综合检索、非 DOI 全文发现；另对已验证/失败候选做 `/api/pdf/verify` 复核。
- 全局限速 3.6 秒/请求起始（约 16.7 次/分钟，低于 20 次/分钟/IP 限制），6 个 worker 处理慢速全文请求；不使用 Mock。
- 原始结果：`phase8_round2_online_50_results.json`（50/50 完成，200/200 个业务请求 HTTP 200；日志 `data/phase8_round2_online_50.log`）；对比派生：`phase8_round2_comparison.json`。
- 两轮对比使用同一批 50 个 DOI/标题，发布日期为上一轮 `phase8_online_50_results.json` 与本轮结果，均为真实线上结果。

### 5.2 修改前后指标对比

| 指标 | 第一轮（`8e2a386` 之前实际功能） | 第二轮（`82a2faa`） | 变化 |
| --- | ---: | ---: | --- |
| DOI 元数据命中独立论文 | 50 | 50 | 0 |
| 标题检索前 10 命中 | 50 | 50 | 0 |
| 关键词检索前 10 命中 | 23 | 22 | -1（线上实时波动/标题派生关键词搜索） |
| 非 DOI 精确匹配目标 DOI | 45 | 44 | -1（实时波动；5 篇匹配其他版本 DOI，1 篇未匹配） |
| 元数据任一检索命中 | 50 | 50 | 0 |
| 全文候选独立论文 | 50 | 50 | 0 |
| PDF 候选独立论文 | 44 | 45 | +1 |
| 有效 PDF 文件数（URL 去重） | 16 | **35** | +19 |
| 有效 PDF 候选条目数 | 18 | **48** | +30 |
| 至少 1 个已验证 PDF 独立论文 | 12 | **20** | +8 |
| 严格身份确认 PDF 独立论文（`match`） | 2 | **20** | +18 |
| 合法免费全文独立论文 | 12 | **20** | +8 |
| 已验证作者接收稿论文 | 1 | **6** | +5 |
| 已验证机构库版本论文 | 11 | **18** | +7 |
| 已验证正式出版版论文 | 5 | **8** | +3 |
| 结果状态 `free_pdf / landing_only / pdf_unverified / no_free_fulltext` | 12 / 38 / 0 / 0 | **20 / 24 / 3 / 3** | 新增 B/D 两类真实状态 |

**严格 12→20 的净增 9 篇（`phase8_round2_comparison.json → net_new_verified_paper_ids`）**：
`F50-006`、`F50-014`、`F50-015`、`F50-030`、`F50-035`、`F50-037`、`F50-040`、`F50-041`、`F50-042`。

**减少 1 篇**：`F50-044`（10.1002/adhm.202501014）。第一轮旧口径下其 Zenodo PDF 是 `verified` 但 `identity_status=unverified`（属于旧口径把身份未确认算 verified 的瑕疵）；第二轮严格口径下 Zenodo 链接 unavailable/未确认，不计 verified，因此为真实口径修正，非有效全文回退。

### 5.3 身份核验结果

- 48 条已验证候选的置信度/依据：
  - `high + pdf_text_doi_exact`：27 条
  - `medium + pdf_text_title_exact+author`：9 条
  - `high + pdf_text_title_exact+author`：8 条
  - `medium + pdf_text_doi_exact`：4 条
- 20 篇身份确认独立论文全部满足 `identity_status=match`；`high=35` 条、`medium=13` 条（按候选条目计）。
- 版本类型（48 条）：preprint 20、unknown 9、accepted_manuscript 8、published_pdf 6、version_of_record 5。
- 许可（48 条）：unknown 24、cc_by 12、cc_by_nc_sa 4、open_license_other 4、cc_by_nc_nd 2、cc_by_nc 2；unknown 不宣称可再分发。
- 已验证来源条目：openalex 23、openaire 12、openaire_graph 8、arxiv 3、osf_preprints 1、hal 1。
- 全部候选验证状态（192 条聚合候选）：`verified 48`、`unverified 88`、`unavailable 33`、`blocked 37`、`invalid 12`；身份 `mismatch` 或“错误 PDF 为 verified”的样本 **0 条观察到**。

### 5.4 分类与国家组（第二轮）

| 类别 | 篇数 | 标题前10 | 关键词前10 | DOI元数据 | 非DOI匹配DOI | 有全文候选 | 有已验证PDF |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 计算机与 AI | 12 | 12 | 6 | 12 | 10 | 12 | 4 |
| 信息安全 | 6 | 6 | 2 | 6 | 6 | 6 | 5 |
| 医学 | 11 | 11 | 7 | 11 | 11 | 11 | 3 |
| 工程 | 10 | 10 | 2 | 10 | 9 | 10 | 2 |
| 经济与社会科学 | 11 | 11 | 5 | 11 | 8 | 11 | 6 |
| **合计** | **50** | **50** | **22** | **50** | **44** | **50** | **20** |

| 国家组 | 篇数 | 标题前10 | 关键词前10 | DOI元数据 | 非DOI匹配DOI | 有已验证PDF |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 美国 | 16 | 16 | 6 | 16 | 15 | 7 |
| 英国 | 10 | 10 | 4 | 10 | 8 | 3 |
| 德国 | 8 | 8 | 6 | 8 | 7 | 1 |
| 法国 | 6 | 6 | 2 | 6 | 5 | 3 |
| 其他欧洲 | 10 | 10 | 4 | 10 | 9 | 6 |

### 5.5 来源级实测统计（50 篇，第二轮）

**元数据来源（50 次标题 + 50 次关键词查询累计，来自线上 50 篇测试汇总）**

| 来源 | 标题 尝试/成功含空/失败 | 标题候选/匹配/独占 | 标题状态（ok/empty/失败类型） | 关键词 尝试/成功含空/失败 | 关键词候选/匹配/独占 | 关键词状态 |
| --- | --- | --- | --- | --- | --- | --- |
| Crossref | 50 / 47 / 3 | 1410 / 1409 / 1314 | ok 47, rate_limited 3 | 50 / 47 / 3 | 1410 / 1390 / 1273 | ok 47, rate_limited 3 |
| OpenAlex | 50 / 35 / 15 | 1003 / 992 / 910 | ok 35, rate_limited 15 | 50 / 35 / 15 | 1028 / 1018 / 861 | ok 35, rate_limited 15 |
| NCBI PubMed | 50 / 50 / 0 | 101 / 101 / 79 | ok 19, empty 31 | 50 / 50 / 0 | 1236 / 1236 / 1124 | ok 48, empty 2 |
| arXiv | 50 / 50 / 0 | 4 / 4 / 3 | ok 4, empty 46 | 50 / 50 / 0 | 1500 / 1500 / 1491 | ok 50 |
| Semantic Scholar | 50 / 8 / 42 | 142 / 119 / 101 | ok 8, rate_limited 42 | 50 / 3 / 47 | 90 / 90 / 65 | ok 3, rate_limited 47 |
| OpenAIRE | 50 / 50 / 0 | 127 / 125 / 63 | ok 50 | 50 / 50 / 0 | 1264 / 1257 / 1167 | ok 50 |
| Europe PMC | 50 / 50 / 0 | 19 / 19 / 0 | ok 19, empty 31 | 50 / 48 / 2 | 1376 / 1373 / 1294 | ok 47, empty 1, timeout 2 |
| DOAJ | 50 / 45 / 5 | 9 / 9 / 0 | ok 9, empty 36, error 4, forbidden 1 | 50 / 49 / 1 | 1061 / 1057 / 971 | ok 43, empty 6, timeout 1 |
| CORE | 0 / — / — | — | not_configured 50 | 0 / — / — | — | not_configured 50 |

**全文来源（50 次 DOI 全文发现）**

| 来源 | 尝试 | 成功/空/失败状态 | 候选总数 | 50 篇中已验证候选条目 | 说明 |
| --- | ---: | --- | ---: | ---: | --- |
| OpenAlex | 50 | ok 44, empty 6 | 146 | 23 | 既有主要来源 |
| Unpaywall | 50 | ok 44, empty 6 | 146 | 0 | 候选位置补全，验证归因到具体全文来源 |
| OpenAIRE | 50 | ok 42, empty 8 | 125 | 12 | 第一轮较多超时，本轮 50 篇全文阶段正常返回（元数据批量仍超时） |
| OpenAIRE Graph v2（新增） | 54 次事件（50 篇 + 矩阵） | ok 36, empty 14（50 篇） | 56（50 篇） | 8 | 新增机构库/作者稿发现；7 篇论文贡献已验证候选 |
| Semantic Scholar | 50 | ok 48, empty 2 | 48 | 0 | 全文阶段稳定（元数据 429 仍高） |
| PubMed Central | 50 | ok 11, empty 37, error 2 | 11 | 0 | 部分被 429/失败拦截，不计成功 |
| Europe PMC | 50 | ok 7, empty 43 | 9 | 0 | — |
| DOAJ | 50 | ok 8, empty 39, timeout 3 | 8 | 0 | — |
| HAL | 50 | ok 5, empty 44, timeout 1 | 5 | 1 | — |
| arXiv | 50 | ok 4, empty 46 | 4 | 3 | — |
| Figshare | 50 | ok 3, empty 47 | 3 | 0 | — |
| Zenodo | 50 | ok 1, empty 28, timeout 21 | 1 | 0 | 超时率高，真实失败 |
| OSF Preprints（新增） | 50 | ok 1, empty 48, timeout 1 | 1 | 1 | F50-015 验证通过 |
| bioRxiv/medRxiv | 50 | empty 50 | 0 | 0 | 本样本不匹配 |
| CORE | 0 | skipped 50 | 0 | 0 | 未配置 `CORE_API_KEY`，不计零命中 |
| OpenAlex 全文存档 | 0 | skipped 50 | 0 | 0 | 未配置 `OPENALEX_API_KEY`，不计零命中 |

**线上 `/api/sources/status` 快照（2026-12-21T15:07:40Z，`phase8_round2_online_source_diagnostics.json`）中的 30 天事件累计错误率/超时率/限流率**

| 来源 | 尝试 | 错误 | 错误率 | 超时率 | 429/限流率 | 平均延迟 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 全文 OpenAlex | 113 | 0 | 0% | 0% | 0% | 0.1（缓存/快速） |
| 全文 OpenAIRE | 113 | 48 | 42.5% | 42.5% | 0% | 6562 |
| 全文 OpenAIRE Graph v2 | 54 | 0 | 0% | 0% | 0% | 1936 |
| 全文 Semantic Scholar | 113 | 0 | 0% | 0% | 0% | 2609 |
| 全文 Europe PMC | 113 | 17 | 15.0% | 14.2% | 0% | 7994 |
| 全文 Zenodo | 113 | 25 | 22.1% | 22.1% | 0% | 4641 |
| 全文 PMC | 113 | 3 | 2.7% | 0% | 2.7% | 1645 |
| 全文 DOAJ | 113 | 4 | 3.5% | 3.5% | 0% | 2576 |
| 全文 OSF Preprints | 55 | 1 | 1.8% | 1.8% | 0% | 3275 |
| 全文 HAL | 113 | 1 | 0.9% | 0.9% | 0% | 3110 |
| 全文 arXiv | 113 | 1 | 0.9% | 0.9% | 0% | 2051 |
| 全文 Figshare / bioRxiv | 113 | 0 | 0% | 0% | 0% | 3563 / 0 |
| 元数据 Crossref | 317 | 11 | 3.5% | — | 3.5% | 8893 |
| 元数据 OpenAlex | 319 | 102 | 32.0% | — | 16.3%（另含预算/其他 429） | 6284 |
| 元数据 Semantic Scholar | 314 | 289 | 92.0% | — | 92.0% | 4180 |
| 元数据 OpenAIRE | 314 | 124 | 39.5% | — | 0% | 11580 |
| 元数据 Europe PMC | 315 | 76 | 24.1% | — | 0% | 12706 |
| 元数据 DOAJ | 315 | 24 | 7.6% | — | 0% | 7456 |
| 元数据 PubMed / arXiv | 217 / 315 | 0 | 0% | — | 0% | 4398 / 7200 |

> 注：全文 attempts 为 30 天窗口事件累计（包括第一轮与第二轮）；元数据 attempts 同样为窗口累计。`matched_papers` 为事件累计非去重独立论文数。

---

## 六、PDF 身份验证失败/待确认案例与误判检查

### 6.1 身份待确认（B 类 `pdf_unverified`）3 篇

| 编号 | DOI | 情况 |
| --- | --- | --- |
| F50-031 | 10.1093/eurpub/ckaf161.331 | figshare 候选 unverified（正文证据不足），openalex 分别 blocked / invalid；无 verified PDF |
| F50-032 | 10.1002/eng2.12390 | figshare unverified；openaire 5 条 unverified（`source_match`，正文未确认）；openalex 3 条 blocked；无 verified PDF |
| F50-039 | 10.3233/bme-171629 | HAL 1 条 unverified，Semantic Scholar 1 条 unverified(`source_match`)；无 verified PDF |

这些论文的 PDF 即使 HTTP 可达，也因正文未出现足够 DOI/标题+作者证据而不计入 verified；前端显示“找到 PDF 文件，论文身份待确认”，不显示为下载成功。

### 6.2 线上代表/失败候选复核（`phase8_round2_verify_candidates_online.json`，8 条）

- 8 条重新调用 `/api/pdf/verify` 的候选均未被判为 verified：`blocked 3`、`invalid 3`、`unavailable 2`。
- 具体：
  - F50-023（Cambridge repository PDF）：检查超时 `unavailable`，不判 verified。
  - F50-034、F50-020、F50-010：来源站点 HTTP 403 `blocked`，不判 verified。
  - F50-038：HTTP 404 `unavailable`。
  - F50-002：HTTP 200 返回网页不是 PDF，`invalid`。
  - F50-040 某条候选、F50-035 某条候选：检测到 PDF 危险动作（`/JavaScript` 等对象）判 `invalid`；这两篇论文另有其他通过正文身份核验的合法 PDF 候选，因此按 URL 逐条拒绝，不按论文整体放行。
- 观察结论：失效、403、网页伪装、超时、含危险动作的链接均未被判为 verified；**测试样本中错误 PDF 误判为 verified = 0 条，失效链接误判为可下载 = 0 条**。该数字是测试样本观察值，不构成对所有未来 URL 的数学保证。

### 6.3 前端四类状态线上验证（`phase8_round2_ui_results.json`，Playwright 真实线上页面）

- 状态 A（`10.1177/19485506241248271`，F50-015）：显示“A · 已确认论文身份并找到合法免费 PDF”；console_errors = []；截图 `phase8_round2_evidence/online_state_A_f50_015.png`。
- 状态 B（`10.1093/eurpub/ckaf161.331`，F50-031）：显示“B · 找到 PDF 文件，论文身份待确认”；preview_buttons=0、download_links=1（仅原始链接，不是已验证下载）；console_errors = []；截图 `online_state_B_f50_031.png`。
- 状态 C（`10.1080/03007995.2020.1734782`，F50-009）：显示“C · 已找到论文来源页面，暂未找到可验证 PDF”；preview_buttons=0；console_errors = []；截图 `online_state_C_f50_009.png`。
- 状态 D（`10.1148/ryai.2019190058`，F50-002）：显示“D · 暂未找到合法免费全文（可能仅有付费或受限版本）”；preview_buttons=0；console_errors = []；截图 `online_state_D_f50_002.png`。

---

## 七、本地自动化测试报告

- 命令：`.\.venv\Scripts\python.exe -m pytest -q --tb=short`
- 最终结果：**179 passed, 321 warnings in 169.13s**（日志 `data/phase8_round2_pytest_local.log`）。
- 基线第一轮 168 项测试全部通过，新增 `tests/test_phase8_round2.py` 11 项全部通过，共 179 项。
- 覆盖项：PDF 文本提取（标题/DOI/作者/年份/期刊）、标题+作者无 DOI 匹配、证据不足 unverified、错误 DOI mismatch、扫描版无文本层 unverified、PDF 服务严格 verified 门槛、缓存键作者/年份/许可与版本升级、聚合器不将身份待确认计 verified、OSF 官方 API 解析与错配拒绝、OpenAIRE Graph v2 仅解析 OPEN 实例、OpenAlex Authorization Header/缓存/预算 429 分类。
- 已验证旧测试未退化：`tests/test_phase5.py`、`tests/test_phase7.py` 中受严格身份口径/新来源数量影响的断言同步更新后通过。
- 已知历史日志 `data/phase8_round2_pytest_local_1.log` 曾出现 2 个旧测试失败（PDF 夹具不含真实文本层），随后通过更新测试夹具（含真实可提取文本）修复；最终日志为 179 passed，不隐瞒该修复过程。

---

## 八、线上 API 测试报告与来源诊断

- 线上基础检查：
  - `GET /health` → HTTP 200 `{"status":"ok","service":"paperfind","version":"1.0.0"}`。
  - `GET /api/sources/status` → HTTP 200，完整 JSON 快照保存 `phase8_round2_online_source_diagnostics.json`；`metadata_source_diagnostics` 9 条，`fulltext_diagnostics` 18 条（含新增 `openaire_graph`、`osf_preprints`，以及 `base`/`ssrn` manual_only）。
  - `metrics_persistence`：`persistent_fulltext_sources=16`、`persistent_metadata_sources=9`、`source=postgresql:source_metric_events`；`api_key_configuration` 明确列出 `CORE_API_KEY=false`、`OPENALEX_API_KEY=false`、`SEMANTIC_SCHOLAR_API_KEY=false`、`UNPAYWALL_EMAIL=true`（仅布尔，不输出值）。
  - CORE、OpenAlex 全文存档状态 `not_configured`，`attempts/candidates/matched_papers=null`，未伪造成 0 命中。
- 50 篇线上执行：
  - 4 类业务请求共 200 次，`http_200_counts` 全部 50/50；完成 50/50；实际生成时间 2026-12-21T15:07:39Z。
  - 关键响应样本：`phase8_round2_smoke_f50_015.json`（F50-015 HTTP 200，耗时 19.52s，含 OSF 新候选与身份证据字段）。
  - 线上候选复核：`phase8_round2_verify_candidates_online.json`（8 条失败/代表候选全部未判 verified）。
- 50 篇测试执行时的来源诊断错误已如实记录在第七节和诊断快照中；OpenAIRE 元数据仍有较高超时率、OpenAIRE 全文 42.5% 超时、Semantic Scholar 匿名 429 高；没有因为单个来源失败而使整次搜索失败（所有 200 个业务请求均 HTTP 200 返回）。

---

## 九、API Key 配置说明（未配置，不产生费用）

| 环境变量 | 用途 | 当前线上 | 获取方式 | 配置后的测试方法 |
| --- | --- | --- | --- | --- |
| `CORE_API_KEY` | CORE 机构库元数据检索 + DOI 全文候选；免费 | **未配置**（`not_configured`，接口 attempts/candidates 为 null） | https://core.ac.uk/services/api 注册申请免费 API Key | 在 Railway Variables 设置 `CORE_API_KEY` 后重新部署；`GET /api/sources/status` 确认 core 从 `not_configured` 变为 `configured_untested`；执行一次标题检索和一次 DOI 检索，确认 `source_diagnostics` 含 core 真实 attempts/candidates，`fulltext_diagnostics` 含 core 候选；检查日志/响应无 Key 明文 |
| `OPENALEX_API_KEY` | OpenAlex 更高搜索额度（免费账户每日约 $1 预算）；API 请求认证使用 `Authorization: Bearer`；OpenAlex 全文存档（按次计费）需该 Key 且可能消耗预算 | **未配置**；当前无 Key 元数据 429 明显 | https://help.openalex.org/quickstart/ 免费注册生成 Key；不要自行购买预付额度 | 设置 Key 后可调用 `/api/search/multi?mode=title&q=...` 多次，查看 `openalex` 元数据 rate_limited 是否下降、`budget_limit_count` 字段是否准确；检查请求日志确认无 Key 泄露；只观察免费额度，不触发付费购买 |
| `SEMANTIC_SCHOLAR_API_KEY` | Semantic Scholar 提高配额（官方免费 Key 初始约 1 RPS；匿名共享池会 429） | **未配置**；匿名标题 42/50、关键词 47/50 rate_limited | https://www.semanticscholar.org/product/api 申请 Key | 设置后确认 `metadata_source_diagnostics.semantic_scholar` attempts 增加且 `rate_limited` 减少；确认 API Key 只在请求头中；观察 429 冷却/缓存行为 |
| `UNPAYWALL_EMAIL` | Unpaywall 合法联系邮箱 | **已配置** | 已有 | 无需改动 |

> 所有 Key 均不写入前端、代码仓库、日志或公开接口；`api_key_configuration` 仅输出 `configured` 布尔值与官方申请链接；未替用户申请 Key，未购买任何付费额度，未产生费用。

---

## 十、Railway 部署记录、迁移与回滚

### 10.1 Railway 部署记录

- 基线：`8e2a386`（第一轮文档提交）
- 功能提交：`578bc5e` → `69d841c` → `949bd2c` → `f3f2d6c` → `82a2faa`
- 当前最终功能 Deployment：`8ce6660a-43d5-45c3-a65c-d923cf14cc13`，SUCCESS，commit `82a2faa`，构建方式 DOCKERFILE，单副本 iad，健康检查 `/health`。
- 完整最近部署记录：`phase8_round2_railway_status.json`。
- 线上最终复核：`/health` 200；`/api/sources/status` 200；50 篇测试与 UI 状态截图均在最终功能部署上执行（时间 15:07–15:11Z）。

### 10.2 数据库迁移情况

- 本轮无新增 Alembic 迁移；`alembic heads` = `0005_phase8 (head)`。
- 未删除、未重建、未清空现有表；仅沿用现有 `paper_fulltext_sources` / `paper_versions` / `paper_version_files` / `fulltext_verification_records` / `repository_sources` / `source_metric_events` 等表写入新运行记录。
- 50 篇测试后 `discovery_store` 数据正常增长（见第二节），原用户/收藏/笔记数据未被修改。

### 10.3 回滚方案

1. Git 回滚：`git revert 82a2faa f3f2d6c 949bd2c 69d841c 578bc5e` 或直接回退到备份标签 `backup-before-phase8-round2`（`8e2a386`），重新推送并等待 Railway 部署 SUCCESS。
2. 无数据库 schema 变更，无需回滚迁移；本轮新增数据仅为现有表的历史运行记录/来源事件，可选择保留（不影响旧代码）或按备份时间点恢复（不删除用户数据）。
3. Redis 缓存：新缓存键（`pdf:check:v4`、DOI/multi 缓存键）与旧键并存，旧代码回退后可继续命中旧键；新键自然 TTL 过期，无需手动清理。
4. 回滚后检查：`/health` 200、`/api/sources/status` 200、旧首页 DOI 检索与个人文献库可访问。
5. 本轮不涉及任何付费 API 购买/扣费，无需账务回滚。

---

## 十一、失败案例、限制与未完成事项（如实披露）

1. **新来源严格净新增 = 0/50（未达到 >0 目标）**：`openaire_graph` 与 `osf_preprints` 参与了 8 篇论文的已验证 PDF（7 篇为本轮净新增验证论文），但这些论文同时也有基线来源经严格正文核验的 PDF；唯一仅新来源验证的 F50-005 第一轮已验证。**不能把 8 篇“新来源参与验证”写成“新来源独占净新增 8 篇”**。
2. **新增元数据来源净新增仅 1 篇（标题）/2 篇（关键词）**：标题 F50-036、关键词 F50-044/F50-047；新元数据来源仍主要增加候选，而非替代基线来源。
3. **关键词检索目标前 10 命中 22/50（44%）**：关键词取自标题 3 个实词，不是完整标题查询；完整标题命中 50/50（100%）。没有把关键词命中率改口径充作标题指标。
4. **匿名 API 限流仍明显**：Semantic Scholar 元数据 289/314 失败（92% 为 429，冷却/节流后仅 8/50 标题成功）；OpenAlex 无 Key 元数据 102/319 错误，其中 52 为 429（含预算/限流）；需要用户免费申请 Key 才能稳定改善。
5. **超时**：OpenAIRE 全文阶段 48/113 超时（42.5%），元数据 124/314 错误；Zenodo 全文 25/113 超时（22.1%）；Europe PMC 全文 17/113 错误；这些来源被标记 degraded，不计成功命中；整次搜索仍返回 HTTP 200。
6. **38/50 仍无身份确认免费全文**：`landing_only 24`、`pdf_unverified 3`、`no_free_fulltext 3`；其中 3 篇 PDF 待确认（F50-031/032/039）严格未计 verified；大量医学/工程付费论文没有合法开放版本，按合规要求未抓取受限来源。
7. **旧口径假阳性剔除**：F50-044 从第一轮 verified 变为第二轮未验证（旧 Zenodo 链接不可用/身份未确认）；这是严格口径的正确结果，不是有效全文回退，但导致 12→20 净增为 9 而不是 10。
8. **50 篇测试均在最终功能版本 `82a2faa` 上执行**：本轮与上一轮不同，50 篇结果与部署版本一致；后续仅追加文档提交部署。
9. **未申请/未配置任何 API Key**：`CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 仍未配置；未产生任何费用；OpenAlex 全文存档仍 `not_configured`。
10. **未新增独立作者主页抓取/BASE/SSRN 抓取**：保持合规边界，BASE/SSRN 仅官方入口；新增关注官方 API 的 OpenAIRE Graph v2 与 OSF Preprints。

---

## 十二、交付文件清单

| 文件 | 内容 |
| --- | --- |
| `phase8_round2_audit.md` | 开发前审计、问题清单、修改方案、预计涉及文件、API Key 与回滚 |
| `phase8_round2_test_report.md` | 本报告 |
| `phase8_round2_online_50_results.json` | 同一 50 篇论文 × 4 类线上请求的完整原始响应摘要/逐篇结果 |
| `phase8_round2_comparison.json` | 两轮指标对比、净新增严格口径、误判复核汇总 |
| `phase8_round2_online_source_diagnostics.json` | 50 篇测试后 `/api/sources/status` 原始快照 |
| `phase8_round2_online_source_diagnostics_pre.json` | 50 篇测试前 `/api/sources/status` 原始快照 |
| `phase8_round2_verify_candidates_online.json` | 8 条代表/失败候选线上复核原始结果 |
| `phase8_round2_ui_results.json` | 线上 A/B/C/D 四类前端状态 Playwright 检查结果与 console_errors |
| `phase8_round2_smoke_f50_015.json` | F50-015 线上 DOI 全文发现完整响应样本 |
| `phase8_round2_railway_status.json` | Railway 部署记录原始 JSON |
| `phase8_round2_evidence/online_state_*.png` | 4 张线上状态截图 |
| `data/phase8_round2_pytest_local.log` | 本地 179 passed 日志（gitignored，本地产物） |
| `data/phase8_round2_online_50.log` | 50 篇线上测试执行日志（gitignored） |

最终线上地址：https://paperfind-production.up.railway.app/
最终功能提交：`82a2faa`；Railway Deployment：`8ce6660a-43d5-45c3-a65c-d923cf14cc13`（SUCCESS）。