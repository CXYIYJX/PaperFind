# PaperFind 技术债务与风险清单（第八阶段封版）

- 生成时间：2026-12-22（归档检查）
- 范围：只记录问题与风险，不修改业务代码、不修改线上部署、不产生费用；待用户确认后再处理。

## P1 — 需要优先关注的部署/安全/一致性问题

| 编号 | 问题 | 证据 | 影响 | 建议（待确认后执行） |
|---|---|---|---|---|
| TD-01 | **Railway 部署 ID 与用户提供基准不一致（文档提交触发自动部署）** | 当前最新部署 `aaa1242c-8056-49f3-bc50-6267794ce432`，状态 `SUCCESS`，commit `05cd5ca`；基准部署 `f8262fd1-6c5b-47de-a2ea-8224c13f30c5`（`faa05d5`）状态 `REMOVED`。`git diff faa05d5..05cd5ca` 仅新增 `phase8_round4_final_summary.md`，业务目录无差异 | 验收若按 Deployment ID 核对会判不一致；自动部署文档提交会持续产生新部署 | 不自动回滚；后续可在 Railway 设置路径过滤或仅部署业务提交；如严格需要 `f8262fd1`，需用户确认后重部署 `faa05d5`（业务代码相同） |
| TD-02 | **公开诊断端点暴露运行元数据** | `/api/system/status` 公开返回环境、DB 连接/迁移版本、Redis 状态、全文 worker、AI 模式；`/api/stats` 公开检索统计；`/api/sources/status` 公开来源/Key 配置布尔值/机构库诊断 | 信息收集面：攻击者可获知依赖版本、内部组件状态；不返回密钥原文 | 评估是否改为管理员鉴权或脱敏；保留 `/health` 最小健康检查 |
| TD-03 | **SSRF 防护存在 DNS TOCTOU 窗口** | `pdf_service.ensure_public_url` 先解析 DNS 检查公网 IP，随后 httpx 再次解析/连接；未固定解析 IP；重定向每跳会复验 | 理论上可通过 DNS rebinding 绕过私网限制（概率/利用门槛较高） | 使用固定解析 IP 的连接/自定义 transport，或出站代理白名单；限制可访问端口/协议 |
| TD-04 | **无 CI/CD、依赖/密钥扫描与覆盖率门槛** | 仓库无 `.github/workflows`；`pytest` 手动运行；`README.md` 仍写旧测试数 `149 passed`（当前 `208 passed`） | 回归依赖人工，文档与测试结果可能漂移 | 增加 CI：pytest、密钥扫描（gitleaks）、依赖审计；更新 README 测试数字与阶段说明 |
| TD-05 | **速率限制/来源节流/缓存降级均为单进程内存状态** | `rate_limit.py`、`source_throttle.py` 进程内；`app` 默认单 uvicorn worker；`scripts/start.py` 未使用 `--workers` | 多实例/重启后限流与冷却失效，可能放大上游 429；单实例故障无高可用 | 多实例前将限流/冷却迁移到 Redis；明确单实例运行假设与告警 |
| TD-06 | **上游来源不稳定与 Key 未配置** | `CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 未配置；Semantic Scholar 匿名 429；HAL/Zenodo/机构库会超时/403/405；封版关键词前10仅 90/200（45%） | 免费全文与关键词召回仍有明显天花板；来源状态随时间波动 | 由用户决定是否申请免费 Key（未配置不产生费用）；继续优化合法来源/缓存/降级，不改严标准 |

## P2 — 数据/功能/测试债务

| 编号 | 问题 | 证据/说明 |
|---|---|---|
| TD-07 | **测试集与真实网络强相关，结果有时效性** | 封版 70/200；7 篇主测丢失中 3 篇单链可恢复、3 篇 unverified、1 篇 unavailable；R3-014 历史 520 本次恢复；不能把单次线上结果当永久保证 |
| TD-08 | **pytest 主体使用 MockTransport，不覆盖真实上游** | `tests` 无真实外网；真实 200 篇脚本 `.tools/phase8_*.py` 被 `.gitignore` 排除、未入库，复现依赖本地环境；本次 208 passed 来自本地 mock 回归 + 云主机真实 API 回归分开记录 |
| TD-09 | **任务书数字与原始记录不一致需留痕** | 任务书称丢失 7 篇中“6 篇单独复核可恢复”；实际 `phase8_round4_final_lost7_recheck.json` 仅 3 篇 verified，3 篇 unverified，1 篇 unavailable；本次不修改原始记录，已在封版文档与 checklist 标明 |
| TD-10 | **README / 历史报告数量漂移** | README 写 149 passed；阶段历史文件多版本并存（phase4/5/6/7/8/round2/3/4/final），读者需辨明最终封版文件 |
| TD-11 | **仓库工作区存在未跟踪历史审计/中间文件** | `git status` 有大量 untracked：`audit_evidence/`、`phase4_audit_*`、`phase7_final_*`、`phase8_round4_*audit*`、`*.partial.json`、`tests/phase4_audit*.py` 等；未纳入本次稳定标签，未删除；长期增加仓库清理成本 |
| TD-12 | **PDF 私有存储使用 PostgreSQL `pdf_blobs` 字节内容** | `pdf_blobs.content` 存 PostgreSQL；支持 SHA-256 去重与私有鉴权，但数据库备份体积/恢复时间较大；非独立对象存储；迁移/备份需评估 |
| TD-13 | **前端无构建工具、`main.js` 单文件较大** | `app/static/js/main.js` 约 113KB，原生 JS 多页面共享；可维护性/缓存粒度受限，无 JS 单元测试（仅 `node --check` 语法检查） |
| TD-14 | **API 文档手工维护，OpenAPI 禁用** | `main.py` 设置 `docs_url=None/redoc_url=None/openapi_url=None`；`PAPERFIND_API_CATALOG.md` 为人工目录，接口变更需同步更新 |
| TD-15 | **无 OCR 实现，扫描版 PDF 仅标记 `needs_ocr`** | 第五阶段队列/全文检索对无文本层 PDF 不提供 OCR；全文检索覆盖受限（文档中明确说明） |
| TD-16 | **历史测试辅助脚本/数据未全部版本化** | `.tools/` 被忽略；`.env` 本地文件存在但未跟踪（安全正确），同事/未来环境需要从 `.env.example` 重新配置；不要提交 `.env`/`.tools` |

## 费用与外部计费风险

- 当前线上配置：无 `CORE_API_KEY`/`OPENALEX_API_KEY`/`SEMANTIC_SCHOLAR_API_KEY`，无 `AI_API_KEY`（抽取式回退）；代码不会自动购买额度，未发现自动产生付费 API 调用的配置或代码。
- 潜在计费点（只有用户配置 Key 后才可能触发）：
  1. `OPENALEX_API_KEY`：OpenAlex 内容下载/更高额度；官方免费账户每日约 $1 额度，超出需用户确认，不自动付费。
  2. `AI_API_KEY`：OpenAI 兼容 Chat Completions 调用，当前未配置；配置后按实际 token 计费，受 AI 限流（20/min）约束。
  3. Railway：当前部署元数据显示 `plan: trial`；未购买额外服务/插件；免费计划资源/休眠策略可能影响可用性。
- 出站公开 API（Crossref/OpenAlex 元数据、PubMed、arXiv、Europe PMC、DOAJ、Semantic Scholar 匿名、HAL、Zenodo、Figshare、OSF、OpenAIRE、Unpaywall）当前为公开/无需付费接口，但需遵守各自限流与条款。

## 安全与费用检查结论（本次已执行）

- **硬编码密钥**：扫描 550 个 Git 跟踪文件，未发现真实 Key/私钥/带密码连接串；唯一命中为 `tests/test_fulltext_sources.py:324` 的测试用字符串 `secret-openalex-key`（测试桩，不是生产密钥）。`.env`、`.tools/`、`.tools/railway_token.txt` 未进入 Git 历史。
- **Git 历史**：扫描全部历史补丁，`sk-`/`AIza`/`ghp_`/私钥/带密码 DB/Redis 连接串匹配 0 条（排除测试占位值）。
- **调试接口**：`/docs`、`/redoc`、`/openapi.json` 已禁用；但 `/api/system/status`、`/api/stats`、`/api/sources/status` 公开暴露运行元数据（见 TD-02），无密钥原文。
- **SSRF**：存在 `clean_http_url` + `ensure_public_url` 私网/回环/DNS 校验和重定向复验，但存在 DNS rebinding 理论缺口（TD-03）；PDF/落地页抓取只允许 http(s)、限制重定向次数与 32 MiB 大小。
- **不必要高频请求/费用**：代码内置 20/min 搜索、30/min PDF、10/min 认证、120/min 库限流、缓存与来源节流；未发现死循环/无界重试；Semantic Scholar 有限重试+退避；未发现自动付费调用。
- **结论**：未发现已发生的密钥泄露或未授权付费；存在公开诊断信息暴露、DNS TOCTOU、多实例限流失效等需后续加固的风险，本次按纪律只记录不修改。
