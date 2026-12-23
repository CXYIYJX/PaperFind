# PaperFind 数据源目录（第八阶段封版真实代码）

- 依据：`app/services/`、`app/routers/api.py`、`app/config.py`、线上 `GET /api/sources/status`（2026-12-22 归档检查）。
- 只记录代码中真实存在并接入请求链路的适配器；不以“代码出现名称”冒充真实启用。

## 1. 元数据检索来源

| 来源 | 适配器/文件 | 官方入口 | 使用条件/Key | 参与模式 | 备注 |
|---|---|---|---|---|---|
| Crossref | `app/services/crossref.py` | `api.crossref.org` | `CROSSREF_MAILTO`（缺省复用联系邮箱） | title / keywords / author / doi / 高级检索 / 引文 | DOI 元数据、部分期刊/会议元数据、参考文献；`mode=orcid` 时不调用 |
| OpenAlex | `app/services/openalex.py` | `api.openalex.org` | `OPENALEX_MAILTO` 或联系邮箱；元数据检索无需 Key；`OPENALEX_API_KEY` 仅用于全文存档与额度 | title / keywords / author / orcid / issn / doi / 高级检索 / 作者 / 引文 | 核心元数据与 OA 位置、引用关系；支持缓存；429/预算错误区分 |
| NCBI PubMed | `app/services/pubmed.py` | E-utilities | `UNPAYWALL_EMAIL`/联系邮箱作为 polite 参数 | title / keywords / author / pmid / 高级检索 | 医学/生命科学元数据补充 |
| arXiv | `app/services/arxiv.py` | `export.arxiv.org/api/query` | 无 Key；`ARXIV_MIN_INTERVAL_SECONDS` 默认 3s 节流 | title / keywords / author / arxiv / 高级检索 | 预印本元数据；429/超时隔离 |
| Semantic Scholar | `app/services/metadata_sources.py` `SemanticScholarSearchService` | `api.semanticscholar.org/graph/v1/paper/search` | 可选 `SEMANTIC_SCHOLAR_API_KEY`；匿名共享池易 429，有间隔/退避/缓存参数 | title / keywords / author / 高级检索 | 实际参与 `MultiSearchService`；未配置 Key 也按公开限流请求，失败不冒充成功 |
| OpenAIRE 搜索 | `app/services/metadata_sources.py` `OpenAireSearchService` | `api.openaire.eu/search/publications` | 无 Key；`OPENAIRE_SEARCH_ENABLED` | title / keywords / author / 高级检索 | 欧洲/机构知识库元数据补充 |
| Europe PMC | `app/services/metadata_sources.py` `EuropePmcSearchService` | `www.ebi.ac.uk/europepmc/webservices/rest/search` | 无 Key；`EUROPEPMC_SEARCH_ENABLED` | title / keywords / author / pmid / 高级检索 | 生命科学元数据与 PMC 链接 |
| DOAJ | `app/services/metadata_sources.py` `DoajSearchService` | `doaj.org/api/search/articles` | 无 Key；`DOAJ_ENABLED` | title / keywords / author / 高级检索 | 开放获取期刊元数据 |
| CORE（元数据） | `app/services/metadata_sources.py` `CoreSearchService` | `api.core.ac.uk/v3/search/works` | **必须 `CORE_API_KEY`**；未配置标记 `not_configured` 且跳过 | title / keywords / author / 高级检索 | 线上当前未配置 Key，不能计为已参与或零命中 |
| 作者检索/详情 | `app/services/author_service.py`、`author_profile.py` | OpenAlex Authors + ORCID 公共 API | 无 Key；可选 `OPENALEX_MAILTO` | `mode=author` / `/api/authors/*` | 按 OpenAlex ID/ORCID 区分作者，不按姓名合并同名 |
| 引文网络 | `app/services/citation_service.py` | OpenAlex + Crossref | 复用上述配置 | 引文/参考文献/相似论文/趋势 | 两来源被引次数口径分开、不可相加 |

## 2. 全文发现来源（DOI 单篇全文发现与统一聚合）

| 来源 | 适配器/文件 | 获取目标 | 条件/限制 | 当前线上配置 |
|---|---|---|---|---|
| OpenAlex OA 位置 | `fulltext/openalex_source.py` | OpenAlex work 的 OA locations / best_oa_location | 复用 OpenAlex work | 启用（无需 Key） |
| OpenAlex 全文存档 | `fulltext/openalex_content_source.py` | OpenAlex Content PDF/TEI 下载地址 | 需要 `OPENALEX_API_KEY`；免费账户有每日额度，代码不自动购买 | **未配置，自动跳过** |
| Unpaywall | `fulltext/unpaywall_source.py` | DOI 的 OA 位置、许可证、版本 | 需要 `UNPAYWALL_EMAIL` | 已配置 |
| Europe PMC | `fulltext/europepmc_source.py` | Europe PMC/PMC 全文 PDF | 无 Key；超时/429 隔离 | 启用 |
| PubMed Central (PMC) | `fulltext/pmc_source.py` | PMC OAI/全文 PDF | 使用联系邮箱；无 Key | 启用 |
| DOAJ | `fulltext/doaj_source.py` | DOAJ 记录中的 PDF | 无 Key；注意 DOAJ 记录可能是 landing page | 启用 |
| CORE（全文） | `fulltext/core_source.py` | CORE works 的 downloadUrl/PDF 线索 | 需要 `CORE_API_KEY`；未配置时明确跳过 | **未配置，未参与** |
| arXiv | `fulltext/arxiv_source.py` | arXiv PDF、版本信息 | 标题/DOI 匹配校验；遵守 arXiv 节流 | 启用 |
| bioRxiv / medRxiv | `fulltext/biorxiv_source.py` | bioRxiv/medRxiv PDF 线索 | DOI/版本匹配 | 启用 |
| OpenAIRE（legacy） | `fulltext/openaire_source.py` | 老接口 publications 记录及全文 URL | `OPENAIRE_ENABLED` | 启用 |
| OpenAIRE Graph v2 | `fulltext/openaire_graph_source.py` | Graph v2 `researchProducts`、机构库版本 | `OPENAIRE_GRAPH_ENABLED`；429/超时隔离 | 启用 |
| Semantic Scholar（全文） | `fulltext/semantic_scholar_source.py` | openAccessPdf、外部 ID | 可选 `SEMANTIC_SCHOLAR_API_KEY`；未配置匿名限流 | 启用（匿名，可能 429） |
| HAL | `fulltext/hal_source.py` | HAL API 的 `fileMain_s`/fulltext URL | `HAL_ENABLED`；单请求超时 5s | 启用（可能超时） |
| Zenodo | `fulltext/zenodo_source.py` | Zenodo records 文件/PDF | `ZENODO_ENABLED` | 启用（可能超时） |
| Figshare | `fulltext/figshare_source.py` | Figshare v2 articles 文件 | `FIGSHARE_ENABLED` | 启用 |
| OSF Preprints | `fulltext/osf_preprints_source.py` | OSF Preprints DOI/API 线索 | `OSF_PREPRINTS_ENABLED` | 启用 |
| 机构知识库与作者公开主页 | `repository_discovery.py`、`author_profile.py`、`fulltext/identity_discovery.py` | OpenAIRE/OpenAlex 记录、机构仓储检索入口、作者主页线索 | `REPOSITORY_DISCOVERY_ENABLED`、`AUTHOR_PROFILE_DISCOVERY_ENABLED`；无公开接口的机构只提供官方入口，不爬受限页面 | 启用；受公开 API 可用性影响 |
| 官方公开解析补充 | `app/services/pdf_service.py` | MIT DSpace 7 REST API ORIGINAL bitstream `/content`、eLife 官方文章 API、公开落地页 HTML 中的 citation_pdf_url/PDF 链接 | 仅允许公网 HTTP(S)，DNS/私网 SSRF 校验；不绕过登录/验证码/付费墙 | 启用 |

## 3. 真实参与与未配置/失败状态（封版回归证据）

- 封版 200 篇回归中实际产生 verified 候选的来源（条目数/覆盖独立论文数）：
  - OpenAlex：78 条 / 58 篇
  - OpenAIRE Graph：52 条 / 36 篇
  - OpenAIRE（legacy）：23 条 / 18 篇
  - arXiv：11 条 / 11 篇
  - DOAJ：7 条 / 7 篇
  - Semantic Scholar：2 条 / 2 篇
- 独占严格身份确认来源：OpenAlex 22 篇、OpenAIRE Graph 10 篇；其余来源无独占论文（多来源重叠）。
- 未配置：`CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY`（线上 `/api/sources/status` 的 `api_key_configuration` 明确 `configured:false`）；`UNPAYWALL_EMAIL` 已配置。未配置 CORE 不计为零命中；未配置 OpenAlex 全文存档不冒充已参与。
- 外部失败：Semantic Scholar 匿名池、OpenAlex/Crossref/arXiv 在上游限流时会出现 429；HAL/Zenodo/部分机构库可能出现超时；来源失败隔离在 `source_statuses` 与 `source_metric_events` 中记录，不阻断其他来源。
- 合规边界：只访问公开官方 API/公开页面；不绕过付费墙、登录、验证码、机构访问控制；对无官方 API 的 BASE/SSRN 等仅保留官方入口，不自行抓取。

## 4. 线上状态接口

- `GET /api/sources/status`：返回 `generated_at`、`sources`、`notes`、`fulltext_diagnostics`、`metadata_source_diagnostics`、`metrics_persistence`、`diagnostics_semantics`、`api_key_configuration`、`source_leaderboard`、`repository_sources`、`discovery_store`。
- 语义：`source_metric_events` 为最近 30 天持久化聚合；单次请求响应中的 `source_diagnostics` 为本次真实调用与去重命中；未配置/跳过来源字段保持 null，不伪造为 0 命中。
