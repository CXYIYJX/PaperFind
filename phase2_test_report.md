# PaperFind 第二阶段测试报告：高级检索与检索结果系统

## 测试概览

- 测试时间：2026-12-20T22:30:51+08:00
- 测试地址：https://paperfind-production.up.railway.app
- 终端：C:\Program Files\Google\Chrome\Application\chrome.exe（Playwright 无头模式）
- 线上高级检索 API 用例：15/15 通过
- 线上前端高级检索页：通过
- 线上来源状态接口：通过
- 线上旧多方式标题检索回归：通过
- 本地白盒测试：102 passed, 1 warning in 3.95s（通过）
- 说明：线上黑盒与本地白盒分开记录；线上结果来自真实公网请求，本地结果来自 MockTransport 白盒测试。

## 一、新增功能清单

- 独立高级检索页面 `/advanced`，支持动态增加/删除多个检索条件。
- 条件字段：主题、篇名、关键词、作者、第一作者、通讯作者、作者单位、摘要、期刊名称、DOI。
- 条件逻辑：AND / OR / NOT；匹配方式：包含 / 精确 / 模糊；后端真实执行。
- 筛选：起止年份、作者、期刊、机构、学科、文献类型、中文/英文、开放获取状态、可验证 PDF。
- 排序：相关性、发表时间、被引次数（有可靠来源时），每页 10/20/50 条，分页与结果总数（候选集数量）。
- 二次检索：在当前高级检索条件与候选结果范围内追加关键词缩小结果。
- 批量选择与导出：BibTeX、RIS、GB/T 7714。
- 来源诊断：逐来源启用/配置/响应/抓取数/命中数/耗时/错误/跳过原因；跳过来源 hits 为 null。
- 旧多方式标题检索：新增精确匹配/高相似度/关键词相关分类，精确标题优先，补充有限候选覆盖说明。
- 顶部导航：首页、综合检索、高级检索可用；作者检索、引文检索、期刊检索、我的文献明确标注为后续阶段，不冒充已实现。

## 二、修改文件清单

| 文件 | 说明 |
| --- | --- |
| `app/services/advanced_search.py` | 新增高级检索服务：条件解析、AND/OR/NOT、筛选、排序、分页、二次检索、PDF 检查、来源诊断 |
| `app/schemas.py` | 新增高级检索请求/响应、来源诊断、覆盖说明、能力说明模型；扩展检索结果元数据字段 |
| `app/services/records.py` | 元数据增加被引次数/来源、文献类型、语言、学科、机构、第一作者、通讯作者、多 PDF 候选 |
| `app/services/openalex.py` | 解析 OpenAlex 被引、类型、语言、学科、作者机构、通讯作者、多 PDF 地址 |
| `app/services/crossref.py` | 解析 Crossref 被引、类型、主题；检索支持 journal/affiliation 字段 |
| `app/services/pubmed.py` | PubMed 检索条件支持 journal/affiliation/doi，解析文献类型 |
| `app/services/arxiv.py` | 元数据增加预印本类型、学科和 PDF 候选 |
| `app/services/labels.py` | 文献类型映射、匹配类型标签 |
| `app/services/multi_search.py` | 扩展合并字段；新增标题匹配分类与精确优先排序；响应增加有限候选覆盖说明 |
| `app/dependencies.py` | 注入高级检索服务 |
| `app/routers/api.py` | 新增 `POST /api/search/advanced`、`GET /api/sources/status` |
| `app/routers/pages.py` | 新增 `/advanced` 页面路由 |
| `app/templates/base.html` | 顶部导航升级 |
| `app/templates/index.html` | 搜索区域锚点与现有首页兼容 |
| `app/templates/advanced.html` | 新增高级检索页面 |
| `app/static/js/advanced.js` | 高级检索页交互、筛选、二次检索、批量选择、导出、来源诊断 |
| `app/static/js/main.js` | 旧多方式结果增加匹配类型、被引信息、覆盖说明 |
| `app/static/css/style.css` | 高级检索页、筛选栏、结果卡片、导出与响应式样式 |
| `tests/test_advanced_search.py` | 新增 16 项本地白盒测试 |
| `PHASE2_PLAN.md` / `README.md` | 开发计划与接口文档更新 |

## 三、数据源配置情况（线上 `/api/sources/status` 实测）

| 来源 | 启用 | 配置 | 状态 | 命中 | 说明 |
| --- | --- | --- | --- | --- | --- |
| Crossref | 是 | 是 | ready | null（暂无历史尝试） | - |
| OpenAlex | 是 | 是 | ready | null（暂无历史尝试） | - |
| NCBI PubMed | 是 | 是 | ready | null（暂无历史尝试） | - |
| arXiv | 是 | 是 | ready | null（暂无历史尝试） | - |
| Unpaywall | 是 | 是 | ready | null（暂无历史尝试） | - |
| Europe PMC | 是 | 是 | ready | null（暂无历史尝试） | - |
| PubMed Central | 是 | 是 | ready | null（暂无历史尝试） | - |
| DOAJ | 是 | 是 | ready | null（暂无历史尝试） | - |
| CORE | 否 | 否 | skipped | null（已跳过，不计为零） | 未配置 CORE_API_KEY，已跳过 CORE 来源。 |
| OpenAlex 全文存档 | 否 | 否 | skipped | null（已跳过，不计为零） | 未配置 OPENALEX_API_KEY，已跳过 OpenAlex 全文存档（PDF / TEI XML）下载。 |
| bioRxiv / medRxiv | 是 | 是 | ready | null（暂无历史尝试） | - |

线上单次高级检索（`and_title_author`）的逐来源诊断示例：

| 来源 | 本次状态 | 抓取数 | 命中数 | 耗时(ms) | 说明 |
| --- | --- | --- | --- | --- | --- |
| crossref | ok | 60 | 1 | 2965 | 返回候选记录。 |
| openalex | ok | 60 | 0 | 723 | 返回候选记录。 |
| pubmed | empty | 0 | 0 | 116 | 未返回候选记录。 |
| arxiv | ok | 40 | 1 | 52 | 返回候选记录。 |
| unpaywall | ready | - | - | - | 用于 DOI 单篇全文查找；高级检索阶段不直接查询 Unpaywall。 |
| europepmc | ready | - | - | - | 仅用于 DOI 单篇全文查找，不参与高级检索元数据候选查询。 |
| pmc | ready | - | - | - | 仅用于 DOI 单篇全文查找，不参与高级检索元数据候选查询。 |
| doaj | ready | - | - | - | 仅用于 DOI 单篇全文查找，不参与高级检索元数据候选查询。 |
| core | skipped | - | - | - | 全文来源；配置 CORE_API_KEY 后在 DOI 单篇全文流程中启用。 |
| openalex_content | skipped | - | - | - | 全文存档下载；按次计费，仅在 DOI 单篇全文流程中按需启用。 |
| biorxiv | ready | - | - | - | 仅用于 DOI 单篇全文查找，不参与高级检索元数据候选查询。 |

说明：`CORE_API_KEY` 与 `OPENALEX_API_KEY` 当前未配置，因此 CORE 与 OpenAlex 全文存档在来源状态中明确标记为 skipped、hits 为 null；OpenAlex 元数据检索不需要 API Key，仍正常启用。

## 四、API 接口说明

### `POST /api/search/advanced`

请求 JSON 示例：

```json
{
  "conditions": [
    {
      "field": "title",
      "operator": "AND",
      "match": "contains",
      "value": "Deep Residual Learning"
    },
    {
      "field": "author",
      "operator": "AND",
      "match": "contains",
      "value": "Kaiming He"
    }
  ],
  "year_from": 2015,
  "year_to": 2024,
  "doc_type": "conference",
  "language": "en",
  "is_oa": true,
  "has_pdf": true,
  "sort": "relevance",
  "page": 1,
  "page_size": 10
}
```

响应包含：`total`、`total_pages`、`results`、`sort`、`match_counts`、`coverage`（有限候选说明）、`source_diagnostics`（逐来源诊断）、`filter_capabilities`（各筛选的应用方式与限制）、`secondary_query`、`warnings`。

### `GET /api/sources/status`

返回所有元数据检索来源与全文来源的启用、配置、跳过原因、历史尝试/错误/平均耗时；skipped 来源 `hits=null`。

### 旧接口兼容

`GET /api/search`、`GET /api/search/multi`、`GET /api/pdf/view`、`GET /api/pdf/download`、`GET /api/stats`、`GET /health` 均保留；`/api/search/multi` 响应新增匹配类型与 `coverage_note`、`candidate_limit_per_source` 字段。

## 五、线上测试结果（真实公网 API）

| 用例 | HTTP | 耗时(ms) | 结果 | 失败原因 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| single_title_exact | 200 | 4028 | 通过 | - | total=5, first=Deep Residual Learning for Image Recognition |
| and_title_author | 200 | 5892 | 通过 | - | total=2, first=Deep Residual Learning for Image Recognition |
| or_two_titles | 200 | 4606 | 通过 | - | total=24, first=Attention Is All You Need |
| not_abstract_survey | 200 | 4584 | 通过 | - | total=127, first=Advancing Spiking Neural Networks Toward Deep Residual Learn |
| filter_year_2015_2017 | 200 | 3731 | 通过 | - | total=3, first=Deep Residual Learning for Image Recognition |
| filter_author | 200 | 4624 | 通过 | - | total=2, first=Deep Residual Learning for Image Recognition |
| filter_journal | 200 | 5342 | 通过 | - | total=3, first=Attention Is All You Need |
| filter_doc_type_conference | 200 | 5429 | 通过 | - | total=26, first=Deep Residual Learning in Spiking Neural Networks |
| filter_oa_true | 200 | 3718 | 通过 | - | total=3, first=Deep Residual Learning for Image Recognition |
| filter_has_pdf_true | 200 | 967 | 通过 | - | total=1, first=Sharing Detailed Research Data Is Associated with Increased  |
| filter_has_pdf_false | 200 | 642 | 通过 | - | total=0, first=- |
| pagination_page_1 | 200 | 5128 | 通过 | - | total=214, first=Artificial intelligence |
| pagination_page_2 | 200 | 7297 | 通过 | - | total=214, first=Artificial intelligence |
| secondary_search | 200 | 7418 | 通过 | - | total=24, first=Deep Residual Learning for Image Recognition: A Survey |
| sort_cited_by | 200 | 7686 | 通过 | - | total=83, first=Deep Residual Learning for Image Recognition |

- 来源状态接口：通过，HTTP 200，失败原因：-
- 旧多方式标题检索回归：通过；首条匹配类型=exact；覆盖说明=当前结果是 Crossref、OpenAlex、NCBI PubMed、arXiv 等来源的有限候选集（每来源最多抓取约 40 条）合并去重后的候选结果，不是全球学术数据库的全部命中数量。
- 空请求/非法请求校验：通过；HTTP 400

## 六、线上前端高级检索页测试（Playwright）

- 结果：通过
- 顶部导航链接：['首页', '综合检索', '高级检索']；后续阶段禁用导航：['作者检索', '引文检索', '期刊检索', '我的文献']
- 动态条件行数量（初始/添加后/删除后）：[1, 2, 1]
- 首次检索 HTTP：200，结果卡片数：2
- 首次请求 payload：`{"conditions": [{"field": "title", "operator": "AND", "match": "exact", "value": "Deep Residual Learning for Image Recognition"}], "year_from": 2015, "year_to": 2017, "author": null, "journal": null, "affiliation": null, "subject": null, "doc_type": null, "language": null, "is_oa": null, "has_pdf": null, "secondary_query": null, "sort": "relevance", "page": 1, "page_size": 10}`
- 排序切换请求 sort：year
- 每页数量切换请求 page_size：20
- 二次检索请求 secondary_query：image recognition，HTTP 200
- 批量选择：已选 1 篇；导出文件名：paperfind-export-bibtex.txt；导出内容预览：`@article{10_1109_cvpr_2016_90,
  title = {Deep Residual Learning for Image Recognition},
  author = {Kaiming He and Xian`
- 失败原因：-
- 截图：`quality_evidence/phase2_advanced_results.png`

## 七、本地白盒测试结果

- 命令：`python.exe -m pytest -q`
- 结果：`102 passed, 1 warning in 3.95s`，退出码 0，耗时 6103 ms
- 新增 `tests/test_advanced_search.py` 覆盖：单条件、精确/模糊、AND/OR/NOT、年份、作者、期刊、机构、学科、文献类型、语言、OA、PDF 可用性、分页、排序、二次检索、来源诊断、跳过来源 hits=null、来源 429 失败诊断、参数校验。

## 八、未完成项目与已知限制

- 作者检索独立页面、ORCID/作者档案、同名作者消歧尚未实现；顶部导航已标注“后续阶段开放”。
- 引文检索（参考文献/被引论文/相似论文/共同作者）尚未实现；当前仅在结果中展示有来源标注的被引次数。
- 期刊检索、个人文献管理（收藏/历史/分类/阅读笔记/数据库持久化）尚未实现。
- 仍无 PostgreSQL / Redis / PDF 全文索引；当前候选结果来自外部 API 有限候选集，结果总数不是全球数据库全部命中数。
- `CORE_API_KEY`、`OPENALEX_API_KEY` 未配置，CORE 与 OpenAlex 全文存档为 skipped。
- 第一作者/通讯作者/机构/语言/学科字段依赖 OpenAlex/Crossref/PubMed 是否返回对应元数据；缺失字段会在筛选中排除，并已在 `filter_capabilities` 中说明。
- 学位论文、报纸、专利、标准、研究报告等类型缺少专门真实来源，只能按现有候选的元数据类型筛选，页面已标注覆盖有限。
- PDF 可用性筛选只对前 20 条候选执行实时检查并尝试来源页面解析，超过上限会在 warnings 中说明。

## 九、Railway 部署说明

- 第二阶段代码已提交并推送到 GitHub `main`，Railway 按仓库 Dockerfile 自动构建部署。
- 启动命令保持 `uvicorn app.main:app --host 0.0.0.0 --port 8080`，健康检查 `/health`。
- 未新增必需环境变量；可选 `CORE_API_KEY`、`OPENALEX_API_KEY` 未配置时对应来源明确 skipped。
- 部署完成后已对线上 `/advanced`、`/api/search/advanced`、`/api/sources/status`、`/api/search/multi` 做真实请求验证。

## 十、证据文件

- 测试结果 JSON：`phase2_test_results.json`
- 测试报告：`phase2_test_report.md`
- 截图：`quality_evidence/phase2_advanced_initial.png`、`quality_evidence/phase2_advanced_results.png`
- 日志：`quality_evidence/phase2_online_log.txt`
