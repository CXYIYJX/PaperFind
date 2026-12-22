# PaperFind 第八阶段第四轮：原 200 篇逐篇失败分析与改进方案

生成时间：2026-12-22（Asia/Shanghai）  
分析基线：第三轮线上测试原始结果 `phase8_round3_online_200_results.json`、测试集 `phase8_round3_papers_200.json`、来源增量 `phase8_round3_source_incremental.json`、第三轮来源诊断 `phase8_round3_online_source_diagnostics.json`。  
本轮只使用真实线上结果与只读补充探测，没有修改代码、没有替换样本、没有降低 `verified` 标准。

## 1. 基线与统计口径

第三轮 200 篇论文（原 50 篇 `F50-001..050` + 新增 150 篇 `R3-001..150`）的严格成功口径保持不变：

1. PDF 文件真实有效（HTTP 200/206、`%PDF-` 文件头、大小与 EOF/结构检查、非 HTML 伪装、无危险动作）；
2. 论文身份为 `identity_status=match`，即 PDF 正文提取到目标 DOI，或标题与作者/年份组合达到既有严格阈值；
3. `is_verified_pdf=true` 且 `verification_status=verified`；
4. 同一论文多个 PDF 只计 1 篇独立论文。

第三轮基线：**52/200（26.0%）** 篇严格确认免费全文，其中原 50 篇回归 20/50（40.0%），新增 150 篇 32/150（21.3%）；PDF 候选 142/200（71.0%）；全文候选 200/200（100%）。本轮目标为整体 ≥35%（70/200）、新增 150 篇 ≥30%（45/150）、原 50 篇不明显退化。

## 2. 52 篇成功论文的共同特征

### 2.1 学科、国家、年份分布

| 维度 | 分组 | 成功/总数 | 成功率 |
|---|---|---:|---:|
| 学科 | 经济与社会科学 | 12/36 | 33.3% |
| 学科 | 计算机与人工智能（cs_ai） | 4/12 | 33.3% |
| 学科 | 信息安全 | 10/31 | 32.3% |
| 学科 | 医学 | 9/36 | 25.0% |
| 学科 | 人工智能 | 6/25 | 24.0% |
| 学科 | 工程 | 8/35 | 22.9% |
| 学科 | 计算机科学 | 3/25 | 12.0% |
| 年份 | 2010–2013 | 5/30 | 16.7% |
| 年份 | 2014–2017 | 11/45 | 24.4% |
| 年份 | 2018–2020 | 13/55 | 23.6% |
| 年份 | 2021–2023 | 12/41 | 29.3% |
| 年份 | 2024–2025 | 11/29 | 37.9% |
| 国家 | 其他欧洲 | 20/77 | 26.0% |
| 国家 | 美国 | 10/26 | 38.5% |
| 国家 | 英国 | 7/20 | 35.0% |
| 国家 | 法国 | 6/15 | 40.0% |
| 国家 | 德国 | 4/17 | 23.5% |

结论：

- 成功率与年份正相关：2024–2025 年论文成功率 37.9%，2010–2013 年仅 16.7%，老论文的开放仓储链接失效和出版社限制更明显。
- 经济学/社科、信息安全、cs_ai 的成功率相对更高；纯计算机科学仅 12.0%，说明 arXiv 来源被严重限流（见 3.3）直接拉低了该学科。
- 原 50 篇贡献 20 篇成功，新增 150 篇贡献 32 篇成功，新增样本更难，成功率 21.3% 低于回归组，但贡献了大部分新增绝对数量。

### 2.2 成功全文的来源、版本、许可和身份依据

52 篇成功论文共产生 107 条严格 verified 候选（同一论文多版本，不重复计论文数）：

| 特征 | 真实统计 |
|---|---|
| 至少 2 条 verified 候选的论文 | 30/52 篇 |
| verified 候选来源（条目数） | OpenAlex 52、OpenAIRE Graph 25、OpenAIRE 21、arXiv 3、DOAJ 3、HAL 2、OSF Preprints 1 |
| 版本类型（条目数） | preprint 38、accepted_manuscript 24、published_pdf 19、unknown 17、version_of_record 9 |
| 许可分类（条目数） | unknown 53、cc_by 33、open_license_other 9、cc_by_nc_sa 5、cc_by_nc_nd 5、cc_by_nc 2 |
| 身份匹配依据（条目数） | `pdf_text_doi_exact` 73、`pdf_text_title_exact+author` 33、`pdf_text_title_similar+author` 1 |
| 身份置信度（条目数） | high 88、medium 19 |

结论：

- 成功的关键是“多来源候选 + PDF 正文身份核验”，不是单一来源名称。OpenAlex 提供绝大多数候选位置，OpenAIRE Graph v2 和 Legacy OpenAIRE 提供了大量机构库/作者接收稿/预印本的真实 PDF。
- 73/107 条通过 PDF 正文 DOI 精确匹配确认，说明只要 PDF 可下载且正文含 DOI，现有严格验证能够稳定确认；33 条通过标题精确+作者确认，依赖正文标题与作者文本是否能被提取。
- 53/107 条 verified 候选的许可证为 unknown，系统没有把 unknown 当作可再分发，这一保守口径保持不变。

## 3. 148 篇未严格确认免费全文的失败原因分类

### 3.1 结果状态与 PDF 候选可用性

| 失败状态 | 论文数 | 说明 |
|---|---:|---|
| `landing_only` | 125 | 只找到来源页面，没有形成 verified PDF |
| `no_free_fulltext` | 16 | 有 PDF 候选但未通过验证，未找到可用全文 |
| `pdf_unverified` | 7 | PDF 文件有效但论文身份证据不足 |

从 PDF 候选维度拆分 148 篇：

- **90 篇有 PDF 直链候选**：但候选在验证中失败（blocked / unavailable / invalid / unverified / restricted / mismatch）。
- **58 篇没有任何 `pdf_url` 候选**：主要只有 Semantic Scholar 落地页（58 篇均含），以及少量 OpenAIRE/Figshare/OpenAlex 落地页；不是简单“没找到论文”，而是没有可验证的 PDF 直链。

### 3.2 失败候选的验证状态分布

148 篇失败论文的候选条目中（去重前 `pdf_sources` 合计 355 条）：`unverified` 278、`unavailable` 105、`blocked` 77、`invalid` 33、`restricted` 3、`mismatch` 1。  
按来源拆分（全 200 篇最终候选条目 / 严格 verified 条目）：

| 来源 | 候选条目 | 严格 verified 条目 | 主要失败特征 |
|---|---:|---:|---|
| OpenAlex | 279 | 52 | 105 条落地页无直链，56 unavailable、62 blocked、23 invalid、86 unverified |
| OpenAIRE Graph v2 | 153 | 25 | 92 unverified、21 unavailable、8 blocked、7 invalid；存在直链被误当落地页的情况 |
| OpenAIRE（legacy） | 160 | 21 | 105 unverified、33 unavailable、1 invalid；存在大量 DOI/落地页重复 |
| Semantic Scholar | 95 | 0 | 64 unverified、20 blocked、6 invalid、5 unavailable；候选多为落地页/受限链接 |
| Europe PMC | 25 | 0 | 大量 `?pdf=render` 返回受限/HTML，无法稳定通过身份核验 |
| Figshare | 15 | 0 | 14 unverified、3 restricted、1 mismatch；部分为补充材料而非论文正文 |
| DOAJ | 21 | 3 | 主要是出版社落地页，部分 MDPI PDF 可验证 |
| arXiv | 7 | 3 | 其余因 arXiv 限流/时间导致来源失败，实际候选 7 条中 3 条 verified |
| HAL | 14 | 2 | 9 条 unverified/不可用，多数是被作为落地页而未被解析成 PDF 直链 |
| OSF Preprints | 1 | 1 | 单条候选有效 |
| Unpaywall（原始候选） | 422（并入其他来源去重） | 0（作为最终条目） | 作为开放获取位置输入源有效，但最终条目与 OpenAlex/OpenAIRE 合并 |
| Zenodo | 0（最终条目） | 0 | 200 次请求中 92 次超时，1 次 ok/empty，无法形成有效候选 |
| PMC | 6 | 0 | PMC 页面多返回 HTML 或 404/受限，无法在不绕过访问控制的前提下获取 PDF |
| CORE / OpenAlex 全文存档 / bioRxiv / medRxiv | 0 | 0 | Key 未配置或当前数据源无命中 |

### 3.3 请求层失败：限流与超时

第三轮 200 次 DOI 全文发现请求中，各来源的请求状态（来自原始记录的 `source_statuses`）：

| 来源 | ok | empty | error | timeout | skipped | 平均耗时 ms |
|---|---:|---:|---:|---:|---:|---:|
| OpenAlex | 137 | 63 | 0 | 0 | 0 | 0（复用元数据） |
| Unpaywall | 137 | 63 | 0 | 0 | 0 | 0（复用预取） |
| OpenAIRE legacy | 145 | 55 | 0 | 0 | 0 | 3583 |
| OpenAIRE Graph v2 | 123 | 77 | 0 | 0 | 0 | 2740 |
| Semantic Scholar | 194 | 6 | 0 | 0 | 0 | 3771 |
| HAL | 15 | 183 | 0 | 2 | 0 | 3806 |
| DOAJ | 27 | 170 | 0 | 3 | 0 | 2442 |
| Figshare | 14 | 186 | 0 | 0 | 0 | 3605 |
| Europe PMC | 30 | 165 | 4 | 1 | 0 | 3424 |
| PMC | 36 | 154 | 10 | 0 | 0 | 2317 |
| **arXiv** | **7** | **60** | **132** | **1** | 0 | **5674** |
| **Zenodo** | **1** | **107** | 0 | **92** | 0 | **5765** |
| OSF Preprints | 1 | 197 | 0 | 2 | 0 | 5026 |
| bioRxiv/medRxiv | 0 | 200 | 0 | 0 | 0 | 0 |
| CORE | 0 | 0 | 0 | 0 | **200** | 0（未配置 Key） |
| OpenAlex 全文存档 | 0 | 0 | 0 | 0 | **200** | 0（未配置 Key） |

元数据层第三轮同样存在严重限流（来自第三轮报告与日志）：OpenAlex 349/400 次 429、Semantic Scholar 387/400 次 429、Crossref 89/400 次 429、arXiv 255/400 次 429。全文层 arXiv 132/200 error（429）和 Zenodo 92/200 超时是可直接定位的稳定性问题。

## 4. 7 篇身份待确认（`pdf_unverified`）逐篇结论

| 编号 | DOI | 候选来源与文件 | 第三轮失败原因 | 本轮复核结论 |
|---|---|---|---|---|
| R3-031 | 10.3390/s16111858 | MDPI / UGent / mdpi-res 等 PDF | 文件 12.0–12.4 MB，超过身份解析 10 MB 上限（`pdf_text_too_large`） | **可恢复**：文件真实可下载且含目标论文正文，仅被 10 MB 上限拦截 |
| R3-050 | 10.1080/24699322.2025.2511126 | arXiv `2410.01443`（12.37 MB，9 页） | PDF 超过 10 MB 上限 + `extract_pdf_first_pages` 24 MB 上限 | **可恢复**：本地 PyMuPDF 提取首页标题为 `SurgPointTransformer: Vertebrae Shape Completion with RGB-D Data`，需要放宽身份解析上限 |
| R3-108 | 10.1021/acssuschemeng.6b02723 | UCM `docta.ucm.es/.../content` | 下载正文超时（`pdf_text_error`），不是内容不匹配 | **可恢复**：需延长身份下载超时并重试/流式读取 |
| F50-031 | 10.1093/eurpub/ckaf161.331 | Figshare `ndownloader.figshare.com/files/40625822` | 正文标题弱证据（`pdf_text_weak_evidence`） | **不可放宽**：未发现与目标论文一致的标题/作者证据，维持 unverified |
| F50-032 | 10.1002/eng2.12390 | Figshare `ndownloader.figshare.com/files/37779369` 等 | 正文弱证据 | **不可放宽**：Figshare 文件疑似补充材料/无关版本，维持 unverified |
| R3-102 | 10.4028/www.scientific.net/msf.753.97 | Figshare `ndownloader.figshare.com/files/70274076`、HAL | 正文弱证据 | **不可放宽**：无法确认目标论文身份，维持 unverified |
| F50-039 | 10.3233/bme-171629 | HAL `hal.univ-lorraine.fr/public/signature_convention_2025.pdf` | PDF 正文证据不足，文件名是无关的 signature convention 文件 | **非目标论文**：不应转为 verified |

结论：7 篇中 **3 篇（R3-031、R3-050、R3-108）是技术上限/超时导致的可恢复漏判**，另外 4 篇不能通过降低标准转为 verified。

## 5. 实际上已有公开全文但现有系统没有发现的缺口

通过只读补充探测，发现以下可核查缺口（全部使用真实线上 `/api/pdf/verify` 或真实文件正文复核）：

### 5.1 30 条明显 PDF 直链被误当“落地页”

失败论文中有 30 条候选 `landing_page_url` 实际是 PDF 直链（如 HAL `/document`、`/articlepdf/`、`/doi/pdfdirect/`、`viewcontent.cgi`、`/article/download/...`、`/bitstreams/.../download`），由于 `OpenAireGraphSource._looks_like_direct_pdf` / `OpenAireSource` / `DOAJSource` 只识别少量 `.pdf` 后缀，被当作 HTML 落地页进入 resolver，部分因 resolver 超时或请求头/跳转失败未拿到最终 PDF。

对 30 条逐条调用线上 `/api/pdf/verify` 复核：**5 条直接通过严格身份验证**：

- F50-036：`https://hal.science/hal-05004168v1/document` → verified，`pdf_text_title_exact+author`
- R3-002：`https://inria.hal.science/hal-01229656v1/document` → verified，`pdf_text_title_exact+author`
- R3-007：`https://hal.science/hal-01955011v1/document` → verified，`pdf_text_doi_exact`
- R3-041：`https://hal.science/hal-02962336v1/document` → verified，`pdf_text_title_exact+author`
- R3-120：`https://journals.vgtu.lt/index.php/JCEM/article/download/16013/10928` → verified，`pdf_text_doi_exact`

其余 25 条：18 条 403 blocked、2 条 404 unavailable、1 条 invalid，其余未通过，不能算成功。

### 5.2 机构知识库落地页中的 PDF 链接未被现有 resolver 提取

对 50 篇失败论文的 88 个机构库/仓储落地页（排除出版社和 DOI）进行只读 HTML 扫描，发现 10 篇论文的页面存在 PDF 链接；逐条线上 `/api/pdf/verify` 验证后，**8 篇新增论文**和 1 篇已计入的 R3-120 通过：

| 编号 | 原始落地页 | 提取到的 PDF 链接 | 线上验证结果 |
|---|---|---|---|
| F50-044 | `dspace.library.uu.nl/handle/1874/466518` 等 | `dspace.library.uu.nl/bitstreams/.../download` | verified，`pdf_text_doi_exact` |
| R3-010 | `hdl.handle.net/2445/124913` → `diposit.ub.edu` | `diposit.ub.edu/bitstreams/.../download` | verified，`pdf_text_title_exact+author` |
| R3-013 | `hdl.handle.net/11245.1/...` → `pure.uva.nl` | `pure.uva.nl/ws/files/53714540/....pdf` | verified，`pdf_text_doi_exact` |
| R3-072 | `hdl.handle.net/10044/1/99455` → `spiral.imperial.ac.uk` | `spiral.imperial.ac.uk/bitstreams/.../download` | verified，`pdf_text_title_exact+author` |
| R3-117 | `hdl.handle.net/2078/225832` → `research.dial.uclouvain.be` | `research.dial.uclouvain.be/bitstreams/.../download` | verified，`pdf_text_title_exact+author` |
| R3-124 | `ltu.diva-portal.org` 落地页 | `ltu.diva-portal.org/smash/get/diva2:1940104/FULLTEXT01` | verified，`pdf_text_title_exact+author` |
| R3-037 | `www.repository.cam.ac.uk/handle/1810/294816` | `www.repository.cam.ac.uk/bitstreams/.../download` | verified，`pdf_text_doi_exact` |
| R3-127 | `archive-ouverte.unige.ch/unige:97610` | `access.archive-ouverte.unige.ch/access/metadata/.../download` | verified，`pdf_text_doi_exact` |
| R3-120 | `journals.vgtu.lt/.../article/download/16013/10928` | 同左（已在 5.1 计入） | verified（不重复计） |

原因：现有 `resolve_pdf_candidates` 只截取前 128 KB HTML、只识别少量 PDF 链接模式、没有读取 `<meta name="citation_pdf_url">`，并且部分落地页先跳转到 `handle` / `pure` / `dspace` 后 PDF 链接位于页面后部。另 R3-038（剑桥机构库）服务端以 `multipart/form-data` 包装 PDF（响应头 `application/pdf`，正文前 141 字节是 MIME part 头，随后才是 `%PDF-`），现有身份下载因只接受以 `%PDF-` 开头而误判为“缺少 PDF 文件头”；剥离合法 MIME 包装后正文为 10 页有效 PDF，标题与 R3-038 目标一致，可作为技术修复项。

### 5.3 OpenAIRE Graph 实例截断与 Semantic Scholar 外部标识

- 对 148 篇失败论文重新查询 OpenAIRE Graph v2，比对所有 OPEN 实例 URL：仅 R3-018（OPUS Augsburg）和 R3-080（SONAR）存在候选集外的新直链；线上验证均未通过（R3-018 超时，R3-080 返回 HTML invalid）。但 Graph 源当前 `limit=2` 且只取前两个实例，限制了对更多机构库实例的覆盖，应提高上限并优先直链。
- 通过 Semantic Scholar 官方 batch 接口只读核查 148 篇失败论文的 `externalIds`：4 篇有 arXiv ID，其中 F50-036、R3-041 已由 HAL 直链恢复；**R3-008（`1107.5638`）与 R3-016（`1911.06582`）**的 arXiv PDF 经线上 `/api/pdf/verify` 验证均 `verified`（`pdf_text_title_exact+author`）。现有 `SemanticScholarSource` 只使用 `openAccessPdf.url`，未利用 `externalIds.ArXiv` 构造 arXiv 公开 PDF 候选，是可修复缺口。

### 5.4 无解或不应算成功的失败

- PMC/Europe PMC：28 个关联 PMCID 的文章页中，15 个有 `citation_pdf_url`，但本地/线上获取均返回 HTML 引导页/受限页，不能绕过访问控制，维持失败。
- 大量出版社 PDF 直链返回 403（Wiley/Taylor & Francis/SAGE/Annual Reviews/ACS 等），属于访问限制，不绕过。
- F50-031、F50-032、R3-102 的 Figshare 文件身份证据不足，不放宽；F50-039 的 HAL 文件与目标论文无关。
- OpenAIRE Graph 额外 URL R3-018/R3-080 验证失败，不伪造成功。

## 6. 来源价值、限流与保留建议

| 来源 | 当前价值 | 第四轮策略 |
|---|---|---|
| OpenAlex | 核心元数据与 OA locations，52 条严格 verified 来自其候选 | 保留；修复 429 退避与失败隔离，不增加付费额度 |
| OpenAIRE Graph v2 | 25 条严格 verified；机构库覆盖核心 | 提高实例上限到 6–8、增强直链识别、优先 PDF 直链，继续保留 |
| OpenAIRE legacy | 21 条严格 verified；补充老记录 | 统一直链识别、延长超时到 10s、限制重复查询 |
| Semantic Scholar | 元数据补充；全文 0 条严格 verified（95 条均为落地页/受限/无直链） | 保留元数据；全文源不优先，利用 batch/cache 降低 429；补充 `externalIds.ArXiv` 候选 |
| arXiv | 3 条严格 verified；但 132/200 次 429 | 保留；必须按官方 3 秒/请求限速，429 退避与短期熔断；共享元数据/全文限速器 |
| HAL | 2 条严格 verified；本可恢复 4 条 HAL `/document` | 保留；直链识别覆盖 `/document` 及跳转，提高超时 |
| DOAJ | 3 条严格 verified | 保留；统一直链识别 |
| OSF Preprints | 1 条严格 verified，但 2 次超时 | 保留；超时/失败隔离，继续按需调用 |
| Figshare | 0 条严格 verified，14 unverified；多为补充材料 | 保留但不优先；不放松身份校验，避免误判 |
| Europe PMC / PMC | 0 条严格 verified；受限/HTML多 | 保留为候选发现，不绕过访问限制，不作为主要增益来源 |
| Zenodo | 0 条严格 verified；92/200 超时 | 延长超时+独立限流/熔断；不期待成为本轮增益主力，但减少稳定性损失 |
| Unpaywall | 作为 OA 位置输入（422 条候选） | 保留；不与 OpenAlex 重复请求 |
| CORE / OpenAlex 全文存档 | 未配置 Key，正确显示 `not_configured` | 不伪造启用；本轮不购买额度；保留申请说明 |
| bioRxiv/medRxiv | 0 命中 | 保留但不优先 |

## 7. 第四轮改进方案（先本地回归，再部署复测）

按投入产出与风险排序，只做增量修复：

1. **统一明显 PDF 直链识别**：新增共享 `looks_like_direct_pdf_url`，覆盖 `.pdf`、`/articlepdf/`、`/doi/pdf/`、`/doi/pdfdirect/`、`viewcontent.cgi`、HAL `/document`、`/bitstream(s)/.../download`、`/article/download/` 等；接入 OpenAIRE Graph v2、OpenAIRE legacy、DOAJ；Graph 实例上限由 2 提升到 6 并优先直链。预期直接恢复 5 篇（5.1）。
2. **增强机构库落地页解析**：`resolve_pdf_candidates` 扫描上限由 128 KB 提升到 512 KB，解析 `<meta name="citation_pdf_url">`，扩展链接模式，过滤明显内部 `.local`/私网地址，避免 SSRF；必要时放宽 resolver 超时到 10–12 秒。预期恢复 5.2 中 8 篇机构库论文。
3. **PDF 身份验证技术上限修复（不降低标准）**：
   - 身份正文下载上限 10 MB → 32 MB；`extract_pdf_first_pages` 大小上限 24 MB → 40 MB，页数 2 → 3，提升长封面/多页前置信息 PDF 的正文提取能力；
   - 身份下载超时由 `min(10s)` 提升到 `min(16s)`，仅对超时做有限重试/合理等待；
   - 识别并剥离 `multipart/form-data` MIME 包装中的合法 PDF 字节（仅当 MIME 头后出现 `%PDF-` 时），用于身份提取和后续预览/下载；仍保留文件头、结构、危险动作、身份证据全部严格检查；
   - 输出明确字段 `doi_match`、`title_match`、`author_match`、`year_match`、`source_metadata_match`、`identity_confidence`、`verification_evidence`，供审计与前端展示；不把 `source_metadata_match` 单独当作 match 依据。
   预期恢复 R3-031、R3-050、R3-108、R3-038（4 篇）。
4. **Semantic Scholar 外部标识补充**：读取 `externalIds.ArXiv`，在 `openAccessPdf` 缺失/不可用时追加官方 arXiv PDF 候选（保持来源标注与版本证据），利用官方 arXiv 3 秒限流与缓存避免新的 429。预期恢复 R3-008、R3-016（2 篇）。
5. **限流/超时/缓存稳定性**：
   - arXiv 元数据与全文共享 3 秒官方最小间隔 + 429 冷却，避免 132/200 次 429；
   - OpenAlex 元数据、Crossref 元数据、Semantic Scholar、OpenAIRE legacy、Zenodo 增加轻量共享限速/429 退避/超时熔断；失败不阻断其他来源；
   - Zenodo 超时 5s → 12s 并加连续超时短路；OpenAIRE legacy 6s → 10s；
   - 保持 Redis 缓存键按 DOI/标题/关键词区分，PDF 验证缓存不改变。
6. **不改动数据库结构**：预计无 Alembic 迁移；保留现有表、用户、收藏、笔记与历史测试数据；不引入付费 API 或额度。

## 8. 预期与验收口径

按上述可核查缺口，理论上可恢复 5 + 8 + 4 + 2 = **19 篇**，从 52/200 提升到 **71/200（35.5%）**，达到 ≥35% 目标；其中原 50 篇新增 F50-036、F50-044 两篇（20→22/50，44.0%），新增 150 篇新增 17 篇（32→49/150，32.7%），均不低于目标且明显提升。  
以上是分析阶段的目标估算，不是第四轮成绩；第四轮最终以 Railway 部署后的 200 篇真实线上复测原始 JSON 为准，任何未实际通过验证的论文都不会计入 `verified`。