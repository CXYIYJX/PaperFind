# PaperFind · 免费文献检索与开放获取平台

输入 DOI，查询论文元数据与开放获取状态，跨来源寻找**合法开放获取** PDF，并对每个候选链接做 PDF 可靠性检查。通过检查的全文支持在线预览与下载；找不到时明确说明原因，并给出出版社页面等正规获取入口。

> 仅检索公开的开放获取来源，不绕过付费墙、不规避登录或访问控制、不伪造下载链接。

## 线上访问

当前线上地址：<https://paperfind-production.up.railway.app>

线上部署在 Railway 免费计划（Dockerfile 构建、8080 端口、健康检查 `/health`）。

## 核心功能

- 多种检索方式：支持 DOI、论文标题（完整/部分匹配）、多个关键词、作者姓名、PMID、arXiv ID（支持 `1706.03762`、`arXiv:1706.03762` 与 arxiv.org 链接）。
- 高级检索页面 `/advanced`：支持动态多个检索条件（主题、篇名、关键词、作者、第一作者、通讯作者、作者单位、摘要、期刊名称、DOI），条件支持 AND / OR / NOT 与包含/精确/模糊匹配；支持年份、作者、期刊、机构、学科、文献类型、中英文、开放获取状态、可验证 PDF 筛选；支持相关度/发表时间/被引次数排序、分页、每页数量选择、二次检索、批量选择与 BibTeX / RIS / GB/T 7714 导出。
- 来源与覆盖透明：高级检索响应返回逐来源诊断（启用、配置、响应状态、抓取/命中数量、耗时、错误、跳过原因）；候选总数明确标注为有限候选集结果，不是全球数据库全部命中数。被跳过来源命中为 null，不计为零命中。
- DOI 单篇检索：支持裸 DOI、`doi:` 前缀与 `https://doi.org/...` 链接。
- 元数据聚合：Crossref + OpenAlex 交叉补全标题、作者、期刊、年份、卷期页码、摘要、出版商。
- 医学文献检索：接入 NCBI PubMed E-utilities，支持 PMID 精确查询以及标题/关键词/作者检索中的医学文献补充。
- 多方式检索结果：Crossref、OpenAlex、NCBI PubMed、arXiv 合并去重（DOI/PMID/arXiv ID 优先，标题相似度需通过作者与年份兼容校验），按相关度排序并分页；每条结果展示标题、作者、期刊、年份、DOI/PMID/arXiv ID、摘要、数据来源、开放获取状态、免费 PDF 状态、PDF 来源与论文版本。
- 结果状态分级：区分 A 已找到免费 PDF、B 找到免费全文页面但暂未验证 PDF、C 有论文信息但暂未找到免费全文、D 未找到匹配论文、E 数据源请求失败暂时无法判断。
- 选中论文后：继续复用原有 DOI 检索流程，多来源寻找并验证合法开放获取 PDF。
- 多来源全文检索：OpenAlex OA 位置、Unpaywall、Europe PMC、PubMed Central、DOAJ、CORE、OpenAlex 全文存档（需 Key）、arXiv、bioRxiv / medRxiv；统一转换为 `RawLocation`，并发查询、超时隔离、缓存、去重与排序。
- 全文版本管理：区分出版社正式版、作者接受稿、预印本、其他公开版本，展示来源、许可、发布日期与验证状态。
- 科研通正规获取助手：无可用免费全文时自动生成包含标题、作者、期刊、年份、DOI 与出版商链接的求助文本，支持一键复制并跳转科研通官网；不爬取科研通数据。
- PDF 可靠性检查：检查 HTTP 状态、重定向链、`Content-Type`、`%PDF-` 文件头，识别登录/付费页、普通 HTML 与失效链接；仅有来源页面时尝试从公开落地页发现明确暴露的 PDF 直链。
- 在线预览与下载：通过 HMAC 签名令牌代理已验证 PDF，防止开放代理；OpenAlex API Key 仅在服务端按需附加，不会暴露给前端；非 PDF 内容不会进入下载。
- 检索统计：`data/stats.jsonl` 记录总检索次数、来源命中情况、各来源成功率/失败原因/耗时与失效链接数量，`GET /api/stats` 查看汇总。
- 健壮性：统一超时、重试、并发上限、缓存、入站限流、安全响应头与清晰的错误提示。

## 技术栈

Python 3.13 · FastAPI · Jinja2 · 原生 HTML / CSS / JavaScript · Crossref API · OpenAlex API · Unpaywall API · Europe PMC API · PubMed Central API · DOAJ API · CORE API · arXiv API · bioRxiv / medRxiv API · pytest

## 本地运行

```powershell
# 在 PaperFind 目录下
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 可选：准备本地环境变量
Copy-Item .env.example .env
# 编辑 .env，至少填写 UNPAYWALL_EMAIL（真实有效邮箱）

.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000>。

如果未设置 `UNPAYWALL_EMAIL`，应用仍可运行，但只会使用 OpenAlex 的开放获取数据，并在结果中显示提示。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

测试使用 `httpx.MockTransport` 模拟外部数据源与 PDF 站点，不依赖外部网络。

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `UNPAYWALL_EMAIL` | Unpaywall 必填的有效联系邮箱；只放环境变量，不写进代码或仓库 |
| `CROSSREF_MAILTO` / `OPENALEX_MAILTO` | 可选 polite pool 邮箱，默认复用 `UNPAYWALL_EMAIL` |
| `OPENALEX_API_KEY` | 可选；配置后启用 OpenAlex 全文存档（PDF / TEI XML）按需下载与验证；未配置时跳过该来源 |
| `CORE_API_KEY` | 可选；配置后启用 CORE 来源；未配置时跳过该来源 |
| `SOURCE_CACHE_TTL_SECONDS` / `PDF_CHECK_CACHE_TTL_SECONDS` | 来源结果与 PDF 检查缓存秒数，默认 300 |
| `APP_SECRET_KEY` | 签名 PDF 预览/下载链接的密钥；生产环境务必设置 |
| `REQUEST_TIMEOUT_SECONDS` | 一般上游请求超时，默认 10 秒 |
| `PDF_CHECK_TIMEOUT_SECONDS` | PDF 检查/流式连接超时，默认 8 秒 |
| `UPSTREAM_MAX_RETRIES` | 上游 429/5xx/网络错误重试次数，默认 1 |
| `RATE_LIMIT_PER_MINUTE` / `PDF_RATE_LIMIT_PER_MINUTE` | 单 IP 每分钟检索/PDF 请求上限，默认 20 / 30 |
| `ENABLE_DNS_GUARD` | 是否阻止代理访问本机/私网地址，默认 true |
| `STATS_FILE` | 统计 JSONL 路径，默认 `data/stats.jsonl` |

## API

| 路径 | 说明 |
| --- | --- |
| `GET /` | 网站首页与检索界面（支持 `/?doi=...` 深链） |
| `GET /advanced` | 独立高级检索页面 |
| `GET /health` | 健康检查 |
| `GET /api/search?doi=...` | 检索论文信息与免费全文 |
| `GET /api/search/multi?mode=...&q=...&page=1&page_size=10` | 多方式检索：`title` / `keywords` / `author` / `pmid` / `arxiv`，返回分页结果列表与结果状态 |
| `POST /api/search/advanced` | 高级检索：动态条件 AND/OR/NOT、真实筛选、排序、分页、二次检索与来源诊断 |
| `GET /api/sources/status` | 数据源启用/配置/跳过原因与历史统计（跳过来源不计为零命中） |
| `GET /api/pdf/view?token=...` | 在线预览已验证 PDF（inline） |
| `GET /api/pdf/download?token=...&name=...` | 下载已验证 PDF（attachment） |
| `GET /api/stats` | 免费全文命中率统计汇总 |

错误响应统一为：

```json
{"error": {"code": "invalid_doi", "message": "中文错误提示"}}
```

## 目录结构

```text
PaperFind/
├─ app/
│  ├─ main.py                  # FastAPI 应用工厂、异常处理与安全响应头
│  ├─ config.py                # 环境变量配置
│  ├─ dependencies.py          # 服务装配
│  ├─ errors.py                # 统一业务错误
│  ├─ schemas.py               # API 数据结构
│  ├─ security.py              # PDF 访问令牌签名与校验
│  ├─ routers/
│  │  ├─ pages.py              # 首页
│  │  └─ api.py                # 检索、PDF 预览/下载、统计接口
│  ├─ services/
│  │  ├─ doi.py                # DOI 清洗与校验
│  │  ├─ http_client.py        # 统一超时、重试、并发限制
│  │  ├─ crossref.py           # Crossref 元数据
│  │  ├─ openalex.py           # OpenAlex 元数据与 OA 信息
│  │  ├─ unpaywall.py          # Unpaywall 开放获取位置
│  │  ├─ pdf_service.py        # PDF 可靠性检查、落地页解析与流式校验
│  │  ├─ pubmed.py             # NCBI PubMed E-utilities（PMID / 医学文献）
│  │  ├─ arxiv.py              # arXiv 官方 API（arXiv ID / 标题 / 关键词 / 作者）
│  │  ├─ advanced_search.py    # 高级检索：布尔条件、筛选、排序、PDF 筛选、来源诊断
│  │  ├─ search_service.py     # DOI 单篇检索流程编排
│  │  ├─ multi_search.py       # 标题/关键词/作者/PMID/arXiv 多方式检索、合并去重、分页
│  │  ├─ stats.py              # 命中率统计
│  │  ├─ rate_limit.py         # 入站滑动窗口限流
│  │  ├─ urls.py / labels.py / records.py / clock.py
│  │  └─ fulltext/
│  │     ├─ base.py            # 统一全文来源协议
│  │     ├─ aggregator.py      # 汇总、去重、PDF 检查与排序
│  │     ├─ openalex_source.py
│  │     └─ unpaywall_source.py
│  ├─ templates/
│  │  ├─ base.html
│  │  └─ index.html
│  └─ static/
│     ├─ favicon.svg
│     ├─ css/style.css
│     └─ js/main.js
├─ tests/
├─ data/                       # 本地统计文件（不提交）
├─ .env.example
├─ .gitignore
├─ .python-version
├─ Dockerfile                  # Railway / 容器部署
├─ .dockerignore
├─ requirements.txt
├─ requirements-dev.txt
├─ render.yaml                 # Render 蓝图（备用，需绑卡时未启用）
└─ README.md
```

## 部署到 Railway（当前线上方案）

1. 将代码推送到 GitHub 仓库（`.env`、`.venv`、`data/*.jsonl` 已被忽略）。
2. 在 Railway 新建项目并连接 GitHub 仓库 `CXYIYJX/PaperFind`，分支 `main`。
3. Builder 选择 Dockerfile，Build Command 留空或保持 `pip install -r requirements.txt`，Start Command 设为 `uvicorn app.main:app --host 0.0.0.0 --port 8080`。
4. 在 Variables 中配置 `UNPAYWALL_EMAIL`（真实有效邮箱）、`APP_SECRET_KEY`（随机长字符串）、`APP_ENV=production`、`RATE_LIMIT_PER_MINUTE=20`、`PDF_RATE_LIMIT_PER_MINUTE=30`、`ENABLE_DNS_GUARD=true`。
5. Public Networking 生成域名后，把 Target port 设为 `8080`；Healthcheck Path 设为 `/health`。
6. 部署完成后访问 `/health` 确认，再用测试 DOI 做线上验收。

> Railway 免费计划：无需绑卡，每月含 $5 使用额度；服务闲置 5–10 分钟后会休眠，下一次请求会自动唤醒（首次访问可能慢一些）。免费实例的文件系统是临时的，`data/stats.jsonl` 可能在重启或重新部署后重置。

## 部署到 Render（备用）

1. 将代码推送到 GitHub 仓库（`.env`、`.venv`、`data/*.jsonl` 已被忽略）。
2. Render 新建 Web Service 并关联该仓库，或使用仓库中的 `render.yaml` 创建 Blueprint。
3. Build Command：`pip install -r requirements.txt`
4. Start Command：`uvicorn app.main:app --host 0.0.0.0 --port $PORT`
5. 在 Environment Variables 中配置 `UNPAYWALL_EMAIL`（真实有效邮箱）、`APP_SECRET_KEY`（随机长字符串），建议设置 `APP_ENV=production` 与 `PYTHON_VERSION=3.13.17`。
6. 部署完成后访问 `/health` 确认，再用测试 DOI 做线上验收。

> Render 免费实例的文件系统是临时的，`data/stats.jsonl` 可能在重启或重新部署后重置；本地和单次运行期间统计有效，长期持久化可在后续接入数据库或持久磁盘。

## 合法与合规说明

- 只读取公开的开放获取元数据与 PDF 链接，不绕过出版社付费墙或访问控制。
- 预览/下载接口只代理经签名令牌确认、且通过 PDF 校验的公开链接。
- 预览和下载前会再次检查链接；如来源链接失效，会返回明确的错误说明。