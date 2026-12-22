# PaperFind 第八阶段第四轮部署与回滚记录

## 1. 部署基线

| 项目 | 值 |
|---|---|
| 项目 | PaperFind |
| 线上地址 | https://paperfind-production.up.railway.app/ |
| Railway 项目 | `d2b633a2-7291-4e23-90b8-ed0f52c74190` |
| Railway 环境 | `d9f0b0bf-1e3c-4652-bb0e-532b8b0f5aea` |
| Railway 服务 | `78aa4390-61eb-4844-8359-202f9dba92d2` |
| 第三轮交付基线（上一阶段） | `82a2faa`（第三轮报告提交 `d0a532d`） |
| 本轮起始开发基线 | `d0a532d` |
| 第四轮最终线上版本 | `1a299ca`（`1a299caec9541d008122c5d01725953530fb1a3d`） |
| 最终 Railway Deployment ID | `3454353c-315b-40b4-bb18-c62ffc52b2bd` |
| 最终部署状态 | `SUCCESS` |
| 部署方式 | `git push origin main` 触发 Railway 自动部署（未手工改生产配置） |
| 数据库迁移 | 无新增迁移；保持 `0005_phase8`（本轮未改数据库结构，未删除/重建表或数据） |
| 新环境变量 / API Key | 无新增；`CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 仍未配置；未购买任何额度或产生费用 |

### 本轮提交链

| Commit | 内容 |
|---|---|
| `ef64906` | PDF 直链识别扩展、OpenAIRE Graph/DOAJ 接入、Semantic Scholar arXiv 外部标识补全、PDF 身份证据字段、缓存版本升级、机构库 resolver 增强、来源节流 |
| `aefca76` | J-STAGE `/_pdf` 直链识别 |
| `f936328` | 缓存键版本升级，避免复用第三轮旧结果 |
| `23eac48` | 移除跨请求冷却阻断，避免标题/关键词触发 429 后跳过全文发现 |
| `a91717a` | PDF 身份下载全局并发信号量、候选超时 15→35 秒、并发 6→4，缓解容器内存与超时 |
| `804808b` | 机构库落地页 64 KB 增量解析并提前返回，resolver 基础超时不低于 12 秒 |
| `95dc5f9` | eLife 官方 API 获取版本并定位官方 CDN PDF（回退解析） |
| `1a299ca` | eLife 文章页返回 HTML 200 时也触发官方 API 回退；搜索/PDF 缓存版本升至 v10/v12 |

### 已确认的历史 Railway Deployment（本轮期间）

| Commit | Deployment ID | 状态 |
|---|---|---|
| `ef64906` | `7c0256ad-c7b3-4fc4-851b-f1adb4044ef7` | 已部署 |
| `aefca76` | `1799dcf8-487d-4067-8913-61be44cc3b4d` | 已部署 |
| `f936328` | `c6e5766a-bcd1-452a-9f6a-64c5521e1485` | 已部署 |
| `23eac48` | `244618ee-3c50-439c-9387-51fc0f84023d` | 已部署 |
| `a91717a` | `ccd56cd8-a920-4da1-b7cc-a38be9581661` | 已部署 |
| `804808b` | `c5cf3612-1d03-4838-be21-a2578a9d3fcb` | 已部署 |
| `1a299ca` | `3454353c-315b-40b4-bb18-c62ffc52b2bd` | **最终，SUCCESS** |

## 2. 修改文件清单

### 2.1 代码与测试（已提交）

| 文件 | 修改说明 |
|---|---|
| `app/config.py` | 暴露 PDF 检查超时、全文候选超时配置；默认候选超时 35 秒 |
| `app/routers/api.py` | 检索缓存键版本升级至 `search:multi:v10`；来源状态缓存键升级至 `sources:status:v12` |
| `app/schemas.py` | 增加/透传 PDF 身份验证证据字段（doi/title/author/year/source_metadata match 等） |
| `app/services/urls.py` | 新增共享 `looks_like_direct_pdf_url`，识别 HAL `/document`、`/article/pdf`、`/doi/pdf/`、`viewcontent.cgi`、J-STAGE `/_pdf`、bitstream download 等明显 PDF 直链 |
| `app/services/source_throttle.py` | 新增来源级最小请求间隔控制（不跨请求阻断，不绕过上游限制） |
| `app/services/fulltext/openaire_graph_source.py` | Graph 实例上限 2→6，优先直链候选，减少仅元数据落地页遗漏 |
| `app/services/fulltext/openaire_source.py` | 适配统一直链识别与证据字段 |
| `app/services/fulltext/doaj_source.py` | 适配明显 PDF 直链识别 |
| `app/services/fulltext/semantic_scholar_source.py` | 使用 `externalIds.ArXiv` 追加 arXiv 公开 PDF 候选 |
| `app/services/fulltext/arxiv_source.py` | 全文来源请求节流与超时控制 |
| `app/services/fulltext/zenodo_source.py` | 12 秒超时与短期熔断，避免拖垮整次检索 |
| `app/services/fulltext/aggregator.py` | 本地 PDF 检查并发 6→4，接入来源节流，候选超时配置 |
| `app/services/arxiv.py` | 元数据/全文共享 3 秒最小请求间隔，遵守 arXiv 限速 |
| `app/services/crossref.py` | 轻量请求间隔，降低 429 |
| `app/services/openalex.py` | 轻量请求间隔与响应处理，降低 429 |
| `app/services/pdf_identity.py` | 身份下载上限 10 MB→32 MB、身份解析 24 MB→40 MB、前 3 页 45k 字符；剥离合法 `multipart/form-data` PDF 包装；输出结构化身份证据字段 |
| `app/services/pdf_service.py` | resolver 读取上限 128 KB→512 KB、64 KB 增量解析并提前返回、读取 `citation_pdf_url`、过滤内部主机、405/416 无 Range 重试、基础超时≥12 秒、全局身份下载并发信号量、eLife 官方 API 回退、PDF 缓存键 `pdf:check:v10` |
| `app/services/search_service.py` | DOI 检索缓存键升级至 `search:doi:v10` |
| `tests/conftest.py` | 测试配置适配（避免本地限速拖慢回归） |
| `tests/test_pdf_service.py` | 增加机构库解析、直链识别等覆盖 |
| `tests/test_phase8_round2.py` | 同步 PDF 缓存键版本断言至 v10 |
| `tests/test_phase8_round4.py` | 新增第四轮专项回归测试：直链识别、J-STAGE、multipart PDF、身份证据字段、OpenAIRE Graph 实例、Semantic Scholar arXiv 候选、eLife API 回退（406/HTML 200 两种场景）等 |

### 2.2 分析证据与报告（已提交/交付）

- `phase8_round4_analysis.md`：第三轮 200 篇逐篇失败原因分析、可恢复候选与根因。
- `phase8_round4_graph_gap.json`、`phase8_round4_direct_landing_probe.json`、`phase8_round4_repo_landing_probe.json`、`phase8_round4_repo_link_verify_probe.json`、`phase8_round4_s2_batch_probe.json`、`phase8_round4_graph_extra_landings.json`：只读探测证据（已提交）。
- `phase8_round4_extra_links_scan.json`、`phase8_round4_all_landing_links_probe.json`：补充扫描证据（本地保留，不参与代码部署）。
- `.tools/phase8_round4_online_200.py`、`.tools/phase8_round4_build_outputs.py`：测试与汇总脚本（`.tools/` 被 gitignore，不提交、不部署）。

### 2.3 最终交付文件（随报告提交）

- `phase8_round4_test_report.md`
- `phase8_round4_comparison.json`
- `phase8_round4_papers_200.json`（与第三轮 200 篇完全相同，SHA-256 记录在报告中）
- `phase8_round4_online_results.json`
- `phase8_round4_online_results.initial.json`（主测试首次原始记录：6 篇 DOI 请求客户端 180 秒超时）
- `phase8_round4_timeout_recheck.json`（6 篇超时 DOI 的逐篇重试记录）
- `phase8_round4_source_diagnostics.json`
- `phase8_round4_pdf_identity_audit.json`
- `phase8_round4_source_incremental.json`
- `phase8_round4_paper_by_paper.csv`
- `phase8_round4_local_results.json`
- `phase8_round4_deployment.md`（本文件）

## 3. 部署验证

1. `git push origin main` 后在 Railway 查询部署记录，确认最新部署：
   - Commit `1a299caec9541d008122c5d01725953530fb1a3d`
   - Deployment `3454353c-315b-40b4-bb18-c62ffc52b2bd`
   - 状态 `SUCCESS`
2. `GET /health` 返回 HTTP 200（见最终测试报告/原始测试记录）。
3. `GET /api/sources/status` 返回 HTTP 200，原始响应保存在 `phase8_round4_source_diagnostics.json`；未配置的 CORE/OpenAlex/Semantic Scholar Key 保持未配置状态，不伪造 `ready`。
4. 线上 200 篇测试确认在最终部署 `1a299ca` 上执行，真实请求 Railway，不使用 Mock 或本地数据代替。
   - 最终结果：**72/200（36.0%）严格身份确认免费全文**（第三轮 52/200，26.0%）；新增 150 篇 53/150（35.3%，第三轮 32/150，21.3%）；原 50 篇回归 19/50（38.0%，第三轮 20/50，40.0%，轻微退化 1 篇，如实记录）。
   - 主测试 200 篇 × 4 类请求共 800 次；其中 6 篇 DOI 全文发现请求在客户端 180 秒读超时（title/keyword/non-DOI 均 200）。主测试结束后按原 DOI 参数逐篇重试 1 次（最长 300 秒），仅替换 `doi_fulltext` 字段；原始首次记录与重试记录分别保存在 `phase8_round4_online_results.initial.json`、`phase8_round4_timeout_recheck.json`。重试后 DOI 元数据 200/200（100%）、标题前 10 200/200（100%）、非 DOI 匹配目标 DOI 196/200；全文候选 200/200（100%）。
   - `phase8_round4_test_report.md` 中逐项列出达标与未达标项；身份审计异常字段 0 条，未把 `unverified` 计为 `verified`。

## 4. 本地自动化测试

- 命令：`.venv\Scripts\python.exe -m pytest -q`
- 最终结果：**200 passed, 0 failed**，耗时约 116.95 秒（完整日志 `data/phase8_round4_local_pytest.txt`）。
- 性质：本地单元/集成回归（MockTransport、临时 SQLite）；不冒充线上真实 API 结果。

## 5. 数据库与迁移

- 本轮未新增数据库迁移，未改动 PostgreSQL 表结构、用户、收藏、笔记或历史论文数据。
- 当前 Alembic 迁移 head 仍为 `0005_phase8`。
- 无需执行 `alembic upgrade head`；部署为纯代码/配置默认值变更。

## 6. 回滚方案

如线上出现异常，按以下步骤回滚（无数据库迁移，无需数据库回滚）：

1. 回滚到上一阶段可部署基线：`82a2faa`（第三轮 `d0a532d` 为文档提交；线上功能版本为 `82a2faa`），或回退到本轮上一稳定提交。
   ```powershell
   git checkout main
   git revert --no-commit 1a299ca 95dc5f9 804808b a91717a 23eac48 f936328 aefca76 ef64906
   git commit -m "revert: rollback phase8 round4 to baseline"
   git push origin main
   ```
   或直接在 Railway 控制台将服务重新部署到历史 Deployment（例如第三轮基线部署）。
2. 观察 Railway 部署状态为 `SUCCESS`，并检查 `GET /health` HTTP 200。
3. 检查 `GET /api/sources/status` 返回正常；由于缓存键已按版本命名，回滚后旧版本代码使用自己的缓存键，无需手工清空 Redis。
4. 回滚后如需确认原有功能：抽查 DOI 检索、标题检索、个人文献库与登录接口；本轮未改表结构，用户数据不受影响。