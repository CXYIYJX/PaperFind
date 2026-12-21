# PaperFind 第五阶段测试与交付报告

- 阶段：PDF 在线阅读、全文检索、论文智能解析与 AI 学术研究辅助
- 代码基线：第四阶段 `d75dc6e` → 第五阶段功能提交 `f77f10d`
- 线上地址：<https://paperfind-production.up.railway.app>
- GitHub：<https://github.com/CXYIYJX/PaperFind>
- 本地与线上测试严格分开记录：本地为 SQLite + `http://127.0.0.1:8765`；线上为 Railway PostgreSQL 16 + Redis 7。

## 1. 总结结论

| 测试层次 | 环境 | 结果 | 证据 |
| --- | --- | --- | --- |
| 本地单元测试 | Windows / Python 3.13.17 / SQLite 内存测试库 | **137 passed, 1 warning**（原 129 + 第五阶段新增 8） | `.\.venv\Scripts\python.exe -m pytest -q` |
| 本地真实质检 | SQLite 文件库 + 真实外网 / PLOS OA PDF + 无头 Chrome | **53 / 53 通过**（API 47 + 浏览器 6） | `phase5_local_results.json` |
| 线上真实质检 | Railway / PostgreSQL 16 / Redis 7 / 真实 PLOS OA PDF | **53 / 53 通过**（API 47 + 浏览器 6） | `phase5_online_results.json` |
| 线上重启持久化验证 | Railway 重启部署 `4ea7e423-f9c2-4803-9e25-9920174e3e56` 后 | **通过**：收藏、阅读进度、全文、摘要、索引统计均在 | `phase5_restart_check.json` |

## 2. 新增功能清单

1. **PDF.js 在线阅读器 `/reader/{paper_id}`、`/reader/doi/{doi}`**
   - 自托管 Mozilla 官方 PDF.js 3.11.174（含 cmaps 与 standard_fonts，支持中文 PDF）。
   - 支持上一页/下一页、页码输入跳转、放大缩小、适宽、适高、旋转、全屏（整个 `#reader-app` 全屏，退出按钮保持可用）、键盘方向键翻页、文本层选择。
   - 左侧：懒加载页面缩略图、目录大纲、文内搜索高亮与定位。
   - 右侧：论文信息、PDF 来源/版本/许可、全文提取状态与任务日志、收藏、阅读状态、私人笔记、AI 总结入口。
   - 阅读进度按用户隔离保存（防抖 700ms），刷新后自动恢复到上次页码；移动端 390×844 下侧栏收起为抽屉，无横向溢出。
2. **PDF 全文提取与持久化后台队列**
   - `pymupdf==1.26.7` 真实提取 PDF 字节：逐页原文、页码、章节、结构化字段与检索分块；双栏 PDF 按文本块列顺序重排，减少左右栏文字交错。
   - `POST /api/papers/{paper_id}/fulltext/process` 入队；数据库表 `fulltext_jobs` 持久化状态、进度、日志、尝试次数；worker 支持去重、最大重试 3 次、超时 120 秒、启动恢复超时任务；PostgreSQL 使用 `FOR UPDATE SKIP LOCKED` 领取任务。
   - 扫描版/无文本层 PDF 返回 `status=needs_ocr`、`ocr_status=needed`，不当作解析成功；第一版不执行 OCR。
   - 不保存原始 PDF 文件；只保存提取文本、章节、分块与页码信息，并保留来源、版本、许可元数据。
3. **全文检索 `/fulltext` 与 `GET /api/fulltext/search`**
   - 只搜索 `paper_fulltexts.status='ready'` 的 `paper_pages`，返回命中片段、页码、章节、来源、版本与 `/reader/{id}?page=N&q=...` 定位链接。
   - PostgreSQL 使用 `to_tsvector('simple', text) @@ plainto_tsquery('simple', q)` + GIN 表达式索引 `ix_paper_pages_fts_gin` + token LIKE fallback；中文使用 CJK bigram + LIKE fallback。
   - 支持 `scope=fulltext|metadata`、DOI、标题、作者、章节、起止年份、文献类型、仅收藏、分页；`metadata` 范围明确标注 `result_scope=metadata_only`、`searched_fulltext=false`；`favorites_only` 未登录返回 401。
   - coverage 明确标注为 PaperFind 已索引全文/已保存元数据候选集合，不是全球总量。
4. **论文结构化解析 `/paper/{paper_id}/analysis`**
   - 字段：标题、摘要、关键词、研究背景、研究问题、研究方法、实验设计、数据集、实验结果、讨论、研究结论、局限性、未来研究方向、参考文献。
   - 每个字段带 `status`（`extracted` / `not_identified`）、`value`、`pages`、`confidence`、`section`；未识别字段返回“未识别”，页面直接展示。
   - 页面展示字数/页数/OCR 状态/解析版本、字段网格、页码引用与章节列表。
5. **AI 单篇论文总结**
   - `GET/POST /api/papers/{paper_id}/analysis`；仅基于 `ready` 全文生成并缓存到 `paper_analyses`，支持 `force=true` 重新生成。
   - 包含一句话总结、关键要点、结构化字段与逐条页码引用；未配置 `AI_API_KEY` 时明确标注 `generated_by=extractive`、`ai_configured=false`、`fallback_reason`。
   - 配置 OpenAI 兼容接口后调用 LLM，强制校验引用页码并附原文片段；调用或解析失败自动降级为抽取式。
6. **AI 多篇论文对比**
   - `POST /api/ai/compare`（2–6 篇）；9 个固定维度，每格返回 `status/value/pages/confidence`；未识别显示“未识别”且无页码；缺全文返回 409 `fulltext_not_ready`。
7. **基于论文内容的 AI 文献问答**
   - `POST /api/ai/qa`（1–10 篇或收藏分类）；按问题 token 检索已提取全文 chunks，返回带页码引用的回答。
   - 无匹配证据时返回 `insufficient_evidence=true`、`generated_by=retrieval_only`、`citations=[]`，明确说明无法回答，不凭空编造。
8. **AI 文献综述辅助 `/ai`**
   - `POST /api/ai/review`（2–10 篇）；4 个 grounded 章节（研究主题概述、研究方法与数据、主要发现与结论、局限性与研究空白），每条带页码与阅读器链接，并声明不是领域穷尽综述。
   - `/ai` 页面支持登录门禁、收藏论文列表与逐篇全文状态、多篇对比/问答/综述切换与页码跳转。
9. **既有功能入口补充**
   - 导航新增“全文检索”“AI 研究”；`/library` 收藏卡片增加“PDF 阅读器”“AI 解析”入口；首页 DOI 检索结果增加“PDF 阅读器”入口；原有 DOI 检索、多方式检索、高级检索、作者/引文检索、收藏/笔记/导出保持可用。

## 3. 修改与新增文件清单

### 后端
- 修改：`app/config.py`、`app/errors.py`、`app/database.py`、`app/dependencies.py`、`app/main.py`、`app/routers/api.py`、`app/routers/pages.py`、`app/routers/system.py`、`app/services/pdf_service.py`
- 新增：`app/routers/phase5.py`、`app/services/pdf_extractor.py`、`app/services/phase5_store.py`、`app/services/fulltext_queue.py`、`app/services/fulltext_search.py`、`app/services/reader_service.py`、`app/services/ai_service.py`
- 迁移：`alembic/versions/0002_phase5_fulltext_reader.py`

### 前端与静态资源
- 修改：`app/templates/base.html`、`app/static/js/library.js`、`app/static/js/main.js`
- 新增：`app/templates/reader.html`、`fulltext.html`、`analysis.html`、`ai.html`、`app/static/css/phase5.css`、`app/static/js/reader.js`、`fulltext.js`、`analysis.js`、`ai.js`
- 自托管 PDF.js：`app/static/vendor/pdfjs/pdf.min.js`、`pdf.worker.min.js`、`LICENSE`、`cmaps/*`、`standard_fonts/*`

### 测试、配置与文档
- 新增：`tests/test_phase5.py`、`tests/phase5_quality.py`、`PHASE5_PLAN.md`、`phase5_test_report.md`、`phase5_local_results.json`、`phase5_online_results.json`、`phase5_restart_check.json`、`phase5_evidence/*.png`
- 修改：`tests/helpers.py`、`tests/test_phase4.py`、`requirements.txt`（新增 `pymupdf==1.26.7`）、`.env.example`（新增 `FULLTEXT_*`、`AI_*`）、`README.md`

## 4. 数据库结构（迁移 `0002_phase5`）

新增表（不改旧表结构，重复升级安全）：
- `paper_fulltexts`：论文全文版本状态、来源、PDF 版本、SHA-256、页数、字符数、OCR 状态、解析版本、结构化 JSON、时间戳。
- `paper_pages`：逐页原文与字符数（`fulltext_id + page_number` 唯一）。
- `paper_sections`：章节名称/类型/文本/起止页/提取方法/置信度/顺序。
- `paper_chunks`：检索分块（页码范围、章节、文本）。
- `fulltext_jobs`：持久化队列（状态、尝试次数、进度、日志、来源 URL、worker、错误信息）。
- `reading_progress`：按用户与论文唯一的阅读进度（页码、百分比、阅读状态、最后阅读时间）。
- `paper_analyses`：AI 总结缓存（paper_id + analysis_type + source_fulltext_id 唯一）。
- PostgreSQL 额外创建：`ix_paper_pages_fts_gin` GIN 表达式索引（`to_tsvector('simple', text)`）。

真实 PostgreSQL 迁移日志确认：`Running upgrade 0001_phase4 -> 0002_phase5, Phase 5: PDF reader, fulltext extraction/search, structured parsing and AI analyses.`，线上 `/api/system/status` 返回 `migration_revision: "0002_phase5"`。

## 5. 新增 API 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/reader/{paper_id}`、`/reader/doi/{doi}`、`/fulltext`、`/paper/{paper_id}/analysis`、`/ai` | 新增页面 |
| GET | `/api/reader/bootstrap?paper_id=&doi=&token=&page=&q=` | 阅读器初始化（公开可读；登录时返回个人收藏/笔记/进度） |
| GET/POST | `/api/reader/{paper_id}/progress` | 获取/保存阅读进度（需登录，按用户隔离） |
| POST | `/api/papers/{paper_id}/fulltext/process` | 入队全文提取（需登录；可传已验证 PDF token、`force`） |
| GET | `/api/papers/{paper_id}/fulltext/status`、`/api/fulltext/jobs/{job_id}`、`/api/fulltext/status` | 全文状态、任务进度日志、索引与 worker 统计 |
| GET | `/api/papers/{paper_id}/fulltext` | 章节、结构化字段与分块（需登录） |
| GET | `/api/fulltext/search` | 全文或元数据范围检索 |
| GET/POST | `/api/papers/{paper_id}/analysis` | 读取/生成单篇总结（需登录） |
| POST | `/api/ai/compare`、`/api/ai/qa`、`/api/ai/review` | 多篇对比 / 文献问答 / 文献综述辅助（需登录） |

`GET /api/pdf/view` 升级为支持 HTTP Range 转发（上游返回 206 时代理返回 206 + `Content-Range` + `Accept-Ranges`）；`GET /api/pdf/download` 保持 attachment 下载。

## 6. 测试环境与真实样本

- 测试论文 1：DOI `10.1371/journal.pone.0261234`（PLOS ONE，CC-BY，12 页），本地 paper_id=2 / 线上 paper_id=1。
- 测试论文 2：DOI `10.1371/journal.pone.0000308`（PLOS ONE，5 页），本地 paper_id=3 / 线上 paper_id=82。
- 回归论文：DOI `10.1016/j.ins.2021.06.071`（Elsevier，非开放获取，用于验证原有 DOI 元数据检索未被破坏，无免费 PDF 时仍返回 `no_free_fulltext` 与正规入口）。
- 错误 DOI：`10.1234/invalid-doi-999` 返回 400 错误响应。
- 浏览器：本机 Chrome（Playwright headless），桌面 1440×950，移动端 390×844。

## 7. 本地测试报告（SQLite，`http://127.0.0.1:8765`）

### 7.1 本地单元测试

命令：`.\.venv\Scripts\python.exe -m pytest -q --tb=short`

结果：**137 passed, 1 warning in 21.20s**（原有 129 项全部保留，新增 `tests/test_phase5.py` 8 项）。覆盖：0001→0002 迁移保留旧数据、真实结构解析与“未识别”、无文本层 OCR 标记、非 PDF 拒绝、中文 bigram 分词、队列处理/重试/全文与元数据范围检索、favorites/年份/章节筛选、reader bootstrap/Range 206/进度隔离/无效 token、AI 总结/对比/问答/综述 grounded 与缺全文 409、无依据问题不编造、LLM 成功与失败降级。

### 7.2 本地真实质检（`phase5_local_results.json`）

运行时间：`2026-12-21T03:25:29+00:00` → `2026-12-21T03:26:29+00:00`；**53/53 通过（API 47/47，浏览器 6/6）**。

| 验证项 | 实际结果 |
| --- | --- |
| 队列真实处理论文 1 | `queued(0%, attempts=0)` → `running(58%, attempts=1)` → `succeeded(100%, attempts=1)`；消息：`全文提取完成：12 页，39196 字符，15 个章节，46 个检索分块。` |
| 队列真实处理论文 2 | `queued` → `succeeded(100%, attempts=1)`；`5 页，31627 字符，9 个章节，38 个检索分块。` |
| 结构化解析 | 15 章节：前置内容、OPEN ACCESS、RESEARCH ARTICLE、**Abstract**、Introduction、Study design、Results、Discussion、Conclusion、Acknowledgments、References 等；14 类字段；摘要来自真实论文，不再误抓 `Published:` 前页信息 |
| 全文检索 `ROX index` | 命中 12 个页面片段（3 页分页，page_size=10）；首条第 8 页；`reader_url=/reader/2?page=8&q=ROX index`；来源 unpaywall，版本 publishedVersion；coverage 明确“仅已索引全文，不是全球总量” |
| 元数据范围 `scope=metadata` | `scope=metadata`、`result_scope=metadata_only`、`searched_fulltext=false`，覆盖说明明确“未搜索 PDF 正文” |
| 中文查询 `呼吸 患者` | 200，SQLite + bigram 分词路径正常返回 0 命中（英文 PLOS 论文不含中文词），未报错 |
| 筛选/分页/错误 | 页码/年份/DOI/仅收藏筛选通过；越界年份 0 命中；空查询 400；无效 DOI 400；无效 PDF token 400；匿名进度/分析/收藏全文检索 401 |
| 用户隔离 | 用户 B 的阅读进度 `null`、收藏 0 条、`favorites_only` 全文检索 0 结果；用户 A 进度保持 current_page=2、reading |
| PDF 流与下载 | `/api/pdf/view` 200，`application/pdf`，717,584 字节，文件头 `%PDF-`；真实 PLOS 源对 Range 返回 200（上游未返回 206；单测已验证上游 206 转发）；`/api/pdf/download` attachment + `%PDF-` |
| 阅读器（真实 Chrome） | canvas 836×1081，12 页，137% 缩放，90 个文本层 span，12 张缩略图；下一页 2→3；页码跳转 5；放大 137%→164%；适宽 137%/适高 350%；旋转；全屏进入并退出成功；键盘 5→6；页码跳转 7 并保存进度（current_page=7, progress=58.3%, reading_status=reading）；刷新恢复到第 7 页；文内搜索 36 处命中并高亮定位；笔记“笔记已保存”；阅读器 AI 总结加载成功；无控制台/页面错误 |
| 移动端阅读器 | 390×844：canvas 346×447；`scrollWidth=390`、`clientWidth=390`（无横向溢出）；左侧抽屉点击前后 `is-open=false→true`；无页面错误 |
| 单篇 AI 总结 | `generated_by=extractive`、`ai_configured=false`、10 条页码引用（[1,1,1,2,3,4,8,8,…]）、10 个字段；缓存 GET `exists=true` |
| 多篇对比 | 9 维度 × 2 篇 = 18 格；16 格 extracted，2 格 `not_identified` 且 value=`未识别`、pages=[]；17 条页码引用 |
| 文献问答（有依据） | 返回带 4 条页码引用的回答（paper 2 pages 2/10/11/1），`insufficient_evidence=false` |
| 文献问答（无依据） | 问题 `zzzqqq flibbertigibbet xylophone quasar?` → `insufficient_evidence=true`、`citations=[]`、`generated_by=retrieval_only`，回答明确无法基于原文回答 |
| 文献综述辅助 | 4 个章节（研究主题概述 2 条、研究方法与数据 6 条、主要发现与结论 3 条、局限性与研究空白 3 条），14 条要点、17 条页码引用、caveats 声明非领域穷尽综述 |
| 浏览器页面 | `/library` 登录、`/reader/{id}`、`/fulltext?q=ROX+index`（10 张结果卡片 + 元数据范围切换）、`/paper/{id}/analysis`（13 项结构化字段 + 15 个章节）、`/ai`（2 篇对比 + 问答 + 综述）全部通过，`console_errors=[]`、`page_errors=[]` |

## 8. 线上测试报告（Railway，`https://paperfind-production.up.railway.app`）

### 8.1 部署记录

- 功能提交：`f77f10df9c2692edf4b6a82a18be489c877cec36`（`feat: phase 5 PDF reader, fulltext search, structured parsing and grounded AI research tools`）
- Railway 部署 ID：`4ea7e423-f9c2-4803-9e25-9920174e3e56`
- 状态：`SUCCESS`（2026-12-21T03:27:49Z → 03:28:31Z）
- 迁移日志：`Running upgrade 0001_phase4 -> 0002_phase5, Phase 5: PDF reader, fulltext extraction/search, structured parsing and AI analyses.`
- 启动日志：`Uvicorn running on http://0.0.0.0:8080`；`GET /health 200 OK`；`replica 1: healthcheck succeeded`。

### 8.2 线上真实质检（`phase5_online_results.json`）

运行时间：`2026-12-21T03:28:54+00:00` → `2026-12-21T03:30:15+00:00`；**53/53 通过（API 47/47，浏览器 6/6）**。

| 验证项 | 线上实际结果 |
| --- | --- |
| 系统状态 | `database.connected=true`、`dialect=postgresql`、`migration_revision=0002_phase5`；`redis.backend=redis`、`connected=true`；`fulltext.worker.enabled=true`、`running=true`、`poll_seconds=2.0`、`max_attempts=3`；`ai.configured=false`、`mode=extractive_fallback` |
| 既有 DOI 回归 | `10.1016/j.ins.2021.06.071` 返回 200；标题 `A novel webpage layout aesthetic evaluation model for quantifying webpage layout design`；Information Sciences 2021；`open_access.is_oa=false`；`verified_pdf_count=0`；`result_state=no_free_fulltext`（未伪造免费 PDF） |
| 全文提取队列（PostgreSQL） | 论文 1：`queued(0%, attempts=0)` → `succeeded(100%, attempts=1)`：`全文提取完成：12 页，39196 字符，15 个章节，46 个检索分块。`；论文 2：`running(58%, attempts=1)` → `succeeded(100%, attempts=1)`：`5 页，31627 字符，9 个章节，38 个检索分块。` |
| 线上结构化解析 | 15 个章节（含 Abstract、Introduction、Study design、Results、Discussion、Conclusion、References 等），14 类字段，46 个 chunks |
| 线上全文检索 | PostgreSQL 路径 `ROX index` 命中 12 个页面片段 / 3 页分页；首条第 8 页；`reader_url=/reader/1?page=8&q=ROX index`；coverage 明确“已索引论文 2 篇 / 17 页；非全球总量”；元数据范围返 `metadata_only`/`searched_fulltext=false` |
| PDF 预览与下载 | Range 请求返回 200，`application/pdf`，717,584 字节，`%PDF-`；PLOS 上游未返回 206，代理 `Accept-Ranges: bytes`；下载接口 200 attachment + `%PDF-`；无效 token 400 |
| 用户隔离 | 用户 B 看不到用户 A 的进度（`null`）与收藏（0 条，`favorites_only` 全文检索 0 条）；用户 A 重新登录后进度仍为 current_page=2、reading |
| 线上单篇 AI 总结 | `generated_by=extractive`、`ai_configured=false`、10 条页码引用、10 个字段；缓存 GET 命中 |
| 线上多篇对比 | 9 维度 × 2 篇 = 18 格；16 extracted / 2 not_identified（“未识别”）；17 条页码引用 |
| 线上文献问答 | 有依据问题返回 4 条页码引用（paper 1 pages 2/10/11/1）；无依据问题 `insufficient_evidence=true`、`citations=[]`、`generated_by=retrieval_only` |
| 线上文献综述 | 4 个章节、14 条要点、17 条页码引用、caveats 声明非领域穷尽综述 |
| 线上阅读器（真实 Chrome） | canvas 836×1081、12 页、137%、90 个文本层 span、12 张缩略图；翻页 2→3、跳转 5、放大至 164%、适宽 137%/适高 350%、旋转、全屏进入并可点击按钮退出、键盘 5→6、跳转 7 并保存进度（current_page=7, 58.3%, reading）；刷新恢复到第 7 页；文内搜索 36 处命中；笔记保存；AI 总结加载；无控制台/页面错误 |
| 线上页面 | `/fulltext?q=ROX+index` 10 张结果卡片、coverage 显示已索引 2 篇/17 页/命中 12 片段、元数据切换成功；`/paper/1/analysis` 13 项结构字段 + 15 个章节 + 缓存摘要；`/ai` 2 篇可选、对比/问答/综述全部成功；`console_errors=[]`、`page_errors=[]` |
| 线上移动端 | 390×844：canvas 346×447，`scrollWidth=390`、`clientWidth=390`，左侧抽屉可打开，无页面错误 |
| 错误处理 | 无效 DOI 400；无效 PDF token 400；空全文查询 400；匿名访问进度/分析/收藏全文检索 401；不存在论文 AI 对比 404；数据源超时/429/500 降级与 HTML 错误页拒绝由单元测试 `tests/test_phase5.py` 覆盖（真实外网上游未发生 429/500 时未人为触发线上故障） |

### 8.3 线上重启持久化验证（`phase5_restart_check.json`）

通过 Railway GraphQL `deploymentRestart` 重启实例后重新验证：
- worker ID 由 `worker-rep-4ea7e423-3a1f4e549fb-589996cb` 变为 `worker-rep-4ea7e423-3a1f4e549fb-bf75aa19`（确认进程已重启），`fulltext.worker.running=true`。
- QA 测试账户重新登录 200；收藏仍为 2 篇（paper_id 1、82）；阅读进度保持 `current_page=7 / 12`、`reading_status=reading`；论文 1 全文仍为 ready（12 页、39196 字符）；单篇 AI 总结缓存仍存在（extractive）；索引统计 2 篇 / 17 页 / 24 章节 / 84 分块。

## 9. 截图证据（`phase5_evidence/`）

| 本地 | 线上 |
| --- | --- |
| `local_reader.png` | `online_reader.png` |
| `local_reader_scrolled.png` | `online_reader_scrolled.png` |
| `local_reader_mobile.png` | `online_reader_mobile.png` |
| `local_fulltext.png` | `online_fulltext.png` |
| `local_analysis.png` | `online_analysis.png` |
| `local_ai.png` | `online_ai.png` |

线上截图均由 `tests/phase5_quality.py --mode online` 用本机 Chrome 对线上地址实际访问生成（非本地截图改名）。

## 10. Railway 环境变量说明

- 已有变量（沿用第四阶段）：`DATABASE_URL`、`REDIS_URL`、`UNPAYWALL_EMAIL`、`CROSSREF_MAILTO`、`OPENALEX_MAILTO`、`OPENALEX_API_KEY`、`CORE_API_KEY`、`APP_SECRET_KEY`、`SESSION_COOKIE_SECURE=true` 等。
- 第五阶段新增项均带默认值，不配置也可运行：`FULLTEXT_WORKER_ENABLED=true`、`FULLTEXT_WORKER_POLL_SECONDS=2.0`、`FULLTEXT_JOB_MAX_ATTEMPTS=3`、`FULLTEXT_JOB_TIMEOUT_SECONDS=120`、`FULLTEXT_MAX_PDF_BYTES=31457280`、`FULLTEXT_MAX_PAGES=300`、`FULLTEXT_SEARCH_CANDIDATE_LIMIT=500`。
- 可选 AI 变量：`AI_API_KEY`、`AI_BASE_URL`、`AI_MODEL`、`AI_TIMEOUT_SECONDS`、`AI_MAX_OUTPUT_TOKENS`、`AI_RATE_LIMIT_PER_MINUTE`、`AI_CONTEXT_CHARS`。**当前线上未配置 `AI_API_KEY`**，因此线上 AI 总结/对比/问答/综述实际运行在 `extractive_fallback` 可追溯抽取式模式；未将任何 API Key 或邮箱凭证写入公开代码。若需启用真实 LLM，只需在 Railway Variables 配置 `AI_API_KEY`（或兼容服务）并重启，无需改代码；LLM 成功与失败降级路径已由单元测试用注入 transport 验证。

## 11. 已知问题与未完成事项（如实说明）

1. **AI 模式**：线上未配置 `AI_API_KEY`，当前输出为抽取式摘要/回答，不是大模型生成；配置后才会启用 LLM 路径。抽取式回答语句拼接可能不如 LLM 流畅。
2. **队列选型**：采用数据库持久化 `fulltext_jobs` + Web 进程内后台 worker 循环（PostgreSQL `FOR UPDATE SKIP LOCKED` 支持多副本，状态/日志/重试在数据库），未引入独立 Celery/RQ/Redis 队列服务；单副本内 worker 生命周期随 Web 进程，重启后运行中任务由启动恢复逻辑处理。
3. **OCR**：第一版未集成 OCR；扫描版/无文本层 PDF 只标记 `needs_ocr`，不参与全文搜索。
4. **解析启发式**：双栏 PDF 已按文本块列顺序改进，但复杂版式仍可能产生少量噪声章节（如 `OPEN ACCESS`、`COPD` 等被识别为小标题），`datasets`、`future_work` 等字段为启发式抽取，不一定完整；未识别的关键词显示“未识别”。
5. **Range 行为**：代理接口支持上游 206 转发（单元测试已覆盖），但真实 PLOS 源对 Range 请求返回 200，因此线上实测 `range_http_status=200`；PDF.js 仍可完整加载，较大文件若上游不支持 Range 将回退为整文件下载。
6. **LLM 线上实测**：无线上 API Key，未实际调用第三方 LLM；仅验证了单元测试中的成功解析与失败降级。
7. **工作台/批量文献管理**：第五阶段只新增阅读进度与阅读状态扩展，收藏/分类/笔记/检索历史/导出沿用第四阶段 `/library`；未新增独立批量 PDF 处理 UI（可通过接口逐篇入队）。
8. **数据源故障演练**：单元测试用模拟上游覆盖超时/429/500/HTML 错误页/重试耗尽；线上实测期间真实数据源未发生 429/500，未人为注入故障。

## 12. 合规说明

- 所有全文提取仅对已经通过 PaperFind 现有合法开放获取流程验证的 PDF 执行；不绕过付费墙、不窃取账户/Cookie、不规避登录或访问控制。
- 仅保存提取文本、章节、分块与页码，不保存/再分发原始 PDF 文件；阅读器通过签名令牌代理访问原始合法来源。
- 未把摘要当作全文，未把收费页面标记为免费 PDF（回归 DOI `10.1016/j.ins.2021.06.071` 返回 `verified_pdf_count=0`、`no_free_fulltext`）；未将元数据候选数说成全球总量。
- 未配置 AI 模型时明确标注抽取式模式；所有总结/对比/问答/综述均限定在已提取全文并带页码引用，无依据问题明确拒答。