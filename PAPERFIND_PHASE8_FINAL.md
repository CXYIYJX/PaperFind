# PaperFind 第八阶段最终封版说明

- 归档日期：2026-12-22（UTC）/ 2026-12-23（北京时间）
- 线上地址：https://paperfind-production.up.railway.app/
- 封版业务代码：`faa05d59d47dd8fa1e50916c8ecccc5a9b8fb888`（`faa05d5`）
- 封版摘要文档提交：`05cd5ca3a5cdb8ca618d74936203a09175d0a2f8`（`05cd5ca`）
- 数据库迁移：`0005_phase8`（未新增迁移）
- 稳定标签：`paperfind-phase8-final`（指向最终归档提交；备份分支 `backup/phase8-final`）

## 1. 项目介绍

PaperFind 是一个面向科研人员和学生的**学术论文检索与合法开放获取（OA）全文发现平台**。用户输入 DOI、论文标题、关键词、作者、ORCID、ISSN、PMID 或 arXiv ID，系统从多个公开学术来源聚合论文元数据，继续寻找合法公开的全文版本，验证 PDF 文件真实性与论文身份，区分正式出版版/作者接收稿/预印本/会议摘要，并标注许可证与访问限制。系统同时提供个人文献库、私有 PDF 上传、共享文献库、邀请码注册、多管理员 RBAC、PDF.js 在线阅读器、全文提取/检索与可追溯的 AI 研究辅助（未配置 AI Key 时使用抽取式回退）。PaperFind 不绕过付费墙、登录或访问控制，不伪造免费全文状态。

## 2. 当前技术架构（以真实代码为准）

| 项目 | 实际实现 |
|---|---|
| 后端框架 | Python 3.13、FastAPI 0.168.3、Uvicorn 0.58.0（`requirements.txt`、`Dockerfile` `python:3.13-slim`） |
| 前端技术 | Jinja2 3.1.6 服务端模板 + 原生 HTML/CSS/JavaScript（无前端构建链）；PDF.js 3.11.174 自托管 |
| 数据库 | PostgreSQL（Railway；线上 `/api/system/status` `connected=true`），SQLAlchemy 2.1.10 + psycopg 3.3.10 |
| 缓存 | Redis 5.3.1（线上 `connected=true`）；不可用时降级为进程内 TTL 缓存 |
| ORM | SQLAlchemy 2.x（45 个 ORM 模型表；`app/database.py`） |
| 迁移工具 | Alembic 1.20.1；5 个增量迁移 `0001_phase4_initial` → `0005_phase8_discovery`；`scripts/start.py` 启动 Web 前执行 `alembic upgrade head` |
| PDF 下载与验证 | `app/services/pdf_service.py` + `pdf_identity.py` + `pdf_extractor.py`：HTTP 状态/Content-Type/`%PDF-`/EOF/结构/危险动作/登录付费页识别/身份证据/内容类型/许可证状态；流式限大小 32 MiB、Range 支持、SSRF DNS 校验、MIT DSpace 官方 REST API 与 eLife API 回退、缓存 `pdf:check:v11` |
| 论文元数据来源 | Crossref、OpenAlex、NCBI PubMed、arXiv、Semantic Scholar、OpenAIRE（legacy search）、Europe PMC、DOAJ、CORE（需 Key）、OpenAlex/ORCID 作者与 OpenAlex+Crossref 引文 |
| 全文发现来源 | OpenAlex OA 位置/OpenAlex 全文存档（需 Key）、Unpaywall、Europe PMC、PMC、DOAJ、CORE（需 Key）、arXiv、bioRxiv/medRxiv、OpenAIRE legacy、OpenAIRE Graph v2、Semantic Scholar、HAL、Zenodo、Figshare、OSF Preprints、机构知识库/作者公开主页发现（公开接口）；官方解析补充 MIT DSpace/eLife/HTML 公开链接 |
| Railway 部署 | Dockerfile 构建；`python scripts/start.py` 启动；`PORT=8080`；健康检查 `/health`；生产环境变量在 Railway Variables 配置，不写仓库 |
| 认证与安全 | Argon2id 密码哈希、HMAC-SHA256 签名 HttpOnly Cookie 会话、私有 PDF 短时 HMAC token、RBAC `super_admin/admin/user`、入站滑动窗口限流、安全响应头 |

## 3. 当前核心功能（均已实际实现）

- **全球学术论文检索**：综合检索 `/api/search/multi` 支持 title/keywords/author/pmid/arxiv/orcid/issn；高级检索 `/api/search/advanced` 支持多条件 AND/OR/NOT、字段/年份/学科/类型/OA/可验证 PDF 过滤、排序、分页和逐来源诊断。
- **DOI 检索**：`GET /api/search?doi=...` 返回论文元数据、开放获取状态、全文来源候选、版本组、PDF 验证结果、获取助手与来源状态；结果缓存 `search:doi:v11`。
- **标题/关键词检索**：Crossref、OpenAlex、PubMed、arXiv、Semantic Scholar、OpenAIRE、Europe PMC、DOAJ、CORE（配置 Key 后）多来源聚合、去重、排序、分页；来源失败隔离。
- **多来源元数据聚合**：DOI/PMID/arXiv ID 优先去重，标题匹配需辅助作者/年份验证，不按标题相似度盲目合并；作者以 OpenAlex ID/ORCID 区分；引文按 OpenAlex/Crossref 分口径展示。
- **非 DOI 全文发现**：`POST /api/fulltext/discover` 通过标题/作者/年份定位目标 DOI 后复用全文发现流程；结果标注匹配依据与身份置信度。
- **合法免费 PDF 发现**：统一 `RawLocation` 聚合 16+ 来源，版本识别（published_version/accepted_manuscript/preprint/full_paper/unknown/会议摘要），失败重试/超时隔离/来源节流/缓存；`/api/sources/status` 区分配置、跳过、限流、超时与真实命中。
- **PDF 身份验证**：`POST /api/pdf/verify` 与 DOI 聚合内验证；检查 HTTP 状态/Content-Type/`%PDF-`/EOF/结构/危险动作/登录或付费页/HTML 伪装；PDF 正文标题、DOI、作者、年份证据链；拒绝仅标题子串+年份；`mismatch/unverified/blocked/invalid/restricted/unavailable/verified` 统一状态；会议摘要单独标记。
- **文献版本与许可证状态**：内容类型 `full_paper/conference_abstract/preprint/accepted_manuscript/published_version/unknown`；许可证状态 `license_confirmed/open_access_status_known/license_unknown/restricted/unknown`；明确区分“可免费访问”与“许可证已确认”；前端显示来源、版本、验证状态、许可证与关系。
- **来源诊断**：`GET /api/sources/status` 返回 30 天持久化来源指标、单次请求诊断语义、API Key 配置布尔值、来源效果排行榜、机构知识库注册表；未配置来源不冒充成功。
- **其他已实现能力**：个人文献库（收藏/分类/笔记/阅读状态/检索历史/导入导出）、私有 PDF 上传与管理、共享文献库申请/审核/撤回/暂停/举报、邀请码注册与多管理员 RBAC、PDF.js 在线阅读器、PyMuPDF 全文提取与后台队列、全文检索、结构化解析与 AI 摘要/对比/问答/综述（未配置 `AI_API_KEY` 时为可追溯抽取式回退）、获取助手（联系作者/图书馆文献传递/出版社入口）。

## 4. 第八阶段最终测试成绩（200 篇固定测试集）

数据来源：`phase8_round4_final_metrics.json`、`phase8_round4_final_reconciled_results.json`、`phase8_round4_final_online_results.json`、`phase8_round4_final_paper_by_paper.csv`。固定测试集 `phase8_round4_papers_200.json`（200 篇：原 50 篇 F50-001..050 + 新增 150 篇 R3-001..150，SHA-256 `f8c22696d1716bd19108176334b83520f845756ed7874b8f56d96146f3a8ff0c`（Windows CRLF 检出）；规范 LF 内容哈希 `8075d8b3d38a3dffa994e47b66c030ead213c26862ed22eedc306287c1823470`）。

| 指标 | 封版结果 | 说明 |
|---|---:|---|
| DOI 元数据命中 | 200/200（100%） | 主测首次 193/200，8 篇 503 重测后 200/200 |
| 标题检索前 10 命中 | 200/200（100%） | DOI 精确或规范化标题相似度≥0.92 |
| 关键词检索前 10 命中 | 90/200（45.0%） | 目标论文进入前 10 |
| 非 DOI 发现匹配目标 DOI | 193/200（96.5%） | 主测首次 188/200，重测对账后 193/200 |
| 全文候选覆盖 | 199/200（99.5%） | candidate_count > 0 |
| PDF 候选独立论文 | 145/200（72.5%） | 至少一个非空 pdf_url |
| verified 候选条目 | **173** | 条目数不等于论文数；同一论文多来源可多条 |
| 去重后 PDF URL | **133** | 规范化 URL 去重，不等于独立论文数 |
| 严格身份确认合法免费全文 | **70/200（35.0%）** | `is_verified_pdf=true` 且 `identity_status=match` |
| 完整论文级严格身份确认 | **70/200（35.0%）** | 且 `is_full_paper=true`；本批无“仅会议摘要”论文 |
| 原 50 篇回归 | **20/50（40.0%）** | 独立审计基线 19/50（38.0%），+1 |
| 新增 150 篇 | **50/150（33.3%）** | 独立审计身份有效 52/150（34.7%）/当前可访问 51/150（34.0%） |
| 本地自动化测试 | 208 passed（133.23s） | 0 skipped，0 xfailed；含 8 个封版修复回归测试 |

口径说明：
- **70/200 是封版严格身份确认免费全文数量**（独立论文数）；`full_paper=70`，`conference_abstract` 候选未计入完整论文。
- **188 是上一轮独立审计梳理的 verified 候选条目原始数量**（审计后身份有效 187、完整论文级 186、当前可访问 185），**不是最终封版数量**；最终封版 verified 候选为 **173 条**（因 R3-035 误判移除、严格标准与本次上游状态变化）。
- **173 条 verified 候选 ≠ 70 篇独立论文**；同一论文多个版本/来源会产生多条候选，严格身份确认按独立论文计 70 篇。
- 新增 150 篇为 **50/150**；原 50 篇为 **20/50**。
- 相对独立审计身份有效 71/200（35.5%）：封版 70/200（-1）；相对当前可访问 70/200（35.0%）：持平。新增 6 篇（F50-005/F50-011/F50-023/F50-046/R3-124/R3-127），丢失 7 篇（F50-006/F50-015/F50-047/R3-007/R3-016/R3-019/R3-038）。
- 内容类型（173 条 verified 候选）：`published_version` 44、`preprint` 63、`accepted_manuscript` 45、`full_paper` 20、`conference_abstract` 1。
- 许可证状态（173 条）：`license_confirmed` 84、`open_access_status_known` 89、`license_unknown` 0、`restricted` 0。

## 5. 已知问题

1. **7 篇论文在主测中丢失**（相对独立审计 71 篇基线）：F50-006、F50-015、F50-047、R3-007、R3-016、R3-019、R3-038。
   - 逐篇原链接单独复核（`phase8_round4_final_lost7_recheck.json`）实际为：
     - **3 篇 verified 可恢复**：F50-006、R3-007、R3-016（主测时上游瞬时不可用，未回填主测；不改变 70/200 口径）。
     - **3 篇 unverified（不满足严格身份证据）**：F50-015、F50-047、R3-019（PDF 有效但缺作者/年份或 DOI 证据，严格标准下不计 verified）。
     - **1 篇 unavailable（超时）**：R3-038。
   - **与任务书差异说明**：任务书提到“其中 6 篇单独复核可以恢复”，但归档核对实际原始 JSON（`phase8_round4_final_lost7_recheck.json`）仅 3 篇 `verified=true`（F50-006 2 条 true、R3-007 3 条 true、R3-016 1/3 条 true），未发现 6 篇可恢复记录；本报告以真实 JSON 为准，不修改口径与原始记录。
2. **8 篇请求遇到 503**：主测最后一批 R3-143..R3-150 的部分端点遇 Railway 瞬时 HTTP 503；单独复测 8/8 论文重测后全部端点 HTTP 200；原始主测 `phase8_round4_final_online_results.json` 保留，`phase8_round4_final_recheck.json` 记录重测，`phase8_round4_final_reconciled_results.json` 为对账视图。
3. **外部来源不稳定**：Semantic Scholar 匿名池、OpenAlex/Crossref/arXiv 可能 429；HAL/Zenodo/部分机构库可能超时/403/405/520；CORE/OpenAlex/Semantic Scholar API Key 未配置；系统隔离失败不阻断其他来源。
4. **开放访问状态与许可证确认不是同一概念**：`open_access_status_known` 只说明当前可访问/开放，不等于许可证已确认；不把 unknown 许可证宣传为可自由再分发。
5. **测试集结果不代表全球论文总体覆盖率**：200 篇固定样本仅用于版本间回归对比，不能外推为全球总体覆盖率；7 篇波动说明单次线上状态具有时效性。
6. **测试环境切换**：本地 Windows 测试机曾在首次 200 篇长测时离线，本地未完成 partial 未计入指标；封版 200 篇在云主机针对同一线上 URL、同一固定测试集真实请求完成；本地 pytest/JS 检查在离线前已完成。
7. **部署编号漂移**：当前 Railway 最新部署为 `aaa1242c-8056-49f3-bc50-6267794ce432`（commit `05cd5ca`，仅新增 `phase8_round4_final_summary.md` 文档），原封版部署 `f8262fd1-6c5b-47de-a2ea-8224c13f30c5` 对应 `faa05d5` 已为 `REMOVED`；业务代码树与 `faa05d5` 完全一致（`05cd5ca` 未改 `app/`、`alembic/`、`scripts/`、`requirements*`、`Dockerfile`）。本次归档未更换部署版本、未修改线上代码。

## 6. 部署和回滚

- **当前提交**：`main` 包含 `faa05d5`（业务）+ `05cd5ca`（封版摘要）；归档文档提交后创建 `paperfind-phase8-final` 标签与 `backup/phase8-final` 分支。
- **Railway 部署**：最新部署 ID `aaa1242c-8056-49f3-bc50-6267794ce432`，状态 `SUCCESS`，commit `05cd5ca`；原基准部署 `f8262fd1-6c5b-47de-a2ea-8224c13f30c5`（`faa05d5`）状态 `REMOVED`。线上 `/health` 200、`/api/system/status` 200（PostgreSQL 已连接、迁移 `0005_phase8`、Redis 已连接、全文 worker 运行中、AI 为 `extractive_fallback`）。
- **数据库迁移版本**：`0005_phase8`；本次归档未新增迁移、未修改数据库、未清空用户数据。
- **回滚注意事项**：
  1. 本次无数据库结构变更，回滚不需要数据库迁移回退或数据恢复。
  2. 代码回滚目标为上一业务 commit `1a299ca`（对应旧部署 `3454353c-315b-40b4-bb18-c62ffc52b2bd`）或 `git revert` 相关提交；不要强制推送/覆盖历史。
  3. 缓存键已版本隔离：新 `pdf:check:v11`、`search:doi:v11`、`search:multi:v11`、`sources:status:v13`；旧版 `v10/v12`，回滚不会串联新缓存；如需清理只清理对应前缀。
  4. 回滚后检查 `/health`、`/api/sources/status`、`/api/system/status`、一篇 DOI 检索和 PDF 验证；不自动购买任何付费额度。
  5. 当前线上是 `05cd5ca` 文档部署，业务代码与 `faa05d5` 相同；如果强制要求 Railway Deployment ID 回到 `f8262fd1` 需重新部署 `faa05d5`，本次归档按“不更换线上部署版本”原则未操作，仅记录。

