# PaperFind 第八阶段第二轮补强：现状审计与修改方案

生成时间：2026-12-21（Asia/Shanghai）
基线版本：`main` / `8e2a386`（备份标签 `backup-before-phase8-round2`，开发分支 `phase8-round2`）
线上地址：https://paperfind-production.up.railway.app/

## 一、当前问题清单

### 1. PDF 身份验证（核心缺陷）
- `PdfCheckResult.verified` 目前只排除 `identity_status == "mismatch"`；当 `identity_status == "unverified"` 时仍返回 `True`，`verification_status` 仍为 `verified`。这会把“文件有效但无法确认属于目标论文”的 PDF 计为已验证。上一轮 50 篇线上测试中，18 个已验证 PDF 只有 2 个有身份匹配依据（严格 DOI 匹配），其余 10 篇独立论文均属于“文件有效但身份未确认”。
- `PdfService._detect_identity` 只解码 Range 前 2048 字节的 latin-1 文本，未下载/解析 PDF 正文首页，无法取得真实标题、DOI、作者、年份、期刊信息。
- `PdfCheckResult` 没有身份置信度、身份证据列表、首页提取标题/DOI/作者/年份等字段；缓存键 `pdf:check:v3` 不包含作者/年份/许可，旧缓存不能区分新的验证口径。
- 聚合器 `FullTextAggregator._prepare` 只把 `expected_doi`、`expected_title` 传入 `check_pdf`，`SearchService` 已拿到的作者列表和年份没有继续下传。
- `identity_discovery.py` 的非 DOI 身份发现只传 `expected_title`，没有传作者/年份。
- 前端 `/api/pdf/verify` 和搜索结果未展示身份可信度与证据；前端只有 A（免费 PDF）/B（仅落地页）等旧状态，未区分“PDF 有效但身份待确认”。

### 2. 新增/既有来源利用率
- 上一轮 50 篇中文/国外测试中，既有来源已有 arXiv、OpenAlex、Unpaywall、OpenAIRE、Semantic Scholar、Europe PMC、DOAJ、HAL、Zenodo、Figshare、bioRxiv/medRxiv、PMC、CORE、OpenAlex 全文存档 14 个适配器，但：
  - 新增来源净新增目标论文为 0/50；
  - Semantic Scholar 匿名调用大量 429；OpenAIRE/Europe PMC 在批量测试中存在超时；
  - `CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 未配置；
  - OpenAlex 认证通过 URL `api_key` 查询参数传递，Key 可能出现在请求 URL/日志中；429 未区分“每日预算耗尽”和普通限流；重复查询缓存不足；
  - 缺少独立预印本/机构存档来源：OSF Preprints 有官方公开 API（`https://api.osf.io/v2/preprints/`），可按标题筛选并直接解析主文件下载地址，上一轮基线 F50-015 仅得到 OSF 落地页、未获得 PDF；实测 OSF API 可返回其 `https://osf.io/download/...` 主文件并读取真实标题。

### 3. 前端全文状态
- 后端 `result_state` 只有 `free_pdf` / `landing_only` / `no_free_fulltext` / `not_found` / `source_error`，无法区分：
  - A 已确认论文身份且合法免费 PDF；
  - B 找到有效 PDF 但论文身份待确认；
  - C 只找到论文来源页面；
  - D 仅付费/受限或暂未找到合法免费全文。
- 来源卡片仅显示检查状态；无身份置信度/依据展示，身份待确认的 PDF 仍可能显示“未通过检查”式文案。

### 4. 诊断与统计
- 需要新增 OSF Preprints 到全文来源目录与 `/api/sources/status`；
- 需要记录 OpenAlex 429 的预算耗尽分类（`budget_limit_count`），并在诊断中输出 API Key 配置清单（只输出是否配置，不输出值）；
- `phase8_followup_*` 基线文件完整，可复用同一 50 篇固定测试集，不需要更换样本。

## 二、增量修改方案（不重写架构）

1. **PDF 身份验证模块**
   - 新增 `app/services/pdf_identity.py`：使用已安装的 PyMuPDF（`pymupdf==1.26.7`）解析 PDF 前 2 页文本与元数据，提取 DOI、标题匹配度、作者命中、年份、期刊线索，输出带置信度和证据列表的身份判断。
   - 识别规则：目标 DOI 在 PDF 正文出现 → 高可信匹配；目标标题在正文出现且作者/年份有佐证 → 匹配；高相似标题 + 作者/年份佐证 → 匹配；正文出现明显不同的主 DOI/作者年份冲突 → mismatch；无法提取文本或证据不足 → unverified（绝不凭文件头/文件名判 verified）。
   - 修改 `app/services/pdf_service.py`：
     - `PdfCheckResult` 增加 `identity_confidence`、`identity_score`、`identity_evidence`、`extracted_title/doi/authors/year/journal`、`pdf_text_extracted`、`text_extraction_status`；
     - `verified` 仅在“结构有效且身份为 match/not_applicable”时为真；身份 unverified 返回状态 `unverified_pdf` / `verification_status=unverified`、`is_pdf=True`、`verified=False`；
     - `check_pdf` 增加 `expected_authors`、`expected_year`、`expected_journal` 参数；缓存键升级为 `pdf:check:v4` 并包含作者/年份/许可；读写缓存包含新字段；
     - 身份核验按需下载有大小上限的 PDF 正文（限制大小、超时、危险标记），不保存原始 PDF。
   - 修改 `app/services/fulltext/aggregator.py`：传递作者/年份；复制身份证据字段到 `PdfSource`；排序优先 verified→身份待确认→落地页→其他；`verified` 只计通过身份确认的候选。
   - 修改 `app/services/fulltext/identity_discovery.py`：非 DOI 身份发现传作者/年份并输出身份证据。
   - 修改 `app/schemas.py` / `app/services/labels.py` / `app/routers/api.py`：扩展响应字段、`unverified_pdf` 状态、结果状态 B/C/D 与标签、`/api/pdf/verify` 请求响应字段。
   - 修改 `app/services/fulltext_check.py`：文案与分类适配新状态。

2. **新增来源与稳定性**
   - 新增 `app/services/fulltext/osf_preprints_source.py`：OSF Preprints 官方 API，标题筛选 + 标题相似度/年份核对 + 主文件 `.pdf` 解析 + 许可读取，接入全文聚合器与来源诊断。
   - 修改 `app/services/openalex.py`：API Key 使用 Authorization Bearer 请求头（不拼 URL），对 429 区分每日预算耗尽与普通限流，增加重复查询缓存（DOI/检索结果）。
   - 修改 `app/services/metadata_sources.py` / 统计聚合逻辑：OpenAlex 预算错误归入 `budget` 分类并计数；Semantic Scholar 已有 Key/冷却/缓存保留并补充诊断字段；CORE 无 Key 明确 `not_configured`。
   - 修改 `app/config.py`、`app/dependencies.py`、`app/services/search_service.py`：新增 `OSF_PREPRINTS_ENABLED`、候选验证超时配置、OpenAlex 缓存注入。
   - 修改 `app/services/repository_discovery.py`、`app/services/advanced_search.py`、`app/services/labels.py`：加入 OSF Preprints 目录、诊断和 API Key 配置清单（只显示配置状态）。
   - 评估并保留 OpenAIRE 现有实现；在超时可控范围内优化（不改变合规边界）。

3. **前端状态展示**
   - `app/static/js/main.js`：新增 `unverified_pdf` 标签/图标；四类状态 A/B/C/D 文案；身份待确认 PDF 不显示预览/下载按钮，仅显示“打开原始 PDF 链接（身份待确认）”和来源页；来源卡片显示身份可信度与证据；版本卡片显示证据。
   - 保持现有 PaperFind 视觉风格和页面结构，仅小范围增量调整。

4. **测试与交付**
   - 更新测试 PDF 夹具，使其包含真实可提取文本（目标标题/DOI），新增身份验证单元测试（DOI 匹配、标题+作者匹配、证据不足、错误 DOI、扫描版/损坏、缓存键、聚合器状态）。
   - 运行本地全量 pytest；提交 Git；部署 Railway；复测 `/health`、`/api/sources/status`；使用同一 `phase8_followup_papers_50.json` 执行 50 篇线上测试并输出原始 JSON、报告、部署记录与回滚方案。
   - 不自动购买任何 API 额度，不进入第九阶段。

## 三、API Key 配置说明（需用户在 Railway 配置，不在仓库中写入）
| 环境变量 | 用途 | 当前状态 | 获取方式 |
| --- | --- | --- | --- |
| `CORE_API_KEY` | CORE 机构知识库检索与全文候选 | 未配置 | https://core.ac.uk/services/api 注册申请免费 API Key；配置后 CORE 元数据/全文适配器自动启用 |
| `OPENALEX_API_KEY` | OpenAlex 全文存档（PDF/TEI）与更高额度 | 未配置 | https://help.openalex.org/quickstart/ 免费账号生成 Key；官方免费账户约 $1/天额度，超出需用户自行确认，不在代码中购买 |
| `SEMANTIC_SCHOLAR_API_KEY` | Semantic Scholar 更高请求配额 | 未配置 | https://www.semanticscholar.org/product/api 页面申请 Key；匿名公开池保留但会限流 |
| `UNPAYWALL_EMAIL` | Unpaywall 合法联系邮箱 | 已配置（线上） | 已存在，无需改动 |

所有 Key 只通过 Railway Variables 配置，不写入 GitHub、前端、日志或公开接口。

## 四、预计涉及文件
- 新增：`app/services/pdf_identity.py`、`app/services/fulltext/osf_preprints_source.py`、`phase8_round2_audit.md`（本文件）、最终报告与 50 篇测试 JSON。
- 修改：`app/services/pdf_service.py`、`app/services/fulltext/aggregator.py`、`app/services/fulltext/identity_discovery.py`、`app/services/search_service.py`、`app/services/fulltext_check.py`、`app/services/labels.py`、`app/services/openalex.py`、`app/services/metadata_sources.py`、`app/services/repository_discovery.py`、`app/services/advanced_search.py`、`app/services/stats.py`（如需 budget 统计）、`app/schemas.py`、`app/routers/api.py`、`app/config.py`、`app/dependencies.py`、`app/static/js/main.js`、`tests/helpers.py` 及相关测试文件。

## 五、风险与回滚
- 风险：严格身份核验会使旧测试中“仅文件头假 PDF 即 verified”的断言失效；将改用含真实文本的测试 PDF 并保留严格业务语义。
- 风险：下载 PDF 正文核验会增大单篇检索耗时；通过大小上限、并发信号量、单候选超时、Redis/内存缓存控制，且单个来源/候选超时不影响其他候选。
- 回滚：代码回滚到 `backup-before-phase8-round2`（`8e2a386`）；本阶段不新增数据库迁移，不修改现有用户/收藏/笔记/论文表数据；Redis 缓存键升级后旧键自然过期，无破坏性操作。