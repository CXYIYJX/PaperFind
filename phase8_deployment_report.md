# PaperFind 第八阶段部署与线上核验报告

## 一、部署结果摘要

| 项目 | 结果 |
| --- | --- |
| 线上地址 | https://paperfind-production.up.railway.app/ |
| 功能部署 Git commit | `2fab7ff0829e69a9cbb9a778a1117d95d2ab2812`（其父功能提交 `0b8335d`） |
| Railway Deployment ID | `a2338e22-ca9a-439e-acd4-8741b3fb0cb3` |
| 部署状态 | `SUCCESS` |
| 构建方式 | Dockerfile（构建后部署元数据确认 `builder=DOCKERFILE`） |
| 数据库迁移 | Alembic `0005_phase8` 已执行（线上 `/api/sources/status` 已能读取新表 `source_metric_events` 与新增 `repository_sources` 字段） |
| 健康检查 | `GET /health` → HTTP 200，`{"status":"ok","service":"paperfind","version":"1.0.0"}` |
| 功能部署前备份 | `data/backups/production_pre_phase8_20261221-104608.json.gz`（45 表、209,460 bytes、SHA-256 `589d3af18b5adf140af4cb5b3b11f01921b9d9582b5d156b31a4e6e7b146d073`，备份响应 SHA-256 校验通过） |
| 临时备份接口 | `37d5515` 临时部署受控只读备份接口，成功导出生产备份后在 `2fab7ff` 删除，线上最终版本不包含该接口 |

部署时间线（UTC）：

1. `10:45:10` 临时备份版本 `37d5515` 开始构建，随后 `SUCCESS`（Deployment `ceada2f6-17f5-4371-ba96-e99002e68a9a`）。
2. `10:46:08` 通过受控只读接口导出第八阶段迁移前生产库逻辑备份（45 张表，含 23 用户、9 收藏、8 笔记、4 个人 PDF、4 共享 PDF 等既有数据）。
3. `10:49:02` 最终功能版本 `2fab7ff` 开始构建，随后 `SUCCESS`（Deployment `a2338e22-ca9a-439e-acd4-8741b3fb0cb3`）。部署记录保存于 `phase8_railway_deployments.json`。

## 二、Railway 环境变量（只列名称，不打印值）

线上确认存在且非空的既有变量：

- `APP_ENV`、`APP_SECRET_KEY`、`DATABASE_URL`、`REDIS_URL`
- `UNPAYWALL_EMAIL`
- `RATE_LIMIT_PER_MINUTE`、`PDF_RATE_LIMIT_PER_MINUTE`、`AUTH_RATE_LIMIT_PER_MINUTE`
- `DB_POOL_SIZE`、`DB_MAX_OVERFLOW`、`ENABLE_DNS_GUARD`
- `BOOTSTRAP_SUPER_ADMIN_EMAIL` / `USERNAME` / `PASSWORD` / `NAME`（既有超级管理员初始化配置）
- Railway 注入的 `RAILWAY_*` 变量

本阶段未写入任何 API Key、密码或凭证到仓库或前端。当前**未配置**（如实记录）：

- `CORE_API_KEY` → 线上 CORE 状态 `not_configured`，元数据与全文请求跳过，不计零命中。
- `OPENALEX_API_KEY` → 线上 OpenAlex 全文存档状态 `not_configured`；OpenAlex 公共元数据仍可正常使用。
- `SEMANTIC_SCHOLAR_API_KEY` → Semantic Scholar 匿名可用但易 429，429 单独计入 `rate_limit_count`。

## 三、Database / Redis 核验

- 线上 PostgreSQL 连接正常，`0005_phase8` 新表 `source_metric_events` 已实际写入数据；2026-12-21 线上重新拉取 `/api/sources/status`（约 19:00 CST）显示：
  - `metrics_persistence.source = "postgresql:source_metric_events"`
  - `persistent_fulltext_sources = 14`，`persistent_metadata_sources = 13`
  - `discovery_store.source_metric_events = 126`
  - `discovery_store.paper_fulltext_sources = 55`、`paper_versions = 32`、`fulltext_verification_records = 39`、`repository_sources = 16`
- Redis 连接由应用启动配置保留（缓存键升级为 `search:multi:v3`、`sources:status:v5`、`search:doi:v3`）；Redis 不可用时仍按既有降级策略回退外部 API/数据库，不会阻断检索。
- 迁移前备份包含原有 45 张表；迁移只新增表和列，未删除或清空原有用户、收藏、笔记、共享库数据。

## 四、线上真实 API 与浏览器验收

线上证据文件（与本地测试分开保存）：

- `phase8_online_sources_status.json`（首次部署后来源诊断，迁移后初始状态）
- `phase8_online_sources_status_after.json`（真实检索后的持久化指标状态）
- `phase8_online_results.json`（5 篇分层样本真实 DOI 全文发现）
- `phase8_online_multi_results.json`（标题/关键词+筛选排序/作者/ORCID/ISSN/高级检索）
- `phase8_online_identity_discovery.json`（非 DOI 标题 → 匹配 DOI → 复用全文发现）
- `phase8_online_pdf_verify.json`（线上真实 PDF 深度验证证据）
- `phase8_online_ui_results.json`、`phase8_local_ui_results.json`（Playwright 11 项检查）
- `phase8_evidence/`（本地/线上截图）

关键结果（详见 `phase8_test_report.md`）：

- `.tools/phase8_online_verify.py` 线上真实检查 **16/16 通过**。
- `tests/phase8_ui_check.py` 本地与线上 Playwright 均 **11/11 通过**，浏览器控制台/页面错误 0。
- 线上来源诊断确认 OpenAIRE、Semantic Scholar、HAL、Zenodo、Figshare、CORE、OpenAlex 全文存档全部存在独立诊断字段；CORE/OpenAlex 全文存档明确 `not_configured`，Semantic Scholar 元数据真实记录 429 限流，未把未执行来源显示为正常。
- 线上 5 篇分层真实样本：5/5 HTTP 200 且返回元数据；部分样本找到已验证 PDF，部分如实显示仅来源页面或无免费全文（未伪造下载状态）。

## 五、已知部署限制与回滚

1. 线上 200 篇全量真实 API 测试未执行：线上限流 20 次/分钟/IP，完整 200 篇真实 API 基准在本地运行并在报告中单独标注；线上按分层样本、五种检索方式、筛选排序、非 DOI 全文发现、PDF 验证和 Playwright 浏览器验收执行。
2. 文档/报告提交位于功能提交 `2fab7ff` 之后；应用代码与功能部署 `2fab7ff` 一致，文档提交仅包含报告与测试证据文件。最终文档提交推送后 Railway 会再次触发纯文档部署，可按同样方式核对最新 Deployment 状态。
3. 回滚：
   - 代码：重新部署 `951a463`（tag `backup-before-phase8`）或 Railway 历史成功部署 `e2621055-d7ed-40bc-8727-6d2b51685d80`；或 revert `2fab7ff` 与 `0b8335d`。
   - 数据库：`0005_phase8` 为增量迁移，可执行 `alembic downgrade 0004_phase7` 仅移除新增表/列；灾难恢复使用 `data/backups/production_pre_phase8_20261221-104608.json.gz`（已校验 SHA-256）。
   - 环境变量未新增任何 Key，无需清理凭证配置。