# PaperFind 第八阶段第四轮审计问题修复与最终封版报告

- 生成时间（UTC）：2026-12-22（封版回归完成于 2026-12-22T17:47Z，8 篇 503 重测完成于 2026-12-22T17:52Z）
- 线上地址：https://paperfind-production.up.railway.app/
- 封版业务代码 Commit：`faa05d59d47dd8fa1e50916c8ecccc5a9b8fb888`（`faa05d5`）
- Railway Deployment：`f8262fd1-6c5b-47de-a2ea-8224c13f30c5`，状态 `SUCCESS`
- 上一业务基线：`1a299ca`（业务）/ `c012a43`（文档）
- 固定测试集：`phase8_round4_papers_200.json`（与 `phase8_round3_papers_200.json` 完全相同，SHA-256 `8075d8b3d38a3dffa994e47b66c030ead213c26862ed22eedc306287c1823470`，200 篇未更换样本）
- 结论：**有条件通过封版**。审计发现的 P0/P1/P2 代码问题均已修复并完成真实线上回归；封版后严格身份确认免费全文为 **70/200（35.0%）**，与独立审计“当前可访问 70/200（35.0%）”持平，比独立审计“身份有效 71/200（35.5%）”少 1 篇，主要是 7 篇回归丢失与 6 篇回归新增相抵后的真实上游波动（详见第 5、6 节），未通过放宽标准制造增长。

> 测试环境说明：本地 Windows 测试机在首次 200 篇长测期间离线（本地仅留下未完成的 partial，不计入任何封版统计）。随后在云主机使用**同一线上 Railway 服务、同一固定 200 篇测试集、相同真实 HTTP 请求参数**重新完成完整 200 篇回归；本报告所有线上数字均来自本次云主机真实请求的原始 JSON，不使用 Mock，不把未完成本地结果计入成功。

---

## 1. 修改文件清单与修改说明

| 文件 | 修改说明 |
|---|---|
| `app/services/pdf_identity.py` | P0：重写标题分析逻辑（`_analyze_title`），区分独立标题、连续行标题、嵌入长标题；不再仅凭“目标标题是 PDF 标题子串 + 年份”或“标题+年份无作者”判定 `match`；有作者元数据但作者不匹配且标题仅嵌入长标题时返回 `mismatch`（`pdf_text_title_embedded_author_conflict`）；证据不足时保持 `unverified`。 |
| `app/services/pdf_service.py` | P1：新增 MIT DSpace 7 官方 REST API 解析（`_resolve_mit_dspace`），从 `hdl.handle.net/1721.1/...`、item UUID 获取 ORIGINAL bundle 的官方 bitstream `/content` URL，仅允许 `dspace.mit.edu` 主机；保留原 HTML 解析与 eLife API 回退；将 PDF 缓存版本升级为 `pdf:check:v11`；校验结果新增 `page_count/document_type/is_full_paper/is_conference_abstract`。 |
| `app/services/labels.py` | 新增 PDF 内容类型分类（`full_paper`/`conference_abstract`/`preprint`/`accepted_manuscript`/`published_version`/`unknown`）和许可证状态（`license_confirmed`/`open_access_status_known`/`license_unknown`/`restricted`/`unknown`）及中文标签；与原有文献类型 `DOCUMENT_TYPE_LABELS` 明确同名隔离（PDF 使用 `PDF_DOCUMENT_TYPE_LABELS`/`pdf_document_type_label`）。 |
| `app/schemas.py` | `PdfSource`、`FulltextVersionFile` 新增 `license_status/license_status_label/license_evidence/page_count/document_type/document_type_label/is_full_paper/is_conference_abstract/doi_relation/version_relation`；`PaperSearchItem` 新增 `license_status/license_status_label`。 |
| `app/services/fulltext/aggregator.py` | 聚合候选携带 page_count、document_type、is_full_paper/is_conference_abstract；排序新增 `content_rank`，完整论文优先于会议摘要；输出内容类型、许可证状态、许可证证据及 DOI/版本关系。 |
| `app/services/fulltext/identity_discovery.py` | 身份发现结果同步输出内容类型、页数、许可证状态与证据，排序优先完整论文。 |
| `app/services/multi_search.py` | 搜索结果项写入 `license_status/license_status_label`。 |
| `app/routers/api.py` | `/api/pdf/verify` 返回内容类型、页数、许可证状态/证据、is_full_paper/is_conference_abstract；缓存版本升级：`sources:status:v13`、`search:multi:v11`。 |
| `app/services/search_service.py` | 缓存版本升级 `search:doi:v11`；`_classify_result_state` 将 `unavailable` 纳入失败状态，全部候选 unavailable 时返回 `no_free_fulltext` 而非 `landing_only`。 |
| `app/static/js/main.js` | 前端全文区域显示内容类型、许可证状态/证据；会议摘要标记“会议摘要（非完整论文）”且不展示为完整免费全文；版本文件详情显示 DOI 关系、版本关系；综合检索卡片显示许可证状态。 |
| `tests/test_phase8_round2.py` | 同步 PDF 缓存版本断言到 `pdf:check:v11:`。 |
| `tests/test_phase8_round4_final_fixes.py` | 新增 8 个回归测试：R3-035 标题子串+作者冲突 → mismatch；标题+年份无作者 → unverified；DOI 精确仍为最强正向证据；MIT DSpace F50-005/F50-011 官方 bitstream 解析；会议摘要分类及许可证状态分离；聚合器完整论文优先于会议摘要；bioRxiv 520/unavailable 不可 verified；unavailable 归类 `no_free_fulltext`。 |

### 本地自动化测试（真实执行）
- `pytest -q`：**208 passed, 321 warnings in 133.23s**（0 skipped，0 xfailed；warnings 均为依赖弃用提示）。
- `node --check app/static/js/main.js`：语法通过。
- 本地真实网络单测：MIT DSpace 两个 handle 解析到官方 `/content` URL；`check_pdf` 对 MIT 论文返回 `verified_pdf`、`full_paper`、`pdf_text_doi_exact`；EGU24-8578 返回 `conference_abstract`、1 页、`is_full_paper=False`。

---

## 2. 线上部署与版本一致性

| 项目 | 结果 |
|---|---|
| Git 推送 | `c012a43..faa05d5 main -> main` 成功 |
| Railway 最新部署 ID | `f8262fd1-6c5b-47de-a2ea-8224c13f30c5` |
| 部署 Commit | `faa05d59d47dd8fa1e50916c8ecccc5a9b8fb888` |
| 部署状态 | `SUCCESS` |
| 线上 `/health` | HTTP 200 `{"status":"ok","service":"paperfind","version":"1.0.0"}` |
| 线上 `/api/sources/status` | HTTP 200 |
| 数据库迁移 | 无新增/修改迁移；代码 Alembic head 仍为 `0005_phase8`；未删除/修改现有数据表 |
| 环境变量 | `CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 仍未配置（诊断接口明确显示 `configured:false`）；`UNPAYWALL_EMAIL` 已配置 |
| 旧功能回归 | 200 篇回归中 DOI 元数据 200/200、标题前 10 200/200、全文候选 199/200、历史数据未清空；本次未新增费用或外部 API Key |

线上新字段已生效证据：`/api/pdf/verify` 对 R3-035 错误 PDF 返回 `status=mismatch`、`document_type=full_paper`、`document_type_label=完整论文`、`license_status=license_unknown`、`license_status_label=许可证无法确认`，证明线上运行的确实是 `faa05d5` 代码。

---

## 3. 审计问题修复验证

### 3.1 P0：R3-035 论文身份误判修复（已通过）
- 目标论文：`Advances in natural language processing`，DOI `10.1126/science.aaa8685`，Julia Hirschberg / Christopher D. Manning，Science，2015。
- 错误 PDF：`https://arxiv.org/pdf/2111.01243v1`（Bonan Min 等 Survey，49 页）。
- 线上 `POST /api/pdf/verify` 实测（`phase8_round4_final_r3_035_verify.json`）：HTTP 200，耗时 2.04s；`verified=false`，`status=verification_status=identity_status=mismatch`，`identity_basis=pdf_text_title_embedded_author_conflict`，`title_match=false`，`author_match=false`，`year_match=true`，`doi_match=false`，`document_type=full_paper`，`license_status=license_unknown`。
- 200 篇回归中 R3-035 的 `result_state=landing_only`、`verified_pdf_count=0`，两个 arXiv 候选均为 `mismatch`，**不再计为严格免费全文**。
- 回归测试覆盖：仅标题子串+年份不再通过；仅有作者元数据且冲突时判 mismatch；标题+年份无作者保持 unverified；不降低 verified 标准。

### 3.2 P1：MIT DSpace 官方公开 PDF 直链（已通过）
- F50-005（DOI `10.1093/cybsec/tyab024`）：线上最终回归 `free_pdf`，HTTP 200，27.4s，`verified_pdf_count=1`；来源 `openaire_graph`，官方直链 `https://dspace.mit.edu/server/api/core/bitstreams/ba1dcfb7-fb32-4222-bc84-7bfe1165588c/content`，`identity_status=match`，`identity_basis=pdf_text_doi_exact`，`accepted_manuscript`，12 页，`is_full_paper=true`。
- F50-011（DOI `10.1080/10429247.2020.1860414`）：线上最终回归 `free_pdf`，HTTP 200，28.1s，`verified_pdf_count=1`；来源 `openalex`，官方直链 `https://dspace.mit.edu/server/api/core/bitstreams/e70dd88c-b089-4372-bcda-d23988ce029e/content`，`identity_basis=pdf_text_doi_exact`，`preprint`，27 页，`is_full_paper=true`。
- 回归测试：F50-005 与 F50-011 两个 handle 均能解析到官方 ORIGINAL bundle 的 bitstream `/content` URL，不请求受限落地页；仅允许 `dspace.mit.edu` 主机；HTTP 405/416/403/404/超时不会绕过访问控制。
- 附带恢复：F50-046 通过 Uniroma1 IRIS 官方链接恢复严格 verified（15 页 accepted_manuscript）。

### 3.3 P1：完整论文与会议摘要区分（已通过）
- F50-035（DOI `10.1029/2024jh000264`）：线上最终回归 `free_pdf`，HTTP 200，29.4s，`verified_pdf_count=6`；排序第一为 HAL 完整全文 `https://hal.science/hal-04750376/document`，18 页，`accepted_manuscript`，`is_full_paper=true`，DOI 精确匹配。
- EGU24-8578 的 `https://digital.csic.es/bitstream/10261/365901/1/EGU24_8578_oral.pdf` 返回 `verification_status=verified`，但 `document_type=conference_abstract`、`document_type_label=会议摘要`、`page_count=1`、`is_full_paper=false`、`is_conference_abstract=true`、`is_recommended=false`，不计为完整论文 PDF。
- 论文级统计只计 1 篇；若仅有 1 页会议摘要且无完整全文，将只进入 `abstract_only_strict_identity_ids`，不计入 `full_paper_strict_identity_papers`。本次 200 篇中 `abstract_only_strict_identity_ids` 为空，70 篇严格论文均有完整论文级 PDF。
- 前端：会议摘要展示“会议摘要（非完整论文）”并说明不可当作完整论文；版本卡片显示内容类型、许可证状态和证据。

### 3.4 P2：许可证状态与来源证据（已通过）
- 173 条 verified 候选的许可证状态分布：`license_confirmed` 84 条，`open_access_status_known` 89 条，`license_unknown` 0 条，`restricted` 0 条。
- 许可证类别：`cc_by` 49、`open_license_other` 20、`cc_by_nc_nd` 8、`cc_by_nc` 3、`cc_by_nc_sa` 3、`cc_by_sa` 1、`unknown` 89。
- 明确区分“全文可免费访问”（`open_access_status_known`）和“许可证已确认”（`license_confirmed`）；未知许可证不冒充已确认，不自动宣称为可自由再分发；前端分别展示许可证状态、许可证证据、原始来源页面。
- 内容类型（173 条 verified 候选）：`published_version` 44、`preprint` 63、`accepted_manuscript` 45、`full_paper` 20、`conference_abstract` 1。

### 3.5 P2：R3-014 当前不可访问处理
- 历史审计：`https://www.biorxiv.org/content/biorxiv/early/2018/03/27/286583.full.pdf` HTTP 520 不可用。
- 封版回归线上实测：HTTP 200，27.6s，`result_state=free_pdf`，`verified_pdf_count=1`；同一个 bioRxiv URL 返回 `verified`、`identity_status=match`、`identity_basis=pdf_text_title_similar+author`、`preprint`、30 页、`is_full_paper=true`、`license_status=open_access_status_known`。
- 结论：该链接本次线上可访问且通过身份校验，按真实结果计入；此前 520 属于来源侧瞬时不可用，不保证未来永久可用；若未来不可用，状态分类会返回 `unavailable/no_free_fulltext`，不会误标 verified。

---

## 4. 200 篇固定测试集真实线上回归

- 数据源：`phase8_round4_papers_200.json`（原 50 篇 F50-001..050 + 新增 150 篇 R3-001..150，SHA-256 `8075d8b3d38a3dffa994e47b66c030ead213c26862ed22eedc306287c1823470`）。
- 方法：真实 Railway 线上 API；每篇执行 4 类请求：标题检索 `GET /api/search/multi?mode=title`、关键词检索 `GET /api/search/multi?mode=keywords`、DOI 全文发现 `GET /api/search?doi=`、非 DOI 身份发现 `POST /api/fulltext/discover`。
- 限速：遵守线上 `RATE_LIMIT_PER_MINUTE=20`，请求开始间隔 3.5s（约 17/min），8 篇一批；对 429/5xx 做有限退避重试并记录尝试次数。
- 原始主测结果完整保留于 `phase8_round4_final_online_results.json`；主测最后一批 8 篇遇到 Railway 瞬时 HTTP 503（R3-143..150 部分端点），随后用完全相同的原始参数与固定数据集逐篇重测（`phase8_round4_final_recheck.json`），8/8 恢复 HTTP 200；**未修改主测原始 JSON**，另生成对账视图 `phase8_round4_final_reconciled_results.json` 用于封版指标。主测首次通过率与对账指标分别列明。

### 4.1 核心指标（封版对账后）
| 指标 | 结果 | 口径说明 |
|---|---:|---|
| DOI 元数据命中 | 200/200（100.0%） | 主测首次 193/200；8 篇最后批次 503 重测后 200/200 |
| 标题检索前 10 命中 | 200/200（100.0%） | DOI 精确或规范化标题精确/相似度≥0.92 命中前10；与旧报告199/200差异来自匹配实现，非放宽论文样本 |
| 关键词检索前 10 命中 | 90/200（45.0%） | 目标论文进入前10 |
| 非 DOI 发现匹配目标 DOI | 193/200（96.5%） | 主测首次 188/200；503 重测后 193/200 |
| 全文候选覆盖 | 199/200（99.5%） | DOI 全文发现 candidate_count>0 |
| PDF 候选独立论文 | 145/200（72.5%） | 至少一个非空 pdf_url |
| 有已验证 PDF 的独立论文 | 70/200（35.0%） | 至少一个 is_verified_pdf=true |
| verified 候选条目 | 173 | 同一论文多来源可能多条，不等于独立论文 |
| 去重后唯一 PDF URL | 133 | 规范化 URL 去重；不等于论文数 |
| 严格身份确认免费全文（论文级） | **70/200（35.0%）** | is_verified_pdf=true 且 identity_status=match |
| 完整论文级严格免费全文 | **70/200（35.0%）** | 同上且 is_full_paper=true；本批无“仅会议摘要”论文 |
| 原 50 篇回归严格免费全文 | **20/50（40.0%）** | 独立审计基线 19/50（38.0%），+1 |
| 新增 150 篇严格免费全文 | **50/150（33.3%）** | 独立审计身份有效 52/150（34.7%）/当前可访问51/150（34.0%） |

### 4.2 状态分布（200 篇）
- `free_pdf`：70
- `landing_only`：104
- `no_free_fulltext`：21
- `pdf_unverified`：5
- 合计 200；所有 200 篇对账后 4 类请求 HTTP 均为 200（首次主测 8 篇最后批次的部分端点 503 已单独记录并重测）。

### 4.3 与独立审计基线对比
- 独立审计原始记录：72/200（36.0%）；修正 R3-035 误判后身份有效 71/200（35.5%）；再剔除 R3-014 当前不可访问后当前可访问 70/200（35.0%）。
- 封版最终：70/200（35.0%），相对原始 72 少 2（R3-035 不再计入、R3-014 本次恢复计入；其他变化见下），相对身份有效 71 少 1，相对当前可访问 70 持平。
- 相对独立审计 71 篇身份有效基线：
  - **新增 6 篇**：`F50-005`、`F50-011`、`F50-023`、`F50-046`、`R3-124`、`R3-127`
  - **丢失 7 篇**：`F50-006`、`F50-015`、`F50-047`、`R3-007`、`R3-016`、`R3-019`、`R3-038`
  - 净变化：-1 篇（严格身份确认免费全文）；按当前可访问比较净变化 0（R3-014 恢复 +1）。
- 丢失 7 篇单独原链接复核结果（`phase8_round4_final_lost7_recheck.json`，主测指标不修改）：
  | 论文 | 主测时状态 | 单独 `/api/pdf/verify` 复核 | 说明 |
  |---|---|---|---|
  | F50-006 | unavailable | **verified**（HTTP 200） | 主测时上游瞬时不可用；单链可恢复，但主测未计入 |
  | F50-015 | unavailable/unverified | **unverified**（HTTP 206） | PDF 有效但新标准下缺作者/年份身份证据，不计 verified |
  | F50-047 | unavailable | **unverified**（HTTP 206） | PDF 有效但缺作者身份证据，不计 verified |
  | R3-007 | unavailable | **verified**（HTTP 206） | 主测时 MDPI/HAL 上游瞬时不可用；单链可恢复，主测未计入 |
  | R3-016 | invalid/unavailable | **verified**（HTTP 200；另一链接 unverified） | 主测时 ETH/Lund 上游失败；单链可恢复，主测未计入 |
  | R3-019 | unavailable | **unverified**（HTTP 206） | PDF 有效但身份证据不足，不计 verified |
  | R3-038 | blocked/unavailable | **unavailable**（超时） | 来源超时，不可计 verified |
- 说明：F50-015/F50-047/R3-019 在旧版（修复前）记录为 verified，本次单链复核在**新严格标准**下为 `unverified`（PDF 有效，但身份证据不符合新标准），因此本批主测也符合更严格标准；未将 unverified 当作 verified。F50-006/R3-007/R3-016 单链复核可恢复，说明主测丢失部分源于长测期间上游瞬时失败，未回填主测数字。

### 4.4 新增来源贡献（verify 条目口径）
| provider | verified 候选条目数 | 覆盖独立论文数 | 独占严格身份确认论文数 |
|---|---:|---:|---:|
| openalex | 78 | 58 | 22 |
| openaire_graph | 52 | 36 | 10 |
| openaire | 23 | 18 | 0 |
| arxiv | 11 | 11 | 0 |
| doaj | 7 | 7 | 0 |
| semantic_scholar | 2 | 2 | 0 |

- 同一篇论文被多个来源同时找到时只计 1 篇独立论文；独占贡献按该论文所有 verified 候选仅来自该 provider 计算。
- CORE/OpenAlex API Key 未配置；CORE 仍为 `not_configured`，未伪造其命中；本次没有新增付费额度或费用。

---

## 5. 失败用例与已知问题

1. **主测最后批次 8 篇 503**：R3-143..R3-150 的 DOI 全文/非 DOI 端点遇到 Railway 瞬时 503；单独重测 8/8 恢复 HTTP 200；已保留首次结果和重测文件，未篡改首次记录。该现象说明 Railway/上游在长测高负载下仍可能出现瞬时 503，客户端测试需允许有限重试。
2. **7 篇回归丢失**：4 篇为上游链接不可用/超时或身份证据不足（见 4.3），3 篇单链可恢复但主测未计入；这是真实波动，不应为凑数放宽标准。
3. **严格标准副作用**：旧版依赖“标题子串+年份”的论文在修复后转为 `unverified`/`mismatch`（例如 R3-035 为不同论文直接 mismatch；F50-015/F50-047/R3-019 文件有效但身份证据不足）。这是预期的严格性提升，不计为 verified。
4. **标题检索匹配口径**：本次脚本 top10 判定使用目标 DOI 精确匹配或规范化标题相似度≥0.92，得到 200/200；旧报告使用不同匹配器得到 199/200。该差异属于度量实现，未更换样本；建议后续固定统一匹配器。
5. **无 API Key 来源限制**：CORE 未配置；OpenAlex 每日免费额度有限；Semantic Scholar 匿名池 429；本次未使用或购买 API Key。
6. **R3-014 可用性波动**：bioRxiv 链接历史上曾 HTTP 520，本次恢复 verified；未来可能再次不可用，系统会按 unavailable 不将其计为 verified。
7. **测试环境限制**：本地 Windows 测试机中途离线，首次本地 200 篇 partial 数据不可用；封版 200 篇数据来自云主机同线上环境真实请求，可能因来源 IP/上游瞬时状态与本地历史结果存在差异；本报告已明确区分本地已执行测试（208 passed、JS 语法检查、本地真实 PDF 解析）与云主机线上回归。

---

## 6. 交付与回滚

### 6.1 原始证据文件
- `phase8_round4_final_online_results.json`：主测原始首轮 200 篇结果（未修改）
- `phase8_round4_final_recheck.json`：8 篇 503 逐篇重测记录
- `phase8_round4_final_reconciled_results.json`：对账视图（明确标注替换字段）
- `phase8_round4_final_source_diagnostics.json`：回归后 `/api/sources/status` 原始响应
- `phase8_round4_final_metrics.json`：核心指标及基线对比
- `phase8_round4_final_paper_by_paper.csv`：200 篇逐篇统计
- `phase8_round4_final_lost7_recheck.json`：7 篇丢失论文单链复核
- `phase8_round4_final_r3_035_verify.json`：R3-035 错误 PDF 线上单链验证证据
- `phase8_round4_final_release_report.md`：本报告
- `phase8_round4_final_deployment.md`：部署记录与回滚方案

### 6.2 回滚方案
- 代码回滚：`git revert faa05d5` 或重新部署上一业务基线 `1a299ca`（上一文档部署 `c012a43`）。
- Railway：由于无数据库结构迁移，回滚仅需一次代码部署，不涉及数据迁移回退；现有 PostgreSQL 用户、文献、收藏、笔记数据不受影响。
- 缓存：新版本缓存键已升级为 `pdf:check:v11`、`search:doi:v11`、`search:multi:v11`、`sources:status:v13`；回滚到旧代码自动使用旧键 `v10/v12`，新键缓存不会污染旧逻辑，建议回滚后按需清理旧缓存。
- 回滚后复测：`/health`、`/api/sources/status`、一篇 DOI 检索与 PDF 验证，确认返回结构回到 `1a299ca` 版本。

## 7. 最终判定
- P0（R3-035 身份误判）：**已修复并通过线上单链与 200 篇回归验证**。
- P1（MIT DSpace 官方直链）：**已修复，F50-005/F50-011 均恢复 verified；F50-046 亦恢复**。
- P1（会议摘要分类）：**已区分，F50-035 首选 HAL 完整论文，EGU 摘要标注 conference_abstract 且不计完整论文**。
- P2（许可证状态与前端）：**已补充，verified 条目无 license_unknown，前端展示内容类型与许可证状态**。
- P2（R3-014）：**本次线上恢复 verified，按真实结果计入并注明波动**。
- 封版回归：**200/200 HTTP 200（对账后）；严格身份确认免费全文 70/200（35.0%），原 50 篇 20/50（40.0%），新增 150 篇 50/150（33.3%）；PDF 身份误判 R3-035 已归零；未放宽标准**。
- 建议：可正式结束第八阶段第四轮封版，**暂不自动进入第九阶段**；如需把单链可恢复的 F50-006/R3-007/R3-016 纳入，应作为上游瞬时故障单独说明，不能冒充主测首次通过。
