# PaperFind 线上与本地自动化质检报告

## 测试概览

- 测试时间：2026-12-20T22:02:51+08:00
- 测试地址：https://paperfind-production.up.railway.app
- 浏览器：C:\Program Files\Google\Chrome\Application\chrome.exe（Playwright 无头模式）
- 线上用例：10/10 通过（浏览器 UI 6/6，线上 API 4/4）
- 本地白盒：通过（`86 passed, 1 warning in 3.03s`）
- 说明：线上黑盒结果与本地白盒结果分开记录；本地白盒通过不代表线上测试通过。

## 一、线上首页与六个检索按钮实测

| 模式 | 切换后输入框标题 | 输入提示 | 实际请求 | HTTP | 耗时(ms) | 结果数 | 首条结果/失败原因 | 结果 | 失败原因 | 截图 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| doi | DOI / 论文标识符 | 支持直接粘贴 DOI，或粘贴 https://doi.org/... 链接 | `/api/search` {"doi": "10.1371/journal.pone.0000308"} | 200 | 2695 | 1 | Sharing Detailed Research Data Is Associated with Increased Citation Rate | 通过 | - | quality_evidence/ui_doi.png |
| title | 论文标题 | 支持完整标题或部分标题，自动处理大小写、标点和部分匹配 | `/api/search/multi` {"mode": "title", "q": "An eye-tracking study of website complexity from cognitive load perspective", "page": "1", "page_size": "10"} | 200 | 4625 | 76 | An eye-tracking study of website complexity from cognitive load perspective | 通过 | - | quality_evidence/ui_title.png |
| keywords | 关键词 | 支持多个关键词，用空格或逗号分隔 | `/api/search/multi` {"mode": "keywords", "q": "artificial intelligence", "page": "1", "page_size": "10"} | 200 | 5298 | 140 | Rule of Thumb: Explaining Artificial Intelligence Systems using Partial Information | 通过 | - | quality_evidence/ui_keywords.png |
| author | 作者姓名 | 输入作者姓名，例如 Hongyan Wan 或 Wan Hongyan | `/api/search/multi` {"mode": "author", "q": "Geoffrey Hinton", "page": "1", "page_size": "10"} | 200 | 5214 | 81 | Hinton: “Is AI Like Us and Will It Like Us?” | 通过 | - | quality_evidence/ui_author.png |
| pmid | PMID（PUBMED ID） | 输入 PubMed 数字编号，例如 17520017 | `/api/search/multi` {"mode": "pmid", "q": "17520017", "page": "1", "page_size": "10"} | 200 | 772 | 1 | Impact of HIV on cell survival and antiviral activity of plasmacytoid dendritic cells. | 通过 | - | quality_evidence/ui_pmid.png |
| arxiv | ARXIV ID | 支持 1706.03762、arXiv:1706.03762 或 arxiv.org 链接 | `/api/search/multi` {"mode": "arxiv", "q": "1706.03762", "page": "1", "page_size": "10"} | 200 | 589 | 1 | Attention Is All You Need | 通过 | - | quality_evidence/ui_arxiv.png |

- 空搜索框测试：通过；发出搜索请求数=0；页面提示=`请输入DOI / 论文标识符，例如 10.1016/j.ins.2021.06.071。`；失败原因=-
- 浏览器控制台错误总数：0；页面脚本错误总数：0

## 二、线上真实搜索样本（HTTP API）

| 用例 | 模式 | 输入 | HTTP | 耗时(ms) | 数量/验证PDF | 状态 | 标题/错误 | 结果 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| api_doi_closed_sample | doi | 10.1016/j.ins.2021.06.071 | 200 | 997 | 0 | C · 有论文信息，暂未找到免费全文 | A novel webpage layout aesthetic evaluation model for quantifying webpage layout design | 通过 | - |
| api_title_second_sample | title | The role of visual complexity and prototypicality regarding first impression of websites | 200 | 4196 | 77 | C · 有论文信息，暂未找到免费全文 | The role of visual complexity and prototypicality regarding first impression of websites: Working to | 通过 | - |
| api_invalid_doi | doi | 10.1234/invalid-doi-999 | 404 | 409 | - | doi_not_found | 未查询到 DOI「10.1234/invalid-doi-999」对应的论文，请确认 DOI 是否完整、正确。 | 通过 | - |
| api_nonexistent_title | title | zzzzqqqqzzzz987654 | 200 | 2184 | 0 | D · 未找到匹配论文 | - | 通过 | - |

## 三、线上 API 路由检查

| 路由 | 参数/说明 | HTTP | 结果 |
| --- | --- | --- | --- |
| `/health` |  | 200 | 通过 |
| `/api/stats` |  | 200 | 通过 |
| `/api/search` | DOI 单篇检索：元数据 + 多来源全文验证 | 200 | 通过 |
| `/api/search/multi` | 多方式检索：标题/关键词/作者/PMID/arXiv ID | - | 通过 |

## 四、每篇论文的元数据、开放获取与 PDF 实测

| 用例 | 论文 | 结果状态 | 元数据 | OpenAlex | Unpaywall | 其他公开全文 | 已验证PDF | 候选数 | 首候选检查 | PDF地址 | 下载成功 | PDF文件头 | 预览成功 | 版本 | PDF来源 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ui_mode_doi | Sharing Detailed Research Data Is Associated with Incre | A · 已找到免费 PDF | 是 | 是 | 是 | ['Europe PMC', 'PubMed Central', 'DOAJ'] | 是 | 5 | verified_pdf | 是 | 是 | %PDF- | 是 | 出版社正式版 | Unpaywall |
| ui_mode_title | An eye-tracking study of website complexity from cognit | C · 有论文信息，暂未找到免费全文 | 是 | 是 | 是 | - | 否 | 0 | no_candidate | 否 | 否 | - | 否 | - | - |
| ui_mode_keywords | Rule of Thumb: Explaining Artificial Intelligence Syste | A · 已找到免费 PDF | 是 | 是 | 否 | ['arXiv'] | 是 | 2 | verified_pdf | 是 | 是 | %PDF- | 是 | 预印本 | OpenAlex |
| ui_mode_author | Hinton: “Is AI Like Us and Will It Like Us?” | B · 找到免费全文页面，暂未验证 PDF | 是 | 是 | 是 | - | 否 | 1 | landing_page_only | 否 | 否 | - | 否 | 出版社正式版 | Unpaywall |
| ui_mode_pmid | Impact of HIV on Cell Survival and Antiviral Activity o | A · 已找到免费 PDF | 是 | 是 | 是 | ['Europe PMC', 'PubMed Central', 'DOAJ'] | 是 | 4 | verified_pdf | 是 | 是 | %PDF- | 是 | 出版社正式版 | Unpaywall |
| ui_mode_arxiv | Attention Is All You Need | A · 已找到免费 PDF | 是 | 是 | 否 | ['arXiv'] | 是 | 4 | verified_pdf | 是 | 是 | %PDF- | 是 | 出版社正式版 | OpenAlex |
| api_doi_closed_sample | A novel webpage layout aesthetic evaluation model for q | C · 有论文信息，暂未找到免费全文 | 是 | 是 | 是 | - | 否 | 0 | no_candidate | 否 | 否 | - | 否 | - | - |
| api_title_second_sample | The role of visual complexity and prototypicality regar | C · 有论文信息，暂未找到免费全文 | 是 | 是 | 是 | - | 否 | 0 | no_candidate | 否 | 否 | - | 否 | - | - |
| api_nonexistent_title | - | D · 未找到匹配论文 | 否 | 否 | 否 | - | 否 | 0 | - | 否 | 否 | - | 否 | - | - |

说明：多方式检索结果本身只返回轻量摘要；上表对带 DOI 的检索结果继续调用 `/api/search?doi=...` 获取 OpenAlex、Unpaywall、全文来源状态、版本和签名 PDF 预览/下载入口。无 DOI 或 DOI 详情不可用的记录已在 `quality_results.json` 中记录原因。

## 五、线上错误处理实测

| 场景 | 实际结果 | 判定 |
| --- | --- | --- |
| 错误 DOI `10.1234/invalid-doi-999` | HTTP 404，错误码 `doi_not_found`，提示：未查询到 DOI「10.1234/invalid-doi-999」对应的论文，请确认 DOI 是否完整、正确。 | 通过 |
| 不存在的论文（标题检索 `zzzzqqqqzzzz987654`） | HTTP 200，total=0，状态=D · 未找到匹配论文 | 通过 |
| 空搜索框（浏览器点击搜索） | 无接口请求=True，提示：请输入DOI / 论文标识符，例如 10.1016/j.ins.2021.06.071。 | 通过 |
| 数据源超时、429、500 | 线上黑盒难以安全触发上游故障，已通过本地白盒 MockTransport 验证；详见第六节 | 本地白盒通过 |
| PDF 失效/跳转登录页 | 线上黑盒无可用故障源，已通过本地白盒 MockTransport 验证 | 本地白盒通过 |
| 多来源重复论文/重复 PDF | 已通过本地白盒及既有测试验证去重 | 本地白盒通过 |

## 六、本地白盒测试结果

- 命令：`python.exe -m pytest -q`
- 结果：`86 passed, 1 warning in 3.03s`，退出码 0，耗时 4799 ms
- 新增的专项错误处理测试：
  - `tests/test_quality_error_handling.py::test_upstream_timeout_is_504_not_doi_not_found`
  - `tests/test_quality_error_handling.py::test_upstream_429_and_500_are_502_not_doi_not_found[429]`
  - `tests/test_quality_error_handling.py::test_upstream_429_and_500_are_502_not_doi_not_found[500]`
  - `tests/test_quality_error_handling.py::test_one_source_429_does_not_break_search_when_others_succeed`
  - `tests/test_quality_error_handling.py::test_pdf_redirected_to_login_page_is_not_marked_free_pdf`
  - `tests/test_quality_error_handling.py::test_duplicate_pdf_sources_are_deduplicated`
- 本地覆盖的关键结论：
  - 上游超时返回 HTTP 504 / `upstream_timeout`，不会伪装成 `doi_not_found`。
  - 上游 429 / 500 返回 HTTP 502 / `upstream_unavailable`，不会伪装成论文不存在。
  - 单一来源 429 时其他来源仍可成功返回，并在 warnings 中说明。
  - PDF 返回 HTML 登录页时不计为已验证 PDF，不生成预览/下载链接。
  - 多个来源指向同一 PDF 时只保留一个已验证候选，不重复计数。

## 七、线上已实现与未实现功能结论

### 当前线上真正已实现

- 首页 DOI、论文标题、关键词、作者、PMID、arXiv ID 六个检索按钮均有真实后端接口。
- DOI 精确检索：Crossref + OpenAlex + Unpaywall 元数据聚合，OpenAlex/Unpaywall/Europe PMC/PMC/DOAJ/CORE/arXiv/bioRxiv/medRxiv 等全文来源编排，PDF 可靠性检查和签名代理预览/下载。
- 多方式检索：`/api/search/multi` 真实支持 `title / keywords / author / pmid / arxiv`，并发查询真实数据源，结果合并、去重、分页、相关度排序。
- 结果状态 A–E、PDF 版本/来源/许可、无免费全文时的正规获取提示。
- `/health`、`/api/stats` 可访问。

### 当前线上未实现或缺席

- 一框式检索中的主题、第一作者、通讯作者、作者单位、摘要、期刊字段专用检索。
- 独立高级检索页面、AND/OR/NOT 动态条件、年份/文献类型/学科/语言/OA/PDF/期刊/机构筛选、二次检索。
- 作者档案、ORCID 检索、合作者、作者机构和同名消歧。
- 文献类型分类检索（硕士/博士学位论文、报纸、专利、标准、研究报告等）。
- 引文检索（参考文献、被引论文、相似论文、共同作者、引用数量来源区分）。
- PDF 全文文本索引与段落定位；目前只有标题/摘要/关键词级检索。
- 期刊检索、个人文献管理、收藏、历史、分类、批量导入、BibTeX/RIS/GB/T 7714 导出。
- PostgreSQL、Redis、PDF.js 本地阅读器；当前仍是内存缓存 + JSONL 统计 + 浏览器 iframe 预览代理。

## 八、失败原因与修复建议

### 1. 搜索失败原因

- 任何线上失败用例会在第二节表格和 `quality_results.json` 的 `failure_reason` 中逐条记录；常见原因包括上游限流/超时、单来源返回空、查询词过于宽泛或标题匹配过滤。
- 当前多方式检索依赖上游 API 返回的有限候选集，不是本地全库索引；某些标题/关键词可能因上游覆盖不足而结果较少。

### 2. PDF 获取失败原因

本次线上样本中未取得已验证 PDF 的论文：

- `ui_mode_title`《An eye-tracking study of website complexity from cognitive load perspective》：C · 有论文信息，暂未找到免费全文；首候选检查=no_candidate；说明：暂未发现合法的开放获取全文记录。可通过科研通、出版社页面或学校图书馆等正规渠道获取。
- `ui_mode_author`《Hinton: “Is AI Like Us and Will It Like Us?”》：B · 找到免费全文页面，暂未验证 PDF；首候选检查=landing_page_only；说明：发现了开放获取记录，但当前没有通过 PDF 可靠性检查、可直接访问的全文。可以尝试打开来源页面，或通过科研通、出版社及学校图书馆等正规渠道获取。
- `api_doi_closed_sample`《A novel webpage layout aesthetic evaluation model for quantifying webpage layout design》：C · 有论文信息，暂未找到免费全文；首候选检查=no_candidate；说明：暂未发现合法的开放获取全文记录。可通过科研通、出版社页面或学校图书馆等正规渠道获取。
- `api_title_second_sample`《The role of visual complexity and prototypicality regarding first impression of websites: Working towards understanding aesthetic judgments》：C · 有论文信息，暂未找到免费全文；首候选检查=no_candidate；说明：暂未发现合法的开放获取全文记录。可通过科研通、出版社页面或学校图书馆等正规渠道获取。

- 上述情况属于论文本身无合法开放获取全文，或仅有开放获取落地页而未通过 PDF 直链检查，系统正确显示 B/C 状态并提供正规获取入口，不应当伪造 PDF。
- PMC/bioRxiv 等部分站点在 Railway 云 IP 上可能返回 403/HTML 或跳转登录页，系统会标记 blocked/not_pdf/unreachable，不计为已验证 PDF。
- CORE、OpenAlex 全文存档依赖未配置的 API Key，当前为 skipped；需要时在 Railway Variables 配置 `CORE_API_KEY`、`OPENALEX_API_KEY`。

### 3. 前端问题与建议

- 现有前端是单页工具形态，没有顶部一级导航、高级检索页、左侧筛选栏、排序控件和二次检索栏；需要后续增量开发新页面，保留现有搜索框和结果卡片。
- 移动端已有响应式基础，但新增筛选侧栏后需要一起做折叠适配。
- 输入框标题使用 CSS 大写样式，PMID/arXiv 模式显示为 `PMID（PUBMED ID）`、`ARXIV ID`，功能不受影响，但视觉大小写可统一。

### 4. 后端问题与建议

- 没有数据库、没有引文/作者持久化、没有高级查询条件和全文索引；建议先备份，再增量添加数据库模型、统一检索接口和高级检索接口，保持旧接口兼容。
- 当前限流为单进程内存实现；如果 Railway 多实例部署，需要迁移到 Redis。

### 5. 数据源问题与建议

- 现有来源覆盖期刊/会议/预印本/部分 OA 仓储，但不覆盖 CNKI、万方、维普等中文学术库，也未覆盖专利/标准/报纸/学位论文专门来源；这些类别如无真实来源应显示数据覆盖不足，不得伪造结果。
- 被引次数必须按来源分别标注（OpenAlex 与 Crossref 统计口径不同），不能混合为一个无来源数字。

## 九、本次生成/修改文件与证据

- 测试程序：`tests/online_quality.py`（线上 Playwright + httpx 黑盒，可重复执行）
- 本地白盒专项测试：`tests/test_quality_error_handling.py`
- 测试结果 JSON：`quality_results.json`
- 测试报告：`quality_report.md`
- 浏览器截图证据：`quality_evidence/ui_*.png`
- 本次测试未修改 PaperFind 业务代码，未重新部署线上。
