# PaperFind 第六阶段「私人协作版」交付与测试报告

- 交付日期：2026-12-21（UTC+8）
- 线上地址：<https://paperfind-production.up.railway.app/>
- GitHub：<https://github.com/CXYIYJX/PaperFind>
- 开发基线：`5054e2b`（第五阶段完成版，标签/分支 `backup-before-phase6`）
- 功能代码提交：`07aaaff` → `df8fe6e` → `12f48e3` → `62127f2` → `4d79b35`（当前功能 HEAD `4d79b35798c3ed73336e56614c21777777d43272`）
- 线上部署版本：`4d79b35`，Railway deployment `a92cce91-9cfd-4fa3-8ffc-6c420e5c9171`（SUCCESS）
- 数据库迁移版本：`0003_phase6`（PostgreSQL）
- 初始超级管理员：`paperfind-admin@example.com` / 用户名 `paperfind_admin`；强随机密码仅保存在本地 `.tools/phase6_admin_credentials.json`（已 `.gitignore`，未写入仓库、日志或本报告），Railway Variables 中保存 `BOOTSTRAP_SUPER_ADMIN_*`。**建议首次登录后通过 `/profile` 修改密码。**

---

## 一、本阶段完成范围

在不重写既有 FastAPI 项目、不删除前三至五阶段功能的前提下，增量完成：

1. 邀请码注册、邀请码管理（创建、批量、有效期、次数上限、单次/多次、禁用、撤销、使用记录）。
2. RBAC 多角色权限：`super_admin`、`admin`、`user`，统一后端 `require_permission` 校验并记录权限拒绝审计。
3. 多管理员后台：系统概览、用户管理（禁用/角色/删除/超管直接创建普通用户）、邀请码管理、共享审核、共享文献管理、举报处理、操作审计、文件访问日志、系统级设置。
4. 个人私有 PDF：上传到 PostgreSQL `pdf_blobs`（SHA-256 内容寻址），仅本人可预览/下载/修改/删除；管理员默认不可读取用户私人 PDF 与私人笔记。
5. 经审核的共享文献库：用户主动申请共享并填写来源/许可与版权确认，管理员审核通过后其他登录用户才能预览/下载（受 `download_allowed` 与全局下载开关约束），支持收藏、举报、撤回、暂停/恢复。
6. PDF 访问与上传安全：扩展名 + MIME + `%PDF-` 文件头 + `%%EOF` + 危险标记检测 + PyMuPDF 实际解析（拒绝加密/损坏/0 页）+ 大小限制 + SHA-256 去重；私有文件不落公开静态目录，不使用客户端文件名作为路径；短时 HMAC 文件 token，且每次访问仍校验登录 Cookie、资源当前归属和共享状态。
7. 前端导航与页面整合：共享文献库、个人中心、管理后台入口、登录/注册独立页面、我的 PDF/共享收藏标签；沿用 PaperFind 品牌与视觉风格。
8. 本地与线上真实测试（Playwright 浏览器 + httpx API + Railway 重启持久化验证 + 旧功能回归）。
9. 顺带修复第四阶段审计遗留的 `/advanced` 过时提示（“只检查前 20 条”）并移除未使用常量 `MAX_PDF_CHECKS`。

---

## 二、修改文件清单（相对基線 `5054e2b`）

### 后端与数据库

| 文件 | 说明 |
| --- | --- |
| `alembic/versions/0003_phase6_collaboration.py` | 新增：角色权限、邀请码、私有/共享 PDF、审计、举报、系统设置表及旧用户回填 |
| `app/database.py` | 新增角色/权限/邀请码/私有 PDF/共享文献/审核/日志/举报/设置等模型；`users.username` 与条件唯一索引 |
| `app/config.py` | 新增 `PRIVATE_PDF_MAX_BYTES`、`PRIVATE_FILE_TOKEN_TTL_SECONDS`、`BOOTSTRAP_SUPER_ADMIN_*` 配置 |
| `app/dependencies.py` / `app/main.py` / `app/security.py` / `app/errors.py` | 依赖注入新服务、启动引导超级管理员、文件签名器/短时 token、权限与业务错误映射 |
| `app/services/access_control.py` | 新增：角色、权限定义、RBAC 映射、权限检查 |
| `app/services/collaboration_store.py` | 新增：邀请码原子占用注册、用户管理、角色变更、审计日志、系统设置、直接创建普通用户 |
| `app/services/auth_service.py` | 注册改为邀请制事务；密码策略、个人资料/改密支持 |
| `app/services/private_files.py` | 新增：私有 PDF 校验、blob 内容寻址存储、私有文件 CRUD、短时链接 token 校验 |
| `app/services/shared_library.py` | 新增：共享申请/审核/撤回/暂停/恢复/收藏/举报、共享内容读取鉴权、审核预览、访问日志 |
| `app/routers/auth.py` | 注册/登录/退出/当前用户/个人资料/修改密码适配邀请制与 RBAC |
| `app/routers/invitations.py` | 新增：邀请码 CRUD、批量生成、使用记录、禁用/撤销 |
| `app/routers/admin.py` | 新增：后台概览、系统状态、设置、用户管理、共享审核、共享管理、举报、访问日志、审计日志 |
| `app/routers/files.py` | 新增：私有 PDF 上传/列表/详情/更新/删除/短时链接/预览/下载 |
| `app/routers/shared_library.py` | 新增：共享库列表、共享申请/审核/预览/下载/收藏/举报/暂停/恢复 |
| `app/routers/library.py` | 共享收藏列表、个人文献概览补充共享收藏 |
| `app/routers/common.py` | `require_permission`、请求元信息、限流公共封装 |
| `app/routers/pages.py` | 新增 `/login`、`/register`、`/profile`、`/shared-library`、`/admin*` 页面与权限服务端拦截 |
| `app/services/advanced_search.py` | 删除未使用 `MAX_PDF_CHECKS` 常量（后端早已无前 20 条限制） |
| `requirements.txt` | 新增 `python-multipart==0.0.20` |
| `.env.example` | 新增第六阶段环境变量示例（无真实密钥） |

### 前端

| 文件 | 说明 |
| --- | --- |
| `app/templates/base.html` | 导航加入共享文献库、个人中心、管理员可见的管理后台；账户区显示用户名/角色/登录/退出 |
| `app/templates/login.html`、`register.html`、`profile.html`、`shared_library.html`、`forbidden.html` | 新增页面/403 页面 |
| `app/templates/admin.html` | 新增管理后台页面 |
| `app/templates/library.html`、`library.js` | 登录/注册加入用户名与邀请码；新增“我的 PDF”“共享收藏”标签、上传与申请共享、私人笔记/阅读状态、共享状态管理 |
| `app/templates/advanced.html` | 将过时“只检查候选集前 20 条”提示改为全候选真实检查说明 |
| `app/static/js/phase6.js`、`phase6-auth.js`、`phase6-admin.js`、`phase6-profile.js`、`phase6-shared.js`、`phase6-library.js` | 新增第六阶段交互脚本 |
| `app/static/css/phase6.css` | 后台布局、卡片、上传表单、共享库、响应式与移动端样式 |

### 测试与文档

| 文件 | 说明 |
| --- | --- |
| `tests/helpers.py`、`tests/test_phase4.py`、`tests/test_phase5.py` | 注册 helper 改为邀请制；迁移版本预期更新为 `0003_phase6` |
| `tests/test_phase6.py` | 新增阶段 6 单元/接口测试（12 项）：RBAC、邀请码并发/过期/禁用、用户管理、审计、系统设置、私有 PDF、共享审核并发、访问日志、隔离、页面/导航 |
| `tests/phase6_ui_check.py` | 新增 Playwright 真实 Chrome 本地/线上通用 E2E 脚本（支持 `--base-url --credentials/--admin-email --prefix --output`） |
| `phase6_test_report.md` | 本报告 |
| `phase6_*.json`、`phase6_evidence/*.png` | 本地/线上证据（见下） |

---

## 三、数据库迁移与结构

迁移文件：`alembic/versions/0003_phase6_collaboration.py`；线上迁移由 `scripts/start.py` 在启动 Web 前自动执行 `alembic upgrade head`，当前 `GET /api/system/status` 返回 `migration_revision = 0003_phase6`。

| 表 | 用途 / 关键约束 |
| --- | --- |
| `roles`、`permissions`、`role_permissions` | 角色与权限定义；种子 `super_admin` / `admin` / `user` |
| `user_roles` | 用户-角色关联（唯一约束），支持多管理员；`authors.display_name` 等既有表未加姓名唯一约束 |
| `users`（扩展现有表） | 新增 `username` 与 `lower(username)` 唯一索引；旧用户回填 `user_<id>` 并赋予 `user` 角色；迁移可重复执行 |
| `invitations` | 邀请码元数据：`code_prefix`/`code_hash`（不存明文）、创建人、过期时间、最大次数、已用次数、状态、备注 |
| `invitation_usages` | 邀请码使用记录（用户、时间、IP/UA）；注册时用原子条件 `UPDATE` 抢占次数，防止并发超额 |
| `admin_audit_logs` | 管理员操作/拒绝审计：操作人、角色、动作、对象、结果、detail、IP/UA、时间；不记录密码/Cookie/Token |
| `system_settings` | 系统级设置键值：`site_notice`、`shared_library_enabled`、`shared_upload_enabled`、`shared_download_enabled` |
| `pdf_blobs` | 私有/共享 PDF 原始字节（PostgreSQL `LargeBinary`），`storage_key`/`sha256` 内容寻址，不写公开静态目录 |
| `user_pdfs` | 用户私人 PDF 元数据（标题、DOI、作者、年份、来源、许可、版本、阅读状态、私人笔记、`sha256`、blob 关联） |
| `sharing_requests` | 共享申请：`pending/approved/rejected/withdrawn`，来源、许可、版本、版权确认、审核人/时间 |
| `shared_papers` / `shared_paper_files` | 审核通过后的共享文献及文件记录；状态 `approved/withdrawn/disabled`，可下载标记、来源/许可/版本 |
| `sharing_reviews` | 每次审核记录（通过/驳回、审核人、备注、时间） |
| `file_access_logs` | 文件预览/下载/审核预览访问日志（用户、文件类型/ID、动作、结果、时间） |
| `user_reports` | 共享文献举报（原因、说明、举报人、状态、处理人/备注） |
| `user_shared_favorites` | 用户对共享文献的收藏，个人隔离 |

已有 `users / papers / user_favorites / user_notes / user_collections / search_history` 等第四阶段表全部保留；生产库迁移前已做全量逻辑备份。

---

## 四、用户角色与权限

| 角色 | 权限范围 | 明确限制 |
| --- | --- | --- |
| `super_admin` 超级管理员 | 全部权限：后台、用户查看/创建普通用户/禁用/角色/删除、邀请码、共享审核/管理、举报、审计、系统状态、系统设置 | 只能通过环境变量在无超管时引导创建；不能经 API 授予 `super_admin`；不能修改/禁用/删除自己或其他超管 |
| `admin` 管理员 | 查看用户列表、禁用普通用户、创建/管理邀请码、审核共享申请、暂停/恢复共享文献、处理举报、查看审计/文件访问日志、基本统计、读取系统设置 | 不能改超管/其他 admin、不能改角色/删用户、不能直接创建用户、不能修改系统级设置；**不能默认读取用户私人 PDF 或私人笔记**（仅审核待审核共享 PDF 时有授权预览并记录日志） |
| `user` 普通用户 | 通过邀请码注册、登录/退出、修改资料/密码、收藏/分类/笔记/检索历史、上传自己有权使用的 PDF、申请共享、浏览/收藏/举报已审核共享文献、按共享权限预览/下载 | 不能访问管理后台、不能管理邀请码/用户/系统、不能读取他人私人 PDF/笔记、不能把他人 PDF 转入共享库 |

RBAC 在 `app/services/access_control.py` 定义，后端通过 `require_permission` 强制校验；前端隐藏入口仅作体验辅助。权限拒绝会写入 `admin_audit_logs`（`permission.denied`）。

---

## 五、邀请码使用说明

1. 管理员/超级管理员在 `/admin/invitations` 生成邀请码：填写数量（1–50）、使用次数上限（1–1000）、有效天数/备注，可批量生成。
2. 邀请码仅创建响应中返回一次明文（格式 `PF-XXXX-XXXX-XXXX`），数据库仅存 SHA-256 与脱敏前缀；列表显示脱敏值。
3. 新用户在 `/register`（或 `/library` 登录区域切换注册）填写用户名、邮箱、密码、邀请码；注册成功后默认获得 `user` 角色。
4. 后端事务内校验：邀请码存在、未禁用/未撤销、未过期、未达使用上限、邮箱未重复、用户名未重复；使用原子条件更新 `used_count < max_uses` 占用次数，防止多人同时注册超额。
5. 支持查看使用记录（`GET /api/invitations/{id}/usages`）、禁用（`PATCH`）、撤销未使用邀请码（`DELETE`）。

---

## 六、共享文献审核流程

1. **上传**：普通用户登录后在 `/library` → “我的 PDF”上传自己有权使用的 PDF（或通过 `POST /api/files/upload`），默认仅本人可见，可填写私人笔记/阅读状态。
2. **申请共享**：用户主动勾选申请共享、确认版权声明、填写来源与许可信息（拒绝“unknown/不明/未授权/All rights reserved/禁止传播/盗版”等；要求含 CC/公共领域/作者授权/机构/开放获取/预印本等允许依据；长度限制来源 ≤1000、许可 ≤500）。
3. **待审核**：生成 `sharing_requests.status = pending`；审核前普通用户不可在共享库看到。
4. **审核**：管理员在 `/admin/sharing` 查看申请并点击“审核预览 PDF”（`GET /api/shared-library/requests/{id}/preview` 或管理端入口，记录文件访问日志），填写审核备注后通过/驳回；通过时再次校验版权/来源/许可；通过后创建 `shared_papers`（`approved`）并记录审核人/时间/下载权限。
5. **访问**：仅登录用户且 `shared_library_enabled` 为真时可在 `/shared-library` 看到 `approved` 共享文献；预览/下载链接为 900 秒短时 HMAC token，且每次访问重新校验登录 Cookie、当前用户、共享状态；`download_allowed=false` 时预览 200、下载 403。
6. **撤回/暂停/恢复/举报**：上传者可撤回共享（`POST /api/shared-library/{id}/withdraw`）；管理员可暂停/恢复（`disable`/`enable`）；用户可举报；管理员处理举报并可同时暂停该文献。暂停/撤回后旧签名链接立即 404，普通用户无法继续访问。
7. **版权原则**：个人上传不等于获得公开传播授权；审核不通过、驳回、撤回、暂停的文件不会出现在共享文献库；不抓取盗版镜像/受限文件，不绕过付费墙或登录控制。

---

## 七、PDF 存储与安全说明

- 私有 PDF 存储在 PostgreSQL `pdf_blobs.content`（内容寻址，SHA-256），不写入公开静态目录；数据库不保存用户本地路径，不使用客户端文件名作为磁盘路径。
- 上传校验：必须 `.pdf` 扩展名且 MIME 为 `application/pdf`/`application/x-pdf`；`%PDF-` 文件头；尾部 `%%EOF`；大小 ≤ `PRIVATE_PDF_MAX_BYTES`（默认 20 MiB）；拒绝含 `/JavaScript`、`/JS`、`/Launch`、`/EmbeddedFile`、`/OpenAction` 等危险标记；PyMuPDF 实际解析且拒绝加密/损坏/0 页。
- 重复文件：同一用户相同 SHA-256 返回 409；不同用户可引用同一内容 blob 但保持独立记录；删除只清理无引用 blob。
- 文件访问：`GET /api/files/{id}/preview|download` 必须登录 Cookie，校验资源归属；`GET /api/shared-library/{id}/preview|download` 必须登录且共享状态 `approved`，并校验下载权限。支持 `token` 短时授权（默认 900 秒，HMAC-SHA256 绑定 file_type/file_id/user_id/action），token 被复制到其他用户/动作/文件或过期均拒绝。管理员无默认读取用户私人 PDF/笔记权限（本地/线上测试均验证超管访问普通用户私有 PDF 元数据返回 404，仅审核待审核申请预览受权并可审计）。
- 访问日志：`file_access_logs` 记录预览/下载/审核预览行为；`admin_audit_logs` 记录审核、暂停、撤回、举报处理、用户/角色/邀请码/设置操作及权限拒绝，不记录密码、Cookie、Token。

---

## 八、新增 API 清单

> 所有管理类 API 均在服务端 `require_permission` 校验；以下路径均为实际路由。

### 认证与个人资料（扩展现有）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/auth/register` | 邀请码注册（`email`、`username`、`password`、`invitation_code`、`display_name`） |
| `PATCH` | `/api/auth/profile` | 修改用户名/昵称（`display_name` 等） |
| `POST` | `/api/auth/password` | 修改密码（校验当前密码，新密码≥8 位） |
| `GET` | `/api/auth/me` | 当前用户信息（含角色/用户名） |

### 邀请码

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` / `GET` | `/api/invitations` | 创建/批量生成邀请码、列表（需 `admin:invitations:manage`） |
| `GET` | `/api/invitations/{id}`、`/api/invitations/{id}/usages` | 详情与使用记录 |
| `PATCH` | `/api/invitations/{id}` | 禁用/启用邀请码 |
| `DELETE` | `/api/invitations/{id}` | 撤销邀请码 |

### 私有 PDF

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/files/upload` | multipart 上传 PDF（需登录 + `library:manage`） |
| `GET` | `/api/files` | 当前用户私有 PDF 列表 |
| `GET` / `PATCH` / `DELETE` | `/api/files/{id}` | 详情 / 更新元数据、私人笔记、阅读状态 / 删除（仅本人） |
| `GET` | `/api/files/{id}/link` | 生成短时预览/下载链接 |
| `GET` | `/api/files/{id}/preview`、`/api/files/{id}/download` | 私有 PDF 预览/下载（inline/attachment） |

### 共享文献库

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/shared-library` | 已审核通过共享文献列表（搜索/年份） |
| `POST` / `GET` | `/api/shared-library/requests` | 提交共享申请 / 查看本人申请（`scope=mine`）或管理员查看全部 |
| `POST` | `/api/shared-library/requests/{id}/withdraw` | 申请人撤回 |
| `POST` | `/api/shared-library/requests/{id}/approve`、`/reject` | 管理员审核通过（可设 `download_allowed`）/驳回（需备注） |
| `GET` | `/api/shared-library/requests/{id}/preview` | 管理员审核预览（需 `admin:sharing:review`） |
| `POST` | `/api/shared-library/{id}/withdraw`、`/disable`、`/enable` | 共享文献撤回/暂停/恢复 |
| `POST` / `DELETE` | `/api/shared-library/{id}/favorite` | 收藏/取消收藏共享文献 |
| `POST` | `/api/shared-library/{id}/report` | 举报共享文献 |
| `GET` | `/api/shared-library/{id}/preview`、`/download` | 共享 PDF 预览/下载（短时 token + 登录 + 当前共享权限校验） |
| `GET` | `/api/library/shared-favorites` | 当前用户共享收藏列表（仅 `approved`） |

### 管理后台

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/admin/overview` | 用户/邀请码/论文/存储/共享库统计（按角色过滤展示） |
| `GET` | `/api/admin/system-status` | 系统运行状态（DB/Redis/全文 worker/AI 模式，不含密码） |
| `GET` / `PATCH` | `/api/admin/settings` | 读取（管理员）/修改（仅超管）系统级开关与公告 |
| `GET` / `POST` | `/api/admin/users` | 用户列表（不返回私人笔记/PDF 内容）/ 超管直接创建普通用户（审计） |
| `PATCH` | `/api/admin/users/{id}/status` | 禁用/启用普通用户（admin 仅可操作普通用户） |
| `PATCH` | `/api/admin/users/{id}/role` | 设置/撤销管理员（仅超管） |
| `DELETE` | `/api/admin/users/{id}` | 删除普通用户（仅超管；拥有共享文献时阻止） |
| `GET` | `/api/admin/sharing/requests`、`/sharing/papers`、`/reports` | 共享申请、共享文献、举报列表 |
| `GET` | `/api/admin/sharing/requests/{id}/preview` | 审核预览（记录访问日志） |
| `POST` | `/api/admin/reports/{id}/resolve` | 处理举报（可同时暂停文献） |
| `GET` | `/api/admin/file-access-logs`、`/audit-logs` | 文件访问日志 / 管理员操作审计（分页） |

### 页面

`/login`、`/register`、`/profile`、`/shared-library`、`/admin`、`/admin/users`、`/admin/invitations`、`/admin/sharing`、`/admin/audit-logs`；原有 `/`、`/library`、`/advanced`、`/authors`、`/citations`、`/fulltext`、`/reader/*`、`/paper/*/analysis`、`/ai` 保留。

---

## 九、Railway 环境变量与部署

### 环境变量清单（只列名称，不包含任何真实密钥）

线上已有：`APP_ENV`、`APP_SECRET_KEY`、`DATABASE_URL`、`REDIS_URL`、`DB_POOL_SIZE`、`DB_MAX_OVERFLOW`、`ENABLE_DNS_GUARD`、`RATE_LIMIT_PER_MINUTE`、`PDF_RATE_LIMIT_PER_MINUTE`、`AUTH_RATE_LIMIT_PER_MINUTE`、`SESSION_COOKIE_SECURE`、`UNPAYWALL_EMAIL`、`PYTHON_VERSION`。

本阶段新增配置到 Railway PaperFind Service（`skipDeploys=true`，随后由 Git push 触发部署）：

- `BOOTSTRAP_SUPER_ADMIN_EMAIL`
- `BOOTSTRAP_SUPER_ADMIN_USERNAME`
- `BOOTSTRAP_SUPER_ADMIN_PASSWORD`
- `BOOTSTRAP_SUPER_ADMIN_NAME`

可选（已有默认值，未显式设置）：`BOOTSTRAP_SUPER_ADMIN_MIN_PASSWORD_LENGTH=12`、`PRIVATE_PDF_MAX_BYTES=20971520`、`PRIVATE_FILE_TOKEN_TTL_SECONDS=900`。

> 生产初始超级管理员凭据保存在本地被忽略文件 `.tools/phase6_admin_credentials.json`；未上传 GitHub，未输出到日志。引导逻辑仅在数据库不存在任何 `super_admin` 且变量齐全时创建一次；**首登后建议修改密码，必要时再从 Railway Variables 移除 `BOOTSTRAP_SUPER_ADMIN_PASSWORD`。**

### Railway 部署记录

- 项目：`d2b633a2-7291-4e23-90b8-ed0f52c74190`；环境：`d9f0b0bf-1e3c-4652-bb0e-532b8b0f5aea`；PaperFind 服务：`78aa4390-61eb-4844-8359-202f9dba92d2`。
- 推送 `main`（`4d79b35`）触发部署，deployment `a92cce91-9cfd-4fa3-8ffc-6c420e5c9171`，状态 `SUCCESS`。
- 部署后预检（`phase6_online_preflight.json`）：
  - `GET /health` → `200 {"status":"ok","service":"paperfind","version":"1.0.0"}`
  - `GET /api/system/status` → PostgreSQL 已连接、`migration_revision=0003_phase6`、Redis 已连接、全文 worker 运行中
  - 临时备份接口 `/api/internal/phase6-backup` → `404`（已随新版本删除）
  - 初始超级管理员登录 → `200`，`role=super_admin`，用户数 15（原 14 位旧用户 + 1 位超管），论文 104 篇
  - `/login`、`/register` 页面可访问；匿名访问 `/shared-library` 与 `/admin` 302 跳转 `/login?next=...`
- Railway 重启验证：调用 `deploymentRestart`（同一 deployment 原地重启），worker 实例标识由 `worker-rep-a92cce91-c8c1e682e5f-d97a7b78` 变为 `worker-rep-a92cce91-c8c1e682e5f-2150aeee`，重启后 `/health` 200，所有数据保留（见下）。

### 备份与回滚方案

- **Git 备份**：标签与分支 `backup-before-phase6` 指向基线 `5054e2b`，已推送到 GitHub。回滚代码可 `git checkout backup-before-phase6` / `git revert` 对应提交；数据库迁移 0003 未包含破坏性删表，回滚应用前请先在 Railway 将部署回退到 `5054e2b`，并按需执行数据库反向迁移或从备份恢复。
- **生产数据库备份**：Railway Hobby 计划不支持卷原生备份（`volumeInstanceBackupCreate` 返回 Pro-only），因此阶段 0 使用临时受控只读导出接口（HMAC 鉴权、仅导出、已从代码删除并线上确认 404）导出生产库全量 JSON gzip：
  - 文件：`data/backups/production_pre_phase6_20261221-042046.json.gz`（gitignored）
  - 大小：138,649 字节；SHA-256：`164efb9811d92b056413c707968a1d81c11b5417933a4471208d247337f32693`（响应头校验一致）
  - 导出时间：2026-12-21T04:20:46Z；21 张表（users=14、papers=104、user_favorites=9、user_notes=8、paper_pages=17 等，详见 `data/backups/production_pre_phase6_backup_meta.json`）
  - 该备份仅保存在本地工作区，未上传公开仓库；它属于逻辑导出而非 Railway 原生恢复快照，如需灾备请另行保存到安全位置。
- **迁移回滚**：本地迁移测试验证 `0003_phase6` 可在旧 SQLite/PostgreSQL 表基础上增量执行且可重复部署；生产回滚可先用 `alembic downgrade 0002_phase5` 移除 0003 新增表/列（注意会丢失阶段 6 数据），再部署旧版本；如有疑问优先从上述逻辑备份恢复数据。

---

## 十、Redis 配置说明

- 沿用第四阶段已接入的 Railway Redis，本阶段未更改连接方式与缓存 TTL；`REDIS_URL` 未变，系统状态显示 `backend=redis`、`connected=true`、`fallback=false`。
- 缓存键包含查询条件/分页/排序等参数；Redis 不可用时由既有 `RedisCache` 降级为进程内 TTL 缓存（第四阶段已测试，本阶段线上回归观察到真实计数器：`hits=19, misses=7, sets=3, deletes=0, errors=0`）。
- 第六阶段新增的邀请码并发占用、共享审核并发通过/驳回均使用数据库事务/原子条件更新，不依赖 Redis 锁；即使 Redis 故障也不影响协作数据一致性。

---

## 十一、本地测试报告

> 本地与线上分别记录，以下为本地环境执行结果，不代表线上。

### 1. 全量 pytest 回归

命令：`.\.venv\Scripts\python.exe -m pytest -q --tb=short`（测试环境 `APP_ENV=test`，SQLite 临时库/本地服务）

结果：**`149 passed`，129 warnings，55.94s**（警告为 Starlette httpx 弃用与 SQLite datetime adapter 弃用，非失败）。其中 `tests/test_phase6.py` 单独运行 `12 passed`；原有阶段 1–5 测试全部保留并通过。

阶段 6 单元/接口测试覆盖：邀请码正常/错误/过期/禁用/次数用尽/并发不超额、普通用户不能注册管理员、管理员不能改超管/自己提权、超管直接创建普通用户与审计、用户列表不泄露私密内容、私有 PDF 上传与仅本人可访问、非 PDF 拒绝、共享申请版权/许可校验、审核通过/驳回/撤回/暂停/恢复/举报/收藏、并发审核仅一方成功、文件访问日志、管理员权限拒绝审计、页面导航与 `/advanced` 提示修复。

### 2. 本地 Playwright 真实浏览器 E2E

- 脚本：`tests/phase6_ui_check.py`（真实 Chrome headless；本地 SQLite 全新库 `alembic upgrade head`；独立服务 `http://127.0.0.1:8770`）
- 结果文件：`phase6_local_ui_results.json`
- 结果：**30/30 步骤通过**；`console_errors=[]`、`page_errors=[]`；预期负向测试产生的 2 条控制台网络错误（普通用户访问 `/admin` 的 403、旧密码登录 401）归类记录在 `expected_console_errors`，不计为前端异常。
- 覆盖步骤：管理员登录与导航、UI 生成邀请码、成员 A 邀请注册→上传 PDF 并申请共享、成员 B 邀请注册、普通用户访问 `/admin` 403、审核前共享库不可见、管理员审核预览 PDF（200、`%PDF-`）、管理员 UI 通过、成员 B 查看共享、收藏、在线预览/下载（200、attachment）、举报、共享收藏进入个人文献库、个人资料修改、修改密码后旧密码失败/新密码成功、管理员处理举报并暂停、暂停后旧签名链 404、UI 提升/降级管理员、操作日志页、系统概览、移动端共享库加载。
- 本地截图（10 张）：`phase6_evidence/local_admin_invitations.png`、`local_library_pdfs.png`、`local_admin_sharing.png`、`local_shared_library.png`、`local_shared_favorites.png`、`local_profile.png`、`local_admin_users.png`、`local_admin_audit.png`、`local_admin_overview.png`、`local_mobile_shared.png`。

---

## 十二、线上测试报告

> 以下测试全部针对 `https://paperfind-production.up.railway.app` 真实线上环境，与本地测试分开记录。

### 1. 部署预检（`phase6_online_preflight.json`）

全部通过：健康检查 200；PostgreSQL 连接且迁移 `0003_phase6`；Redis 连接；临时备份接口 404；`/login`、`/register` 正常；匿名 `/shared-library` 302 跳登录；初始超管登录成功（`super_admin`）；后台概览、系统状态、设置 API 200；主页 200。

### 2. 线上 Playwright 真实浏览器 E2E（`phase6_online_ui_results.json`）

- 使用 `tests/phase6_ui_check.py --base-url https://paperfind-production.up.railway.app --credentials .tools/phase6_admin_credentials.json --prefix online`
- 结果：**30/30 步骤通过**；`console_errors=[]`、`page_errors=[]`（预期负向 403/401 单独计入 `expected_console_errors`）。
- 覆盖与本地相同的全流程（线上真实账号、真实邀请码、真实 PDF 上传/审核/预览/下载/收藏/举报/暂停/改密/角色调整/审计页/移动端）。
- 线上测试账号 `ui_author_cc81ffb4` / `ui_reader_cc81ffb4` 临时提升管理员后已降回普通用户；其共享测试文献在举报处理后处于 `disabled`。
- 线上截图（10 张）：`phase6_evidence/online_admin_invitations.png`、`online_library_pdfs.png`、`online_admin_sharing.png`、`online_shared_library.png`、`online_shared_favorites.png`、`online_profile.png`、`online_admin_users.png`、`online_admin_audit.png`、`online_admin_overview.png`、`online_mobile_shared.png`。

### 3. 线上 API 权限/隔离/Railway 重启持久化（`phase6_online_restart_check.json`）

结果：**39/39 步骤通过**。测试使用真实 API + Railway deploymentRestart（原地重启）：

- 管理员创建 2 个单次邀请码；A/B 分别通过邀请码注册成功。
- A 上传私有 PDF（id=4，标题 `PaperFind Persistence Check 21508d29`，私人笔记 `PRIVATE-PERSIST-NOTE-21508d29`），A 读取/预览成功（`%PDF-`，1012 bytes）。
- B 读取 A 私有 PDF 元数据/预览均 404；超级管理员直接读取普通用户私有 PDF 元数据也 404（无默认越权）。
- A 提交共享申请（id=4）；审核前 B 共享库不可见；管理员审核预览 pending PDF 返回 200 PDF；管理员通过后 `shared_paper id=4`。
- B 在共享库看到该文献，预览/下载 200 `%PDF-`，收藏成功且进入 `/api/library/shared-favorites`。
- 重启前后台审计包含 `sharing.approve`、`invitation.create`、`user.role_change`、`report.resolve`；概览 users=23、shared total=4/approved=3/favorites=4。
- `deploymentRestart` 返回 `true`；worker 标识由 `worker-rep-a92cce91-c8c1e682e5f-d97a7b78` 变为 `worker-rep-a92cce91-c8c1e682e5f-2150aeee`（同一 deployment id `a92cce91-9cfd-4fa3-8ffc-6c420e5c9171` 原地重启成功，`/health` 恢复 200）。
- 重启后（复用重启前 Cookie）：A 私有 PDF 与私人笔记仍在且可预览；B 访问仍 404（隔离持续）；B 共享收藏与共享预览仍有效；重启后用同一账号重新登录成功且 PDF/后台统计/审计日志/Database/Redis 状态全部保留；`migration_revision=0003_phase6`、Redis connected。
- 诚实记录：此前两次脚本运行未作为有效结果——第一次因测试脚本误断言审计中必须含 `user.create`（线上用户均为邀请码注册，实际审计为 `sharing.approve`/`invitation.create`/`report.resolve` 等）而中止；第二次因 Railway 重启是原地重启、不产生新 deployment id 导致脚本轮询 `new id` 超时。均属测试脚本问题，修正脚本后的最终运行 39/39 通过，期间未发现产品功能失败。

### 4. 线上旧功能回归（`phase6_online_regression.json`）

结果：**26/26 检查通过**（最终一次运行）。

- 页面：`/`、`/advanced`、`/authors`、`/citations`、`/fulltext`、`/ai`、`/login`、`/register` 均 200；匿名 `/shared-library`、`/admin` 302 跳登录；`/library` 页面 200 并渲染登录门。
- `/advanced` 已无“只对候选集中前 20 条”旧提示，显示全候选检查说明。
- 旧 DOI 检索 `GET /api/search?doi=10.1371/journal.pone.0000308` 200（394ms），返回论文《Sharing Detailed Research Data Is Associated with Increased Citation Rate》；无效 DOI `10.1234/invalid-doi-999` 返回 404 `doi_not_found` 且明确提示（不是超时/论文不存在混淆）。
- 标题检索 `Deep Residual Learning for Image Recognition` 返回 5 条（含精确标题《Deep Residual Learning for Image Recognition》）；关键词 `artificial intelligence` 3 条；作者检索 `Geoffrey Hinton` 7 位作者且详情 `A5108093963` 200；引文图 DOI `10.1016/j.ins.2021.06.071` 200。
- 全文状态、全文搜索接口、来源状态接口 200；PostgreSQL+Redis 连接正常，真实缓存计数增长（hits=19、misses=7、sets=3、errors=0）。
- 诚实记录：前几次快速重复执行回归脚本时，因同一 IP 短时间请求过多触发应用自身限流返回 429（3 个检索项）；等待 65 秒限流窗口后重跑全部 26/26 通过。这说明线上限流按预期生效，最终结论以 26/26 那次结果为准。

### 5. 测试数据清理（`phase6_online_cleanup.json`）

自动化测试结束后通过真实管理员 API 清理测试痕迹：

- 暂停 3 篇仍处于 `approved` 的测试共享文献（id=2/3/4，均为 `PaperFind Persistence Check ...`）；UI 测试文献 id=1 已处于 `disabled`。
- 禁用 8 个自动化测试普通用户（`persist_a_*`、`persist_b_*`、`ui_author_*`、`ui_reader_*`）。
- 清理后概览：users total=23 / active=15 / disabled=8 / roles user=22、super_admin=1；shared total=4 / approved=0 / pending_requests=0 / open_reports=0 / favorites=4（`favorites` 为历史收藏行计数，共享库与共享收藏列表只显示 approved，禁用文献对普通用户不可见）。
- 清理操作无错误；禁用用户与暂停文献保留记录用于审计与溯源，未物理删除公共数据。

---

## 十三、测试结果 JSON 与截图证据

| 文件 | 内容 |
| --- | --- |
| `phase6_local_ui_results.json` | 本地 Playwright 30/30 步骤、控制台/页面错误、预期负向错误、截图目录 |
| `phase6_online_preflight.json` | 线上部署预检、DB/Redis/迁移/超管登录/旧接口移除 |
| `phase6_online_ui_results.json` | 线上 Playwright 30/30 步骤 |
| `phase6_online_restart_check.json` | 线上 API 权限隔离 39/39 + Railway 重启前后持久化、worker ID、部署 ID |
| `phase6_online_regression.json` | 线上旧功能回归 26/26、真实命中/耗时/错误、缓存计数 |
| `phase6_online_cleanup.json` | 测试共享文献暂停与测试账号禁用记录、清理后概览 |
| `phase6_evidence/local_*.png` | 本地 10 张页面截图 |
| `phase6_evidence/online_*.png` | 线上 10 张页面截图 |

---

## 十四、已知问题与未完成事项（如实列出）

1. **删除共享文献的独立申请审批工作流未实现**：当前共享上传审核、申请人撤回、管理员暂停/恢复/处理举报已实现；没有单独的“用户提交删除共享文献申请 → 管理员审批删除”流程。超级管理员/管理员可通过暂停（disable）下架不合规共享文献；上传者可通过撤回（withdraw）退出共享。数据库记录和审计保留，物理删除未开放。
2. **私有 PDF 存储依赖 PostgreSQL LargeBinary**：适合私人小范围协作与中小文件（默认单文件 ≤20 MiB），不适合大容量/大量 PDF；后续可迁移到私有对象存储（如 S3/R2）并保留数据库元数据与鉴权层。当前没有后台存储配额管理页面（概览展示数量与字节数）。
3. **备份能力受 Railway Hobby 计划限制**：无法使用 Railway 原生卷备份；本阶段生产备份为一次性逻辑 JSON gzip 文件保存在本地，未自动定期备份到异地。建议后续升级计划或增加定期导出到私有对象存储。
4. **超级管理员引导环境变量仍保留在 Railway**：引导逻辑不会在已有超管时重复创建；但为最小权限，建议首次登录后在 `/profile` 修改初始密码，并从 Railway Variables 移除 `BOOTSTRAP_SUPER_ADMIN_PASSWORD`。
5. **账户体系为基础版本**：无邮箱验证、忘记密码/邮件重置、2FA、登录设备管理；注册仅邀请码；密码最小长度默认 8（引导超管默认 12）。生产使用建议继续强密码并限制邀请码分发。
6. **共享/私有 PDF 未进入第五阶段全文检索索引**：`/fulltext` 与 AI 研究辅助仍只针对合法获取的公开论文 PDF 提取索引；用户上传的私人 PDF 不参与公共全文检索与 AI，避免隐私与再分发风险。
7. **审计与访问日志无自动清理/归档策略**：当前仅分页查看；后续数据量大时需要归档/保留期设置。
8. **测试账号与测试共享文献采用禁用/暂停而非物理删除**：为避免外键/历史审计破坏及误删，线上保留了 8 个禁用测试账号与 4 条已暂停测试共享文献记录（approved=0），不影响普通用户共享库展示；如需彻底删除可由超管在后台评估后处理。
9. **线上未重复做 Redis 断开演练**：本阶段沿用第四阶段 Redis 降级机制，未在线故意断开生产 Redis 以免影响线上服务；Redis 可用性、真实写入/命中计数已在线上验证，Redis 故障降级由第四阶段本地测试覆盖。
10. **AI_API_KEY / CORE_API_KEY / OPENALEX_API_KEY 仍未配置**：与第六阶段无关，保持原状；AI 仍为可追溯抽取式回退模式，CORE/OpenAlex 存档按既定策略跳过并在来源状态中说明。

---

## 十五、验收结论

| 验收项 | 结果 | 证据 |
| --- | --- | --- |
| 邀请码注册（正确/错误/过期/禁用/单次/并发/普通用户不能注册管理员） | 通过（本地接口/并发测试） | `tests/test_phase6.py`、`149 passed` |
| 多管理员 RBAC 后端校验与边界 | 通过（本地 + 线上 UI 提升/降级/403） | `tests/test_phase6.py`、`phase6_local_ui_results.json`、`phase6_online_ui_results.json` |
| 普通用户不能访问管理后台 | 通过 | 本地/线上 E2E（普通用户 `/admin` 403 页面“无访问权限”） |
| 私人 PDF 仅本人访问、超管默认不可读 | 通过 | 本地接口测试 + 线上 `phase6_online_restart_check.json`（B/超管访问 A 私有 PDF 均 404） |
| 非 PDF 伪装上传被拒 | 通过 | `tests/test_phase6.py` |
| 共享申请审核通过前普通用户不可见 | 通过 | 本地/线上 E2E + 线上 restart check |
| 审核通过后可预览/下载/收藏；暂停后旧链接 404 | 通过 | 本地/线上 E2E + restart check |
| 审核不通过/驳回/撤回不进入共享库 | 通过 | 本地接口测试；线上 UI 暂停验证 |
| 管理员不默认读取私人笔记/PDF | 通过 | 本地接口测试（用户列表字段、私有文件 404） |
| 审计日志不含密码/Cookie/Token；权限拒绝有审计 | 通过 | 本地测试、线上审计页 E2E |
| PostgreSQL 真实持久化、Alembic 0003 | 通过 | 线上 `/api/system/status`、`phase6_online_restart_check.json` |
| Redis 真实连接与命中 | 通过 | 线上 real counts `hits=19, misses=7, sets=3, errors=0` |
| Railway 重启后收藏/笔记/共享/审计保留 | 通过 | `phase6_online_restart_check.json` 39/39（worker 前后变化、健康恢复、数据保留） |
| 原有前三至五阶段功能回归 | 通过（本地 149 passed；线上 26/26 回归） | `phase6_online_regression.json`、全量 pytest |
| 本地与线上证据分开 | 已完成 | 本地/线上 JSON 与截图分列，无混用 |
| 未实现/风险事项如实披露 | 已完成 | 第十四节 10 项 |

**总体：第六阶段在现有项目上增量完成并通过本地与线上真实测试；测试数据已清理/暂停，当前线上共享库 `approved=0`，初始超级管理员可正常登录并管理邀请码、用户、审核与系统设置。**