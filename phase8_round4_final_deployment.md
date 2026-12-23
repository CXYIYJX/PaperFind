# PaperFind 第八阶段第四轮封版部署记录

- 生成时间（UTC）：2026-12-22
- 项目：PaperFind
- 线上地址：https://paperfind-production.up.railway.app/
- Railway 项目 ID：`d2b633a2-7291-4e23-90b8-ed0f52c74190`
- Environment ID：`d9f0b0bf-1e3c-4652-bb0e-532b8b0f5aea`
- Service ID：`78aa4390-61eb-4844-8359-202f9dba92d2`

## 1. 部署版本
| 项目 | 值 |
|---|---|
| 封版业务代码 Commit | `faa05d59d47dd8fa1e50916c8ecccc5a9b8fb888` |
| Commit 说明 | `fix: resolve phase8 round4 audit issues (pdf identity, MIT DSpace, document type, license status)` |
| 部署 ID | `f8262fd1-6c5b-47de-a2ea-8224c13f30c5` |
| 部署状态 | `SUCCESS` |
| 部署创建时间（UTC） | `2026-12-22T14:52:30.548Z` |
| 上一业务部署 | `3454353c-315b-40b4-bb18-c62ffc52b2bd`（commit `1a299ca`，现状态 `REMOVED`） |
| 上一文档部署 | `762e7acb-601c-410f-a994-dd412f8ccada`（commit `c012a43`，现状态 `REMOVED`） |
| Git 分支 | `main` |

## 2. 上线检查结果
| 检查项 | 结果 |
|---|---|
| `GET /health` | HTTP 200，`{"status":"ok","service":"paperfind","version":"1.0.0"}` |
| `GET /api/sources/status` | HTTP 200 |
| 线上代码验证 | `/api/pdf/verify` 返回新字段 `document_type/document_type_label/license_status/license_status_label/page_count/is_full_paper`；R3-035 错误 PDF 返回 `mismatch` |
| 数据库 Alembic 版本 | `0005_phase8`（本次无新增迁移文件，未修改数据库结构，未清空用户/文献/收藏/笔记数据） |
| 环境变量 | `CORE_API_KEY` / `OPENALEX_API_KEY` / `SEMANTIC_SCHOLAR_API_KEY` 未配置；`UNPAYWALL_EMAIL` 已配置；本次未新增或修改收费服务 |
| 线上来源诊断 | HTTP 200；三个未配置 Key 明确 `configured:false`，未伪造为已启用成功 |
| 本地自动化测试 | `pytest -q`：208 passed，0 skipped，0 xfailed（133.23s）；`node --check app/static/js/main.js` 通过 |

## 3. 修改与交付文件
业务代码与测试提交在 `faa05d5`：
- `app/services/pdf_identity.py`
- `app/services/pdf_service.py`
- `app/services/labels.py`
- `app/schemas.py`
- `app/services/fulltext/aggregator.py`
- `app/services/fulltext/identity_discovery.py`
- `app/services/multi_search.py`
- `app/routers/api.py`
- `app/services/search_service.py`
- `app/static/js/main.js`
- `tests/test_phase8_round2.py`
- `tests/test_phase8_round4_final_fixes.py`

封版回归证据文件：
- `phase8_round4_final_release_report.md`
- `phase8_round4_final_online_results.json`（主测原始）
- `phase8_round4_final_recheck.json`（8 篇 503 重测）
- `phase8_round4_final_reconciled_results.json`（对账视图）
- `phase8_round4_final_source_diagnostics.json`
- `phase8_round4_final_metrics.json`
- `phase8_round4_final_paper_by_paper.csv`
- `phase8_round4_final_lost7_recheck.json`
- `phase8_round4_final_r3_035_verify.json`

## 4. 线上回归摘要
- 固定测试集：`phase8_round4_papers_200.json`（200 篇；SHA-256 `8075d8b3d38a3dffa994e47b66c030ead213c26862ed22eedc306287c1823470`）
- 真实 Railway 线上请求（非 Mock）：每篇 DOI 元数据、标题检索、关键词检索、DOI 全文发现、非 DOI 全文发现、PDF 验证字段。
- 封版结果（503 重测对账后）：DOI 元数据 200/200；标题前 10 命中 200/200；关键词前 10 命中 90/200；非 DOI 匹配目标 DOI 193/200；全文候选 199/200；PDF 候选 145/200；严格身份确认免费全文 70/200（35.0%）；原 50 篇 20/50（40.0%）；新增 150 篇 50/150（33.3%）；完整论文级严格确认 70/200。
- 原始主测保留：`phase8_round4_final_online_results.json`（首次 193/200 元数据，最后批次 8 篇遇到瞬时 503）；重测 8/8 恢复 HTTP 200，未修改首次结果，对账明细见 `phase8_round4_final_recheck.json`。
- 已知波动：7 篇相对审计基线丢失（其中 3 篇单链复核可恢复，3 篇新标准下身份证据不足，1 篇超时）；未为提升数字放宽验证标准。

## 5. 回滚方案
1. 代码回滚：
   - 方式 A（推荐）：在 Git 上 `git revert faa05d59d47dd8fa1e50916c8ecccc5a9b8fb888` 后推送，触发 Railway 自动部署。
   - 方式 B：在 Railway 将服务回滚到上一业务部署 `3454353c-315b-40b4-bb18-c62ffc52b2bd`（commit `1a299ca`）。
2. 数据库：本次无 Alembic 迁移、无表结构变化，回滚不需要数据库迁移或数据恢复；现有 PostgreSQL 数据保持完整。
3. Redis 缓存：新版本使用 `pdf:check:v11`、`search:doi:v11`、`search:multi:v11`、`sources:status:v13`；旧版本使用 `v10/v12`，键空间隔离；回滚后如出现旧缓存过期可按需清理对应前缀，不影响数据正确性。
4. 回滚后验证：
   - `GET /health` 返回 200；
   - `GET /api/sources/status` 返回 200；
   - 抽测一篇 DOI 检索、`POST /api/pdf/verify`，确认服务恢复且无数据库报错。
5. 费用：本次未新增收费 API、未购买额度、未产生费用；回滚不涉及费用变更。

## 6. 结论
- 线上运行 Commit `faa05d5` 与封版代码一致，部署状态 `SUCCESS`。
- 第四轮审计 P0/P1/P2 问题已完成代码修复与真实线上回归验证。
- 封版结果：严格身份确认免费全文 70/200（35.0%），无 R3-035 类身份误判；F50-005/F50-011 官方公开全文恢复；F50-035 完整论文与会议摘要已区分；许可证状态已补充。等待用户确认，不自动进入第九阶段。
