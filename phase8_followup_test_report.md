# PaperFind 第八阶段专项补强测试报告

测试日期：2026-12-21（UTC+8）
线上地址：https://paperfind-production.up.railway.app/
报告口径：**本地测试与线上测试分开记录**；所有数字来自实际运行输出文件，未把本地结果写成线上结果。

## 一、部署与版本

| 项目 | 值 |
| --- | --- |
| 起点版本 | `e113dd4`（Phase 8 原版本，功能提交 `2fab7ff`） |
| 第一次修复提交 | `be5efa4`（来源诊断修复、高级检索新增来源、Semantic Scholar 退避/缓存） |
| 第一次修复 Railway Deployment | `8a5c7faf-34d8-46e2-b10e-063879a679e2`（SUCCESS） |
| 最终修复提交 | `4b367de`（`search:multi` 缓存键 v3→v4，避免旧缓存返回旧版诊断字段） |
| 最终 Railway Deployment | `b896db0c-ca16-4240-8b63-17143c2c584b`（SUCCESS） |
| `/health` | HTTP 200 `{"status":"ok","service":"paperfind","version":"1.0.0"}` |
| 数据库迁移 | 无新增迁移；保留 `0005_phase8`；保留原有数据库和用户数据 |
| 报告/测试数据提交 | 交付文件位于本次后续文档提交（见 Git 日志） |

> 50 篇线上测试在第一次修复部署 `be5efa4` 上执行；之后的 `4b367de` 仅将多方式检索缓存键由 `search:multi:v3` 改为 `search:multi:v4`（1 行代码），用于避免升级前写入 Redis 的旧诊断缓存继续返回 `matched=fetched`、`unique_papers=null` 的旧结构。来源矩阵测试和最终诊断快照在最终部署 `4b367de` 上重新执行。
>
> 为什么需要缓存键升级：重跑矩阵时发现，使用与 Phase 8 旧测试相同的查询会命中 Redis 中旧结构缓存，返回 `unique_papers: null` 且 `matched` 等于 `fetched`；升级缓存键后重跑，`unique_papers` 和去重后的 `matched` 均正确返回。这是本次审计发现的真实问题并已修复。

## 二、本地测试结果

### 2.1 完整 pytest 回归

- 命令：`.\.venv\Scripts\python.exe -m pytest -q --tb=short`
- 结果：**168 passed, 321 warnings**（原 163 项全部保留通过 + 新增 `tests/test_phase8_followup.py` 5 项全部通过；日志 `data/phase8_followup_pytest_local.log`）。
- 新增测试覆盖：
  1. 元数据来源显式目录（9 个）及状态映射；CORE 未配置为 `not_configured` 且 `attempts/candidates/matched_papers=null`；旧污染键 biorxiv/pmc/unpaywall/openalex_content 不进入元数据诊断；`matched_total` 映射正确；
  2. Semantic Scholar 长 `Retry-After` 快速失败并保持冷却，第二次调用不再请求上游；
  3. Semantic Scholar 成功响应缓存命中；
  4. 综合检索单次 `source_diagnostics` 的 `matched`/`unique_papers` 去重统计正确；缓存命中不增加持久化 attempts；`/api/sources/status` 元数据诊断无全文来源污染；
  5. 高级检索标题种子下真实调用新增元数据来源（Semantic Scholar/OpenAIRE/Europe PMC/DOAJ，CORE 未配置跳过），持久化诊断无污染。
- 修改的原测试：`tests/test_advanced_search.py` 中 429 的诊断状态由宽泛 `error` 精确为 `rate_limited`（行为改进，断言同步更新）。
- 编译检查：`python -m compileall app` 通过。

### 2.2 本地与线上边界

- 本次没有重新执行本地 200 篇全文基准（沿用第八阶段原报告结果，仍保留在 `phase8_local_results.json`，未改动）。
- 本报告的 50 篇测试、来源矩阵、最终来源诊断快照均为**线上 Railway 真实请求**，与本地 pytest/旧本地基准严格分开。

## 三、50 篇国外论文线上测试集

文件：`phase8_followup_papers_50.json`

- 构建方式：真实 Crossref REST API `/works`：按 `query.affiliation`（美国/英国/德国/法国/其他欧洲高校或机构）+ `query.bibliographic`（学科关键词）+ `from-pub-date:2015-01-01` + `until-pub-date:2025-12-31` + `type:journal-article` 获取候选；仅收录作者 affiliation 明确包含目标机构/国家的论文，逐篇保存真实 DOI、标题、作者、期刊、年份、Crossref 元数据来源和 `affiliation_evidence`。
- 说明：原本尝试用 OpenAlex API 构建测试集，但本地网络无 OpenAlex Key 的无 Key 免费预算（$0.10/天共享）耗尽，连续返回 HTTP 429 `Insufficient budget`，因此改用真实的 Crossref 元数据构建；这也成为审计报告中建议申请免费 OpenAlex Key 的实测依据。
- 分布（50 篇）：

| 维度 | 分布 |
| --- | --- |
| 国家/地区组 | 美国 16、英国 10、德国 8、法国 6、其他欧洲 10（瑞士 2、荷兰 2、瑞典 2、比利时 1、意大利 1、西班牙 1、丹麦 1） |
| 学科类别 | 计算机与 AI 12、信息安全 6、医学 11、工程 10、经济与社会科学 11 |
| 年份 | 2015–2025 年 Crossref journal-article |

## 四、线上 50 篇测试执行与总览

脚本：`.tools/phase8_followup_online_50.py`
执行方式：50 篇 × 4 个请求 = **200 次真实线上请求**；全局限速 **3.8 秒/请求起始**（约 15.8 次/分钟，低于公开实例 20 次/分钟/IP 限制）；6 个并发 worker 处理慢速全文请求（实际起始仍由全局 Pacer 串行限速）；无 Mock。测试完成时间约 20:05–20:26 CST；输出 `phase8_online_50_results.json`。

### 4.1 请求与元数据命中

- 四类请求 HTTP 200：标题检索 **50/50**、关键词检索 **50/50**、DOI 全文发现 **50/50**、非 DOI 全文发现 **50/50**；没有 HTTP 4xx/5xx/429 响应。
- 并发批量下平均请求耗时（含服务端多来源并发与上游慢请求等待，不代表单用户延迟）：标题 36,372 ms、关键词 39,052 ms、DOI 全文 34,451 ms、非 DOI 发现 33,330 ms。来源矩阵顺序请求示例：标题 22.4 s、关键词 24.4 s、作者 23.4 s、ORCID 1.8 s、ISSN 5.7 s。

| 指标（口径见 `phase8_online_50_results.json → summary.metric_definitions`） | 实测结果 |
| --- | ---: |
| DOI 检索返回真实且 DOI 一致的论文元数据 | **50/50（100%）** |
| 标题检索目标命中前 10 | **50/50（100%），全部 rank=1** |
| 关键词检索（每篇标题提取 3 个实词）目标命中前 10 | **23/50（46%）** |
| 元数据命中并集（标题/关键词/DOI 任一命中） | **50/50（100%）** |
| 非 DOI 全文发现精确匹配目标 DOI | **45/50（90%）** |
| 非 DOI 全文发现匹配到同一论文的其他版本 DOI | **5/50（10%）**（见下表，未计为精确 DOI 命中） |

非 DOI 发现未匹配目标 DOI 的 5 篇（均为真实 API 返回，未伪造）：

| 编号 | 目标 DOI | 非 DOI 发现返回的 DOI | 匹配依据 | 说明 |
| --- | --- | --- | --- | --- |
| F50-015 | 10.1177/19485506241248271 | 10.31234/osf.io/gu4pv | title_exact+author_year | OSF 预印本版本 DOI，与目标期刊论文同标题/作者/年份 |
| F50-017 | 10.1029/2025jh000864 | 10.22541/essoar.175244520.03337116/v1 | title_similar+author_year | ESSOAr 预印本版本 DOI |
| F50-025 | 10.1080/21582041.2023.2188486 | 10.2139/ssrn.4446099 | title_exact+author_year | SSRN 工作论文版本 DOI |
| F50-032 | 10.1002/eng2.12390 | 10.22541/au.159378849.92568719 | title_similar+author_year | Authorea 预印本版本 DOI |
| F50-035 | 10.1029/2024jh000264 | 10.5194/egusphere-egu24-8578 | title_exact+author_year | EGU 会议摘要版本 DOI |

> 这些记录是同一论文的不同版本（预印本/工作论文/会议摘要），不是不同论文被误合并；但非 DOI 入口无法区分“用户要找的正式版 DOI”与“最早匹配的公开版本 DOI”，因此严格口径只计 45/50 精确目标 DOI。后续如用户提供 DOI，应始终以 DOI 为准。

### 4.2 免费全文与 PDF 验证（核心指标）

| 指标 | 实测结果 |
| --- | ---: |
| 有全文候选的独立论文（DOI 全文发现 `candidate_count>0`） | **50/50（100%）** |
| 有 PDF 候选的独立论文（候选中至少一条有非空 `pdf_url`，含未验证） | **44/50（88%）** |
| 真实验证通过 PDF 候选条目数（`is_verified_pdf=true`，未去重 URL） | **18** 条 |
| 真实验证通过 PDF 文件数量（按规范化 `pdf_url` 去重，缺失用 `source_url`） | **16** 个 |
| 至少有一个验证通过 PDF 的独立论文 | **12/50（24%）** |
| 身份确认匹配的独立论文（严格：已验证 PDF 的 `identity_status=="match"`） | **2/50**（F50-045、F50-046，PDF 头部出现目标 DOI） |
| 身份确认匹配（宽松：`match/source_match` 或 DOI 查询匹配依据） | **2/50**（其余 10 篇已验证 PDF 因文件头未检出 DOI/标题证据标为 `unverified`，并非 `mismatch`，未冒充身份已确认） |
| 免费获取的独立论文（≥1 个 `verified` 合法开放 PDF） | **12/50（24%）** |
| 有已验证作者接受稿（`accepted_manuscript`）的独立论文 | **1/50**（F50-047，OpenAlex 候选，已验证） |
| 有已验证机构库/仓储版本候选的独立论文 | **11/50**（host_type=repository 或 OpenAIRE/arXiv/DOAJ/PMC 等） |
| 有已验证正式出版版（`version_of_record`/`published_pdf`）的独立论文 | **5/50** |
| DOI 全文发现 `result_state` | `free_pdf` 12、`landing_only` 38（未找到合法免费全文时如实返回来源页面，不伪造下载链接） |
| 非 DOI 全文发现结果 | 50/50 进入 `doi_full_discovery`；有候选 50/50；有已验证 PDF 11/50（比直接 DOI 查询少 1 篇） |

**候选验证状态分布（聚合后 `pdf_sources` 候选共 153 条；各来源原始候选累计 400 条，经聚合去重/上限后为 153 条）**：`verified` 18、`unverified` 34、`unavailable` 81、`blocked` 14、`invalid` 6。
**已验证 PDF 版本类型（18 条）**：preprint 8、version_of_record 4、unknown 3、published_pdf 2、accepted_manuscript 1。
**已验证 PDF 许可类别（18 条）**：unknown 7、cc_by 6、cc_by_nc_nd 2、cc_by_nc_sa 2、open_license_other 1；许可不明不宣称可再分发。
**已验证 PDF 来源**：OpenAlex 15、arXiv 2、OpenAIRE 1（按候选条目计；同一 PDF 可被多个来源发现，文件数按 URL 去重后为 16）。
**聚合后候选来源分布**：OpenAlex 101、OpenAIRE 13、Semantic Scholar 13、DOAJ 6、Europe PMC 5、HAL 5、arXiv 4、Figshare 3、PMC 2、Unpaywall 1（共 153 条聚合后候选；各来源原始候选累计 400 条，最终按论文/URL 去重并受聚合候选上限约束）。

### 4.3 分类与国家组结果

| 类别 | 篇数 | 标题前10命中 | 关键词前10命中 | DOI元数据 | 非DOI匹配DOI | 有全文候选 | 有已验证PDF |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 计算机与 AI | 12 | 12 | 6 | 12 | 10 | 12 | 3 |
| 信息安全 | 6 | 6 | 3 | 6 | 6 | 6 | 3 |
| 医学 | 11 | 11 | 7 | 11 | 11 | 11 | 0 |
| 工程 | 10 | 10 | 1 | 10 | 9 | 10 | 3 |
| 经济与社会科学 | 11 | 11 | 6 | 11 | 9 | 11 | 3 |
| **合计** | **50** | **50** | **23** | **50** | **45** | **50** | **12** |

| 国家/地区组 | 篇数 | 标题前10命中 | 关键词前10命中 | DOI元数据 | 非DOI匹配DOI | 有已验证PDF |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 美国 | 16 | 16 | 6 | 16 | 15 | 4 |
| 英国 | 10 | 10 | 5 | 10 | 8 | 3 |
| 德国 | 8 | 8 | 7 | 8 | 7 | 0 |
| 法国 | 6 | 6 | 2 | 6 | 5 | 0 |
| 其他欧洲 | 10 | 10 | 3 | 10 | 10 | 5 |

> 该 50 篇为按国家/学科分层抽样的真实样本，不是全球随机样本；12/50（24%）已验证 PDF 只代表此样本，不是 PaperFind 的全球总体覆盖率。样本中大量为出版社付费论文/临床医学论文，且无 CORE/OpenAlex Key，符合“找不到就明确显示来源入口”的预期。

### 4.4 标题/关键词检索来源级诊断（50 次查询累计）

**标题检索（50 次）**

| 来源 | 尝试 | 成功(含空) | 失败 | 空结果 | 候选累计 | 去重匹配累计 | 独占候选累计 | 状态分布 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Crossref | 50 | 50 | 0 | 0 | 1499 | 1498 | 1409 | ok 50 |
| OpenAlex | 50 | 36 | 14 | 0 | 1033 | 1022 | 940 | ok 36 / rate_limited 14 |
| PubMed | 50 | 50 | 0 | 31 | 101 | 101 | 80 | ok 19 / empty 31 |
| arXiv | 50 | 50 | 0 | 46 | 4 | 4 | 3 | ok 4 / empty 46 |
| Semantic Scholar | 50 | 3 | 47 | 0 | 61 | 60 | 49 | ok 3 / rate_limited 47 |
| OpenAIRE | 50 | 9 | 41 | 0 | 37 | 36 | 27 | ok 9 / timeout 41 |
| Europe PMC | 50 | 32 | 18 | 23 | 9 | 9 | 0 | ok 9 / empty 23 / timeout 14 / error 4 |
| DOAJ | 50 | 44 | 6 | 35 | 9 | 9 | 0 | ok 9 / empty 35 / timeout 1 / error 4 / forbidden 1 |
| CORE | 0 | - | - | - | - | - | - | not_configured 50（跳过，不计零命中） |

- 标题目标前 10 的来源归属（可多来源）：Crossref 50、OpenAlex 34、PubMed 15、OpenAIRE 9、DOAJ 8、Europe PMC 8、Semantic Scholar 3、arXiv 1。
- **新元数据来源净新增目标论文（仅新来源且无基线来源）：0/50**。本样本每个目标论文在前 10 均有基线来源（主要是 Crossref/OpenAlex）同时覆盖；新来源增加了候选宽度和版本线索，但没有带来“基线完全找不到”的目标论文。
- 候选级 `unique_papers_total` 只是候选集合中仅由该来源返回的候选论文累计（如 Crossref 1409、OpenAlex 940、Semantic Scholar 49、OpenAIRE 27），不是“新来源净新增目标论文”，两者不能混用。

**关键词检索（50 次）**

| 来源 | 尝试 | 成功(含空) | 失败 | 空结果 | 候选累计 | 去重匹配累计 | 独占候选累计 | 状态分布 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Crossref | 50 | 50 | 0 | 0 | 1500 | 1481 | 1370 | ok 50 |
| OpenAlex | 50 | 34 | 16 | 0 | 1020 | 1010 | 873 | ok 34 / rate_limited 16 |
| PubMed | 50 | 50 | 0 | 2 | 1236 | 1236 | 1155 | ok 48 / empty 2 |
| arXiv | 50 | 50 | 0 | 0 | 1500 | 1500 | 1493 | ok 50 |
| Semantic Scholar | 50 | 1 | 49 | 0 | 30 | 30 | 16 | ok 1 / rate_limited 49 |
| OpenAIRE | 50 | 10 | 40 | 0 | 248 | 247 | 239 | ok 10 / timeout 40 |
| Europe PMC | 50 | 19 | 31 | 1 | 528 | 528 | 506 | ok 18 / empty 1 / timeout 30 / error 1 |
| DOAJ | 50 | 50 | 0 | 6 | 1091 | 1087 | 1042 | ok 44 / empty 6 |
| CORE | 0 | - | - | - | - | - | - | not_configured 50 |

- 关键词目标前 10 的来源归属：Crossref 20、OpenAlex 17、PubMed 6、OpenAIRE 2、Europe PMC 1、DOAJ 1；新来源净新增目标论文 **0/50**（目标前 10 均同时含基线来源）。
- 结论：新增元数据来源确实被调用并返回候选，但在本 50 篇标题/关键词样本中没有带来“目标论文仅由新来源命中”的净新增；不能把候选级 `unique` 或调用次数宣传为覆盖率净增。

### 4.5 DOI 全文发现 14 来源实测（50 次 DOI 查询）

| 全文来源 | 50 次查询状态分布 | 尝试次数(非跳过) | 候选总数 | 说明 |
| --- | --- | ---: | ---: | --- |
| OpenAlex | ok 44 / empty 6 | 50 | 146 | 主要候选与已验证 PDF 来源（15 条验证通过） |
| Unpaywall | ok 44 / empty 6 | 50 | 146 | 提供 OA 位置/候选；最终验证通过记在具体来源上 |
| Semantic Scholar | ok 48 / empty 2 | 50 | 48 | 全文阶段基本正常（与元数据搜索 429 形成对比） |
| OpenAIRE | timeout 44 / ok 6 | 50 | 20 | 线上批量期间超时严重，实际降级 |
| PubMed Central | ok 12 / empty 38 | 50 | 12 | 医学/生命科学开放全文 |
| DOAJ | ok 8 / empty 42 | 50 | 8 | 开放获取期刊 |
| Europe PMC | ok 6 / timeout 14 / empty 29 / error 1 | 50 | 7 | 批量期间部分超时 |
| HAL | ok 5 / empty 45 | 50 | 5 | 线上可访问（与本地旧压测超时不同） |
| arXiv | ok 4 / empty 46 | 50 | 4 | 2 条验证通过 |
| Figshare | ok 3 / empty 47 | 50 | 3 | 线上可访问（与本地旧压测 403 不同） |
| Zenodo | ok 1 / empty 47 / timeout 2 | 50 | 1 | 偶发超时 |
| bioRxiv/medRxiv | empty 50 | 50 | 0 | 本样本无匹配 |
| CORE | skipped 50 | 0 | 0 | `not_configured`，未调用且不计零命中 |
| OpenAlex 全文存档 | skipped 50 | 0 | 0 | `not_configured`，未调用且不计零命中 |

## 五、线上来源诊断接口最终快照

文件：`phase8_online_source_diagnostics.json`（2026-12-21T12:26:00Z，50 篇测试完成后抓取，HTTP 200；最终矩阵快照在 `phase8_metadata_source_matrix.json`，时间略晚）。

- `metrics_persistence.source = postgresql:source_metric_events`
- `persistent_fulltext_sources = 14`，`persistent_metadata_sources = 9`，`window_days = 30`
- `discovery_store` 中 `source_metric_events` 已持久化大量真实事件（50 篇测试后继续增加）。
- `metadata_source_diagnostics`（9 个目录来源，必须与全量日志区分）：

| 来源 | 状态 | attempts | errors | 429 限流 | candidates（30 天事件累计） | matched_papers（30 天匹配事件累计） |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Crossref | degraded | 159 | 1 | 1 | 3569 | 3047 |
| OpenAlex | degraded | 160 | 50 | 50 | 2562 | 2073 |
| NCBI PubMed | normal | 110 | 0 | 0 | 1500 | 1342 |
| arXiv | normal | 158 | 0 | 0 | 1608 | 1511 |
| Semantic Scholar | degraded | 157 | 150 | 150 | 104 | 93 |
| OpenAIRE | degraded | 157 | 118 | 0 | 410 | 305 |
| Europe PMC | degraded | 158 | 68 | 0 | 593 | 551 |
| DOAJ | degraded | 158 | 11 | 0 | 1149 | 1108 |
| CORE | **not_configured** | null | null | 0 | null | null |

> matched_papers 为 30 天事件累计（同一论文在不同查询重复出现会重复计数，且包含测试期间 200+ 次检索），**不是去重独立论文数**；字段内 `matched_papers_semantics` 与响应顶层 `diagnostics_semantics` 已明确说明。单次请求去重结果以搜索响应 `source_diagnostics.matched/unique_papers` 为准。

- `fulltext_diagnostics` 重点来源字段（完整 16 行在 JSON 中）：

| 来源 | 状态 | attempts | candidates | matched_papers | verified_pdf_count | 超时/429/403 | 跳过/失败原因 |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| OpenAIRE | degraded | 58 | 26 | 7 | 1 | timeout 47 / 429 0 / 403 0 | OpenAIRE 响应超时。 |
| Semantic Scholar | normal | 58 | 49 | 49 | 0 | 0/0/0 | — |
| HAL | normal | 58 | 5 | 5 | 0 | 0/0/0 | — |
| Zenodo | degraded | 58 | 0 | 0 | 0 | timeout 3 / 0 / 0 | Zenodo 响应超时。 |
| Figshare | normal | 58 | 3 | 3 | 0 | 0/0/0 | — |
| CORE | not_configured | null | null | null | null | 0/0/0 | 未配置 CORE_API_KEY，已跳过 CORE 来源。 |
| OpenAlex 全文存档 | not_configured | null | null | null | null | 0/0/0 | 未配置 OPENALEX_API_KEY，已跳过 OpenAlex 全文存档（PDF / TEI XML）下载。 |

- 结论：`candidates/matched_papers=null` 只出现在未配置/跳过来源（CORE、OpenAlex 全文存档、BASE/SSRN manual_only、未尝试来源），属于正确的“未执行统计”；所有实际调用的来源均有非 null 的 attempts/candidates/matched 数值；`configured_untested` 不再错误地出现在未配置的 CORE 上。

## 六、逐模式来源参与矩阵（最终部署 `4b367de` 实测）

文件：`phase8_metadata_source_matrix.json`（真实线上请求，2026-12-21 约 20:30 CST 重跑，缓存键 v4）。

| 入口/模式 | HTTP/耗时 | 实际参与并返回候选的来源（candidates / 去重 matched / unique） | 实际失败/跳过 | 未参与（该模式未调用，不按零命中计） |
| --- | --- | --- | --- | --- |
| 首页 HTML | 200 / — | 不调用数据源；模式入口检查通过 | — | 全部（静态页面） |
| 综合 标题（total 58） | 200 / 22.4 s | Crossref 30/30/28；OpenAlex 30/30/28；PubMed 0/0/0；arXiv 0/0/0；DOAJ 0/0/0 | Semantic Scholar `rate_limited`；OpenAIRE `timeout`；Europe PMC `timeout`；CORE `not_configured` | — |
| 综合 关键词（total 71） | 200 / 24.4 s | Crossref 30/0/0；OpenAlex 30/11/10；PubMed 30/0/0；arXiv 30/19/19；Semantic Scholar 30/14/13；DOAJ 30/28/28 | OpenAIRE `timeout`；Europe PMC `timeout`；CORE `not_configured` | — |
| 综合 作者（total 33） | 200 / 23.4 s | Crossref 30/6/0；OpenAlex 30/30/19；PubMed 13/0/0；OpenAIRE 30/5/3；Europe PMC 12/0/0；DOAJ 9/5/0；arXiv 空 | Semantic Scholar `rate_limited`；CORE `not_configured` | — |
| 综合 ORCID（total 30） | 200 / 1.8 s | OpenAlex 30/30/30；PubMed 0/0/0 | — | Crossref、arXiv、Semantic Scholar、OpenAIRE、Europe PMC、DOAJ、CORE（该模式未调用） |
| 综合 ISSN（total 90） | 200 / 5.7 s | Crossref 30/30/30；OpenAlex 30/30/30；PubMed 30/30/30 | — | arXiv、Semantic Scholar、OpenAIRE、Europe PMC、DOAJ、CORE（该模式未调用） |
| 高级检索（total 104） | 200 / 34.5 s | Crossref 60/0/0；OpenAlex 60/18/17；PubMed 60/0/0；arXiv 40/18/18；Semantic Scholar 60/31/30；DOAJ 50/38/38 | OpenAIRE `timeout`；Europe PMC `timeout`；CORE `skipped`（未配置） | 该种子下 8 个可用元数据来源全部参与；CORE 仅跳过 |
| 非 DOI 全文发现 | 200 / 21.5 s | 标题身份：Crossref 6/匹配1；OpenAlex 6/匹配1；Europe PMC 1/1；arXiv 空；DOAJ 空；匹配到 DOI `10.1016/j.ins.2021.06.071` 后复用 14 来源全文发现（candidate 1, verified 0, 来源 Semantic Scholar 1 条候选；Zenodo 超时） | Semantic Scholar `rate_limited`；OpenAIRE/Europe PMC `timeout`；Zenodo 全文超时；CORE `skipped` | PubMed 不参与标题身份识别；CORE 未配置跳过 |
| 首页 DOI + 全文发现 | 200 / 0.48 s（热/缓存响应） | 返回 Information Sciences 论文元数据；14 来源全文状态：Semantic Scholar ok 1 候选，其余空/跳过/超时 | Zenodo timeout；CORE/OpenAlex 全文存档 skipped | 非元数据来源不参与元数据候选检索 |

> 说明：矩阵中 `executed=true` 表示该来源在本次请求中被真实调用（含 `rate_limited`/`timeout` 等真实请求结果），失败状态在 `status` 明确给出，不会把失败显示成成功；`unique` 为仅该来源返回的候选独立论文数。`non_doi_discovery` 路径的 unique 没有做二次归并，字段为 null（不伪造）。

**哪些来源真正参与了全球论文检索、哪些只用于全文、哪些未配置、哪些实际失败：**

- **真实参与元数据检索（可用且实际调用）**：Crossref、OpenAlex、NCBI PubMed、arXiv、Semantic Scholar（匿名大量 429，冷却/节流后部分成功）、OpenAIRE（元数据查询可用但本次批量大量超时）、Europe PMC（元数据可用但本次批量部分超时）、DOAJ。
- **已登记元数据适配器但未配置**：CORE（`CORE_API_KEY` 未配置，`not_configured`，不伪造成零命中）。
- **仅用于 DOI 全文/全文位置发现（不参与综合/高级元数据候选）**：Unpaywall、PubMed Central、HAL、Zenodo、Figshare、OpenAlex 全文存档（需 `OPENALEX_API_KEY`，当前未配置）、bioRxiv/medRxiv；BASE、SSRN 仅官方入口（manual_only，不自动抓取）。其中 Semantic Scholar、OpenAIRE、Europe PMC、DOAJ、CORE、arXiv 同时具有元数据与 DOI 全文两种能力。
- **实际失败/降级（本次测试真实结果）**：
  - Semantic Scholar 元数据：匿名共享池 429 严重（50 次标题 47 次 rate_limited、50 次关键词 49 次 rate_limited；30 天窗口 attempts 157 errors 150 rate_limit_count 150）；高并发/连续请求下仍难以获得稳定匿名配额，**申请免费 API Key 是首要改进项**。
  - OpenAlex：无 Key 共享日预算/速率限制导致元数据 429（30 天窗口 50/160 errors，50 次标题 14 次 rate_limited、关键词 16 次 rate_limited）；开发期间本地无 Key 预算已实际耗尽。**申请免费 OpenAlex Key 价值高**。
  - OpenAIRE / Europe PMC：本次线上批量期间元数据与全文多次 `timeout`（OpenAIRE 元数据 118/157 errors；全文 47/58 timeout；Europe PMC 元数据 68/158 errors；全文 14/50 timeout）；属于当前批量/上游稳定性问题，单次矩阵有成功也有超时，未计入命中。
  - DOAJ：元数据 11/158 errors（含少量 403/超时），多数查询正常；全文 8/50 有候选。
  - Zenodo 全文偶发超时（3/58），PMC 1 次 429，Figshare/HAL 线上本次正常返回候选（HAL 5、Figshare 3），与本地旧压测结果不同，按线上真实记录。
- **未配置/未启用付费**：CORE、OpenAlex 全文存档仍 `not_configured`；Semantic Scholar/OpenAlex Key 未配置；没有产生任何费用。

## 七、失败用例、已知问题与未完成事项

1. **50 篇样本中 38/50 仅找到来源页面/未能验证 PDF**：其中包含大量出版社收费/临床医学论文；结果如实返回 `landing_only` 与出版社/正规入口，没有伪造下载链接；同时验证状态包含 `unavailable 81 / blocked 14 / invalid 6 / unverified 34`，说明验证器拦截了失效/受限/HTML/非 PDF 资源，而不是把 HTTP 200 当成功。
2. **身份严格匹配比例低**：12 篇有已验证 PDF 的论文中仅 2 篇在 PDF 文件头直接出现目标 DOI（`identity_status=match`）；其余 10 篇的 PDF 有效但头部无 DOI/标题证据，被标为 `unverified`（不是 `mismatch`）。其中部分为 arXiv/预印本版本与目标论文 DOI 不同路径但经 DOI 来源索引匹配；报告严格区分“来源匹配”与“内容身份确认”，不把 `source_match` 冒充内容 `match`。
3. **非 DOI 入口版本选择**：5/50 匹配到同一论文的其他版本 DOI（OSF/SSOAr/SSRN/Authorea/EGU 等），不是精确目标 DOI；已逐条列出，不当作精确 DOI 命中。建议后续优先保留/展示多个匹配 DOI 由用户选择正式版。
4. **新增元数据来源净新增为 0（本样本目标级）**：本 50 篇标题/关键词前 10 命中中，目标均同时有基线来源覆盖；新来源增加了候选/版本线索但没有产生“仅新来源命中”的净新增独立目标论文。不把候选级 unique_papers 或调用量虚报成净新增覆盖率。
5. **无 Key 限流/超时明显**：Semantic Scholar、OpenAlex 429，OpenAIRE/Europe PMC 在批量并发下大量 timeout；50 篇测试在 6 并发慢请求下运行，平均单请求 33–39 秒，不能作为单用户延迟 SLA。正式使用建议申请免费 OpenAlex Key、Semantic Scholar Key、CORE Key（均免费，不自行购买付费额度）。
6. **旧数据库事件**：修复前写入的少量污染事件仍保留在 `source_metric_events`（未删除用户/历史数据），新接口已用显式目录过滤，不会展示为元数据来源；30 天后自然过期。
7. **50 篇测试部署与最终部署差异**：50 篇在 `be5efa4`（已含全部统计修复）执行；最终 `4b367de` 只改缓存键 v4，用于解决旧 Redis 缓存返回旧诊断结构的问题；矩阵与最终状态快照在 `4b367de` 重新实测。下一轮可选在最终版本上重跑 50 篇以获得完全同 commit 的 50 篇证据（本次未重跑，明确披露）。
8. **未执行项**：未重新测试 200 篇本地全文基准；未做新的用户注册/收藏/共享库测试（本次改动仅涉及搜索/诊断模块，完整 168 项本地回归覆盖旧功能）；未申请 Key、未启用付费。

## 八、交付文件

- `phase8_followup_audit.md`：审计报告（问题原因、修复清单、S2/CORE/OpenAlex 官方额度研究与配置测试方法）。
- `phase8_metadata_source_matrix.json`：逐入口/逐来源真实线上矩阵（含 `source_participation`、`unique_papers`、候选/失败状态、状态快照）。
- `phase8_online_50_results.json`：50 篇国外论文 × 标题/关键词/DOI 全文/非 DOI 全文真实线上记录及完整统计口径。
- `phase8_followup_papers_50.json`：50 篇真实论文数据集（真实 DOI/标题/作者/期刊/年份/机构国家/Crossref 来源）。
- `phase8_online_source_diagnostics.json`：50 篇测试后 `/api/sources/status` 完整原始 JSON 快照。
- `phase8_followup_test_report.md`：本报告。
- 本地日志：`data/phase8_followup_pytest_local.log`、`data/phase8_followup_online_50.log`、`data/phase8_followup_matrix.log`。
- 修改文件：`app/config.py`、`app/dependencies.py`、`app/routers/api.py`、`app/schemas.py`、`app/services/metadata_sources.py`、`app/services/metadata_diagnostics.py`（新增）、`app/services/multi_search.py`、`app/services/advanced_search.py`、`app/services/fulltext/identity_discovery.py`、`app/services/discovery_store.py`、`app/services/repository_discovery.py`、`tests/test_phase8_followup.py`（新增）、`tests/test_advanced_search.py`。

## 九、线上访问

https://paperfind-production.up.railway.app/

最终部署：`4b367de` / Deployment `b896db0c-ca16-4240-8b63-17143c2c584b`（SUCCESS）。