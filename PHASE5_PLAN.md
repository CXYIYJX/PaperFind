# PaperFind 第五阶段开发计划

- 阶段：PDF 在线阅读、全文检索、论文智能解析与 AI 学术研究辅助
- 基线版本：第四阶段已完成提交 `d75dc6e`
- 备份：`PaperFind_backup_20261221_before_phase5/`（143 个文件）+ Git 标签 `backup-before-phase5`
- 原则：增量开发、不破坏前四阶段、所有内容来源于真实 PDF/元数据、带页码引用、不伪造未识别字段、不绕过付费墙、不保存/转发不允许再分发的 PDF。

## 1. 现有系统审查结论

- 后端：FastAPI + SQLAlchemy 2.x + Alembic + PostgreSQL 16 + Redis 7，`scripts/start.py` 启动前执行 `alembic upgrade head`；已有 `/health`、`/api/system/status`、DOI/多方式/高级检索、作者/引文网络、个人文献管理 `/library`、PDF 签名预览/下载接口。
- 前端：Jinja2 模板 + 原生 CSS/JS；导航位于 `app/templates/base.html`。
- PDF 能力：可发现并验证合法 OA PDF，通过 HMAC 签名令牌代理；已有 `PdfService.fetch_verified_bytes` 可复用来下载已验证 PDF 字节供文本提取（不落盘保存原 PDF）。
- 数据模型：第四阶段迁移 `0001_phase4_initial` 已建立 papers/authors/users/user_favorites 等表；第五阶段通过新迁移 `0002_phase5` 只新增表与索引，不修改旧表结构。

## 2. 模块划分与实施顺序

1. **PDF.js 阅读器（模块一）**
   - 页面：`/reader/{paper_id}`、`/reader/doi/{doi}`。
   - 资源：自托管 Mozilla PDF.js 3.11.174（`pdf.min.js`、`pdf.worker.min.js`、cmaps、standard_fonts）。
   - 功能：Range 代理加载、上一页/下一页、页码跳转、缩放、适宽/适高、旋转、全屏（整个 `#reader-app` 进入全屏，顶部工具栏与退出按钮保持可见）、键盘翻页、页面缩略图懒加载、目录大纲、文内搜索高亮定位、文本层选择、阅读进度防抖保存与刷新恢复、右侧论文信息/来源版本许可/笔记/收藏/AI 总结、移动端抽屉面板。
2. **全文提取与持久化队列（模块二基础）**
   - `PyMuPDF 1.26.7` 提取真实 PDF 字节：逐页文本（双栏 PDF 按文本块列顺序重排）、章节标题、结构化字段与约 1100 字符分块（重叠 140，带页码范围）。
   - 扫描版/无文本层 PDF 返回 `needs_ocr` 与 `ocr_status=needed`，不把空文本当成功解析；第一版不执行 OCR。
   - 队列：数据库表 `fulltext_jobs` 持久化任务；后台 worker 循环领取（PostgreSQL `FOR UPDATE SKIP LOCKED` 防多副本重复领取）；去重（同论文 queued/running 或同来源已 ready 直接复用）、最大重试（默认 3）、执行超时（默认 120s）、进度/日志、启动恢复超时任务；不保存原始 PDF 文件。
3. **全文搜索页面与接口（模块二）**
   - 页面 `/fulltext`；接口 `GET /api/fulltext/search`。
   - 只搜索 `paper_fulltexts.status='ready'` 的 `paper_pages`；PostgreSQL 使用 `to_tsvector('simple', text) @@ plainto_tsquery('simple', q)` + GIN 表达式索引 `ix_paper_pages_fts_gin`，并按 token LIKE fallback；中文采用 CJK bigram + LIKE fallback，不假设 PG 默认英文分词适用中文。
   - `scope=metadata` 仅匹配元数据并明确标注 `result_scope=metadata_only`、`searched_fulltext=false`；不把未提取全文的论文伪装成支持全文搜索。
   - 支持 q/doi/title/author/section/year_from/year_to/doc_type/favorites_only/page/page_size；返回命中页码、章节、片段、来源、版本、reader_url 与 coverage（明确是 PaperFind 已索引语料，不是全球总量）。
4. **论文结构化解析（模块三）**
   - 识别标题、摘要、关键词、研究背景、研究问题、方法、实验设计、数据集、结果、讨论、结论、局限性、未来方向、参考文献。
   - 每个字段包含 `status`（extracted / not_identified）、`value`、`pages`、`confidence`、`section`、`extraction_method`；无法识别的字段返回“未识别”。
   - 页面 `/paper/{paper_id}/analysis` 展示结构化字段、引用页码与章节。
5. **AI 单篇总结 / 多篇对比 / 文献问答 / 文献综述（模块四–七）**
   - 接口：`GET/POST /api/papers/{paper_id}/analysis`、`POST /api/ai/compare`、`POST /api/ai/qa`、`POST /api/ai/review`；页面 `/ai` 与阅读器 AI 总结面板。
   - 仅当论文存在 `status=ready` 全文时生成；缺全文返回 409 `fulltext_not_ready` 与 `missing_paper_ids`。
   - 默认使用可追溯抽取式引擎（`generated_by=extractive`，`ai_configured=false`）；配置 `AI_API_KEY`（OpenAI 兼容接口）时调用 LLM，但校验引用页码与来源后才合并，失败自动降级为抽取式并记录 `fallback_reason`。
   - 单篇总结缓存到 `paper_analyses`（paper_id + analysis_type + source_fulltext_id 唯一，可 `force=true` 重新生成）；对比固定 9 维度（2–6 篇），未识别显示“未识别”；问答按问题 token 检索 chunks（1–10 篇或收藏分类），无足够匹配时返回 `insufficient_evidence=true`、不生成引用；综述固定 4 个 grounded 章节（2–10 篇）并声明不是领域穷尽综述。

## 3. 数据库增量（迁移 `0002_phase5`）

新增表：`paper_fulltexts`、`paper_pages`、`paper_sections`、`paper_chunks`、`fulltext_jobs`、`reading_progress`、`paper_analyses`；PostgreSQL 额外创建表达式 GIN 索引 `ix_paper_pages_fts_gin`。迁移只 `create_all(checkfirst=True)` 补新表，重复升级安全，downgrade 只删除 Phase 5 表；SQLite 与 PostgreSQL 均可执行。

## 4. 新增/修改文件摘要

- 后端：`app/config.py`、`app/errors.py`、`app/database.py`、`app/dependencies.py`、`app/main.py`、`app/routers/system.py`、`app/routers/api.py`（PDF Range）、`app/routers/pages.py`、`app/routers/phase5.py`、`app/services/pdf_service.py`、`pdf_extractor.py`、`phase5_store.py`、`fulltext_queue.py`、`fulltext_search.py`、`reader_service.py`、`ai_service.py`；迁移 `alembic/versions/0002_phase5_fulltext_reader.py`。
- 前端：`base.html`、`reader.html`、`fulltext.html`、`analysis.html`、`ai.html`、`phase5.css`、`reader.js`、`fulltext.js`、`analysis.js`、`ai.js`、`library.js`、`main.js`、`app/static/vendor/pdfjs/*`。
- 测试与文档：`tests/test_phase5.py`、`tests/helpers.py`、`tests/test_phase4.py`、`tests/phase5_quality.py`、`requirements.txt`、`.env.example`、`README.md`。

## 5. 测试策略（本地与线上分开）

- 本地单元测试：`.\.venv\Scripts\python.exe -m pytest -q`（目标 ≥137 passed：原 129 + 新增 8）。
- 本地真实质检：SQLite 本地服务 `http://127.0.0.1:8765`，运行 `tests/phase5_quality.py --mode local`；真实 PLOS OA PDF（12 页 / 5 页）完成队列提取、全文搜索、AI 总结/对比/问答/综述，Playwright 验证 PDF.js 渲染、缩略图、翻页、缩放、旋转、全屏、键盘、文内搜索、进度恢复、笔记、移动端布局。
- 线上真实质检：Railway 部署完成后运行 `tests/phase5_quality.py --mode online`，验证真实 PostgreSQL 迁移 `0002_phase5`、GIN 索引、Redis、队列 worker、全部页面与接口，并保存 `phase5_online_results.json` 与线上截图。

## 6. 风险与限制（如实记录）

- 本阶段队列为“数据库持久化队列 + Web 进程内异步 worker 循环”，任务状态存数据库、PostgreSQL 用 `SELECT ... FOR UPDATE SKIP LOCKED` 支持多副本共享；未引入独立 Celery/RQ/Redis 队列服务，Web 进程退出时运行中的任务在下次启动按超时恢复机制处理。
- 未配置 `AI_API_KEY` 时线上使用抽取式引擎，不应宣称使用真实大模型；配置 Key 后启用 LLM 路径并保留页码校验与降级。
- OCR 第一版不执行，扫描版 PDF 仅标记 `needs_ocr` 并说明不参与全文检索。
- 结构化字段与抽取式摘要/回答基于启发式规则，可能遗漏或不够精炼；未识别字段明确显示“未识别”，不编造。
- 真实 PLOS PDF 对 Range 请求返回 200（上游未返回 206）；代理接口支持 206 转发（单测中验证），实际是否 206 取决于上游来源。
- 本阶段不新增 BibTeX/RIS 导出到 Phase 5 页面（Phase 4 `/library` 已支持导出）；收藏、笔记、进度均复用 Phase 4 用户隔离。