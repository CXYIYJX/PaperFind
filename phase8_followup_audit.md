# PaperFind 第八阶段专项补强审计报告

审计日期：2026-12-21（UTC+8）
审计对象：
- 线上地址：https://paperfind-production.up.railway.app/
- 审计前线上功能版本：`e113dd4`（代码功能提交 `2fab7ff` / Phase 8 原版本）
- 第一次修复部署：`be5efa4`（Railway Deployment `8a5c7faf-34d8-46e2-b10e-063879a679e2`，SUCCESS）
- 最终修复部署：`4b367de`（Railway Deployment `b896db0c-ca16-4240-8b63-17143c2c584b`，SUCCESS；多方式检索缓存键 v3→v4，避免旧缓存返回旧诊断字段）
- 本地项目：`C:\Users\26875\Doubao\chats\2026-12-20\new-chat\PaperFind`

> 本审计只做增量修复，没有重构项目、没有修改或清空数据库表结构、没有删除既有功能。所有修复先通过本地回归测试，再部署 Railway。

---

## 一、审计结论摘要

| 问题 | 审计结论（修复前） | 修复动作（be5efa4） |
| --- | --- | --- |
| `candidates` / `matched_papers` 大量为 null | **两种原因叠加**：① 未实际执行/未配置来源（如 CORE、OpenAlex 全文存档）按设计为 null，这是“未执行统计”，不是映射丢失；② 已执行来源的 `matched_papers` 映射错误——API 把 `candidate_searches`（有候选返回的请求次数）当作 matched_papers，且单次检索诊断把 `fetched` 直接复制到 `matched/matched_papers`，没有按去重后论文计算 | 新增 `matched_total` 聚合；单次响应 `source_diagnostics` 按合并去重后的论文重新计算 `matched`、`matched_papers`、`unique_papers`；30 天历史 `matched_papers` 明确标注为“命中事件累计，非去重独立论文”，未调用/跳过保持 null |
| 实际调用过的来源显示 `configured_untested` | ① 来源诊断缓存 `sources:status:v5` TTL 300 秒，且搜索后不失效，迁移/部署后首次读取可能仍是旧状态；② 状态计算只看 `attempts==0`，不看 `skip_reason`，导致未配置的 CORE 被显示成 `configured_untested`；③ 修复矩阵重跑时发现旧 Redis 缓存 `search:multi:v3` 仍返回升级前诊断（`matched=fetched`、`unique_papers=null`） | 缓存升级 `sources:status:v6` 并在非缓存检索写入诊断后立即失效；建立显式元数据来源目录，`CORE_API_KEY` 未配置固定为 `not_configured`；`configured_untested` 仅表示“已配置且确实 0 次真实调用”；`search:multi` 缓存键升级 v4，矩阵已在新缓存结构下重跑验证 |
| 新增元数据适配器是否真实参与综合检索 | **是**（Semantic Scholar、OpenAIRE、Europe PMC、DOAJ 在 title/keywords/author 模式真实并发调用；CORE 仅在配置 Key 后调用）。但 ORCID 模式只调用 OpenAlex/PubMed；ISSN 模式只调用 Crossref/OpenAlex/PubMed；PMID/arXiv 模式的 Crossref/OpenAlex DOI 补全调用此前未写入诊断 | 保留各模式真实参与范围，在 `phase8_metadata_source_matrix.json` 逐模式列明；为 PMID/arXiv 的 Crossref/OpenAlex 补全补齐来源诊断 |
| 新增来源是否参与高级检索 | **修复前不参与**：高级检索 `_fetch_candidates` 只调用 Crossref、OpenAlex、NCBI PubMed、arXiv；`source_diagnostics` 末尾追加的 7 条全文配置状态被 API 一并写入了 `role=metadata` 的 `source_metric_events`，造成元数据诊断污染 | 高级检索在 title/author/keywords 种子下接入 Semantic Scholar、OpenAIRE、Europe PMC、DOAJ、CORE（配置后），失败隔离；API 只持久化真实 `role=metadata_search` 诊断，排除 `fulltext_or_doi_enrichment` 与 `not_queried` |
| 每次检索是否写入 `source_metric_events` | **部分正确**：`/api/search/multi` 每次请求（包括 Redis 缓存命中）都写入，导致缓存命中虚增 attempts；`/api/search/advanced` 把全文配置诊断也写入 metadata；`/api/fulltext/discover` 的标题身份检索调用未写入 | 仅非缓存请求写入真实元数据调用；缓存命中不增加 attempts；高级检索过滤后写入；身份全文发现返回并持久化标题检索的真实 `source_diagnostics`；DOI 全文发现仍由 SearchService 写入 `role=fulltext` |
| 诊断接口是历史数据还是当前请求数据 | **两者都有，但此前未说明**：`/api/sources/status` 返回 30 天 PostgreSQL 历史聚合 + JSONL 回退；具体检索响应 `source_diagnostics` 才是本次请求数据；此前高级检索把配置诊断混入历史导致两种口径错乱 | API 新增 `metrics_persistence` 与 `diagnostics_semantics`：明确 30 天历史窗口、事件累计口径、单次请求口径；每次请求数据不冒充历史全库 |

---

## 二、逐项审计详情

### 2.1 `/api/sources/status` 修复前线上快照（2026-12-21 19:30 CST 左右）

修复前真实请求返回关键字段：

- `metrics_persistence`: `{"source":"postgresql:source_metric_events","persistent_fulltext_sources":14,"persistent_metadata_sources":13,"window_days":30}`
- `metadata_source_diagnostics` 包含 **13** 个键，其中混入非元数据来源：
  - `biorxiv` attempts=1, candidates=0, matched_papers=0
  - `pmc` attempts=1, candidates=0, matched_papers=0
  - `unpaywall` attempts=1, candidates=0, matched_papers=0
  - `openalex_content` status=`configured_untested`, attempts=0, skip_reason=`全文存档下载；按次计费，仅在 DOI 单篇全文流程中按需启用。`
  - `core` status=`configured_untested`, attempts=0, skip_reason=`CORE_API_KEY 未配置，CORE 元数据检索已跳过。`
  - `semantic_scholar` status=`request_failed`, attempts=6, errors=6, rate_limit_count=6, candidates=0, matched_papers=0
  - `openalex` attempts=9, candidates=300, matched_papers=9；`crossref` attempts=8, candidates=240, matched_papers=7（这里的 9/7 实际上是有候选返回的查询次数，不是去重后匹配论文数）
- 原因定位（代码级）：
  1. `app/routers/api.py` `/api/search/advanced` 将 `response.source_diagnostics` 全量传给 `record_metadata_diagnostics_sync(..., role="metadata")`；而高级检索响应末尾通过 `diagnostics.extend(self._fulltext_source_diagnostics())` 追加了 Unpaywall、Europe PMC、PMC、DOAJ、CORE、OpenAlex 全文存档、bioRxiv 的配置状态（`role="fulltext_or_doi_enrichment"`、`used_in_search=False`、`fetched=None`）。
  2. `record_metadata_diagnostics_sync` 不检查 `role`/`used_in_search`，将上述 7 条全部写成 `role=metadata` 的 `SourceMetricEvent`，导致 `metadata_source_diagnostics` 出现 13 个键：除 9 个元数据来源外，还混入了 `biorxiv`、`pmc`、`unpaywall`、`openalex_content` 等全文来源的配置状态。
  3. `aggregate_source_metrics_sync` 只有 `candidate_searches`（`candidates > 0` 的请求次数），API 把 `metric.get("candidate_searches")` 映射成 `matched_papers`；`record_metadata_diagnostics_sync` 写事件时 `matched=1 if (fetched>0 or hits>0) else 0`，并非匹配论文数。
  4. `metadata_source_diagnostics` 仅遍历 `persistent_metadata` 非零键，没有显式目录，导致某些已配置来源在尚无事件时缺失或状态随旧缓存显示 `configured_untested`。
  5. `/api/sources/status` 缓存键 `sources:status:v5`、TTL 300 秒，写入事件后从不删除/失效缓存；首次访问（迁移后）返回 `configured_untested` 后，即使马上检索，300 秒内仍返回旧快照。
  6. `/api/search/multi` 在 `from_cache=True` 时仍执行 `record_metadata_diagnostics_sync`，使相同查询重复命中缓存时 attempts 持续增加，但外部 API 并未被调用。
  7. `MultiSearchService._diagnostic` 设置 `matched=fetched if attempts else 0`、`matched_papers=fetched if attempts else 0`，没有在 `merge_records` 后按去重论文数更新。
  8. `/api/fulltext/discover` 的标题身份检索通过 `_collect_title_candidates` 直接调用 Crossref/OpenAlex/S2/OpenAIRE/Europe PMC/DOAJ/arXiv/CORE，未生成或持久化元数据诊断。

### 2.2 为什么 `candidates` / `matched_papers` 为 null 不能一概判为故障

- `app/services/repository_discovery.py::build_fulltext_source_diagnostics` 对 `measured_attempts == 0`（含 `not_configured`、`manual_only`）设定 `display_measured=0`，因此：
  - `candidates`、`matched_papers`、`verified_pdf_count`、`average_latency` 为 `None`；`attempts` 为 `None`；`skipped_attempts` 可显示跳过次数。
  - 这是为了不把“未配置 / 未执行”的来源显示成“0 候选 = 已测试但无结果”。
- 修复后仍然保留这一语义：
  - CORE 未配置 → `not_configured`，`attempts/candidates/matched_papers = null`；绝不伪造为 0。
  - 已配置且实际调用后 → `attempts >= 1`，`candidates` 为原始候选累计，`matched_papers` 为去重命中事件累计；若真实调用返回 0 候选（如 DOAJ 在部分查询无结果）则 `candidates=0`、`matched_papers=0` 且状态为 `normal`（不是 null）。
  - 配置了但从未真实调用 → `configured_untested`，字段为 null。
- 修复后线上快照（部署 `be5efa4` 后、50 篇测试前）验证：
  - `persistent_metadata_sources = 9`（不再包含 biorxiv/pmc/unpaywall/openalex_content）
  - `crossref degraded attempts=9 errors=1 rate_limit=1 candidates=270 matched_papers=8`
  - `openalex normal attempts=10 candidates=330 matched_papers=10`
  - `semantic_scholar request_failed attempts=7 errors=7 rate_limit_count=7 candidates=0 matched_papers=0`
  - `core not_configured attempts=null candidates=null matched_papers=null skip_reason=未配置 CORE_API_KEY`
  - 所有 9 个目录来源均出现，不再缺失或误标 `configured_untested`。

### 2.3 综合检索与高级检索：修复前来源参与矩阵（代码级）

检索入口说明：首页的 DOI 输入走 `/api/search`；首页的标题/关键词/作者/ORCID/ISSN/PMID/arXiv 入口都调用 `/api/search/multi`；`/advanced` 调用 `/api/search/advanced`；非 DOI 全文按钮调用 `/api/fulltext/discover`。

| 入口/模式 | Crossref | OpenAlex | PubMed | arXiv | Semantic Scholar | OpenAIRE | Europe PMC | DOAJ | CORE | Unpaywall / PMC / HAL / Zenodo / Figshare / OpenAlex 全文存档 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 综合 title | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 仅配置 Key 后 | 否（仅 DOI 全文/补全） |
| 综合 keywords | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 仅配置 Key 后 | 否 |
| 综合 author | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 仅配置 Key 后 | 否 |
| 综合 orcid | 否 | 是 | 是 | 否 | 否 | 否 | 否 | 否 | 否 | 否 |
| 综合 issn | 是 | 是 | 是 | 否 | 否 | 否 | 否 | 否 | 否 | 否 |
| 综合 pmid | 否（直接检索） | 否 | 是 | 否 | 否 | 否 | 否 | 否 | 否 | 否；Crossref/OpenAlex 会在 PubMed 记录有 DOI 时做 DOI 元数据补全（修复前未计入诊断） |
| 综合 arxiv | 条件（非 arXiv DOI 时补全） | 是（DOI 补全） | 否 | 是 | 否 | 否 | 否 | 否 | 否 | 否 |
| 高级检索（修复前） | 是 | 是 | 是 | 仅 title/author/keywords | **否** | **否** | **否** | **否** | **否** | 不参与候选，仅追加全文配置诊断到响应（造成污染） |
| 非 DOI `/api/fulltext/discover` 标题识别 | 是 | 是 | 否 | 是 | 是 | 是 | 是 | 是 | 仅配置 Key 后 | 匹配 DOI 后复用 14 来源 DOI 全文发现；无 DOI 时仅验证身份匹配记录的公开链接 |

> 修复后高级检索在 title/author/keywords 种子下也真实调用 Semantic Scholar、OpenAIRE、Europe PMC、DOAJ、CORE（配置后）；DOI 精确种子仍仅 Crossref/OpenAlex；其他种子不查 arXiv/新增来源。修复后矩阵与实测结果见 `phase8_metadata_source_matrix.json`。

### 2.4 统计口径定义（修复后）

- **单次检索响应 `source_diagnostics`（当前请求）**：
  - `fetched` / `candidates`：本次上游真实返回的原始候选记录数。
  - `matched` / `matched_papers`：本次请求经 `merge_records` 去重、并经过模式匹配与筛选后，来源归因包含该来源的独立论文数（同论文多来源合并只算一篇，同一来源在该论文出现多次也只算一篇）。
  - `unique_papers`：上述独立论文中，仅归因于该来源（`papers.sources == [该来源]`）的论文数（即去重后该来源独占的独立论文数）。
  - `hits`：上游返回的总命中数（如 API 提供）；不代表全库真实总量。
  - 失败/跳过来源 `matched/matched_papers/unique_papers` 为 null。
- **`/api/sources/status` 历史聚合（最近 30 天 PostgreSQL `source_metric_events`）**：
  - `attempts`：真实非跳过调用次数（缓存命中不再计数）；`errors`、`timeout_count`、`rate_limit_count`、`forbidden_count` 分项。
  - `candidates`：30 天内每次调用 `fetched` 的累计。
  - `matched_papers`：30 天内每次请求去重后匹配论文数的累计（同一论文在不同查询中可能重复计数，因此不是全窗口去重独立论文数；字段说明字段 `matched_papers_semantics` 与顶层 `diagnostics_semantics` 已明确）。
  - `verified_pdf_count`：全文发现事件累计验证通过 PDF 候选数（历史事件口径）。
  - 状态：`not_configured`（缺必需 Key）/`disabled`（环境变量禁用）/`configured_untested`（已配置且 attempts=0）/`normal`（attempts>0 且 errors=0）/`degraded`（0<errors<attempts）/`request_failed`（errors>=attempts>0）。
- **论文级 / PDF 级统计口径**（50 篇测试同口径）：见 `phase8_online_50_results.json → summary.metric_definitions` 与 `phase8_followup_test_report.md`。

---

## 三、Semantic Scholar 限流研究与修复

### 3.1 官方资料（2026-12-21 查阅）

- 官方页面：https://www.semanticscholar.org/product/api
  - 未认证公开请求：所有未认证用户共享 **1000 requests/second** 的共享池，高峰期可能进一步被限流；共享池被其他用户消耗时会出现大量 429。
  - API Key：官方说明 **introductory rate limit 为 1 RPS（所有端点）**，并有申请入口 https://www.semanticscholar.org/product/api#api-key-form ；官方教程建议大型批量任务使用 bulk/batch 端点或下载数据集。
  - 官方文档：https://api.semanticscholar.org/api-docs/
- 结论：**值得申请，免费且不需要付费**；匿名共享池在高并发/高峰时不可控，配置 Key 后 1 RPS 专用额度更稳定。Key 仅放在 Railway 环境变量 `SEMANTIC_SCHOLAR_API_KEY`，不得写入 GitHub 或前端。

### 3.2 已实现修复（`app/services/metadata_sources.py`）

- 最小请求间隔：匿名默认 **3.0 秒**（原 1.15 秒），配置 Key 后默认 **1.05 秒**（≈1 RPS），可用 `SEMANTIC_SCHOLAR_MIN_INTERVAL_SECONDS` 调整；全进程 `asyncio.Lock` 串行节流。
- 超时控制：默认 8 秒（`SEMANTIC_SCHOLAR_TIMEOUT_SECONDS`），错误隔离为 `UpstreamTimeoutError`，不影响其他来源并发检索。
- 429 退避：`HttpClient` 对本服务设置 `retries=0`，由服务自己处理；读取 `Retry-After`，默认指数退避（`SEMANTIC_SCHOLAR_BACKOFF_SECONDS`，默认 2 秒），只有冷却 ≤4 秒才自动重试一次（`SEMANTIC_SCHOLAR_MAX_RETRIES` 默认 1）；`Retry-After` 较长时立即失败并保持冷却，避免等待拖垮请求和反复冲击上游。
- 冷却熔断：收到 429 后进入 1–60 秒冷却期，期间新的调用直接抛出带“429/冷却”信息的 `UpstreamError`，不再向上游发请求；其他来源继续工作，multi-search 将其标记为 `rate_limited`。
- 缓存：成功响应缓存到 Redis/进程内回退缓存，键为 `semantic_scholar:search:{sha256(mode|query|limit|offset)}`，默认 TTL 6 小时（`SEMANTIC_SCHOLAR_CACHE_TTL_SECONDS`），不同查询条件不共用缓存键；429/错误不缓存。
- 不使用代理轮换或任何规避平台限制的手段。
- 单元测试：`tests/test_phase8_followup.py` 覆盖长 Retry-After 快速冷却、不重复请求、成功结果缓存命中。

---

## 四、CORE 与 OpenAlex API Key 价值、额度与配置测试说明

> 以下均为官方公开信息与本地代码核查；当前**没有替用户申请 Key、没有开启任何付费/预付费服务、没有产生任何费用**。

### 4.1 CORE API

- 官方页面：https://core.ac.uk/services/api
  - 官方描述：免费实时机器访问 CORE 的开放获取论文元数据与全文；覆盖 16,000+ 数据提供方、150+ 国家、5,700 万+ 全文、5.19 亿+ 可检索论文（页面实时数字）。
  - 官方免费额度：**每 10 秒 1 次批量请求或 5 次单次请求**（约等于 0.5 次/秒）；需要更快可联系 CORE 获取注册用户更高性能/VIP 报价（付费仅针对更快速度，不是基础使用必需）。
  - 申请入口：https://core.ac.uk/services/api （注册 CORE 账号并创建 API Key；官方文档 https://api.core.ac.uk/docs/v3 ）。
- 代码现状：`CoreSearchService`（元数据检索，Bearer `CORE_API_KEY`）与 `CoreSource`（DOI 全文发现）均已实现；未配置时明确 `not_configured` 跳过，不计零命中。
- 价值判断：**值得申请（免费）**。CORE 聚合大学/机构知识库，是作者接收稿（accepted manuscript）和机构存档版本的重要来源，对“出版社收费但存在作者公开版本”的免费全文命中率提升价值高；注意 5 次/10 秒的限速，批量测试必须分批限速。
- 配置后的测试方法：
  1. 仅由用户在 Railway Variables 中设置 `CORE_API_KEY`（不写入仓库），重新部署；
  2. 调用 `/api/sources/status`，确认 `metadata_source_diagnostics` 中 core 为 `configured_untested`（尚未调用），`fulltext_diagnostics` 中 core 不再是 `not_configured`；
  3. 调一次 `/api/search/multi?mode=title&q=<有机构库版本的论文标题>`，确认 `source_diagnostics` 含 core 且 `used_in_search=true`、记录 `fetched/matched/unique_papers`；再查 `/api/sources/status` 确认 core 状态为 `normal/degraded`，`candidates/matched_papers` 不再为 null；
  4. 调用 `/api/search?doi=<已知机构库有接收稿的 DOI>`，确认 `source_statuses` 中包含 `provider="core"`，并验证候选的版本类型/许可/PDF 状态；
  5. 确认日志、Git diff、前端响应中均无 Key 明文。

### 4.2 OpenAlex API Key 与全文存档

- 官方页面：
  - 快速入门/Key：https://help.openalex.org/quickstart/
  - 价格与免费额度：https://help.openalex.org/access/pricing/
  - 单次操作成本：https://help.openalex.org/access/example-costs/
  - 全文属性（`has_fulltext` / `has_content` / `content_urls`）：https://help.openalex.org/data/works/attributes/
- 官方关键信息：
  - 免费账号可申请 API Key，赠送 **$1/天 API 使用预算**，无需绑定支付方式；无 Key 请求仅 **$0.10/天** 且与同网络 IP 的其他无 Key 用户共享，繁忙网络可能提前耗尽。
  - 免费 Key 速率上限约为无 Key 的更高档（官方 LLM 参考：普通请求无 Key 10/s、免费 Key 30/s；搜索类更严格）；元数据单实体查询免费，搜索操作按 credit 计费，但 $1/天通常覆盖约 1,000 次直接搜索。
  - OpenAlex 缓存了 **7000 万+ 开放获取全文 PDF 和 TEI XML**；通过 `content.openalex.org` 下载需要 API Key，并且按次计费。官方示例：**每 1,000 个 PDF 下载 $10.00（即约 $0.01/PDF），$1/天免费额度约可下载 100 个 PDF**；超出可自选购买 **$1 起的预付额度（pay-as-you-go，过期 3 个月）**，不会在没有购买预付额度的情况下自动扣费；如购买，$1 增量从免费日额度耗尽后扣减。
- 本审计期间真实观察：在本地尝试用无 Key OpenAlex API 构建 50 篇数据集时，因共享网络无 Key 每日预算耗尽，连续返回 `HTTP 429 Insufficient budget`；这直接验证了申请免费 OpenAlex Key 的实际价值（不是理论推测）。
- 代码现状：OpenAlex 元数据检索无需 Key；`OpenAlexContentSource` 仅在配置 `OPENALEX_API_KEY` 后启用 OpenAlex 全文存档候选（`content_urls` / `has_content`），否则 `not_configured` 跳过；项目没有自动购买/充值逻辑。
- 价值判断：
  - **免费 OpenAlex API Key：非常值得申请**（免费、不需要付费确认），可把元数据共享日预算提高 10 倍并提高速率上限，直接缓解 429；
  - **OpenAlex 全文存档：有价值但为可选**。它可能为部分论文提供缓存的开放全文 PDF/TEI（对找不到 PDF 的开放获取论文有补充价值），但每次下载消耗预算（$1/天约 100 个 PDF，超过需用户主动购买预付额度）。在用户明确确认前，不应配置会触发付费的预付额度；仅配置免费 Key 时每日免费额度用尽后请求会失败（429），不会自动产生费用。
- 配置后的测试方法（需用户确认后）：
  1. 用户在 openalex.org 注册并复制 Key，在 Railway 仅设置 `OPENALEX_API_KEY`；无需购买预付；
  2. `/api/sources/status` 确认 `openalex_content` 从 `not_configured` 变为可测试状态；执行若干 `/api/search/multi` 确认 OpenAlex 元数据 429 明显减少、`metadata_source_diagnostics.openalex` 状态正常；
  3. 选 `has_content.pdf:true` 的 DOI 执行 `/api/search?doi=...`，确认 `source_statuses` 出现 `openalex_content` 候选，检查 `pdf_sources` 中来源/许可/验证状态；
  4. 查看 `/api/sources/status` 中 `openalex_content` attempts/candidates/verified 和错误原因；确认没有开启付费预付、没有把 Key 写进代码/日志/前端；如免费额度耗尽应如实显示 429/跳过而不是伪造成功。

---

## 五、修复文件与验证摘要

### 5.1 修改文件

- `app/config.py`：新增 Semantic Scholar 速率/重试/退避/超时/缓存 TTL 环境配置（默认匿名 3s 间隔、8s 超时、6h 缓存等）。
- `app/services/metadata_sources.py`：Semantic Scholar 串行节流、冷却熔断、Retry-After 处理、单次重试、Redis/内存缓存。
- `app/services/metadata_diagnostics.py`（新增）：元数据来源显式目录（9 个）、配置/启用状态、30 天统计映射与口径字段。
- `app/services/multi_search.py`：单次检索 `matched/matched_papers/unique_papers` 去重统计；PMID/arXiv 的 Crossref/OpenAlex 补全来源诊断。
- `app/services/advanced_search.py`：高级检索接入 Semantic Scholar/OpenAIRE/Europe PMC/DOAJ/CORE（可选），失败隔离；`rate_limited/forbidden` 状态区分；去重统计；更新来源说明。
- `app/services/fulltext/identity_discovery.py`：非 DOI 标题识别返回并记录来源诊断。
- `app/services/discovery_store.py`：`matched_total`、`last_skipped_at`；元数据事件只接受真实 metadata_search 调用，过滤全文配置与 not_queried；跳过不更新 last_checked。
- `app/services/repository_discovery.py`：历史 matched_papers 映射兼容 `matched_total`、增加口径说明与 `last_skipped_at`。
- `app/routers/api.py`：`sources:status:v6` 缓存键与搜索后失效；`search:multi:v4` 缓存键；仅非缓存请求持久化真实元数据诊断；身份全文发现持久化；显式目录生成 `metadata_source_diagnostics`；返回 `diagnostics_semantics` 与扩展 `metrics_persistence`。
- `app/schemas.py`：`SourceDiagnostic.unique_papers`。
- `app/dependencies.py`：注入 S2 缓存/配置参数；高级检索注入新增元数据服务。
- `tests/test_phase8_followup.py`（新增 5 项）：诊断映射、S2 冷却/缓存、单次去重统计、缓存不虚增 attempts、高级检索新来源参与及元数据诊断无污染。
- `tests/test_advanced_search.py`：适配 429 状态由 `error` 精确为 `rate_limited`。

### 5.2 本地回归结果

- 完整 pytest：**168 passed, 321 warnings**（原 163 项 + 新增 5 项，全部通过；最终日志 `data/phase8_followup_pytest_local.log`）。
- `python -m compileall app` 通过。

### 5.3 线上部署与初步复核

- Git 提交：`be5efa4`（第一次修复）→ `4b367de`（最终缓存键 v4 修复）。
- Railway Deployment：`8a5c7faf-34d8-46e2-b10e-063879a679e2`（`be5efa4`，SUCCESS）；最终 `b896db0c-ca16-4240-8b63-17143c2c584b`（`4b367de`，SUCCESS）。
- 部署后 `/health`：HTTP 200；最终矩阵重新测试全部 HTTP 200。
- 部署后 `/api/sources/status`：9 个元数据来源完整；`core=not_configured` 且 `candidates/matched_papers=null`；无 biorxiv/pmc/unpaywall/openalex_content 污染；`persistent_metadata_sources=9`。
- 50 篇国外论文线上测试与最终诊断见 `phase8_followup_test_report.md`、`phase8_online_50_results.json`、`phase8_online_source_diagnostics.json`、`phase8_metadata_source_matrix.json`。

---

## 六、已知限制（如实说明）

1. `CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 仍未被用户配置；本审计没有代替用户注册或购买，也没有产生费用。CORE/OpenAlex 全文存档保持 `not_configured`；Semantic Scholar 匿名请求仍可能 429，但现在会节流/冷却/缓存且不拖垮其他来源。
2. 高级检索新接入的 S2/OpenAIRE/Europe PMC/DOAJ/CORE 只覆盖 title/author/keywords 种子；DOI 种子仍只查 Crossref/OpenAlex，ORCID/ISSN 综合检索仍按原来源能力执行（已在矩阵中列明，不冒充所有模式都查所有来源）。
3. 历史 30 天 `matched_papers` 是事件累计而非全窗口去重论文数；真正去重独立论文数只对单次请求 `source_diagnostics.matched/unique_papers` 或测试脚本按论文聚合结果有定义。旧污染事件仍保留在数据库中（未删数据），新 API 用显式目录过滤，30 天后自然过期。
4. OpenAlex 无 Key 每日共享预算在本次本地构建数据集时已真实耗尽（429）；申请免费 Key 需要用户提供邮箱完成官方验证，不能由助手代为编造或跳过激活。
5. 50 篇线上测试受公开实例 20 次/分钟/IP 限流约束，采用全局限速分批执行；结果代表该 50 篇分层样本，不代表全球总体覆盖率。
6. CORE 官方页面写明“Free API access without registration”同时商业用途/速率条款需查看其 T&C；当前项目实现按 CORE API v3 官方要求使用 Bearer Key，Key 申请与使用需遵守官方条款及引用要求。