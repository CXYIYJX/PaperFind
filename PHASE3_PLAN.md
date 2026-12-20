# PaperFind 第三阶段开发计划与完成状态

目标：在现有第二版 PaperFind（FastAPI + 原生前端 + Railway）基础上增量增加**独立作者检索、作者详情、引文检索与论文关系入口**，不重写项目、不删除已有功能、不伪造数据。

## 0. 开发前保护

| 项目 | 内容 |
| --- | --- |
| 代码备份目录 | `C:\Users\26875\Doubao\chats\2026-12-20\new-chat\PaperFind_backup_20261220_before_phase3`（90 个文件） |
| Git 备份标签 | `backup-before-phase3`（提交 `464f892`） |
| 备份前基线测试 | 102 passed, 1 warning |
| 线上基线 | `https://paperfind-production.up.railway.app`（第二阶段版本） |

## 1. 先检查，再计划

- 检查了现有路由（`/`、`/advanced`、`/api/search*`、`/api/sources/status`、`/api/pdf/*`、`/api/stats`）、`dependencies.py`、`schemas.py`、`main.js`、`advanced.js`、模板与样式。
- 用真实请求探测 OpenAlex 与 ORCID 官方 API，确认可用字段与过滤语法，避免编造接口：
  - OpenAlex Authors / Institutions / Topics / Works / `filter=cites:W...` / `group_by=publication_year` / `filter=openalex_id:W1|W2` 均验证可用。
  - OpenAlex 不支持 `last_known_institutions.display_name.search`、`affiliations.institution.display_name.search`（返回 400）。
  - ORCID 公共 API `expanded-search/`、`/{orcid}/person`、`/{orcid}/works` 验证可用；`expanded-search` 支持 `orcid:...` 查询。

## 2. 分模块开发顺序与状态

| 步骤 | 计划内容 | 状态 |
| --- | --- | --- |
| 1 | 数据模型与错误：`schemas.py` 增加作者/引文模型；`Author` 增加 `openalex_id`/`orcid`；`errors.py` 增加 `AuthorNotFoundError` | ✅ 完成 |
| 2 | OpenAlex / Crossref 元数据补充：OpenAlex 作者解析 ID/ORCID；Crossref 增加 `fetch_raw(doi)` 读取原始参考文献与被引计数 | ✅ 完成 |
| 3 | 新建 `author_service.py`：OpenAlex + ORCID 检索、同名不按姓名合并、ORCID-only 单独展示、作者详情、作品/合作者聚合、TTL 缓存、错误隔离 | ✅ 完成 |
| 4 | 新建 `citation_service.py`：OpenAlex + Crossref 并发查询、分来源引用计数、参考文献、被引分页/年份筛选、相似论文、共同作者、趋势、真实关系图、TTL 缓存 | ✅ 完成 |
| 5 | 接入依赖注入、API 路由与页面路由：`/api/authors/search`、`/api/authors/{id}`、`/api/citations/paper`、`/authors`、`/authors/{id}`、`/citations` | ✅ 完成 |
| 6 | 前端页面：`authors.html` / `author_detail.html` / `citations.html` + 3 个 JS + `phase3.css`；导航启用“作者检索”“引文检索”；DOI 卡片与高级检索卡片增加作者/引文入口 | ✅ 完成 |
| 7 | 数据库增量设计：`database/phase3_schema.sql`（`papers`、`authors`、`author_affiliations`、`paper_authors`、`"references"`、`citations`、`paper_citation_metrics` 等） | ✅ 完成（仅 DDL，未接入线上数据库） |
| 8 | 第二阶段遗留问题检查：PDF 前 20 条检查、候选 60 条限制、分页、作者字段、来源隔离、缓存 | ✅ 完成检查与必要补强（详见测试报告） |
| 9 | 测试：新增 `tests/test_phase3.py`（13 个单测/集成测试）与 `tests/phase3_quality.py`（真实 API + Playwright）；本地与线上分开记录 | ✅ 完成：pytest 115 passed；本地 20/20；线上 20/20 |
| 10 | 部署 Railway 并用真实公网请求验收 | ✅ 完成（提交 `32b44ec` + 图布局修复 `c269bf9`） |

## 3. 设计原则执行情况

- 不重写现有项目：原有 DOI、多方式、高级检索、PDF 验证/预览/下载、科研通助手、统计接口均保留并通过回归测试。
- 同名作者消歧：只按 ORCID 精确匹配合并 OpenAlex 与 ORCID 记录；**禁止仅按姓名合并**；同名候选分别展示并提示核对机构/ORCID。
- 引用口径分离：OpenAlex 与 Crossref 被引次数分别返回、分别标注更新时间，明确“不可直接相加”。
- 失败隔离：OpenAlex / ORCID / Crossref 各自捕获异常；单一来源失败仍可返回另一来源数据并附 warnings 与逐来源状态。
- 不伪造数据：缺失字段返回 `null`/空数组并在前端显示“暂无数据”；关系图只使用真实的 `graph_nodes/graph_edges`，无随机生成。
- 不绕过付费墙：本阶段只查询公开元数据与引文关系，不下载或再分发版权不明 PDF；既有 PDF 合规检查保持不变。
- 敏感信息：没有把任何邮箱、API Key 或凭证写入代码/仓库；OpenAlex 可选 `api_key/mailto` 仅在配置存在时由服务端附加。

## 4. 备份与回滚

- 备份目录与 Git 标签见上表。
- 如需回滚到第三阶段前：`git checkout backup-before-phase3`（或恢复备份目录内容），不要覆盖当前线上分支前先与维护者确认。