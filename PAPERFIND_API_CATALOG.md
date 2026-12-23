# PaperFind API 接口目录（第八阶段封版）

- 来源：`app/main.py` 路由挂载 + `app/routers/*.py` 实际装饰器（共 103 个 API/健康检查端点（102 个 /api 端点 + /health）和 21 个页面路由（合计 124 条路由））。
- 所有 `/api/*` 接口由 FastAPI 提供；鉴权基于登录会话 Cookie + 后端 RBAC 权限检查，前端隐藏按钮不作为权限依据。
- 入站限流为进程内滑动窗口（单 uvicorn worker）：搜索类默认 20/min、PDF 类 30/min、认证类 10/min、文献库类 120/min、AI 类 20/min（可由环境变量覆盖）。
- 响应错误统一为 `{"error":{"code","message","details?"}}`；PDF 错误页面仅在 `/api/pdf/*` 且请求接受 HTML 时返回 HTML。

## 1. 检索与全文发现（`app/routers/api.py`，prefix `/api`）

| 方法 | 路径 | 说明 / 鉴权 |
|---|---|---|
| GET | `/api/search` | DOI 单篇元数据 + 多来源全文发现 + PDF 验证 + 获取助手；公开，search 限流；DOI 结果缓存 `search:doi:v11` |
| POST | `/api/fulltext/check` | 按需重新检查单篇论文全文/PDF（A–E 状态）；公开，pdf/search 限流检查 |
| POST | `/api/search/advanced` | 多条件 AND/OR/NOT 高级检索、筛选、排序、分页、逐来源诊断；公开，search 限流 |
| GET | `/api/sources/status` | 来源状态与 30 天诊断/排行榜/API Key 配置布尔值/机构库注册表；公开，缓存 `sources:status:v13` |
| GET | `/api/authors/search` | 作者姓名/ORCID/机构/领域检索（OpenAlex + ORCID）；公开，search 限流 |
| GET | `/api/authors/{author_id:path}` | 作者详情（OpenAlex ID/ORCID）；公开，search 限流 |
| GET | `/api/citations/paper` | 引文网络/参考文献/被引论文/相似论文/趋势；公开，search 限流 |
| GET | `/api/search/multi` | 综合检索：title/keywords/author/pmid/arxiv/orcid/issn；聚合 Crossref/OpenAlex/PubMed/arXiv/Semantic Scholar/OpenAIRE/Europe PMC/DOAJ/CORE；公开，search 限流，缓存 `search:multi:v11` |
| GET | `/api/pdf/view` | 使用 HMAC 签名 token 代理在线预览已验证 PDF（Range/流式）；公开 token 校验，pdf 限流 |
| GET | `/api/pdf/download` | 使用 HMAC 签名 token 代理下载已验证 PDF；公开 token 校验，pdf 限流 |
| GET | `/api/stats` | 检索统计摘要（来源命中/失败等）；公开 |
| POST | `/api/pdf/verify` | PDF 深度验证：HTTP/Content-Type/%PDF-/EOF/结构/危险动作/身份/内容类型/许可证状态；公开，pdf 限流 |
| POST | `/api/fulltext/discover` | 非 DOI 全文身份发现（标题+作者+年份匹配 DOI 后多来源发现）；公开，search 限流 |
| GET | `/api/fulltext/stored/{doi:path}` | 读取已持久化的全文发现快照；公开 |
| GET | `/api/fulltext/discovery/{doi:path}` | 查询 DOI 全文发现缓存/存储结果；公开 |
| GET | `/api/repository/sources` | 机构知识库来源注册表与可访问状态；公开，search 限流 |

## 2. 第五阶段：阅读器、全文与 AI（`app/routers/phase5.py`，prefix `/api`）

| 方法 | 路径 | 说明 / 鉴权 |
|---|---|---|
| GET | `/api/reader/bootstrap` | 阅读器初始化（论文元数据/来源/进度）；可选登录 |
| GET | `/api/reader/{paper_id}/progress` | 获取阅读进度；依赖登录/匿名可选 |
| POST | `/api/reader/{paper_id}/progress` | 保存阅读进度；需登录 |
| POST | `/api/papers/{paper_id}/fulltext/process` | 入队/触发 PDF 全文提取任务；需登录 |
| GET | `/api/papers/{paper_id}/fulltext/status` | 查询全文提取任务状态；需登录 |
| GET | `/api/papers/{paper_id}/fulltext` | 读取已提取的页面/章节/结构化全文；需登录 |
| GET | `/api/fulltext/jobs/{job_id}` | 查询单个全文提取任务；需登录 |
| GET | `/api/fulltext/status` | 全文队列/覆盖率状态；需登录 |
| GET | `/api/fulltext/search` | 全文检索（PostgreSQL tsvector + CJK fallback，支持元数据 scope 标注）；需登录 |
| GET | `/api/papers/{paper_id}/analysis` | 获取论文结构化解析/AI 总结；需登录 |
| POST | `/api/papers/{paper_id}/analysis` | 生成/刷新论文总结；需登录 |
| POST | `/api/ai/compare` | 2–6 篇论文对比；需登录，AI 限流 |
| POST | `/api/ai/qa` | 基于已提取全文片段的文献问答；需登录，AI 限流 |
| POST | `/api/ai/review` | 2–10 篇文献综述辅助；需登录，AI 限流 |

## 3. 第六阶段：认证、邀请码、用户、私有/共享文献、管理后台

### 认证 `/api/auth`（`auth.py`）
| 方法 | 路径 | 说明 / 鉴权 |
|---|---|---|
| POST | `/api/auth/register` | 邀请码注册（事务校验邀请码/过期/禁用/次数/邮箱/用户名；默认 user 角色）；认证限流 |
| POST | `/api/auth/login` | 登录（Argon2id 校验，HttpOnly 签名 Cookie 会话）；认证限流 |
| POST | `/api/auth/logout` | 退出登录；需登录 |
| GET | `/api/auth/me` | 当前用户信息与角色；需登录 |
| PATCH | `/api/auth/profile` | 修改个人资料；需登录 |
| POST | `/api/auth/password` | 修改密码；需登录 |

### 邀请码 `/api/invitations`（`invitations.py`）
| 方法 | 路径 | 说明 / 鉴权 |
|---|---|---|
| GET | `/api/invitations` | 邀请码列表；`admin:invitations:manage` |
| POST | `/api/invitations` | 创建/批量生成邀请码（有效期/max_uses/备注）；`admin:invitations:manage` |
| GET | `/api/invitations/{invitation_id}` | 邀请码详情；`admin:invitations:manage` |
| GET | `/api/invitations/{invitation_id}/usages` | 邀请码使用记录；`admin:invitations:manage` |
| PATCH | `/api/invitations/{invitation_id}` | 修改/禁用/撤销邀请码；`admin:invitations:manage` |
| DELETE | `/api/invitations/{invitation_id}` | 删除邀请码（受控）；`admin:invitations:manage` |

### 个人文献库 `/api/library`（`library.py`，需登录用户）
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/library/overview` | 收藏/分类/笔记/历史概览 |
| GET | `/api/library/shared-favorites` | 我收藏的共享文献 |
| GET | `/api/library/favorites` | 收藏列表 |
| GET | `/api/library/favorite-dois` | 已收藏 DOI 集合 |
| POST | `/api/library/favorites` | 新增/收藏论文 |
| PATCH | `/api/library/favorites/{favorite_id}` | 修改收藏（分类/阅读状态） |
| DELETE | `/api/library/favorites/{favorite_id}` | 删除收藏 |
| GET | `/api/library/collections` | 分类列表 |
| POST | `/api/library/collections` | 创建分类 |
| PATCH | `/api/library/collections/{collection_id}` | 修改分类 |
| DELETE | `/api/library/collections/{collection_id}` | 删除分类 |
| GET | `/api/library/notes` | 私人笔记列表 |
| POST | `/api/library/notes` | 新增私人笔记 |
| PATCH | `/api/library/notes/{note_id}` | 修改私人笔记 |
| DELETE | `/api/library/notes/{note_id}` | 删除私人笔记 |
| GET | `/api/library/history` | 检索历史 |
| DELETE | `/api/library/history` | 清空检索历史 |
| DELETE | `/api/library/history/{history_id}` | 删除单条历史 |
| POST | `/api/library/import` | 批量 DOI 导入（逐条结果） |
| GET | `/api/library/export` | BibTeX/RIS/JSON 导出 |

### 私有 PDF `/api/files`（`files.py`）
| 方法 | 路径 | 说明 / 鉴权 |
|---|---|---|
| GET | `/api/files` | 当前用户私有 PDF 列表；`library:manage` |
| POST | `/api/files/upload` | 上传私有 PDF（扩展名/MIME/PDF头/大小/SHA-256/危险检查）；`library:manage`，library 限流 |
| GET | `/api/files/{pdf_id}` | 私有 PDF 详情；所属用户鉴权 |
| GET | `/api/files/{pdf_id}/link` | 生成短期文件访问链接；所属用户鉴权 |
| PATCH | `/api/files/{pdf_id}` | 修改私有 PDF 元数据/笔记；所属用户鉴权 |
| DELETE | `/api/files/{pdf_id}` | 删除私有 PDF（检查共享关联避免误删）；所属用户鉴权 |
| GET | `/api/files/{pdf_id}/preview` | 私有 PDF 预览（每次校验登录与归属/token）；pdf 限流 |
| GET | `/api/files/{pdf_id}/download` | 私有 PDF 下载（每次校验登录与归属/token）；pdf 限流 |

### 共享文献库 `/api/shared-library`（`shared_library.py`）
| 方法 | 路径 | 说明 / 鉴权 |
|---|---|---|
| GET | `/api/shared-library` | 已审核通过共享文献列表；`shared:view` |
| POST | `/api/shared-library/requests` | 提交共享申请（来源/许可/版权确认）；`shared:upload_request` |
| GET | `/api/shared-library/requests` | 我的共享申请列表；`shared:view` |
| POST | `/api/shared-library/requests/{request_id}/withdraw` | 上传者撤回申请；申请归属校验 |
| POST | `/api/shared-library/requests/{request_id}/approve` | 审核通过；管理员审核权限 |
| POST | `/api/shared-library/requests/{request_id}/reject` | 审核驳回并记录原因；管理员审核权限 |
| GET | `/api/shared-library/requests/{request_id}/preview` | 申请预览（审核/归属权限校验）；pdf 限流 |
| POST | `/api/shared-library/{shared_paper_id}/withdraw` | 上传者撤回已共享文献；归属校验 |
| POST | `/api/shared-library/{shared_paper_id}/disable` | 管理员暂停共享；管理权限 |
| POST | `/api/shared-library/{shared_paper_id}/enable` | 管理员恢复共享；管理权限 |
| POST | `/api/shared-library/{shared_paper_id}/favorite` | 收藏共享文献；`shared:view` |
| DELETE | `/api/shared-library/{shared_paper_id}/favorite` | 取消收藏共享文献；`shared:view` |
| POST | `/api/shared-library/{shared_paper_id}/report` | 举报错误/版权问题；`shared:view` |
| GET | `/api/shared-library/{shared_paper_id}/preview` | 共享 PDF 预览（共享状态+权限校验）；pdf 限流 |
| GET | `/api/shared-library/{shared_paper_id}/download` | 共享 PDF 下载（download_allowed+权限校验）；pdf 限流 |

### 管理后台 `/api/admin`（`admin.py`，后端 `require_permission` RBAC）
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/overview` | 系统统计概览（`admin:stats:view`） |
| GET | `/api/admin/system-status` | 系统运行状态（`admin:system:status`） |
| GET | `/api/admin/settings` | 系统设置（`admin:access`） |
| PATCH | `/api/admin/settings` | 修改系统设置（`admin:system:settings`，超管） |
| GET | `/api/admin/users` | 用户列表 |
| POST | `/api/admin/users` | 创建用户 |
| PATCH | `/api/admin/users/{user_id}/status` | 启用/禁用用户（不能修改超管） |
| PATCH | `/api/admin/users/{user_id}/role` | 设置/撤销管理员（RBAC 限制） |
| DELETE | `/api/admin/users/{user_id}` | 删除用户（不能删除超管） |
| GET | `/api/admin/sharing/requests` | 共享申请列表 |
| GET | `/api/admin/sharing/requests/{request_id}/preview` | 审核预览申请文件 |
| GET | `/api/admin/sharing/papers` | 共享文献管理列表 |
| GET | `/api/admin/reports` | 举报列表 |
| POST | `/api/admin/reports/{report_id}/resolve` | 处理举报 |
| GET | `/api/admin/file-access-logs` | 文件访问日志 |
| GET | `/api/admin/audit-logs` | 管理员操作审计日志 |

### 系统 `/api/system`（`system.py`）
| 方法 | 路径 | 说明 / 鉴权 |
|---|---|---|
| GET | `/api/system/status` | 运行状态：环境、数据库连接/迁移版本、Redis 状态、全文队列、AI 模式；公开（不返回密钥原文） |

### 健康检查
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 返回 `{"status":"ok","service":"paperfind","version":"1.0.0"}`；Railway 健康检查 |

## 4. 页面路由（`app/routers/pages.py`）

`/`（首页）、`/login`、`/register`、`/profile`、`/advanced`、`/authors`、`/authors/{author_id:path}`、`/citations`、`/library`、`/shared-library`、`/admin`、`/admin/users`、`/admin/invitations`、`/admin/sharing`、`/admin/audit-logs`、`/reader/doi/{doi:path}`、`/reader/{paper_id}`、`/fulltext`、`/paper/{paper_id}/analysis`、`/ai`、`/sources`（共 21 个页面路由；`/static` 挂载静态资源）。

## 5. 说明 / 已知接口层债务

- `/api/stats`、`/api/system/status`、`/api/sources/status` 为公开诊断端点，暴露环境/迁移版本/缓存状态/来源统计等运行元数据，但不返回密钥原文；生产环境是否继续公开需按安全策略确认。
- `/api/pdf/verify`、`POST /api/fulltext/discover`、`/api/search*` 会触发外部网络请求，依赖入站滑动窗口限流与单实例部署假设；多实例部署前需改为共享限流（Redis）。
- 没有 `/docs`、`/redoc`、`/openapi.json`（`docs_url=None, redoc_url=None, openapi_url=None`）。
