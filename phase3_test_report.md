# PaperFind 第三阶段真实测试报告（作者检索 / 作者详情 / 引文网络）

- 测试日期：2026-12-20（UTC+8）
- 线上地址：<https://paperfind-production.up.railway.app>
- 代码版本：`32b44ec`（第三阶段主功能）+ `c269bf9`（引文关系图布局修复），分支 `main`
- 本地与线上测试**分开执行、分开记录**；原始 JSON：
  - 本地：`phase3_local_results.json`
  - 线上：`phase3_online_results.json`
  - 截图证据：`phase3_evidence/`
- 重要说明：本地/线上“真实 API + Playwright”测试均访问真实外部数据源；上游超时/500/429 无法在线上人为注入，另由本地 pytest `httpx.MockTransport` 用例覆盖并单独标注。

## 1. 最终结果总览

| 测试层级 | 结果 | 说明 |
| --- | --- | --- |
| 本地 `pytest -q`（修改前基线 102 passed） | **115 passed, 1 warning** | 新增 `tests/test_phase3.py` 13 项；1 个 warning 为已有 Starlette TestClient 弃用提示 |
| 本地真实 API + Playwright 质量测试 | **20 / 20 通过**（API 14/14 + 浏览器 6/6） | 服务运行于 `http://127.0.0.1:8765`，访问真实 OpenAlex/ORCID/Crossref |
| 线上真实 API + Playwright 质量测试 | **20 / 20 通过**（API 14/14 + 浏览器 6/6） | 访问 `https://paperfind-production.up.railway.app`，浏览器控制台错误 0 |
| 部署后健康检查 | `/health` 返回 `{"status":"ok","service":"paperfind","version":"1.0.0"}` | Railway 自动部署生效 |

## 2. 真实 API 测试结果（本地 / 线上分列）

### 2.1 线上测试明细（2026-12-20T15:35Z，即北京时间 23:35）

| # | 用例 | 方法与路径 / 输入 | HTTP | 线上耗时 | 实际结果摘要 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 原有 DOI 检索回归 | `GET /api/search?doi=10.1371/journal.pone.0261234` | 200 | 2199ms | 标题 `Expanding the utility of the ROX index...`，PDF 候选 2 条 | ✅ |
| 2 | 原有多方式标题检索回归 | `GET /api/search/multi?mode=title&q=webpage layout aesthetic evaluation` | 200 | 1829ms | 候选总数 76，本页返回 5 | ✅ |
| 3 | 原有数据源状态回归 | `GET /api/sources/status` | 200 | 308ms | 返回 11 个来源 | ✅ |
| 4 | 作者姓名 + 同名消歧 | `GET /api/authors/search?q=Geoffrey Hinton&page_size=10` | 200 | 438ms | 共 7 条：6 条不同 OpenAlex ID（`A5108093963`、`A5098035523`、`A5153609875`、`A5160214549`、`A5139521503`、`A5164357994`）+ 1 条 ORCID-only `0000-0002-8063-7209`；未按姓名合并；OpenAlex/ORCID 状态均 ok | ✅ |
| 5 | ORCID 检索 | `GET /api/authors/search?orcid=0000-0002-1992-2684` | 200 | 390ms | 返回 1 条 Yann LeCun，`openalex_id=A5001226970`，`sources=["OpenAlex","ORCID"]` | ✅ |
| 6 | 作者机构检索 | `GET /api/authors/search?q=Geoffrey Hinton&affiliation=University of Toronto` | 200 | 527ms | 2 条：Geoffrey E. Hinton（A5108093963）、Geoffrey Hinton（A5153609875）；机构含 University of Toronto | ✅ |
| 7 | 作者研究领域检索 | `GET /api/authors/search?field=Artificial Intelligence&page_size=5` | 200 | 562ms | 返回 5 条，候选总数 286,471（OpenAlex topic 过滤较宽，见局限说明） | ✅ |
| 8 | 作者详情（OpenAlex） | `GET /api/authors/A5108093963` | 200 | 709ms | Geoffrey E. Hinton；展示论文 20 / 总数 412；共同作者 20；h-index 160；i10-index 333；被引 723,113（OpenAlex）；首篇 `Deep learning` | ✅ |
| 9 | 作者详情（ORCID） | `GET /api/authors/0000-0002-1992-2684` | 200 | 875ms | Yann LeCun；OpenAlex `A5001226970` + ORCID 匹配；主页 `http://yann.lecun.com`（来自 ORCID）；展示论文 20；数据源 `OpenAlex + ORCID` | ✅ |
| 10 | 不存在的作者 | `GET /api/authors/A999999999999` | 404 | 392ms | `code=author_not_found`，提示“未查询到作者「A999999999999」” | ✅ |
| 11 | 引文网络真实 DOI | `GET /api/citations/paper?doi=10.1145/3065386&page_size=5` | 200 | 855ms | 标题 `ImageNet classification with deep convolutional neural networks`，OpenAlex `W2163605009`；OpenAlex 被引 95,062 / Crossref 被引 33,615（分开）；参考文献计数 OpenAlex 20 + Crossref 32，展示 50 条；被引总数 93,165（分页计数，另有未筛选 95,062）；被引本页 5；相似论文 9；共同作者 3；趋势、关系节点/边均返回；OpenAlex/Crossref 状态 ok | ✅ |
| 12 | 引文年份筛选 + 第 2 页 | `GET /api/citations/paper?doi=10.1145/3065386&year_from=2020&year_to=2024&page=2&page_size=5` | 200 | 637ms | `year_from=2020`、`year_to=2024`、`cited_by_page=2`；匹配总数 55,439，共 11,088 页；本页 5 条年份均为 2024；趋势年份 2020–2024 | ✅ |
| 13 | 错误 DOI | `GET /api/citations/paper?doi=not-a-doi` | 400 | 313ms | `code=invalid_doi`，返回中文格式提示 | ✅ |
| 14 | 不存在 DOI | `GET /api/citations/paper?doi=10.1234/invalid-doi-999` | 404 | 383ms | `code=doi_not_found`，提示未查询到对应论文 | ✅ |

### 2.2 本地真实 API 测试明细（2026-12-20T15:34Z，即北京时间 23:34）

| 用例 | HTTP | 本地耗时 | 关键实际结果 | 结果 |
| --- | --- | --- | --- | --- |
| 原有 DOI 检索 | 200 | 5041ms | 标题 `Expanding the utility of the ROX index...`，PDF 候选 2 | ✅ |
| 原有标题多方式检索 | 200 | 22968ms | 总数 76，返回 5；首次上游较慢但成功 | ✅ |
| 原有来源状态 | 200 | 15ms | 11 个来源 | ✅ |
| 作者姓名 + 同名消歧 | 200 | 1142ms | 7 条候选，6 个不同 OpenAlex ID + 1 ORCID-only，OpenAlex/ORCID 均 ok | ✅ |
| ORCID 检索 | 200 | 526ms | Yann LeCun，`A5001226970`，OpenAlex + ORCID 合并 | ✅ |
| 机构检索 | 200 | 1255ms | 2 条，均含 University of Toronto | ✅ |
| 研究领域检索 | 200 | 1276ms | 5 条，总数 286,471 | ✅ |
| 作者详情（OpenAlex） | 200 | 1582ms | Hinton：论文展示 20 / 总 412，合作者 20，h-index 160，i10 333 | ✅ |
| 作者详情（ORCID） | 200 | 3103ms | LeCun：OpenAlex + ORCID，展示论文 20，主页来自 ORCID | ✅ |
| 不存在作者 | 404 | 439ms | `author_not_found` | ✅ |
| 引文网络真实 DOI | 200 | 1991ms | OpenAlex 95,062 / Crossref 33,615；参考文献 50；相似 9；合作者 3 | ✅ |
| 引文年份筛选第 2 页 | 200 | 1381ms | 2020–2024 匹配 55,439，第 2 页年份均为 2024 | ✅ |
| 错误 DOI | 400 | 3ms | `invalid_doi` | ✅ |
| 不存在 DOI | 404 | 455ms | `doi_not_found` | ✅ |

> 说明：本地测试中旧 DOI/标题检索耗时较高是因为走真实公网数据源并包含 PDF 验证；线上同一用例耗时约 1.8–2.2 秒（Railway 出口网络较好），两者均记录实际值，不能互相替代。

## 3. 浏览器自动化测试（Playwright + 本机 Chrome 无头）

| 用例 | 本地 | 线上 | 实际验证内容（线上） |
| --- | --- | --- | --- |
| DOI 结果页关系入口 | ✅ | ✅ | 顶部导航含 `/`、`/#search`、`/advanced`、`/authors`、`/citations`；`/.paper-relations` 有“引文网络、参考文献、被引论文、相似论文、查找作者：Andrew Li”5 个入口；无控制台错误 |
| 作者检索页 | ✅ | ✅ | 输入 `Geoffrey Hinton` 点击检索，显示 7 张作者卡片，摘要“共找到 7 条作者候选”，存在 ORCID-only 卡片并可点击进入详情 |
| 作者详情页 | ✅ | ✅ | 点击第一张卡片进入 `/authors/A5108093963`，展示 `Geoffrey E. Hinton`、20 篇论文、20 位共同作者、4 个统计卡（500 / 723113 / 160 / 333） |
| 引文检索页与全部标签页 | ✅ | ✅ | `?doi=10.1145/3065386` 自动加载；2 张分来源被引卡片；6 个标签：概览、参考文献(50)、被引论文(93165)、相似论文(9)、共同作者(3)、引文关系图；参考文献 50 条、被引 10 条、相似 9 条、共同作者 3 位、SVG 关系图真实节点渲染 |
| 引文页年份筛选（UI 操作） | ✅ | ✅ | 在被引论文标签填写 2020–2024 点击筛选，页面刷新为“当前筛选条件下 OpenAlex 匹配 55439 条被引论文（第 1 / 5544 页）”，并显示“年份筛选：2020 至 2024” |
| 原有高级检索页回归 | ✅ | ✅ | `/advanced` 正常打开，条件构建器可渲染（1 个默认条件），导航 5 个可用链接 |

- 本地与线上测试过程中浏览器 `console.error` / `pageerror` 均为 **0**。
- 截图证据：
  - `phase3_evidence/local_authors.png`、`online_authors.png`
  - `phase3_evidence/local_author_detail.png`、`online_author_detail.png`
  - `phase3_evidence/local_citations_graph.png`、`online_citations_graph.png`
  - `phase3_evidence/local_doi_relations.png`、`online_doi_relations.png`
- 视觉修复记录：首次截图发现引文关系图左右标签被裁切，已把 SVG viewBox 从 `920×560` 扩展到 `1100×620` 并缩短标签截断长度；重新部署（`c269bf9`）后重跑本地/线上测试，截图确认标签完整可读。

## 4. 本地单元/集成测试覆盖（pytest 115 passed）

`tests/test_phase3.py`（13 项，全部通过）：

| 测试 | 验证点 |
| --- | --- |
| `test_author_search_keeps_same_name_authors_separate_and_isolates_orcid` | 同名作者不按姓名合并；ORCID-only 独立保留 |
| `test_author_search_merges_only_by_exact_orcid` | 仅 ORCID 精确匹配才合并 OpenAlex + ORCID |
| `test_author_search_resolves_affiliation_and_field_filters` | 机构解析为 OpenAlex Institution ID、领域解析为 Topic ID 并真正传给后端过滤 |
| `test_author_detail_openalex_aggregates_real_works_and_coauthors` | 作者详情、作品列表、真实共同作者聚合、总数/来源标注 |
| `test_author_detail_orcid_only_uses_orcid_without_inventing_fields` | 仅 ORCID 详情不伪造被引/合作者/机构字段 |
| `test_author_detail_invalid_identifier_returns_400` | 非法作者标识 400 `invalid_search_query` |
| `test_citation_graph_returns_separate_counts_references_and_real_graph` | OpenAlex/Crossref 计数分开、参考文献分来源、趋势、关系图真实节点/边、状态 |
| `test_citation_graph_year_filter_and_pagination_reach_openalex` | 年份过滤与 page=2 真实传到 OpenAlex `cites` 过滤参数 |
| `test_citation_graph_survives_openalex_timeout_with_crossref_only` | OpenAlex 超时隔离，Crossref 仍返回并给出 warnings/状态 |
| `test_citation_graph_invalid_doi_and_unknown_doi` | 错误 DOI 400；不存在 DOI 404 |
| `test_author_search_survives_openalex_timeout_and_keeps_orcid_results` | OpenAlex 超时隔离，ORCID 结果保留并给出状态 |
| `test_phase3_services_cache_repeated_requests` | 作者检索/引文网络重复相同请求命中 TTL 缓存，不再重复请求上游 |
| `test_phase3_pages_render_and_new_nav_links_exist` | 三个新页面可渲染、新导航可用、`/api/authors/search` 不被路径参数路由吞掉 |

全量回归 `pytest`：**115 passed**（原 102 项全部保留通过 + 新增 13 项），证明未破坏既有 DOI、多方式检索、高级检索、PDF 验证/预览/下载、来源状态与统计测试。

## 5. 新增与修改文件清单

### 新增文件

| 文件 | 说明 |
| --- | --- |
| `app/services/author_service.py` | OpenAlex + ORCID 作者检索/详情服务；机构/领域解析；同名消歧；作品/合作者聚合；TTL 缓存；错误隔离 |
| `app/services/citation_service.py` | OpenAlex + Crossref 引文网络服务；分来源计数；参考文献；被引分页/年份筛选；相似；共同作者；趋势；真实关系图；TTL 缓存 |
| `app/templates/authors.html` | 作者检索页面 |
| `app/templates/author_detail.html` | 作者详情页面 |
| `app/templates/citations.html` | 引文检索页面 |
| `app/static/js/authors.js` | 作者检索交互、结果/分页/来源状态 |
| `app/static/js/author_detail.js` | 作者详情渲染、论文/合作者/来源状态 |
| `app/static/js/citations.js` | 引文页交互、6 个标签页、被引年份筛选/分页、SVG 关系图 |
| `app/static/css/phase3.css` | 第三阶段响应式样式（桌面 + 移动端） |
| `database/phase3_schema.sql` | 第三阶段 PostgreSQL 增量 DDL 设计 |
| `tests/test_phase3.py` | 13 项本地单测/集成测试 |
| `tests/phase3_quality.py` | 可重复执行的本地/线上真实 API + Playwright 质量测试脚本 |
| `PHASE3_PLAN.md` | 第三阶段开发计划与完成状态 |
| `phase3_test_report.md` | 本报告 |
| `phase3_local_results.json` / `phase3_online_results.json` | 本地/线上原始测试结果（分开保存） |
| `phase3_evidence/*.png` | 本地与线上页面截图证据 |

### 修改文件

| 文件 | 修改点 |
| --- | --- |
| `app/schemas.py` | `Author` 增加 `openalex_id`/`orcid`；新增作者检索/详情、引文计数/参考文献/被引/趋势/关系图等模型 |
| `app/errors.py` | 新增 `AuthorNotFoundError`（404，`author_not_found`） |
| `app/services/openalex.py` | 作者解析补充 OpenAlex Author ID 与 ORCID（不改变原有元数据字段） |
| `app/services/crossref.py` | 新增 `fetch_raw(doi)` 返回原始 `message` 以解析参考文献/被引次数；原 `fetch` 未改 |
| `app/dependencies.py` | 装配 `AuthorService`、`CitationService` |
| `app/routers/api.py` | 新增 3 个 API 路由（均接入原有入站限流） |
| `app/routers/pages.py` | 新增 3 个页面路由 |
| `app/templates/base.html` | 启用导航“作者检索”“引文检索”；引入 `phase3.css` |
| `app/static/js/main.js` | DOI 结果卡片：作者可跳转作者详情/作者检索；新增“引文网络/参考文献/被引论文/相似论文/作者”关系入口 |
| `app/static/js/advanced.js` | 高级检索卡片：作者可跳转作者详情；新增“引文网络”按钮 |
| `README.md` | 更新第三阶段功能、API、目录结构、测试脚本与数据库说明 |
| `app/static/js/citations.js`（`c269bf9`） | 扩大关系图 SVG 画布，避免左右标签裁切 |

## 6. 新增 API 接口说明

### 6.1 `GET /api/authors/search`

- 来源：OpenAlex Authors API + ORCID 公共检索 API（并发查询，独立失败隔离）。
- 参数：`q`（姓名，≤200）、`orcid`（支持裸 ORCID 或 `https://orcid.org/...`）、`affiliation`（机构名，解析为 OpenAlex 机构 ID）、`field`（研究领域，解析为 OpenAlex 最相关 Topic ID）、`page≥1`、`page_size` 1–25。
- 返回：`query/orcid/affiliation/field/page/page_size/total/total_pages/results/warnings/source_statuses/disambiguation_note/coverage_note/updated_at`。
- 消歧规则：仅 ORCID 精确匹配时合并 OpenAlex 与 ORCID 同一作者；否则分别保留，每条给出 `same_name_possible`、ID/ORCID、机构、主题、论文数、被引数（标来源）。
- 错误：未填写任何条件或 ORCID 格式非法返回 400 `invalid_search_query`；上游失败时返回 200 + warnings + 来源状态（不把失败当“无结果”）。

### 6.2 `GET /api/authors/{author_id}`

- `author_id` 支持 OpenAlex Author ID（如 `A5108093963`）、完整 OpenAlex URL、ORCID 或完整 ORCID URL。
- 逻辑：ORCID 先尝试匹配 OpenAlex（`filter=orcid:https://orcid.org/{orcid}`）；匹配则取 OpenAlex 作者详情 + 作品（前 20 篇按被引排序，`works_total` 取 OpenAlex `meta.count`）+ 可选 ORCID person；未匹配则走 ORCID-only（person + works），缺失字段不填充。
- 合作者：基于前 50 篇作品作者列表按 OpenAlex ID/姓名回退统计，最多 20 位，附样本覆盖说明。
- 返回：`id/openalex_id/orcid/name/biography/institutions/affiliations/topics/keywords/homepage_url/profile_url/orcid_url/works_count/cited_by_count/cited_by_source/h_index/i10_index/works/works_total/coauthors/coauthors_coverage_note/counts_by_year/data_sources/source_statuses/updated_at/retrieved_at/warnings/same_name_warning`。
- 错误：格式非法 400 `invalid_search_query`；不存在 404 `author_not_found`；上游超时/失败映射为 504/502。

### 6.3 `GET /api/citations/paper`

- 来源：并发请求 OpenAlex Work（含 `referenced_works`/`related_works`/`cites`/`group_by=publication_year`）与 Crossref `works/{doi}` 原始 `message`；单来源失败降级到另一来源并附 warnings/状态。
- 参数：`doi`（必填）、`year_from`/`year_to`（1400–2200，起≤止，用于被引论文和趋势过滤）、`page≥1`、`page_size` 1–25。
- 返回：
  - `citation_counts`：OpenAlex 与 Crossref 各一条（`count`、`updated_at`、`note` 标明口径不同不可相加）。
  - `references`：OpenAlex（最多解析 20 条）+ Crossref（最多 30 条），保留每项 `source/title/authors/journal/year/doi/openalex_id/unstructured/url`；`references_count_by_source` 分别给出各自计数。
  - `cited_by` + `cited_by_total` + `cited_by_total_pages` + `cited_by_total_unfiltered`（分页计数与作品对象被引次数分别展示）。
  - `similar`（OpenAlex `related_works` 最多 10 条）、`coauthors`、`citation_trend`（真实 `group_by` 年份分组）。
  - `graph_nodes` / `graph_edges`：仅来自真实返回的参考文献前 5、被引前 5、相似前 5、作者前 8，关系 `references/cites/related/authored`。
  - `source_statuses`、`data_sources`、`retrieved_at`、`updated_at`（按 OpenAlex/Crossref 分开）、`warnings`。
- 错误：非法 DOI 400 `invalid_doi`；双方均 404 404 `doi_not_found`；双方失败/超时返回 502/504。

## 7. 数据源与配置情况

| 来源 | 接口 | 认证/配置 | 使用场景 | 本阶段在线实测 |
| --- | --- | --- | --- | --- |
| OpenAlex | `/authors`、`/institutions`、`/topics`、`/authors/{id}`、`/works`（`author.id`、`openalex_id`、`cites`、`group_by`） | 公共 API 无需强密钥；如配置 `OPENALEX_API_KEY` / `OPENALEX_MAILTO` 由服务端附加 | 作者检索/详情、机构/领域解析、被引/相似/趋势/参考文献 | 正常（`status=ok`） |
| ORCID | `/v3.0/expanded-search/`、`/v3.0/{orcid}/person`、`/v3.0/{orcid}/works` | 公共 API，`Accept: application/json`，无需密钥 | 作者检索、ORCID 精确匹配、ORCID-only 详情、个人主页/简介 | 正常（`status=ok`） |
| Crossref | `/works/{doi}`（原始 `message`） | 可选 `CROSSREF_MAILTO` | 引文元数据、Crossref 被引计数、参考文献、更新时间 | 正常（`status=ok`） |
| 原有 CORE / OpenAlex 全文存档 | 见 `/api/sources/status` | `CORE_API_KEY` / `OPENALEX_API_KEY` 当前线上未配置，状态为 skipped 且 `hits=null` | 全文获取引擎（非本阶段作者/引文功能） | 未改变；不计零命中 |

- 缓存：`AuthorService` 与 `CitationService` 均使用 `TTLCache`，TTL 取 `SOURCE_CACHE_TTL_SECONDS`（至少 60 秒）；重复请求不会重复调用上游（已由单元测试验证）。
- 超时/重试：统一复用 `HttpClient`（`REQUEST_TIMEOUT_SECONDS`、`UPSTREAM_MAX_RETRIES`、并发信号量）。
- 限流：3 个新增 API 均经 `deps.search_limiter`（`RATE_LIMIT_PER_MINUTE`）。

## 8. 数据库设计说明（`database/phase3_schema.sql`）

PostgreSQL 14+ 增量 DDL，包含：

| 表 | 作用 / 关键设计 |
| --- | --- |
| `papers` | 论文主表；`DOI` 小写唯一、OpenAlex/PMID/arXiv ID 部分唯一索引；标题 GIN 全文索引 |
| `authors` | 作者主表；`openalex_id` 与 `orcid` 分别建部分唯一索引；`display_name` **不唯一**，允许同名作者并存；`authors_identity_check` 要求至少具备 OpenAlex ID 或 ORCID；含机构/主题/关键词 JSONB 与统计字段 |
| `author_identity_links` | 记录作者身份关联依据（`exact/probable/unverified`），禁止无依据合并 |
| `author_affiliations` | 作者-机构关系，含 ROR、国家、起止年份、是否主机构；唯一索引含起止年份 |
| `paper_authors` | 论文-作者多对多，含作者顺序、第一作者/通讯作者标记、机构文本；允许 `raw_author_name` 在未解析到作者主表时保留原始姓名 |
| `"references"` | 源论文参考文献；因 PostgreSQL 保留字 `REFERENCES` 加引号命名，并创建 `paper_references` 视图方便查询；保留 `source`（OpenAlex/Crossref/...）与匹配状态 |
| `citations` | 引用关系（施引论文 → 被引论文），按来源去重，禁止自引环 |
| `paper_citation_metrics` | **按来源分别存储**被引次数/参考文献数（主键 `paper_id + source`），从数据结构上防止把 OpenAlex 与 Crossref 计数混合相加 |
| `search_history` | 可选检索历史记录表 |

**当前状态说明**：Project 第一阶段未引入数据库；Railway 线上实例仍为无状态 API 模式，本阶段只交付 DDL 设计与幂等建表脚本，尚未在线上创建 PostgreSQL/Redis 实例，也未将查询结果写入数据库。后续接入时将复用上述表结构，不改变现有 API 契约。

## 9. 第二阶段遗留问题检查与结果

| 遗留项 | 检查结论 | 本阶段处理 / 验证 |
| --- | --- | --- |
| PDF 实时检查仅前 20 条 | `advanced_search.py` 中 `MAX_PDF_CHECKS=20`，超出时 `pdf_check_status=unchecked_coverage_limit` 并在 warnings 与能力说明中明确；不是静默截断 | 保留限制避免高级检索响应过慢，并确认前端/响应持续显示覆盖限制；原测试 `test_pdf_filter_and_metadata_are_real` 通过 |
| 每来源候选抓取上限 60 条 | `FETCH_LIMIT=60`；`coverage.note` 明确说明“不是全球数据库全部命中数”，分页与总数基于候选集 | 保持不变，以免改变第二阶段真实响应语义；原分页/排序/二次检索测试通过 |
| 分页准确性 | 高级检索分页基于候选集；引文被引分页使用 OpenAlex `meta.count` 与 `page/page_size`，并单独展示未筛选作品被引次数 | 新增本地/线上分页测试：年份筛选 + `page=2` 实际传到 OpenAlex，页面与计数一致 |
| 作者字段缺失 | 原 PaperFind `Author` 仅有姓名/机构；本阶段 OpenAlex 作者解析补充 `openalex_id/orcid`，前端在有 ID 时链接作者详情，无 ID 时跳作者姓名检索 | 新页面缺失值统一显示“暂无数据”；`test_author_detail_orcid_only_uses_orcid_without_inventing_fields` 验证不伪造 |
| 数据源错误处理 | 原高级检索逐来源诊断已具备；新服务同样逐来源捕获异常并返回 `source_statuses`/`warnings` | 新增 OpenAlex 超时隔离测试（作者检索保留 ORCID；引文保留 Crossref），线上真实 `status` 字段验证 |
| 缓存与重复请求 | 原来源缓存已有；新服务新增 `TTLCache` | `test_phase3_services_cache_repeated_requests` 验证第二次相同请求不增加上游调用 |
| 不降低原有准确性 | 原有 102 项测试全量重跑通过 | 115 passed；线上 DOI 检索、标题多方式检索、来源状态、高级检索页均回归通过 |

## 10. 尚未完成事项与已知限制（如实说明）

1. **数据库/Redis 尚未接入线上**：`database/phase3_schema.sql` 已设计，但 Railway 实例仍为无状态运行；`data/stats.jsonl` 在重启/重新部署后可能重置，后续阶段再接 PostgreSQL/Redis。
2. **ORCID 公共作品数据并非人人完整**：实测 Geoffrey Hinton 的 ORCID 公共记录（`0000-0002-8063-7209`）`/works` 返回空列表；页面如实显示暂无数据，并用 OpenAlex 记录补全匹配后的作者详情。未匹配到 OpenAlex 的 ORCID 作者仅展示 ORCID 公开字段，被引/合作者/机构缺失显示暂无数据。
3. **OpenAlex 部分作者未关联 ORCID**：如 `A5108093963`（Geoffrey E. Hinton）OpenAlex 返回 `orcid=null`；系统不会按姓名合并，详情页提示同名风险并列出 OpenAlex 记录。
4. **覆盖上限**：作者详情展示前 20 篇作品、共同作者基于前 50 篇作品聚合最多 20 位；引文参考文献 OpenAlex 最多解析 20 条、Crossref 最多 30 条；相似论文最多 10 条；被引论文每页最多 25 条（分页可取后续页）。这些上限均在响应 warnings/页面提示中说明，不代表全部数据库记录。
5. **引用统计口径差异**：OpenAlex 作品对象 `cited_by_count=95,062` 与 `filter=cites:W...` 的分页计数 `93,165` 不同；页面同时展示并解释，不做平均或合并。OpenAlex 与 Crossref 被引次数也严格分开展示，不可直接相加。
6. **研究领域过滤较宽**：OpenAlex `topics` 搜索 “Artificial Intelligence” 首个 Topic 为 “Artificial Intelligence in Healthcare and Education”，过滤后可匹配 286,471 位作者候选；这是 OpenAlex Topic 粒度导致，已在覆盖面说明中标注，后续可提供更精确的 Topic 选择器。
7. **线上无法人为注入上游 429/500/超时**：线上测试只能验证真实可用来源与错误 DOI；上游超时/失败隔离与缓存由本地 MockTransport 测试覆盖，线上与本地记录已分开。
8. **未新增作者详情之间的合并/别名编辑、期刊检索、我的文献**：属于后续规划，本阶段未实现，导航仍保留“期刊检索/我的文献”为 disabled 占位。

## 11. Railway 部署说明与线上验收

1. 代码已推送 GitHub `https://github.com/CXYIYJX/PaperFind` 的 `main` 分支；Railway 项目 `PaperFind`（服务 `paperfind-production`）监听 GitHub 自动部署，Dockerfile 构建 8080 端口，健康检查 `/health`。
2. 推送 `32b44ec` 后约 45 秒内自动完成部署，线上 `/authors`、`/citations` 与 `/api/authors/search` 均返回 200；随后推送 `c269bf9` 布局修复，确认线上 `/static/js/citations.js` 包含新画布尺寸并重新通过全部线上测试。
3. 本阶段**不需要新增环境变量**：OpenAlex 作者/引文接口与 ORCID 公共 API 均可匿名访问；原有 `UNPAYWALL_EMAIL`、`APP_SECRET_KEY` 等配置保持不变，未将任何密钥/邮箱写入仓库。若后续在 Railway 配置 `OPENALEX_API_KEY`，服务端会自动附加到 OpenAlex 请求，前端不可见。
4. 线上访问：
   - 首页：<https://paperfind-production.up.railway.app/>
   - 作者检索：<https://paperfind-production.up.railway.app/authors>
   - 作者详情示例：<https://paperfind-production.up.railway.app/authors/A5108093963>
   - 引文检索示例：<https://paperfind-production.up.railway.app/citations?doi=10.1145%2F3065386>
   - 健康检查：<https://paperfind-production.up.railway.app/health>
5. Railway 免费计划闲置后首次访问可能休眠唤醒较慢；重新验证时若遇冷启动，等待首屏后再检查结果即可。