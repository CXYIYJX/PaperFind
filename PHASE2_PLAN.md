# PaperFind 第二阶段开发计划：高级检索与检索结果系统

## 约束

- 不重写现有 FastAPI 项目和前端单页检索功能。
- 保留 `/api/search`、`/api/search/multi`、`/api/pdf/view`、`/api/pdf/download`、`/api/stats` 兼容。
- 所有筛选、条件、排序、二次检索都由真实后端执行；前端不使用假数据。
- 外部数据源候选数量有限，结果页必须明确说明“不是全球数据库全部命中数”。
- 来源未配置或跳过时不得统计为零命中。

## 模块拆分

1. **元数据扩展**（`records.py`、`openalex.py`、`crossref.py`、`pubmed.py`、`arxiv.py`）
   - 增加被引次数及来源、文献类型、语言、学科、作者单位、第一作者、通讯作者字段。
2. **高级检索服务**（新增 `advanced_search.py`）
   - 解析字段条件、AND/OR/NOT、精确/包含/模糊匹配。
   - 查询 Crossref、OpenAlex、PubMed、arXiv，本地合并去重并真实执行筛选。
   - 支持年份、作者、期刊、机构、学科、文献类型、语言、OA、PDF 可用性过滤。
   - 支持相关度/年份/被引次数排序、分页、二次检索、精确/高相似度/关键词匹配分类。
   - PDF 可用性筛选只对有限候选做真实 `check_pdf` 检查并报告覆盖限制。
   - 输出逐来源诊断（启用/配置/响应/命中/耗时/错误/跳过原因）。
3. **API 接口**（`schemas.py`、`routers/api.py`、`dependencies.py`）
   - `POST /api/search/advanced`
   - `GET /api/sources/status`
   - 旧接口保持兼容，多方式检索补充匹配类型与覆盖说明。
4. **前端**
   - `base.html` 增加顶部导航（可用页面可点击，后续阶段页面明确标识，不伪装功能）。
   - 新增独立高级检索页 `/advanced`：动态条件、筛选侧栏、二次检索、排序、分页、每页数量、批量选择与 BibTeX/RIS/GB/T 7714 导出。
   - 现有首页多方式结果卡片增加匹配类型和候选覆盖说明。
5. **测试与部署**
   - 本地白盒测试覆盖单条件、AND/OR/NOT、年份/作者/期刊/类型/OA/PDF 筛选、排序、分页、二次检索、来源诊断。
   - 线上真实 API + Playwright 测试高级检索页面。
   - 分别保存线上与本地测试结果。
   - 提交并推送 GitHub，Railway 自动部署后线上验收。