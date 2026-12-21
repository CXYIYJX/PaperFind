# PaperFind 第八阶段审查报告：现有数据源、检索流程与能力差距

- 审查时间：2026-12-21（UTC+8）
- 审查基线：线上运行版本 `951a463`（Deployment `e2621055-d7ed-40bc-8727-6d2b51685d80`，SUCCESS，迁移 `0004_phase7`，PostgreSQL/Redis connected）
- 审查方式：逐文件阅读当前仓库 `app/config.py`、`app/routers/api.py`、`app/services/{search_service,multi_search,advanced_search,crossref,openalex,pubmed,arxiv,unpaywall,author_service,citation_service,stats,repository_discovery,fulltext_check}.py`、`app/services/fulltext/*`、`app/services/pdf_service.py`、`app/database.py`、`alembic/versions/*`、前端模板与 `main.js`，并核对线上最终诊断快照。本次审查未修改业务代码、未执行任何数据库写操作。

---

## 一、当前系统基线

| 项目 | 现状 |
| --- | --- |
| 架构 | Python + FastAPI + SQLAlchemy 2.x + Alembic + PostgreSQL + Redis + 原生 HTML/CSS/JavaScript，Docker 部署 Railway |
| 线上版本 | commit `951a463`，Deployment `e2621055-d7ed-40bc-8727-6d2b51685d80`，`/health` 200 |
| 数据库 | PostgreSQL connected=true，迁移版本 `0004_phase7`，共 44 张表（前七阶段全部保留） |
| Redis | connected=true，`backend=redis`，有降级逻辑 |
| 自动测试基线 | 上一轮 `pytest`：157 passed（本阶段未改代码；实施前会重新跑基线） |
| 已有功能 | DOI 单篇检索与全文发现、多方式检索（标题/关键词/作者/PMID/arXiv ID）、高级布尔检索、作者检索与详情、引文检索、个人文献库、邀请码与多管理员、共享文献库、PDF.js 阅读器、全文提取与检索、AI 辅助（当前 `extractive_fallback`）、PDF 验证与版本分组、来源诊断 |

---

## 二、数据源总清单

### 2.1 元数据/综合检索来源

| 来源 | 代码位置 | 当前负责什么 | 已接入的检索字段/模式 | 分页/候选能力 | 限制/现状 |
| --- | --- | --- | --- | --- | --- |
| Crossref | `app/services/crossref.py` | DOI 元数据；综合/高级检索元数据 | DOI 精确；`query.title`、`query.author`、`query.bibliographic`（关键词/默认）、`query.container-title`（期刊）、`query.affiliation` | 服务层支持 `rows`（代码上限 100）和 `offset`；**调用方固定 `rows=40 / offset=0`（多方式）或 `rows=60 / offset=0`（高级），未按用户页码向 Crossref 分页** | 使用 `mailto` polite pool；未把年份/文献类型/OA 等筛选下推为 Crossref filter；返回的 `total-results` 被丢弃，不展示上游总数 |
| OpenAlex | `app/services/openalex.py` | DOI 元数据、OA 状态、OA 位置、作者/机构/主题/摘要/被引信息；作者检索与引文检索 | DOI 精确；作者：`filter=raw_author_name.search`；标题/关键词：`search` 参数；高级检索作为元数据种子 | 服务层支持 `per-page`（代码上限 200）、`page`；**调用方固定 `per-page=40/page=1`（多方式）或 `60/page=1`（高级），未用 cursor、未真正翻页**；返回值里的 `meta.count` 被丢弃，未展示上游总数 | `OpenAlexService.search_works` 只带 `mailto`，**未使用 `OPENALEX_API_KEY`**（Key 仅在作者、引文、PDF 验证和 OpenAlex 全文存档中使用）；免费匿名调用受共享 IP 日预算限制，第七阶段实测出现 429；未下推 year/type/OA/language filter |
| NCBI PubMed | `app/services/pubmed.py` | 医学/生命科学元数据 | `pmid`、`title`（`[Title]`）、`author`（`[Author]`）、`journal`（`[Journal]`）、`affiliation`（`[Affiliation]`）、`doi`（`[doi]`）；关键词默认 term | ESearch `retmax` 代码上限 100；**调用方固定 `limit=40/60`，只取第 1 页，未传 `retstart`，无法继续翻页**；返回的 `count` 被丢弃 | 无 API Key 配置；仅元数据（ESearch+ESummary），不包含摘要/参考文献，也不返回 PMC 全文；未在 PubMed 侧下推年份/类型 |
| arXiv | `app/services/arxiv.py` | 预印本元数据 | arXiv ID 精确；标题（`ti:`）、作者（`au:`）、关键词（`all:`） | API `max_results` 代码上限 50；**调用方多方式 `limit=20`、高级 `40`，`start` 固定 `"0"`，无翻页**；返回的 `totalResults` 被丢弃 | 无 Key；未传 `sortBy/sortOrder`；ArXiv 返回的期刊 DOI 仅在存在时附带；高级检索只对标题/作者/关键词种子查询 arXiv |
| Semantic Scholar | `app/services/fulltext/semantic_scholar_source.py` | **仅 DOI 全文发现**（读取 `openAccessPdf`、`isOpenAccess`、`venue`、`externalIds` 等） | 仅 `GET /graph/v1/paper/DOI:{doi}`；**未接入论文搜索接口，不参与综合/高级元数据检索** | 单 DOI 查询，不适用分页 | 无 Key 使用共享公开限流（代码串行锁约 1.1 秒/请求），配置 `SEMANTIC_SCHOLAR_API_KEY` 后约 0.25 秒/请求；未请求摘要、引用数、参考文献等字段 |
| OpenAIRE | `app/services/fulltext/openaire_source.py` | **仅 DOI 全文发现** | 使用旧版公共 JSON 接口 `api.openaire.eu/search/publications?doi=...&format=json&size=5`；**未使用 OpenAIRE Graph API 的论文/机构/项目检索** | 固定 `size=5`；无标题/关键词/作者检索、无分页 | 进程内串行锁 0.2 秒/请求，`retries=0`、超时 6 秒；网络超时或空结果按来源隔离记录 |
| Europe PMC | `app/services/fulltext/europepmc_source.py` | **仅 DOI 全文发现**（读取 `fullTextUrlList` 等） | 仅 `query=DOI:"..."`，`pageSize=3` | 固定 3 条；**未接入 Europe PMC 元数据检索 API** | 无标题/作者/摘要检索；仅在 DOI 全文发现阶段被调用 |
| PubMed Central (PMC) | `app/services/fulltext/pmc_source.py` | DOI → PMCID → PMC 文章页 | PMC ID Converter API | 每个 DOI 只取转换记录；PDF 地址依赖 landing page 解析 | 不直接返回 PDF；只把 PMC 页面作为候选来源页交给 PDF 解析器解析公开链接 |
| CORE | `app/services/fulltext/core_source.py` | **DOI 全文发现**（机构知识库聚合） | `GET https://api.core.ac.uk/v3/search/works?q=doi:"..."&limit=3` | 固定 `limit=3` | 当前代码要求 `CORE_API_KEY`（Bearer 鉴权），**线上未配置 → `skipped`，不计零命中**；未接入关键词/标题检索与分页；官方服务页说明免费 API 访问与注册用户更高性能、速率约 5 次单请求/10 秒，实施前需按官方 v3 文档实测鉴权与额度，不能假定无 Key 可用或伪造成功 |
| Unpaywall | `app/services/unpaywall.py`、`fulltext/unpaywall_source.py` | DOI → OA 状态与合法 OA 位置；综合检索当前页的 OA 信息补全 | 仅按 DOI 查询 | 单 DOI；返回 `best_oa_location` 与 `oa_locations` | 必须配置有效 `UNPAYWALL_EMAIL`（线上已配置）；无标题/关键词检索 |
| DOAJ | `app/services/fulltext/doaj_source.py` | DOI 开放获取全文发现 | DOAJ articles API `doi:...` | 单 DOI；无分页 | **未接入 DOAJ 按标题/关键词/期刊的元数据检索**；仅作为全文来源 |
| bioRxiv / medRxiv | `app/services/fulltext/biorxiv_source.py` | 仅 `10.1101/*` DOI 的预印本全文 | details API 精确 DOI | 每个 DOI 查询 biorxiv、medrxiv 两个端点 | 不支持标题/关键词检索，不处理其他 DOI 的预印本 |
| HAL | `app/services/fulltext/hal_source.py` | 法国 HAL 机构仓储的 DOI 全文发现 | Solr `doi:"..."`，`rows=5` | 固定 5 条 | 进程内锁 0.2 秒/请求，`retries=0`、超时 5 秒；未接入标题/作者检索 |
| Zenodo | `app/services/fulltext/zenodo_source.py` | Zenodo DOI 全文发现 | `q=doi:"..."`，`size=3` | 固定 3 条 | `retries=0`、超时 5 秒；未接入标题/关键词检索 |
| Figshare | `app/services/fulltext/figshare_source.py` | Figshare DOI 全文发现 | `POST /v2/articles/search`（`search_for=DOI`, `limit=3`）+ 详情 + 文件列表 | 固定 3 条 | `retries=0`、超时 4.5 秒；本地网络曾返回 403，线上诊断可见实际请求；未接入标题/关键词检索 |
| OpenAlex 全文存档 | `app/services/fulltext/openalex_content_source.py` | OpenAlex `content_urls` 的 PDF / TEI XML 存档 | 仅当已有 OpenAlex work 且开启 | 单篇 | **需要 `OPENALEX_API_KEY`，线上未配置 → `skipped`**；该来源不等于 OpenAlex 元数据/OA 位置 |
| BASE | `app/services/repository_discovery.py`（登记表） | 仅登记官方入口 | 无自动请求 | — | 无开放公开 API，按合规要求只提供入口，不抓取 |
| SSRN | 同上 | 仅登记官方入口 | 无自动请求 | — | 无稳定公开 API/限制自动访问；只给官方入口，不抓取 |
| DSpace@MIT（OAI-PMH 示例） | 同上 | 仅登记 OAI-PMH 入口示例 | 无后台 OAI-PMH 采集器 | — | 未做通用 OAI-PMH 连接器或批量镜像抓取；通过 OpenAlex/OpenAIRE/CORE 间接覆盖 |
| OpenAlex Authors + ORCID | `app/services/author_service.py` | 作者检索/详情：姓名、ORCID、机构、研究领域 | OpenAlex Authors API + ORCID 公共记录；支持姓名、ORCID、机构、领域过滤 | 作者页有分页控件（见现有接口） | **ORCID 只存在于作者检索/作者详情，尚未成为论文检索的检索项**；与 `MultiSearchService` 分离 |
| OpenAlex Citations + Crossref | `app/services/citation_service.py` | 参考文献、被引论文、相似论文、共同作者、引用趋势 | OpenAlex 引用 API + Crossref reference 解析 | 详情限制：参考文献详情 20、相似论文 10、Crossref 参考文献 30；有缓存 | 引文数量按来源分别标注；无全球引文数据库；不参与综合检索候选池 |

**来源数量小结**：全文适配器 14 个（OpenAlex、OpenAlexContent、Unpaywall、Europe PMC、PMC、DOAJ、CORE、arXiv、bioRxiv/medRxiv、OpenAIRE、Semantic Scholar、HAL、Zenodo、Figshare）；综合/高级检索实际会调用的元数据来源只有 4 个（Crossref、OpenAlex、PubMed、arXiv）；作者来源 2 个（OpenAlex、ORCID）；引文来源 2 个（OpenAlex、Crossref）；机构知识库/入口登记表 16 条。

---

## 三、当前搜索接口执行顺序

### 3.1 DOI 单篇全文发现：`GET /api/search?doi=...`

入口：`app/routers/api.py::search_paper` → 搜索限流（默认 20 次/分钟/IP）→ `SearchService.search(doi)`：

1. 规范化 DOI，查 Redis DOI 缓存 `search:doi:v3:<doi>`（TTL 7 天）；命中则刷新 PDF 签名令牌直接返回。
2. 并发调用 `Crossref.fetch(doi)`、`OpenAlex.fetch_work(doi)`、`Unpaywall.fetch(doi)`（未配置 Unpaywall 邮箱时跳过并警告）。
3. 合并元数据与开放获取状态（OA 状态/来源/版本/许可优先采用 OpenAlex/Unpaywall 等强来源）。
4. 组装全文来源：OpenAlex OA locations、OpenAlex 全文存档（Key 控制）、Unpaywall、Europe PMC、PMC、DOAJ、CORE（Key 控制）、arXiv（有标题时）、bioRxiv/medRxiv，以及 Phase 7 的 OpenAIRE、Semantic Scholar、HAL、Zenodo、Figshare（受配置开关控制）。
5. `FullTextAggregator.search()` 并发 `collect(doi)`；每个来源独立超时/异常隔离；各来源结果按规范化 URL 精确去重（不是按论文标题或 DOI 跨记录聚合），按版本/许可/来源等打分排序，**取前 14 条候选**；并发 6 验证候选 PDF，单候选超时 6 秒；landing page 解析最多 3 个候选链接再验证。
6. 生成统一 `PdfSource` / `VersionGroup` / `versions[]` / `fulltext_discovery` / `repository_records`，并进行版本类型识别、验证状态、身份匹配、许可证限制处理。
7. `AuthorProfileDiscovery` 从 OpenAlex work 作者与 ORCID 公开 researcher-urls 发现作者主页（过滤社交站点）。
8. `DiscoveryStore` 以 best-effort 方式写入 7 张 Phase 7 表（失败不影响响应），`StatsStore` 记录来源状态与命中；返回响应并生成预览/下载签名令牌（`/api/pdf/view|download`）。
9. 另：`POST /api/fulltext/check` 支持强制刷新（同一 `SearchService`，结果分类 A–E），`GET /api/fulltext/discovery/{doi}` / `GET /api/fulltext/stored/{doi}` 读取已保存记录。
10. 非 DOI 的多方式/高级检索结果**不会自动调用上述完整 14 来源全文发现流程**：多方式只对当前页做 Unpaywall 补全（无 PDF 实时验证）；高级检索对当前页做 Unpaywall + PDF URL 检查（`has_pdf` 筛选时对全部过滤候选检查）。要获得完整多来源全文发现，用户通常需点击进入 DOI 结果页/全文检查。

### 3.2 多方式检索：`GET /api/search/multi`

入口：`api.py::search_multi` → 搜索限流 → Redis 缓存 `search:multi:v2:<hash(mode|query|page|page_size)>`（TTL 12 小时）→ `MultiSearchService.search`：

- 支持模式：`title`、`keywords`、`author`、`pmid`、`arxiv`。**没有 `doi` 模式（DOI 走 `/api/search`），没有 ORCID、ISSN、机构、期刊独立模式。**
- 查询预处理：统一大小写/标点/CJK 二元分词；关键词按空格/中英文逗号/分号拆分；PMID 1–9 位；arXiv ID 规范化。
- 普通模式并发调用：Crossref（40）、OpenAlex（40）、PubMed（40）；标题/关键词/作者额外调用 arXiv（20）。**每家只请求一次第一页**。
- `merge_records()` 按 DOI → PMID → arXiv ID → 规范化标题合并；标题相似合并需 ≥0.92 且作者/年份兼容，不同 DOI 的带 DOI 记录不按标题合并。
- 计算本地相关性；标题模式过滤相关度 >0；作者模式过滤 `relevance >= 90`（严格作者匹配，可能漏掉部分作者检索结果）。
- 排序后按**内存候选列表**分页（`page_size` 最大 20，默认 10）；总数为当前合并候选数。
- 只对当前页执行 `_enrich_with_unpaywall`；返回 `PaperSearchItem`（含 OA 状态、可能 PDF 链接、`pdf_verified` 仅来自有限检查/未实时全查）。**不返回真实上游总数、不跨页抓取、不在多方式结果内执行完整 14 来源全文聚合。**
- 响应含 `coverage_note` 明示“每来源最多约 40 条候选，不是全球全库命中数”，但没有把上游各来源总数/翻页游标暴露给前端。

### 3.3 高级检索：`POST /api/search/advanced`

入口：`api.py::search_advanced` → 搜索限流 → `AdvancedSearchService.search`：

- 支持条件字段：`topic`、`title`、`keywords`、`author`、`first_author`、`corresponding_author`、`affiliation`、`abstract`、`journal`、`doi`；最多 10 个条件；AND/OR/NOT；`contains/exact/fuzzy` 匹配。
- 筛选字段：`year_from/year_to`、`author`、`journal`、`affiliation`、`subject`、`doc_type`（期刊/会议/学位论文/图书/报纸/专利/标准/预印本/报告等映射）、`language`（仅 zh/en）、`is_oa`、`has_pdf`、`secondary_query`（二次检索）；排序 `relevance/year/cited_by`；分页 `page_size` 最大 50。
- 执行顺序：
  1. `_plan_seed()` 从条件中选择种子（如 DOI 条件走 `/works/{doi}`；否则用某条件的文本构造 seed 查询）。
  2. `_fetch_candidates()` 并发固定抓取 Crossref（60）、OpenAlex（60）、PubMed（60）；arXiv（40，仅 title/author/keywords 种子）。**没有向这些来源传页码/offset，不能继续翻页；总数同样只是本地候选集。**
  3. `merge_records()` 合并去重。
  4. 本地评估全部布尔条件和筛选（真实参与，但不是全球全库执行；例如 author/journal/affiliation/subject/doc_type/language 无法下推给所有上游）。
  5. `has_pdf` 为 true/false 时：先对所有过滤候选做 Unpaywall 补全并最多检查 4 个 PDF URL + 2 个 landing 解析 URL（并发 8）；之后才筛选/分页。非 `has_pdf` 查询只检查当前页，并后台预热下一页。
  6. 排序、分页；输出候选覆盖说明、各来源诊断 `source_diagnostics`、`filter_capabilities`。
- 限制：没有响应级 Redis 缓存；无国别/国家筛选、无 PDF 版本筛选、无“仅公开全文版本”独立筛选（只有 `is_oa` 与 `has_pdf`）；没有独立期刊检索页面/ISSN 检索；没有继续加载游标；全部基于每来源 60 条的首批候选。

### 3.4 作者/引文/其他入口

- `GET /api/authors/search`、`GET /api/authors/{author_id}`：OpenAlex + ORCID 作者检索与详情，已有同名消歧提示与分页。
- `GET /api/citations/paper`：OpenAlex + Crossref 引文网络，已有年份筛选、引用趋势、相似论文、共同作者。
- 现有路由中没有独立期刊数据库接口；`/api/sources/status` 为来源诊断；`/api/repository/sources` 为机构知识库登记；`/api/pdf/verify` 为单 URL 深度 PDF 验证；`/api/pdf/view|download` 为带签名令牌的 PDF 代理。

---

## 四、分页能力、候选限制、缓存与限流总表

| 项目 | 当前实现 |
| --- | --- |
| 综合检索每来源抓取上限 | `multi_search.py` `FETCH_LIMIT = 40`（arXiv 20）；只取第 1 页/offset 0；分页只在内存候选集上切页（`page_size` 1–20） |
| 高级检索每来源抓取上限 | `advanced_search.py` `FETCH_LIMIT = 60`（arXiv 40）；只取第 1 页/offset 0；分页只在内存候选集上切页（`page_size` 1–50） |
| OpenAlex 服务层分页 | 支持 `per-page` ≤200、`page`；未实现 cursor、未读取 `next_cursor`，调用方固定 40/60 且不传递用户页码 |
| Crossref 服务层分页 | 支持 `rows` ≤100、`offset`；调用方固定 offset=0 |
| PubMed 服务层分页 | `retmax` ≤100；无 `retstart` 参数；调用方固定 limit=40/60 |
| arXiv 服务层分页 | `max_results` ≤50；`start` 固定 `"0"`；无排序参数 |
| 全文聚合候选上限 | `FullTextAggregator(max_candidates=14, check_concurrency=6, candidate_timeout_seconds=6.0)`；去重按 URL（canonicalize），超出去重候选在验证前被截断 |
| 单来源请求锁/间隔 | Semantic Scholar：无 Key 1.1s / 有 Key 0.25s；OpenAIRE 0.2s；HAL 0.2s；arXiv 0.1s；均为进程内锁，多实例不共享 |
| HTTP 客户端 | 默认超时 10s（环境 `REQUEST_TIMEOUT_SECONDS`）、默认重试 1（`UPSTREAM_MAX_RETRIES`）、并发信号量 6；重试状态 `429/500/502/503/504`，退避 0.5s 指数、最多读取 `Retry-After` 3s；新来源 (OpenAIRE/S2/HAL/Zenodo/Figshare) 关闭额外重试并设置 4.5–6s 来源超时 |
| API 限流 | 搜索 20 次/分钟/IP；PDF 30 次/分钟/IP；登录/注册 10 次/分钟/IP；用户库 120/分钟；AI 20/分钟（均见 `config.py`） |
| Redis 缓存键与 TTL | DOI 结果 `search:doi:v3:` 7 天；多方式 `search:multi:v2:` 12 小时（key 含 mode/query/page/page_size）；作者搜索 12 小时、作者详情 24 小时、引文 24 小时；PDF 验证成功 24 小时/失效 1 小时；来源状态 `sources:status:v4` 300 秒 |
| 进程内缓存 | 各来源 `TTLCache` 300 秒（`source_cache_ttl_seconds`）；作者/引文内部 300s；PDF 检查内存 300s；多实例不共享 |
| 诊断统计存储 | `StatsStore` 追加写 `data/stats.jsonl`（自述“Railway 实例重启或重新部署后可能重置”）；`DiscoveryStore` 写 7 张 PostgreSQL 表（paper_fulltext_sources、paper_versions、paper_version_files、fulltext_verification_records、repository_sources、repository_search_logs、author_public_profiles） |
| 环境变量（线上） | 已配置：`DATABASE_URL`、`REDIS_URL`、`UNPAYWALL_EMAIL`、`APP_SECRET_KEY`、限流/连接池等；**未配置**：`CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY`、`AI_API_KEY`（线上诊断与历史部署检查一致，未读取/泄露任何值） |
| 部署配置 | Railway Docker 部署；`/health`、`/api/system/status`；迁移 `0004_phase7`；后台全文提取 worker 运行中 |

### 4.1 各来源 API 限制（当前已知/代码约束）

- **Crossref**：需 polite pool 邮箱（`mailto`，现回落使用 `UNPAYWALL_EMAIL`/`CROSSREF_MAILTO`）；代码单次 `rows` 上限 100；查询参数只支持当前实现字段，未利用 filter 下推；未见 Key 需求。
- **OpenAlex**：代码单次 `per-page` 上限 200；无 Key 受共享 IP 免费日预算限制（第七阶段实测 429，非永久额度）；`OPENALEX_API_KEY` 可用于更高额度与内容存档；当前检索服务未使用 Key，仅引文/作者/全文存档使用。
- **NCBI PubMed**：ESearch/ESummary 无 Key 可用，代码 `retmax≤100`；`tool=PaperFind` + email（当配置时）；没有翻页 `retstart` 实现，工具调用频率受 NCBI 限制（代码默认重试 1、限流）。
- **arXiv**：官方 Atom API，代码 `max_results≤50`，无 Key；仅固定 start=0；返回总数被丢弃。
- **Semantic Scholar**：公开 API 无 Key 受共享池限流（代码 1.1s/请求并锁串行），可选 `SEMANTIC_SCHOLAR_API_KEY`（0.25s/请求）；当前仅 DOI 全文查询，字段不含摘要/引用/参考文献。
- **OpenAIRE**：官方公共搜索 JSON API，无需 Key；代码 `size=5`，0.2s 锁、超时 6s、无重试；**未使用 Graph API 搜索**；官方 Graph API 支持研究产品、机构、项目等，是 Phase 8 重点迁移/扩展项（实施前核对官方文档与限额）。
- **Europe PMC**：REST 搜索，代码用于 DOI 查询 `pageSize=3`；官方支持 metadata/fulltext 查询与 cursor/分页（Phase 8 需核实并接入）。
- **CORE**：API v3 `https://api.core.ac.uk/v3/search/works`；代码使用 Bearer `CORE_API_KEY`，未配置则 skipped；官方服务页（2026-12-21 查阅）说明有免费 API 访问与注册用户更高性能、约 5 次单请求/10 秒；**需在实现阶段按官方 v3 文档核对无 Key/有 Key 的实际鉴权与限额，通过 Railway 环境变量配置 Key，未配置不伪造成功**。
- **Unpaywall**：必须提供有效邮箱（`email` 参数），线上已配置；仅 DOI 查询；历史 422 表示邮箱被拒绝。
- **DOAJ**：官方 API，无需 Key；当前仅用于 DOI 全文，无通用检索接入。
- **PMC**：ID Converter 无需 Key；仅 DOI→PMCID→landing page；PDF 由 landing resolver 最多解析有限链接。
- **bioRxiv/medRxiv**：仅 10.1101 DOI；无 Key；只查询 details API。
- **OpenAIRE/S2/HAL/Zenodo/Figshare**：各来源均有独立超时与进程内锁；HAL/Zenodo/Figshare 在本地网络曾超时或 403，线上第七阶段诊断可见实际请求状态；失败隔离，不拖垮其他来源。

---

## 五、当前全文发现、PDF 验证与失败原因

### 5.1 统一全文模型与版本识别（已有）

- `RawLocation` / `PdfSource` 统一字段：`paper_id`、`source_name`、`source_url`、`pdf_url`、`version`/`version_type`、`license`、`is_open_access`、`is_downloadable`、`is_verified_pdf`、`verification_status`、`identity_status`、`version_evidence`、`embargo`、`access_restriction`、`repository_name`、`institution_name`、`last_checked_at` 等。
- 版本类型：`published_pdf`、`version_of_record`、`accepted_manuscript`、`preprint`、`unknown`，支持按版本分组 `build_versions()`；不会丢弃同一论文的不同版本文件。
- 许可证：保留来源原始许可字符串（`cc-by`、`cc_by_nd`、`other-oa` 等变体未统一归一），`license_info` 明确含 `all rights reserved` 等会置 `restricted`，不标记为可下载。
- 认证与身份：`matching.py` 实现 DOI 精确匹配、标题标准化、标题相似度、作者/年份辅助；聚合器对不同 DOI 设置 mismatch 不合并；无 DOI 身份未确认时 `unverified`/`source_match`，不冒充已确认。

### 5.2 PDF 验证（已有）

- 请求方法/URL 白名单/SSRF 防护（公网 HTTP(S)、DNS 检查，跳转最多 5 次）。
- HTTP 状态、重定向、Content-Type、`%PDF-` 文件头、`Range: bytes=0-2047` 头部分、文件大小、尾部 `%%EOF` Range 检查、结构标记检查、危险 PDF 动作（`/JavaScript`、`/JS`、`/Launch`、`/EmbeddedFile`、`/OpenAction`）、登录/验证码/HTML/付费页识别、文件头 DOI/标题身份匹配、许可证限制、空文件/损坏文件、超时与大小限制。
- 验证状态：`verified / unverified / blocked / invalid / mismatch / unavailable / restricted`。
- PDF 预览/下载：签名 token 代理 `/api/pdf/view`、`/api/pdf/download`，流式/ Range 转发；`fetch_verified_bytes` 上限 30 MB；全文提取 worker 最大 30 MB、300 页、单任务超时 120s、重试 3 次。

### 5.3 第七阶段真实数据揭示的主要瓶颈与失败原因（已有证据）

依据 `phase7_local_real_api_results.json`（100 篇真实 DOI、本地真实 API、并发 8 基准，不是 Mock）：
- 100 篇中 99 篇找到元数据，98 篇至少 1 条候选，最终 26 篇有已验证 PDF（26.26%）；基线旧来源 25 篇，新增来源净新增仅 **+1 篇**（OpenAIRE）。
- 289 条去重候选中：verified 43、unverified 108（37.4%）、unavailable 91、blocked 33、invalid 13、mismatch 1；无效/受限（unavailable+blocked+invalid+mismatch）占 47.75%。
- 主要失败原因：
  1. **仅来源页面无直链**（`landing_page_only` / unverified 108 条）：OpenAIRE/Semantic Scholar 等常返回 landing page；当前不继续对所有 landing page 做深度解析，或在索引层无法取得 PDF 链接。
  2. **上游不可达/超时**（unavailable 91 条）：HAL 在本地网络 99 次 timeout（线上可响应）、Zenodo 28 次 timeout、候选链接超时；并发基准下来源排队增加延迟。
  3. **访问受限/反爬**（blocked 33 条）：出版社/仓储返回 HTTP 403/429 或 HTML 登录/付费页（如 bioRxiv 429、PMC/机构库返回 HTML）。
  4. **非 PDF/损坏/空文件**（invalid 13 条）：链接实际是 HTML 页面、PDF 结构不完整。
  5. **来源未配置 Key**：CORE、OpenAlex 全文存档在线上为 `not_configured`，无法贡献候选/PDF。
  6. **候选被截断**：聚合器只验证前 14 条去重候选，后续候选从未检查；综合/高级检索只抓各来源前 40/60 条且没有真正翻页，导致长尾论文覆盖不足。
  7. **全文发现只对 DOI 链路生效**：多方式/高级检索返回的标题/关键词结果只做有限 Unpaywall 补全与 PDF URL 检查，不自动查询 14 个全文来源；很多没有 DOI 或未走 DOI 结果页的论文因此没有完整免费全文发现。
  8. **元数据来源覆盖窄**：Semantic Scholar/OpenAIRE/EuropePMC/CORE/DOAJ 主要只是全文 DOI 适配器，不能用于标题、关键词、作者、主题的全球检索；OpenAlex 无 Key、无翻页、无筛选下推。
  9. **版本/许可展示有限**：`accepted_manuscript` 在真实候选中仅 4 条（候选版本分布 unknown 132、VOR 62、preprint 61、published_pdf 30、accepted_manuscript 4），版本识别依赖来源字段与 URL 启发式；许可字符串大小写/连字符不统一。
  10. **身份核验证据较弱**：PDF 身份匹配只读头部 DOI/标题证据；大量 PDF verified 但 `identity_status=unverified`；无全文解析级 DOI/标题确认。

---

## 六、已经具备的能力（第八阶段不能重复开发）

1. 七阶段全部功能：DOI 单篇检索、标题/关键词/作者/PMID/arXiv ID 检索、高级布尔检索、作者检索/详情、引文网络、个人文献库、邀请码/多管理员、共享文献库、PDF.js 阅读器、全文提取/全文检索、AI 辅助（非本阶段重点）。
2. 真实 14 个全文来源适配器与统一 `RawLocation`/`PdfSource` 模型、版本分组、许可字段、PDF 深度验证、预览/下载令牌代理。
3. OpenAlex/Crossref/PubMed/arXiv 的元数据抓取、基本字段解析与去重匹配（`merge_records`）。
4. OpenAlex + ORCID 作者检索、OpenAlex + Crossref 引文检索、Redis 缓存与数据库持久化基础设施。
5. 来源诊断 `/api/sources/status`（包含 `fulltext_diagnostics`、仓库登记、修复后的 `candidates/matched_papers/verified_pdf_count/attempts/skipped_attempts`）、`/sources` 诊断页。
6. PostgreSQL 44 张表、Alembic 迁移 0001–0004、Redis 缓存与降级、签名 PDF 访问控制、用户数据隔离。
7. 100 篇真实 DOI 数据集与可复现真实 API 测试脚本方法、证据保存机制。

---

## 七、尚未具备/需要第八阶段补齐的能力（差距清单）

### 7.1 全球元数据检索覆盖（核心差距）

- [ ] **Semantic Scholar 元数据搜索**：只有 DOI 全文适配器，没有 `paper/search` 论文搜索、摘要/引用/参考文献/开放获取 PDF 搜索。
- [ ] **OpenAIRE Graph 检索**：只有旧版按 DOI 查询，没有 Graph 的研究成果/机构/项目搜索与分页。
- [ ] **CORE 元数据/全文检索**：线上 Key 未配置导致跳过；当前仅按 DOI `limit=3`，没有关键词/标题检索、分页、机构知识库检索。
- [ ] **Europe PMC 元数据检索**：只有 DOI 全文 `pageSize=3`，没有 title/abstract/author 检索与分页。
- [ ] **OpenAlex 检索升级**：综合/高级检索不传 API Key；每来源只拿第一页 40/60；无 cursor 翻页；不记录上游 total；未下推年份/OA/类型/语言/机构过滤；无法显示候选覆盖率以外的真实总量。
- [ ] **Crossref 检索升级**：调用方固定 offset=0/rows=40 或 60；没有按用户分页真实翻页；没有将年份/类型/ISSN/出版商等条件下推为 filter；返回的 total 未展示。
- [ ] **PubMed/arXiv 真分页**：PubMed 无 `retstart`；arXiv 无 `start`/排序；调用方固定上限；返回上游 total 被丢弃。
- [ ] **ORCID 进入论文检索**：ORCID 仅在 `/api/authors`；论文检索没有 ORCID 模式；作者姓名检索没有 ORCID 精确解析。
- [ ] **期刊/ISSN 检索**：没有独立期刊检索页面/接口，也不支持 ISSN 检索；期刊只可作为高级检索本地筛选。
- [ ] **机构/国家/地区检索**：高级检索 `affiliation` 仅是本地候选字段匹配；没有国家/地区筛选字段，也没有国家元数据来源（OpenAlex institutions country 等未采集）。
- [ ] **摘要关键词检索**：高级有 `abstract` 字段，但所有来源字段覆盖不完整（PubMed 仅 ESummary 不含摘要；Crossref 部分有；Semantic Scholar/EuropePMC 未接入）。
- [ ] **中文/多语言扩展**：仅 OpenAlex language 字段与语言筛选 zh/en；中文期刊库覆盖弱。

### 7.2 全文发现引擎（核心差距）

- [ ] **非 DOI 论文全文发现**：全文聚合只接受 DOI 字符串；没有以标准化的标题 + 作者 + 年份 + 期刊/卷期页码对非 DOI 记录执行多来源匹配；`FullTextAggregator` 只按 `doi` 调用 `collect(doi)`，多数来源只支持 DOI。
- [ ] **多来源全文搜索策略**：Semantic Scholar/OpenAIRE/CORE/Europe PMC/DOAJ 尚未接入标题/关键词全文搜索；`SemanticScholarSource`、`OpenAireSource`、`CoreSource` 等未支持 query 检索模式。
- [ ] **候选数量与后续候选验证**：`max_candidates=14` 截断；没有按页/按需对后续候选进行验证队列或继续加载 API。
- [ ] **机构知识库连接器**：仅有 `repository_sources` 登记和 OpenAIRE/OpenAlex/CORE 间接覆盖；没有通用 OAI-PMH/DSpace/EPrints 连接器接口与监控（只有 DSpace@MIT 入口示例）。
- [ ] **作者公开主页/自存档深度发现**：`AuthorProfileDiscovery` 只做 OpenAlex 作者/ORCID researcher-urls 发现主页 URL；没有继续检索作者公开论文列表、实验室主页 PDF 或逐页核验（且不得越权抓取）。
- [ ] **CORE 正式启用**：未配置 `CORE_API_KEY`；官方服务页提示免费 API/注册用户更高性能与 5 单请求/10 秒限制，需按官方文档确认鉴权后再实现/启用；不得伪造配置。
- [ ] **OpenAlex 全文存档**：需要 `OPENALEX_API_KEY`（可能涉及费用，需用户确认，不得擅自引入收费服务）。
- [ ] **全文身份核验**：未做完整 PDF 文本正文核验（目前仅头部 DOI/标题证据；PDF 很大或 DOI 不在首页时不确认）；无 `mismatch` 之外更细的标题作者年份联合证据。
- [ ] **许可归一化与传播权限**：许可仍为原始字符串；没有统一 CC BY/CC BY-NC/CC BY-ND/CC BY-SA/other/unknown/all rights reserved 归一；没有把“用户免费下载”与“PaperFind 再分发”区分成独立字段/策略。
- [ ] **来源统计持久化**：来源诊断使用 `data/stats.jsonl`，Railway 重启/重新部署后易重置（Phase 7 最终核验已实际观察到）；`repository_search_logs` 虽在 PostgreSQL 中，但 `/api/sources/status` 聚合未完全使用持久化统计；没有按 429/403/timeout 分项计数与来源净贡献排行榜。
- [ ] **URL 去重 vs 论文级去重**：聚合器按 canonical URL 合并，未按统一 paper identity/DOI/版本聚合多来源；多来源重复链接与不同版本归并仍有误合并/漏合并风险。

### 7.3 排序与前端（差距）

- [ ] 多方式检索结果没有“只看已验证免费 PDF / 只看有公开全文版本 / 国别 / 学科 / 年份 / 期刊 / 论文类型 / OA 状态 / PDF 版本”筛选（这些只部分在 `/advanced` 页面存在；无国别、PDF 版本筛选）。
- [ ] 多方式检索卡片不展示完整来源、PDF 版本类型、许可证、PDF 验证状态；只有进入 DOI 结果页才有 Phase 7 完整版本卡片（PDF 状态展示和免费全文优先排序需要前端整合）。
- [ ] 排序选项：多方式只有本地相关度/年份/标题默认；高级支持 relevance/year/cited_by；**没有全局“免费全文优先 / 正式出版版本优先”排序**（聚合器内有候选排序但非搜索结果排序）。
- [ ] 没有“继续加载”/真实服务端分页（当前仅页码分页且基于内存候选集）；搜索结果总数没有明确区分“上游总数”和“本地候选总数”的 UI 双指标展示。
- [ ] 首页仍偏 DOI 入口说明（虽然已有六种模式），需要突出全球检索+免费全文发现并保留现有品牌风格；保留作者、引文、个人库导航。
- [ ] 搜索框没有 ORCID/ISSN 检索入口；没有国家/学科多选筛选组件。

---

## 八、对现有功能的主要风险点（实施前须知）

1. **误改现有响应结构**：`/api/search` 的 `SearchResponse` 被前端 `main.js`、PDF 验证、discovery_store 共用；第八阶段只能新增可选字段/独立端点，旧字段保持兼容。
2. **数据库迁移风险**：现有 44 张表与用户收藏/笔记/检索历史；任何 schema 变更只能使用新的 Alembic 增量迁移（预计 `0005_phase8`），不得重建/清空旧表。
3. **外部 API 限流与日预算**：OpenAlex 无 Key 时会 429；Semantic Scholar 无 Key 很慢（1.1s/请求）；CORE/OpenAlex 内容可能需要 Key/付费额度，不能在未确认前启用收费调用。
4. **超时放大**：若把 5+ 个新检索来源全部并发加入每次搜索，必须设置独立超时/熔断/并发上限；否则像第七阶段并发基准那样单次请求可能达 40 秒以上。
5. **标题匹配误合并**：扩大跨来源检索后，必须保持 DOI 严格优先、不同 DOI 不合并、标题相似匹配需作者/年份验证、身份未确认只标 `unverified`。
6. **数据源合规**：BASE/SSRN 无公开 API 不能抓取；OAI-PMH 只使用官方公开接口，不绕过访问限制、不抓取登录/付费/验证码页面；不传播未授权 PDF。
7. **线上限流**：公开搜索限流默认 20 次/分钟/IP，200 篇线上全量真实测试需要分批/延迟，否则 429；必须区分本地真实测试与线上真实测试，不能互相冒充。
8. **现有测试基线**：实施每个阶段后至少重跑现有 157 项测试 + 新增测试，防止破坏作者/引文/用户库/共享库/PDF 代理功能。

---

## 九、第八阶段实际实现更新（部署版本 `2fab7ff`）

本节记录审查后实际落地的代码变化；原有数据源审查结论保留作为基线对照。

### 9.1 新增的元数据检索来源与真实接入方式

| 来源 | 官方接口/方式 | 实际用途 | 当前线上配置 |
| --- | --- | --- | --- |
| Semantic Scholar | `GET https://api.semanticscholar.org/graph/v1/paper/search`（`x-api-key` 可选） | 标题/关键词/作者元数据搜索，返回 DOI、摘要、作者、期刊、被引、OA PDF | 未配置 Key；匿名池真实请求经常 429，按来源单独记录并隔离失败 |
| OpenAIRE | `GET https://api.openaire.eu/search/publications?format=json&size=&page=` | 标题/关键词/作者元数据搜索；Graph `/graph/v1/researchProducts` 实测 HTTP 405，未伪造使用 | 已启用，无需 Key |
| Europe PMC | `GET https://www.ebi.ac.uk/europepmc/webservices/rest/search?format=json&resultType=core&pageSize=&cursorMark=` | 医学/生命科学标题/关键词/作者/PMID 元数据搜索与 PMID/PMC OA 线索 | 已启用，无需 Key |
| DOAJ | `GET https://doaj.org/api/search/articles/{query}?pageSize=&page=` | 开放获取期刊标题/关键词/作者元数据搜索与全文链接 | 已启用，无需 Key |
| CORE | `GET https://api.core.ac.uk/v3/search/works` + Bearer `CORE_API_KEY` | 元数据搜索与机构知识库全文线索 | 未配置 Key，状态 `not_configured`，跳过且不计零命中 |
| Crossref / OpenAlex / PubMed / arXiv | 既有官方 API | 真实分页大小随页码递增（每来源从 30 增至最多 100，受 `metadata_search_candidate_cap` 限制）；OpenAlex 支持可选 `OPENALEX_API_KEY` 及 ISSN/ORCID/机构过滤 | 已启用；OPENALEX_API_KEY 未配置，不启用收费全文存档 |

### 9.2 新增能力

- `/api/search/multi` 增加 `orcid`、`issn` 检索模式；新增全局筛选/排序参数：年份、文献类型、语言、OA、公开全文版本、已验证 PDF（按需真实检查）、PDF 版本、国家代码、学科，以及 `relevance/year/cited_by/free_pdf_first/version_of_record_first` 排序；响应新增 `source_totals`、`source_diagnostics`、`filter_capabilities`、`has_more/next_page`，并明确上游总数与本地候选总数不同。
- 新增 `POST /api/fulltext/discover`：接受 DOI/标题/作者/年份，先做严格身份匹配（DOI 冲突绝不合并），匹配到 DOI 后复用原 14 来源全文发现与验证；无 DOI 时只对身份匹配记录的公开 PDF/landing 链接执行真实检查，不凭相似标题伪造全文。
- 新增 `POST /api/pdf/verify` 返回字段证据：`header_checked`、`eof_checked`、`dangerous_action_found`、`blocked_reason`、`license_category`、`license_category_label`、`is_redistributable`。
- 全文候选上限从 14 调整为 28，并同步验证前 20 条真实 PDF 候选；超出同步窗口的候选明确标为 `unchecked/unverified` 并说明原因，不冒充已验证。
- 许可归一化：`cc_by / cc_by_sa / cc_by_nc / cc_by_nd / cc_by_nc_sa / cc_by_nc_nd / cc0 / open_license_other / all_rights_reserved / unknown`，并保守计算 `is_redistributable`；不把“可访问”视为“可再分发”。
- 新增 `source_metric_events` 持久化表（Alembic `0005_phase8`），`/api/sources/status` 读取 PostgreSQL 聚合的 30 天来源指标，新增 `timeout_count`、`rate_limit_count`、`forbidden_count`、`error_count`、`average_latency`（兼容字段 `response_time_ms`）、`last_error`、`skip_reason`、来源排行榜和元数据来源诊断；`repository_sources` 增加国家、机构、检索次数、有效 PDF 数、错误原因字段。
- 前端：新增 ORCID/ISSN 模式、跨来源筛选/排序面板、上游总数 chip、文章卡片 PDF 版本/许可/验证状态徽标，以及无 DOI 记录的“查找免费全文”面板。

### 9.3 仍未实现或有意限制

- 高级检索 `/api/search/advanced` 仍以 Crossref/OpenAlex/PubMed/arXiv 作为候选元数据来源；新增筛选/排序已接入后端，但高级检索未接入 Semantic Scholar/OpenAIRE/Europe PMC/DOAJ/CORE 元数据检索（综合检索 `/api/search/multi` 已接入）。
- BASE、SSRN 仍为仅官方入口（不抓取）；未新增 OAI-PMH 自动逐库抓取连接器；机构库覆盖主要通过 OpenAIRE/CORE/OpenAlex/DOAJ 聚合。
- `CORE_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY`、`OPENALEX_API_KEY` 当前未配置；CORE/OpenAlex 全文存档明确显示未配置；Semantic Scholar 匿名 429 如实记录。
- 机构知识库/作者主页深度抓取不做网页爬虫；身份匹配 PDF 主要依据 PDF 头部证据与来源记录匹配，仍有 `unverified` 保守状态。