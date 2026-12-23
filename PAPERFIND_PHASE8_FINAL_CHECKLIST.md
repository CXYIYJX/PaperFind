# PaperFind 第八阶段封版归档检查清单

- 检查日期：2026-12-22（UTC）/ 2026-12-23（北京时间）
- 执行范围：只做归档、检查、文档整理；不开发新功能、不修改业务代码、不新增迁移、不修改原始数据、不更换线上部署版本、不购买额度、不进入第九阶段。
- 归档文件清单与 SHA-256：见 `PAPERFIND_ARCHIVE_MANIFEST.json`（已核验 11 个必需文件全部存在且解析成功）。

## 1. Git 与版本检查

| 检查项 | 结果 |
|---|---|
| 分支 | `main` |
| 检查开始时 HEAD | `05cd5ca3a5cdb8ca618d74936203a09175d0a2f8` |
| 业务代码 Commit `faa05d5` 存在 | 是（`faa05d59d47dd8fa1e50916c8ecccc5a9b8fb888`） |
| 封版摘要 Commit `05cd5ca` 存在 | 是（`05cd5ca3a5cdb8ca618d74936203a09175d0a2f8`） |
| 工作区未提交文件 | 归档前存在历史未跟踪文件（`audit_evidence/`、`phase4_audit_*`、`phase7_final_*`、`phase8_round4_*audit*`、`*.partial.json`、`tests/phase4_audit*.py` 等）；未删除，未纳入稳定标签；本次只新增归档文档和封版证据文件 |
| 是否修改业务代码 | 否；归档提交仅新增 `PAPERFIND_*.md/json` 与 10 个封版证据文件（+ 已存在的 dataset/summary） |
| 业务目录与 `faa05d5` 差异 | `app/`、`alembic/`、`scripts/`、`requirements*.txt`、`Dockerfile` 与 `faa05d5` 完全一致 |
| 稳定 Git 标签 | `paperfind-phase8-final`（指向本次归档提交；归档命令创建并校验） |
| 备份分支 | `backup/phase8-final`（指向同一归档提交） |
| 是否强制推送/覆盖历史 | 否 |
| 归档提交推送策略 | 为避免 Railway 检测 main 后再次自动部署、改变线上 Deployment ID，归档提交保存在本地 main 与 ackup/phase8-final/标签；不推送 main，origin/main 保持 `05cd5ca`；仅推送稳定标签与备份分支（如平台不触发 main 部署） |

## 2. 归档文件完整性（来自 manifest）

| 文件 | 存在 | 大小(字节) | JSON/CSV 校验 | SHA-256（前16位） |
|---|---|---:|---|---|
| `phase8_round4_final_release_report.md` | 是 | 21,841 | text-ok | `f691b377302d843c` |
| `phase8_round4_final_deployment.md` | 是 | 5,429 | text-ok | `d25a85b4951bc97f` |
| `phase8_round4_final_paper_by_paper.csv` | 是 | 113,081 | csv-ok, 200 行 × 45 列 | `2c3c959ad68bae8c` |
| `phase8_round4_final_metrics.json` | 是 | 48,181 | json-ok, strict=70, entries=173, unique_urls=133 | `00357307f720b2a1` |
| `phase8_round4_final_online_results.json` | 是 | 8,605,876 | json-ok, 200 records；首轮有 8 篇非200端点（原始保留） | `69ba85a3021393ca` |
| `phase8_round4_final_reconciled_results.json` | 是 | 8,710,092 | json-ok, 200 records, strict=70 | `34aef00a121715da` |
| `phase8_round4_final_recheck.json` | 是 | 254,214 | json-ok, bad_records=8, retried=8 | `a55f1b9b9997e068` |
| `phase8_round4_final_source_diagnostics.json` | 是 | 86,586 | json-ok, http_status=200 | `24bfefb1e3610cd6` |
| `phase8_round4_final_lost7_recheck.json` | 是 | 9,612 | json-ok, items=7 | `7105af61b9448449` |
| `phase8_round4_final_r3_035_verify.json` | 是 | 1,168 | json-ok, HTTP 200, verified=false, mismatch | `aba04e87364effb3` |
| `phase8_round4_papers_200.json` | 是 | 350,822 | json-ok, papers=200 | `f8c22696d1716bd1`（LF 规范哈希 `8075d8b3d38a3dff…`） |

> 说明：同一份 JSON 在 Windows 检出为 CRLF 时文件哈希为 `f8c22696…`，规范 LF 内容哈希为 `8075d8b3…`；两者解析出的 200 篇（ID+DOI+标题）完全一致。原始测试集未修改。

## 3. 生成的归档文档

| 文档 | 内容 | 状态 |
|---|---|---|
| `PAPERFIND_PHASE8_FINAL.md` | 项目介绍、真实技术架构、核心功能、最终成绩、已知问题、部署/回滚 | 已生成 |
| `PAPERFIND_PROJECT_STRUCTURE.md` | 目录树、后端模块、前端页面/JS、PDF 流程、缓存/限流、环境变量名、测试覆盖、技术债务摘要 | 已生成 |
| `PAPERFIND_API_CATALOG.md` | 103 个 API/健康检查端点（102 个 /api 端点 + /health）+ 21 个页面路由（合计 124 条路由）真实清单与鉴权说明 | 已生成 |
| `PAPERFIND_DATABASE_SCHEMA.md` | 45 张 ORM 表、5 个 Alembic 迁移、字段/约束摘要 | 已生成 |
| `PAPERFIND_DATA_SOURCE_CATALOG.md` | 元数据/全文来源适配器、条件、Key 状态、实际贡献、合规边界 | 已生成 |
| `PAPERFIND_TECHNICAL_DEBT.md` | 技术债务、安全/费用审计、风险与建议 | 已生成 |
| `PAPERFIND_ARCHIVE_MANIFEST.json` | 文件清单、大小、SHA-256、解析结果、Git/部署/指标摘要 | 已生成 |
| `PAPERFIND_PHASE8_FINAL_CHECKLIST.md` | 本检查清单 | 已生成 |

## 4. 线上健康检查（低频，9 个请求 + 1 个系统状态请求；证据 `data/archive_health_check.json`）

| 检查项 | HTTP | 耗时 | 结果 |
|---|---:|---:|---|
| `GET /health` | 200 | 907 ms | `{"status":"ok","service":"paperfind","version":"1.0.0"}` |
| `GET /api/sources/status` | 200 | 4515 ms | 返回来源诊断；`api_key_configuration` 显示 3 个 Key 未配置、`UNPAYWALL_EMAIL` 已配置 |
| `GET /` 首页 | 200 | 515 ms | HTML 正常返回（22,500 字节） |
| `GET /static/css/style.css` | 200 | 397 ms | 70,852 字节 |
| `GET /static/js/main.js` | 200 | 502 ms | 113,116 字节 |
| `GET /static/vendor/pdfjs/pdf.min.js` | 200 | 915 ms | 320,004 字节 |
| `GET /api/search?doi=10.1093/cybsec/tyab024` | 200 | 600 ms | 检索接口正常返回（命中缓存） |
| `GET /api/search/multi?mode=title&q=...` | 200 | 6683 ms | 综合检索正常返回 |
| `POST /api/pdf/verify`（R3-035 错误 PDF） | 200 | 747 ms | `verified=false`、`identity_status=mismatch`、`document_type=full_paper`、`license_status=license_unknown`，接口正常 |
| `GET /api/system/status` | 200 | — | `environment=production`；PostgreSQL `connected=true`、`migration_revision=0005_phase8`；Redis `connected=true`；全文 worker `enabled=true,running=true`；AI `configured=false,mode=extractive_fallback` |

- 未发现明显 500 错误。
- Railway 当前部署：**最新 `aaa1242c-8056-49f3-bc50-6267794ce432`，状态 `SUCCESS`，commit `05cd5ca`**；用户提供的基准部署 `f8262fd1-6c5b-47de-a2ea-8224c13f30c5`（commit `faa05d5`）当前状态为 `REMOVED`。
- 部署一致性说明：`05cd5ca` 仅新增 `phase8_round4_final_summary.md`；`git diff faa05d5..05cd5ca` 对业务目录（`app/`, `alembic/`, `scripts/`, `requirements*`, `Dockerfile`）无差异。按**业务代码**与 `faa05d5` 一致；按**Railway Deployment ID** 与基准不一致（文档提交触发自动部署）。本次未修改线上部署。

## 5. 安全与费用检查

| 检查项 | 结果 |
|---|---|
| 硬编码 API Key/私钥/带密码连接串（当前跟踪文件 550 个） | 未发现真实密钥；唯一命中 `tests/test_fulltext_sources.py:324` 的 `secret-openalex-key` 为测试桩 |
| Git 历史密钥扫描（全部提交补丁） | `sk-`/`AIza`/`ghp_`/私钥/带密码 DB/Redis 连接串匹配 0 条（排除测试占位值） |
| `.env`、`.tools/`、`.tools/railway_token.txt` 是否进入 Git | 否；`.env` 与 `.tools/` 被 `.gitignore` 忽略，历史追踪为空 |
| 调试/诊断接口 | `/docs`、`/redoc`、`/openapi.json` 已禁用；但 `/api/system/status`、`/api/stats`、`/api/sources/status` 公开暴露运行元数据（非密钥原文）—记录为风险 TD-02 |
| SSRF | 已实现 `clean_http_url` + `ensure_public_url` 私网/回环/DNS 校验、重定向复验、32 MiB 上限；存在 DNS 解析后连接重解析的 TOCTOU 理论风险 —记录为 TD-03；未发现直接私网访问缺陷 |
| 不必要高频请求 | 代码有限流（20/30/10/120/20 per min）、缓存、来源节流与有限重试；本次健康检查仅 10 个低频请求，未做 200 篇重复压测 |
| 可能产生费用的配置 | 当前未配置 `CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY`、`AI_API_KEY`；OpenAlex 全文/CDN 与 AI 仅在用户配置 Key 后可能产生费用，代码不会自动购买额度；Railway 元数据 `plan=trial`；未发现当前自动计费调用 |
| Railway 环境变量缺失/配置 | DB/Redis/UNPAYWALL_EMAIL 已配置且工作；3 个可选来源 Key 未配置（符合 0 费用约束）；未打印任何密钥原文 |

## 6. 关键数据一致性核对

- 最终封版指标与用户提供的基准一致：DOI 200/200、标题前10 200/200、关键词前10 90/200、全文候选 199/200、PDF 候选 145/200、verified 候选 173、去重 PDF URL 133、严格免费全文 70/200（35.0%）、原50篇 20/50（40.0%）、新增150篇 50/150（33.3%）、本地测试 208 passed。原始 JSON/CSV/报告数值互相一致。
- **差异记录 1（任务书 vs 原始 JSON）**：任务书称丢失 7 篇“其中 6 篇单独复核可以恢复”；`phase8_round4_final_lost7_recheck.json` 实际为 **3 篇 verified 可恢复**（F50-006、R3-007、R3-016）、**3 篇 unverified**（F50-015、F50-047、R3-019）、**1 篇 unavailable**（R3-038）。未修改原始记录或统计口径。
- **差异记录 2（部署编号）**：基准部署 `f8262fd1-6c5b-47de-a2ea-8224c13f30c5`（`faa05d5`）已 `REMOVED`；当前线上最新部署 `aaa1242c-8056-49f3-bc50-6267794ce432`（`05cd5ca`，仅文档提交）；业务代码与 `faa05d5` 相同，部署 ID 不同。
- 188 为上一轮审计梳理的 verified 候选原始数量（不是封版数量）；封版 verified 候选 173 条，对应 70 篇独立论文；173 ≠ 70，未混淆。

## 7. 最终汇报问题的明确回答

1. **第八阶段是否成功归档？** 是；11 个必需归档文件全部存在并通过 JSON/CSV 解析与 SHA-256 校验，6 份技术地图文档、manifest、checklist 已生成并提交。
2. **Git 稳定标签是否创建成功？** `paperfind-phase8-final` 在归档提交上创建并校验；备份分支 `backup/phase8-final` 同步创建；未覆盖任何已有标签/分支。
3. **业务代码是否保持不变？** 是；本次仅新增文档/归档证据，未修改 `app/`、`alembic/`、`scripts/`、依赖或数据库；`HEAD` 之前为 `05cd5ca`，业务树与 `faa05d5` 一致。
4. **原始测试数据是否完整？** 是；11 个必需文件全部存在，JSON/CSV 可解析，未覆盖或修改任何原始测试结果；200 篇固定测试集保持 200 篇一致。
5. **最终部署版本是否一致？** **按业务代码一致**（与 `faa05d5` 完全一致）；**按 Railway Deployment ID 不一致**：最新为 `aaa1242c-8056-49f3-bc50-6267794ce432` / `05cd5ca`（仅摘要文档提交），基准 `f8262fd1-6c5b-47de-a2ea-8224c13f30c5` / `faa05d5` 已 `REMOVED`。原因：`05cd5ca` 推送触发 Railway 自动部署；本次未更换部署版本，等待用户确认是否需要处理。
6. **项目技术地图是否完整？** 已基于真实代码生成项目结构、API（103 个 API/健康检查端点+21 个页面路由）、数据库（45 表+5 迁移）、数据源、技术债务、封版说明与清单；未验证项已标注，如真实第三方未来可用性/未配置 Key 来源。
7. **是否发现安全风险？** 未发现真实硬编码密钥或 Git 历史密钥泄露；发现需加固项：公开诊断端点运行元数据暴露（TD-02）、SSRF DNS rebinding TOCTOU 理论缺口（TD-03）、单进程限流/节流（TD-05）；本次只记录未修改。
8. **是否发现可能产生费用的配置？** 当前无已启用收费 API/额度；`OPENALEX_API_KEY`（若配置后 OpenAlex 全文存档下载额度）与 `AI_API_KEY`（LLM token）是潜在计费点但当前均未配置；Railway 为 `trial` 计划；未购买任何额度或产生费用。
9. **当前是否具备进入第九阶段的条件？** 技术基线完整、可复现，具备进入第九阶段规划的条件；但建议先由用户确认 (a) 是否接受当前 `05cd5ca` 文档部署/或恢复业务部署 `faa05d5` 的部署编号一致性，(b) 是否处理公开诊断端点/单进程限流/SSRF 加固等技术债务；按指令本次不进入第九阶段，等待确认。

## 8. 归档结论

- 归档状态：**成功（附 2 项差异记录与安全/技术债务待确认）**。
- 本次未修改业务代码、未新增迁移、未修改原始测试数据、未更换线上部署版本、未购买额度、未进入第九阶段。
- 后续如用户确认，可处理：部署编号一致性（重部署 `faa05d5` 或接受 `05cd5ca` 文档部署）、TD-02/03/05 加固、申请可选免费 API Key。


