# PaperFind 第八阶段第二轮补强：最终数据审计报告

审计日期：2026-12-22（Asia/Shanghai）
线上地址：https://paperfind-production.up.railway.app/
线上功能版本：`82a2faa`（Deployment `8ce6660a-43d5-45c3-a65c-d923cf14cc13`，SUCCESS）；最终文档提交 `645162e`（Deployment `3eb4cd25-7142-4441-bc1a-e54d2cb14f37`，SUCCESS）
审计范围：只做数据核查与真实链接复核，**未修改业务代码、未进入第九阶段、未修改原始 JSON、未购买或产生任何 API 费用**。

## 一、审计结论摘要

| 问题 | 审计结论 |
| --- | --- |
| 2/50 → 20/50（+18）与“净增 9 篇”是否矛盾 | **不矛盾，分属两个集合口径**：+18 = 9 篇“第一轮已验证但身份未确认→第二轮严格确认（升级）” + 9 篇“第一轮未 verified→第二轮严格确认（全新）”；净增 9 篇是第二轮严格验证集合减去第一轮旧口径 verified 集合（旧集合包含 9 篇后来升级的论文 + 2 篇原本严格 + 1 篇丢失 F50-044）。详见 `phase8_round2_strict_identity_reconciliation.md` 与逐篇 CSV。 |
| 12/50 → 20/50（+8）是否正确 | **正确，但需要区分旧口径与严格口径**：旧报告口径下 12→20 净增 8 = 全新 9 篇 − 丢失 1 篇（F50-044）；同时有 9 篇“身份从未确认升级为严格确认”不改变旧 verified 成员集合。若统一按严格身份口径重算两轮：**第一轮 2/50、第二轮 20/50，净增 18 篇**。 |
| 是否存在历史误判 | **是，F50-044（10.1002/adhm.202501014）** 第一轮 3 条 Zenodo 候选均为 `identity_status=unverified`，旧口径仍计为 `verified/free_pdf`；第二轮这些链接不可用/未确认，已剔除。第一轮旧 verified 12 篇中有 10 篇没有严格身份依据（含 F50-044 和 9 篇升级论文）。 |
| 去重变化 | 第一轮已验证条目 18 条 → 精确唯一 URL 16 个 → 规范化文件 16 个（summary 16）。第二轮已验证条目 48 条 → 精确唯一 URL 37 个 → 规范化文件 35 个（summary 35，`canonical_url` 去掉 query）。论文数始终按独立论文 ID 统计（20 篇，不把同一论文多 URL/多来源算多篇）。 |
| 样本状态变化 | 50 个样本 ID、DOI、标题与国家/学科分布完全未更换；实时外部 API 状态有正常波动：关键词前 10 命中 23→22、非 DOI 匹配目标 DOI 45→44，F50-044 从旧 verified 变为 `landing_only`，这些均保留原始记录未改写。 |
| 20 篇严格身份确认 PDF 链接 | 20 篇共 48 条已验证候选、37 个精确唯一 URL、35 个规范化文件；**37/37 个精确 URL 在本轮复核中均重新取得有效 PDF 并通过正文身份核验（`identity_status=match`）**：本地直连通过 19 个、本地 Range 重试通过 3 个、通过 Railway `/api/pdf/verify` 线上复核通过 15 个；无最终不可达链接。 |
| 新来源参与 vs 独占 | `OpenAIRE Graph v2` 参与 7 篇已验证论文（8 条条目），第二轮独占仅 **F50-005 1 篇**，但 F50-005 第一轮已由基线 OpenAlex 验证，**严格净新增独占 0 篇**；`OSF Preprints` 参与 F50-015 1 篇（1 条），独占 0 篇；两者合计参与 8 篇，**严格仅靠新来源净新增 0 篇**。不能把参与 8 篇说成独占 8 篇。 |
| 404 / 403 / 429 / 超时影响 | 50 篇 200 次业务请求全部 HTTP 200；各来源内部有 429/超时/403 失败，但**没有使整次检索失败**（失败隔离，状态如实记为 rate_limited/timeout/forbidden，不计为命中）。具体汇总见第五节；代表性候选复核 8 条全部未判 verified，其中 1 条 404 判 unavailable。 |

---

## 二、统计口径与集合对账（2→20、净增 9、12→20）

### 2.1 统一口径定义

- **第一轮旧口径 verified/free（原始 JSON 原值，不修改）**：`is_verified_pdf=true`；当时旧规则只排除 `identity_status=mismatch`，`identity_status=unverified` 仍可标为 verified。
- **第一轮严格身份确认（审计重算，不改原始 JSON）**：同一批第一轮候选中，要求 `is_verified_pdf=true` 且 `identity_status=="match"`。重算结果 2 篇（F50-045、F50-046）。
- **第二轮严格身份确认 / verified / free**：第二轮要求文件结构有效且 PDF 正文身份证据匹配（`identity_status=="match"`）；结果 20 篇，三者同一集合（20 篇）。
- **独立论文**：以 `paper_id` 去重；同一篇论文多个来源、多个 URL、多个版本只算 1 篇。

### 2.2 四个互斥分类（50 篇全集）

| 分类 | 数量 | 论文 ID | 对 2→20 的贡献 | 对旧 12→20 的贡献 |
| --- | ---: | --- | ---: | ---: |
| retained_strict：第一轮严格且第二轮严格 | 2 | F50-045、F50-046 | 0（原有严格） | 保留 2 |
| upgraded_verified_to_strict：第一轮旧 verified 但非严格 → 第二轮严格 | 9 | F50-001、F50-003、F50-005、F50-011、F50-017、F50-019、F50-022、F50-047、F50-050 | **+9** | 0（原已在旧 verified 集合，仅身份升级） |
| net_new_strict_verified：第一轮未 verified → 第二轮严格 | 9 | F50-006、F50-014、F50-015、F50-030、F50-035、F50-037、F50-040、F50-041、F50-042 | **+9** | **+9** |
| lost_old_verified：第一轮旧 verified → 第二轮未 verified | 1 | F50-044 | 0 | **−1** |
| not_verified_both_rounds：两轮均未 verified | 29 | 其余 29 篇（逐篇见 CSV） | 0 | 0 |

**校验等式**：

- 第一轮旧 verified = 2 + 9 + 1 = **12**
- 第二轮严格 verified = 2 + 9 + 9 = **20**
- 严格身份增量 = 9（升级）+ 9（全新）= **+18**（2 → 20）
- 旧 verified 集合增量 = 9（全新）− 1（丢失）= **+8**（12 → 20）
- 50 篇 = 20（第二轮严格）+ 29（两轮均未）+ 1（第一轮旧 verified 后丢失）= **50**

### 2.3 逐篇证据入口

- 完整 50 篇逐篇对照：`phase8_round2_paper_by_paper_audit.csv`（含两轮 result_state、verified/strict/legal_free、DOI 匹配、非 DOI 匹配、来源、身份依据、提取 DOI、版本类型、许可、复核状态、变化分类）。
- 20 篇严格确认逐篇分解与 F50-044 说明：`phase8_round2_strict_identity_reconciliation.md`。

### 2.4 历史误判、去重变化、样本状态核实

1. **历史误判**：
   - 第一轮旧口径 verified 12 篇中仅 F50-045、F50-046 有 `identity_status=match`（旧验证只看文件头/结构）；其余 10 篇为 `identity_status=unverified` 仍被计为 verified/free。
   - **F50-044** 第一轮 3 条已验证候选均来自 OpenAlex 指向 Zenodo 的链接，身份均为 `unverified`；第二轮候选身份/访问复核不再通过（2 条 Zenodo 链接 unavailable，Wiley/EuropePMC blocked 等），因此第二轮 `landing_only` 且 `verified=0`。这是旧口径假阳性剔除，不是真实有效全文回退；**第一轮原始 JSON 保留 `verified_pdf_count=3 / free_pdf` 不改**。
   - 9 篇升级论文第一轮文件本身有效（例如 arXiv/econstor/ORA/Diposit 等有效 PDF），但第一轮仅查文件头未取得正文身份证据；第二轮 PyMuPDF 正文解析确认了 DOI 或完整标题+作者，因此升级为严格确认。它们不是“新增发现”，而是“身份从待确认变为确认”。
2. **去重变化**：
   - 第一轮：18 条已验证候选 → 16 个精确唯一 URL → 16 个规范化文件（无 query 重复）。
   - 第二轮：48 条已验证候选 → 37 个精确唯一 URL → 35 个规范化文件。精确 URL 37→规范化 35 的差异来自 `canonical_url` 去掉 query string：F50-030 的 `mdpi.com/.../pdf?version=...` 与 `/pdf` 合并为 1 个 canonical URL（2 raw→1 canonical）；F50-041 的 `mdpi.com/.../pdf?version=...` 与 `/pdf` 合并（3 raw→2 canonical，`mdpi-res.com` 是不同 URL）。
   - 论文级去重不依赖 URL：第二轮 48 条已验证候选落在 20 个独立 `paper_id` 上；不把同一论文的 arXiv/OpenAlex/OpenAIRE 多版本或同 URL 多来源算作多篇论文。20 篇复核仍按 37 个精确 URL 逐一访问（因为带 query 与不带 query 的 URL 可能响应不同），最终 37/37 通过。
3. **样本状态变化**：
   - 样本完全相同（`phase8_followup_papers_50.json`，50 个 ID/DOI/国家/学科未变）。
   - 实时网络/上游波动导致非核心检索计数微调：关键词前 10 命中 23→22、非 DOI 精确匹配目标 DOI 45→44、F50-044 丢失；均来自真实线上 API 返回，未修改第一轮结果，也未通过替换样本消除差异。

### 2.5 “合法免费全文”12→20 的核实

| 统计方法 | 第一轮 | 第二轮 | 差值 | 说明 |
| --- | ---: | ---: | ---: | --- |
| 原报告旧口径 verified/free | 12 | 20 | +8 | +9 全新、−1 丢失；9 篇升级不改变旧集合成员 |
| 两轮都按严格身份口径重算 | **2** | **20** | **+18** | 第一轮严格仅 F50-045/F50-046；第二轮 20 篇全部 `identity_status=match` |
| 第一轮旧 verified 中无严格身份证据 | 10 | — | — | 旧口径只看文件有效，不看正文身份 |
| 第一轮误判（身份未确认仍 verified） | 1（F50-044） | 0 | −1 | 第二轮剔除 |
| 第一轮严格身份确认 | 2 | — | — | F50-045、F50-046 |

> “合法免费全文”在本报告中指 `result_state=free_pdf` 且 PDF 通过严格正文身份核验（可合法免费获取）；不等于“允许再分发”。第二轮 48 条已验证候选中许可为 unknown 24 条、cc_by 12 条、cc_by_nc_sa 4 条、open_license_other 4 条、cc_by_nc_nd 2 条、cc_by_nc 2 条；unknown 许可不宣称可再分发。

---

## 三、20 篇严格身份确认论文逐篇复核

### 3.1 复核方法

- 对象：第二轮 20 篇严格身份确认论文的全部已验证候选 URL，共 **48 条候选 / 37 个精确唯一 URL / 35 个规范化文件**。
- 第一轮本地直连审计（`phase8_round2_pdf_link_recheck.json`）：对 37 个精确 URL 直接 GET（跟随重定向，最大 30 MB），检查 HTTP 状态、Content-Type、文件头 `%PDF-`、末尾 `%%EOF`、PyMuPDF 可打开页数、危险动作扫描、提取前 2 页正文；用与线上相同的 `identify_pdf_identity` 核对目标 DOI/标题/作者/年份/期刊。
- 本地第一轮失败的链接，用与应用一致的 Range 头（`Range: bytes=0-`、`Accept: application/pdf`）第二次本地复核（`phase8_round2_pdf_link_recheck_pass2.json`）。
- 本地网络仍不可达的 15 个 URL（HAL 超时、csecurity 超时、uniroma 403、CSIC 502 等），调用线上 Railway `POST /api/pdf/verify` 复核（`phase8_round2_pdf_link_recheck_online.json`）；该接口对每个 URL 独立返回验证/身份依据，没有绕过访问限制，也没有将失败链接算作成功。
- 复核是审计时点的实时结果，与第二轮 50 篇测试时点的原始 JSON 分开保存；不覆盖原结果。

### 3.2 复核结果汇总

| 项目 | 结果 |
| --- | ---: |
| 严格身份确认论文 | 20 篇 |
| 已验证候选条目 | 48 条 |
| 精确唯一 URL | 37 个 |
| 规范化文件 | 35 个 |
| 本地直连复核通过（有效 PDF + `identity_status=match`） | 19 个 URL |
| 本地 Range 重试通过（MIT DSpace 3 个 URL 返回 206 PDF） | 3 个 URL |
| Railway 线上 `/api/pdf/verify` 复核通过 | 15 个 URL |
| **最终复核通过** | **37/37 URL（100%），覆盖 20/20 论文** |
| 最终复核身份不匹配 / 无效 PDF / 不可达 | **0 / 0 / 0** |
| 发现危险动作（`/JavaScript`、`/Launch`、`/EmbeddedFile`、`/OpenAction`） | 0 |
| 本地第一轮 HTTP 状态分布 | 200:20、405:3、403:1、502:1、网络超时/连接失败:12 |
| 本地第二轮 Range 重试状态分布 | 206:3、网络超时/连接失败:13、403:1、502:1 |
| 线上 API 复核状态 | 15/15 API HTTP 200，15/15 `verified` + `identity_status=match` |

**过程说明（不隐藏）**：
- F50-005、F50-011、F50-014 的 MIT DSpace `/download` 在本地不带 Range 的 GET 返回 HTTP 405；带 `Range: bytes=0-` 后返回 HTTP 206、真实 PDF 并通过正文身份核验，因此记为本地 Range 重试通过。
- F50-030 的第二个 MDPI `/pdf` URL 本地首轮返回 200 但只有 1865 bytes HTML（非 PDF），被本地判为无效；线上 `/api/pdf/verify` 复核返回 206 PDF、身份 `pdf_text_doi_exact` 通过；它已有第一轮 `/pdf?version=...` 有效 PDF，因此该论文并非依赖 HTML 判通过。
- 本地网络对部分 HAL/csecurity/uniroma/CSIC 链接存在连接超时、403 或 502；这些未被隐瞒，改由 Railway 线上验证接口复核并全部通过。最终 404 链接数量为 0；本地首轮 405/403/502 不是“404”。
- 20 篇论文全部 37 个精确 URL 均独立复核；CSV 记录每篇的复核 URL 总数与通过数；无模拟数据。

### 3.3 20 篇逐篇复核表

| 编号 | DOI | 变化分类 | 第二轮来源 | 身份依据 | 条目/精确URL/规范化文件 | 本轮复核通过 URL（渠道） | 文件有效 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F50-001 | `10.59275/j.melba.2022-16cc` | upgraded → strict | arXiv; OpenAlex; OpenAIRE | pdf_text_title_exact+author | 3 / 2 / 2 | 2/2（local_pass1） | True |
| F50-003 | `10.1039/c7sc03542j` | upgraded → strict | arXiv; OpenAlex; OpenAIRE | pdf_text_title_exact+author | 3 / 2 / 2 | 2/2（local_pass1） | True |
| F50-005 | `10.1093/cybsec/tyab024` | upgraded → strict | OpenAIRE Graph v2 | pdf_text_doi_exact | 1 / 1 / 1 | 1/1（local_pass2_range） | True |
| F50-006 | `10.28925/2663-4023.2019.4.8589` | net new strict | OpenAlex | pdf_text_doi_exact | 2 / 2 / 2 | 2/2（online_api） | True |
| F50-011 | `10.1080/10429247.2020.1860414` | upgraded → strict | OpenAlex | pdf_text_doi_exact | 1 / 1 / 1 | 1/1（local_pass2_range） | True |
| F50-014 | `10.3982/te436` | net new strict | OpenAlex | pdf_text_doi_exact | 2 / 2 / 2 | 2/2（local_pass1; local_pass2_range） | True |
| F50-015 | `10.1177/19485506241248271` | net new strict | OpenAlex; OSF Preprints | pdf_text_title_exact+author | 2 / 2 / 2 | 2/2（local_pass1） | True |
| F50-017 | `10.1029/2025jh000864` | upgraded → strict | OpenAlex; OpenAIRE Graph v2 | pdf_text_doi_exact | 2 / 1 / 1 | 1/1（local_pass1） | True |
| F50-019 | `10.1093/cybsec/tyac004` | upgraded → strict | OpenAlex | pdf_text_doi_exact | 1 / 1 / 1 | 1/1（local_pass1） | True |
| F50-022 | `10.1080/23311916.2018.1477448` | upgraded → strict | OpenAlex | pdf_text_doi_exact | 1 / 1 / 1 | 1/1（local_pass1） | True |
| F50-030 | `10.3390/jcm13113295` | net new strict | OpenAlex; OpenAIRE | pdf_text_doi_exact | 3 / 2 / 1 | 2/2（local_pass1; online_api） | True |
| F50-035 | `10.1029/2024jh000264` | net new strict | OpenAIRE Graph v2; OpenAlex; OpenAIRE; HAL | pdf_text_doi_exact; pdf_text_title_exact+author | 7 / 5 / 5 | 5/5（online_api） | True |
| F50-037 | `10.3390/jcp5020015` | net new strict | OpenAIRE | pdf_text_doi_exact | 1 / 1 / 1 | 1/1（local_pass1） | True |
| F50-040 | `10.1080/00036846.2021.1922586` | net new strict | OpenAIRE Graph v2; OpenAlex; OpenAIRE | pdf_text_title_exact+author | 4 / 4 / 4 | 4/4（online_api） | True |
| F50-041 | `10.3390/jcm9072078` | net new strict | OpenAlex; OpenAIRE Graph v2; OpenAIRE | pdf_text_doi_exact | 5 / 3 / 2 | 3/3（local_pass1） | True |
| F50-042 | `10.1109/jbhi.2025.3577328` | net new strict | OpenAlex; arXiv | pdf_text_title_exact+author | 2 / 2 / 2 | 2/2（local_pass1） | True |
| F50-045 | `10.1080/13504851.2017.1403555` | retained strict | OpenAlex; OpenAIRE | pdf_text_doi_exact | 2 / 1 / 1 | 1/1（local_pass1） | True |
| F50-046 | `10.1080/09537325.2017.1313405` | retained strict | OpenAIRE Graph v2; OpenAlex | pdf_text_doi_exact | 2 / 1 / 1 | 1/1（online_api） | True |
| F50-047 | `10.1080/00036846.2019.1588949` | upgraded → strict | OpenAlex; OpenAIRE Graph v2 | pdf_text_title_exact+author | 2 / 1 / 1 | 1/1（local_pass1） | True |
| F50-050 | `10.28925/2663-4023.2024.23.310317` | upgraded → strict | OpenAlex | pdf_text_doi_exact | 2 / 2 / 2 | 2/2（online_api） | True |

> 全部 URL、HTTP 状态、字节数、页数、提取 DOI/标题、复核渠道见 `phase8_round2_pdf_link_recheck.json`、`phase8_round2_pdf_link_recheck_pass2.json`、`phase8_round2_pdf_link_recheck_online.json`。

---

## 四、新增来源参与贡献 vs 独占贡献

完整机器可读数据：`phase8_round2_source_incremental_audit.json`（`new_fulltext_sources`、`fulltext_sources`、`metadata_sources`、`new_metadata_source_net_new`）。

### 4.1 新增全文来源

| 来源 | 参与验证论文（至少一条已验证候选） | 参与篇数 / 条目数 | 第二轮独占（仅该来源有已验证候选） | 严格“仅靠该来源净新增”（独占且第一轮未 verified） |
| --- | --- | --- | --- | --- |
| **OpenAIRE Graph v2** (`openaire_graph`) | F50-005、F50-017、F50-035、F50-040、F50-041、F50-046、F50-047 | **7 篇 / 8 条** | **F50-005（1 篇）** | **0 篇**（F50-005 第一轮已由 OpenAlex 验证，本轮属于身份升级而非净新增） |
| **OSF Preprints** (`osf_preprints`) | F50-015 | **1 篇 / 1 条** | 无（F50-015 同时有 OpenAlex 已验证候选） | **0 篇** |
| **新增来源合计** | F50-005、F50-015、F50-017、F50-035、F50-040、F50-041、F50-046、F50-047 | **8 篇 / 9 条** | 仅 OpenAIRE Graph 对 F50-005 独占（1 篇；非净新增） | **0 篇** |

**为什么参与 8 篇而严格净新增为 0**：
- 8 篇中 F50-005 在本轮只有 OpenAIRE Graph 已验证候选（独占），但第一轮已由基线 OpenAlex 验证；其余 7 篇都同时有基线 OpenAlex（及 OpenAIRE/HAL 等）已验证候选；OSF 的 F50-015 也同时有 OpenAlex 已验证候选。
- 因此“新增来源参与贡献”= **8 篇**，“第二轮独占”= **1 篇（F50-005）**，“严格净新增独占（vs 第一轮）”= **0 篇**。这三个数不能混用；本轮没有达到“新来源严格净新增 >0”的目标。

### 4.2 既有全文来源的独占/净增对照（说明净增 9 篇真正来自哪里）

| 来源 | 参与已验证论文数（篇） | 条目数 | 第二轮独占已验证论文 | 其中相对第一轮的净新增独占 |
| --- | ---: | ---: | --- | --- |
| OpenAlex | 18 | 23 | F50-006、F50-011、F50-014、F50-019、F50-022、F50-050 | **F50-006、F50-014（2 篇）** |
| OpenAIRE（legacy） | 8 | 12 | F50-037 | **F50-037（1 篇）** |
| OpenAIRE Graph v2（新增） | 7 | 8 | F50-005 | 0 |
| arXiv | 3 | 3 | 0 | 0 |
| HAL | 1 | 1 | 0 | 0 |
| OSF Preprints（新增） | 1 | 1 | 0 | 0 |

> 其余 6 篇净新增（F50-015、F50-030、F50-035、F50-040、F50-041、F50-042）由多个来源共同覆盖（均包含 OpenAlex 或 OpenAIRE 等基线来源）。结论：本轮 12→20 的净增 9 篇主要来自 **PDF 正文身份核验规则修复**（使 9 篇已存在但身份未确认的 PDF 升级）和 **既有源候选在严格核验下新增通过**；新增来源贡献了更宽的候选与 8 篇参与验证，但没有产生严格独占净新增。

### 4.3 新增元数据来源净新增（不是全文来源）

| 检索模式 | 净新增目标论文（进入前 10 且仅由新元数据来源覆盖） | 证据（目标来源/排名） |
| --- | --- | --- |
| 标题检索 | **F50-036（1 篇）** | 目标来源 OpenAIRE，rank 1 |
| 关键词检索 | **F50-044、F50-047（2 篇）** | F50-044：Europe PMC，rank 1；F50-047：OpenAIRE，rank 1 |

---

## 五、所有来源超时、429、403、404 汇总及整体影响

### 5.1 50 篇测试的 200 次真实业务请求（原始 JSON 状态消息统计）

**元数据检索（50 标题 + 50 关键词 = 100 次请求/来源）**

| 来源 | 状态分布 | 429 | 超时 | 403 | 404 | 是否影响整次请求 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Crossref | ok 94，rate_limited 6 | 6 | 0 | 0 | 0 | 否，单来源失败隔离 |
| OpenAlex | ok 70，rate_limited 30 | 30 | 0 | 0 | 0 | 否 |
| PubMed | ok 67，empty 33 | 0 | 0 | 0 | 0 | 否 |
| arXiv | ok 54，empty 46 | 0 | 0 | 0 | 0 | 否 |
| Semantic Scholar | ok 11，rate_limited 89 | 89 | 0 | 0 | 0 | 否（但元数据严重限流） |
| OpenAIRE | ok 100 | 0 | 0 | 0 | 0 | 否 |
| Europe PMC | ok 66，empty 32，timeout 2 | 0 | 2 | 0 | 0 | 否 |
| DOAJ | ok 52，empty 42，error 4，forbidden 1，timeout 1 | 0 | 1 | 1 | 0 | 否 |
| CORE | not_configured 100（未调用） | 0 | 0 | 0 | 0 | 否（未配置，不计零命中） |
| **元数据合计事件** | — | **125** | **3** | **1** | **0** | 全部业务请求仍 HTTP 200 |

**DOI 全文发现（50 次查询）**

| 来源 | 状态分布 | 超时 | 429 | 403 | 404 | 是否影响整次请求 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| OpenAlex | ok 44，empty 6 | 0 | 0 | 0 | 0 | 否 |
| Unpaywall | ok 44，empty 6 | 0 | 0 | 0 | 0 | 否 |
| OpenAIRE | ok 42，empty 8 | 0 | 0 | 0 | 0 | 否 |
| OpenAIRE Graph v2 | ok 36，empty 14 | 0 | 0 | 0 | 0 | 否 |
| Semantic Scholar | ok 48，empty 2 | 0 | 0 | 0 | 0 | 否 |
| PubMed Central | ok 11，empty 37，error 2（消息均为 429） | 0 | 2 | 0 | 0 | 否 |
| DOAJ | ok 8，empty 39，timeout 3 | 3 | 0 | 0 | 0 | 否 |
| Europe PMC | ok 7，empty 43 | 0 | 0 | 0 | 0 | 否 |
| HAL | ok 5，empty 44，timeout 1 | 1 | 0 | 0 | 0 | 否 |
| arXiv | ok 4，empty 46 | 0 | 0 | 0 | 0 | 否 |
| Figshare | ok 3，empty 47 | 0 | 0 | 0 | 0 | 否 |
| OSF Preprints | ok 1，empty 48，timeout 1 | 1 | 0 | 0 | 0 | 否 |
| Zenodo | ok 1，empty 28，timeout 21 | 21 | 0 | 0 | 0 | 否 |
| bioRxiv/medRxiv | empty 50 | 0 | 0 | 0 | 0 | 否 |
| CORE | skipped 50（未配置） | 0 | 0 | 0 | 0 | 否 |
| OpenAlex 全文存档 | skipped 50（未配置） | 0 | 0 | 0 | 0 | 否 |
| **全文合计事件** | — | **26** | **2** | **0** | **0** | 全部业务请求仍 HTTP 200 |

> 50 篇测试中四类业务接口 `title_search`/`keyword_search`/`doi_fulltext`/`non_doi_discovery` 均 50/50 HTTP 200；以上 429/超时/403 仅出现在单来源状态中，已被隔离并标记失败/空/限流，不计为成功命中。

### 5.2 线上 `/api/sources/status` 30 天窗口汇总（2026-12-21T15:07:40Z）

| 类别 | 来源数 | attempts | errors | timeout_count | rate_limit_count(429) | forbidden_count(403) | budget_limit_count | 404 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 元数据来源 | 9 | 2426 | 626 | 199 | 352 | 4 | 50（OpenAlex 预算/429 子集） | 状态接口无单独 404_count 字段；50 篇原始消息 0 次 |
| 全文来源 | 18 | 1465 | 100 | 96 | 3 | 0 | 0 | 状态接口无单独 404_count 字段；50 篇原始消息 0 次 |

主要高错误来源（30 天窗口）：元数据 Semantic Scholar 289/314 错误（92.0%，289 次 429）、OpenAIRE 124/314（39.5%）、OpenAlex 102/319（32.0%，其中 rate_limit_count 52）、Europe PMC 76/315、DOAJ 24/315、Crossref 11/317；全文 OpenAIRE 48/113（42.5% 超时）、Zenodo 25/113（22.1% 超时）、Europe PMC 17/113、DOAJ 4/113、PMC 3/113（429）、OSF 1/55、HAL 1/113、arXiv 1/113。完整逐来源数据见 JSON `error_audit.online_status_30d`。

### 5.3 404 专项与代表性候选复核

- `/api/sources/status` 当前没有独立的 `not_found_404_count` 字段（仅分 timeout/rate_limit/forbidden/budget）；不能伪造 404 总数。本次可核查证据：
  - 50 篇原始来源状态消息中，元数据与全文均 **0 条 404 消息**。
  - 第二轮 8 条代表/失败候选复核（`phase8_round2_verify_candidates_online.json`）：**1 条 HTTP 404**（F50-038，`https://jcsm.aasm.org/doi/pdf/10.5664/jcsm.8864`）被判 `unavailable`、未判 verified；另 3 条 403（F50-034、F50-020、F50-010）判 `blocked`；3 条 `invalid`（F50-002 HTML 伪装；F50-040/F50-035 危险 PDF 动作）；2 条 `unavailable`（F50-023 超时、F50-038 404）。8/8 均未误判为 verified。
  - 20 篇严格身份论文的 37 个原始已验证链接本轮复核最终 **0 个 404**（37/37 有效匹配）；过程状态与渠道见第三节。
- **整体影响结论**：单来源 429/超时/403/404 会造成该来源降级或候选减少（例如 Semantic Scholar 元数据 89/100 次限流、Zenodo 全文 21/50 超时、OpenAIRE 全文 30 天 42.5% 超时），但**没有导致整次接口失败**：50 篇 200/200 业务请求 HTTP 200，元数据 50/50，全文候选 50/50；失败链接被拒绝而不进入 verified。检索延迟与部分来源候选数量确实受影响，未掩盖为“全部正常”。

---

## 六、审计结论与限制

1. 统计对账成立：**2→20（+18）= 9 升级 + 9 全新**；**净增 9 = 第二轮严格新增 9**；**旧口径 12→20（+8）= 全新 9 − 丢失 1**；同一严格口径重算两轮为 **2→20（+18）**。没有修改第一轮原始 JSON，也没有为了好看改口径。
2. 历史误判为 F50-044（旧口径 identity=unverified 仍计 verified，第二轮剔除）；其余 10 篇旧 verified 中 9 篇升级为严格身份，1 篇丢失。
3. 去重差异已定位：48 条已验证候选 → 37 个精确 URL → 35 个规范化文件（query 归一化导致 2 个差异）；论文级统计始终按 `paper_id` 去重（20 篇）。
4. 20 篇严格身份确认论文、37 个原始 URL 全部在审计时点复核可访问、有效 PDF、正文身份 `match`；本地网络限制通过线上 `/api/pdf/verify` 复核补足，过程与失败均保留在原始 JSON。
5. 新增来源严格仅靠新来源的净新增为 **0**（参与 8 篇，独占 1 篇且非净新增）；新增元数据来源净新增为目标 3 篇（标题 1、关键词 2），两者口径不同，不混淆。
6. 原始 JSON 全部保留，未覆盖、未模拟；本次只新增审计产物和复核原始 JSON，未改业务代码、未改数据库、未进入第九阶段。

## 七、交付文件

| 文件 | 说明 |
| --- | --- |
| `phase8_round2_paper_by_paper_audit.csv` | 50 篇逐篇对照（两轮状态、DOI/非 DOI 匹配、身份依据、来源、版本、许可、复核、变化分类，56 列） |
| `phase8_round2_strict_identity_reconciliation.md` | 2→20 vs 净增 9 vs 12→20 的口径对账、集合校验、第一轮 12 篇与 20 篇逐篇分解 |
| `phase8_round2_source_incremental_audit.json` | 新增来源参与/独占/严格净新增、全部全文与元数据来源统计、错误汇总、URL 复核汇总 |
| `phase8_round2_final_audit.md` | 本报告 |
| `phase8_round2_pdf_link_recheck.json` | 37 个 URL 本地第一轮真实复核原始结果 |
| `phase8_round2_pdf_link_recheck_pass2.json` | 本地 Range 头重试原始结果 |
| `phase8_round2_pdf_link_recheck_online.json` | Railway `/api/pdf/verify` 线上复核原始结果 |

审计用的原始输入保持不变：`phase8_online_50_results.json`、`phase8_round2_online_50_results.json`、`phase8_followup_papers_50.json`、`phase8_round2_online_source_diagnostics.json`、`phase8_round2_verify_candidates_online.json`。