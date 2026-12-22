# PaperFind 第八阶段第三轮：200 篇国外论文真实覆盖率测试报告

测试时间：2026-12-22T08:21:28Z（UTC）

线上地址：https://paperfind-production.up.railway.app　测试类型：真实 Railway 线上 API 测试（非 Mock；200 篇 = 原 50 篇回归 + 新增 150 篇；与本地测试分开保存）

数据集：`phase8_round3_papers_200.json`（原 50 篇回归 + 新增 150 篇；总 200 篇，200 篇已校验）

## 一、测试说明与真实数据

- 保留原 `phase8_followup_papers_50.json` 的 50 篇完全不变，作为回归测试。
- 新增 150 篇通过真实 Crossref REST API `/works`（共 95 次真实查询）按 `query.affiliation`（16 个国家的高校/科研机构）+ `query.bibliographic`（6 个新增学科）+ 日期过滤（2010–2025 多个年份段）获取；仅收录有真实 DOI、英文标题≥25字符、有作者、有年份且明确包含目标国外机构 affiliation 的 journal-article；排除中国目标机构。新增 150 篇按类别每类 25 篇：computer_science、artificial_intelligence、cybersecurity、medicine、engineering、economics_social；跨 5 个年份段；16 个国家。
- 每篇均执行 4 次真实线上请求：标题检索 `GET /api/search/multi?mode=title`、关键词检索 `GET /api/search/multi?mode=keywords`、DOI 全文发现 `GET /api/search?doi=`、非 DOI 全文发现 `POST /api/fulltext/discover`。共 200×4=800 次业务请求；无 Mock；原始逐篇响应保存在 `phase8_round3_online_200_results.json`。
- 严格身份确认免费全文：DOI 全文发现候选中 `is_verified_pdf=true` 且 `identity_status=="match"`（PDF 正文身份证据）；同时统计合法免费获取状态与来源/版本/许可。

**数据集分布（200 篇）**：

- 国家：{"USA": 26, "United Kingdom": 20, "Germany": 17, "France": 15, "Switzerland": 11, "Belgium": 11, "Netherlands": 12, "Italy": 10, "Spain": 11, "Sweden": 11, "Denmark": 11, "Canada": 9, "Australia": 9, "Japan": 9, "South Korea": 10, "Singapore": 8}
- 类别：{"cs_ai": 12, "cybersecurity": 31, "medicine": 36, "engineering": 35, "economics_social": 36, "computer_science": 25, "artificial_intelligence": 25}
- 年份段：{"2010-2013": 30, "2014-2017": 45, "2018-2020": 55, "2021-2023": 41, "2024-2025": 29}

## 二、总体验收指标

| 指标 | 200 篇整体 | 原 50 回归 | 新增 150 篇 | 建议目标 |
| --- | ---: | ---: | ---: | --- |
| DOI 元数据命中率 | 100.0% | 100.0% | 100.0% | ≥95% |
| 标题前 10 命中率 | 99.5% | 98.0% | 100.0% | ≥95% |
| 关键词前 10 命中率（标题 3 词派生查询） | 38.5% | 44.0% | 36.7% | 仅参考，不是标题指标 |
| 全文候选覆盖率 | 100.0% | 100.0% | 100.0% | ≥90% |
| 严格身份确认免费全文率 | 26.0% | 40.0% | 21.3% | 相比当前40%有实质提升 |

| 指标 | 200 篇 | 原 50 回归 | 新增 150 篇 |
| --- | ---: | ---: | ---: |
| DOI 元数据命中独立论文数 | 200 | 50 | 150 |
| 标题前 10 命中独立论文数 | 199 | 49 | 150 |
| 全文候选独立论文数 | 200 | 50 | 150 |
| PDF 候选独立论文数 | 142 | 45 | 97 |
| 严格身份确认免费全文独立论文数 | 52 | 20 | 32 |
| 已验证 PDF 候选条目数 | 107 | 52 | 55 |
| 规范化已验证文件数 | 78 | 36 | 42 |
| 合法免费全文独立论文数 | 52 | 20 | 32 |
| 作者接收稿论文数 | 21 | 7 | 14 |
| 机构库/仓储版本论文数 | 48 | 18 | 30 |
| 正式出版版论文数 | 21 | 9 | 12 |
| 非 DOI 精确匹配目标 DOI 论文数 | 192 | 44 | 148 |

**与原 50 篇（第二轮）对比**：

- 第二轮原 50 篇：严格身份确认免费全文 **20/50**（40.0%）；原报告口径 12 篇 verified 中包含非严格身份，严格口径为 2/50（4.0%）。

- 本轮回归原 50 篇：严格身份确认免费全文 **20/50**（40.0%）；与第二轮严格口径 20/50（40.0%）一致，说明原 50 篇回归无退化。

- 本轮新增 150 篇：严格身份确认免费全文 **32/150**（21.3%）。

- **目标达成结论（如实）**：DOI 元数据（100% vs ≥95%）、标题前 10（99.5% vs ≥95%）、全文候选覆盖率（100% vs ≥90%）达标；**严格身份确认免费全文率 26.0% 未达到“相比当前 40% 有实质提升”的目标**，且 200 篇整体低于原 50 篇的 40%（新增 150 篇仅 21.3%）。原 50 篇回归保持 20/50（40%），未退化；整体下降来自新增 150 篇样本覆盖了更多 2010–2013 年老论文和未经 OA 筛选的真实期刊论文，不能只报整体而隐去该失败项。

## 三、HTTP 请求与失败情况

- 四类请求 HTTP 200 计数：{"title_search": 200, "keyword_search": 200, "doi_fulltext": 200, "non_doi_discovery": 200}（应为 200/200/200/200 = 800 次）。

- HTTP 非 200 业务请求：0 条。

- 候选验证状态分布（全部聚合候选）：{"verified": 107, "unverified": 378, "unavailable": 135, "blocked": 113, "invalid": 40, "restricted": 3, "mismatch": 1}

- 已验证候选的身份状态分布：{"match": 107}（严格口径仅统计 match）

- 结果状态分布：{"free_pdf": 52, "no_free_fulltext": 16, "landing_only": 125, "pdf_unverified": 7}

### 来源失败事件（从 200 篇原始响应的 source_statuses/source_diagnostics 统计）

- 元数据阶段主要限流/失败：OpenAlex 349/400 次 429；Semantic Scholar 387/400 次 429（另有 2 次超时）；Crossref 89/400 次 429、14 次超时；arXiv 255/400 次 429；DOAJ 1 次 403；OpenAIRE 1 次错误。
- 全文阶段主要失败：arXiv 132/200 次 429、Zenodo 92/200 次超时、PMC 10/200 次 429、DOAJ 3/200 次超时、HAL 2/200 次超时、OSF 2/200 次超时、arXiv 1 次超时、Europe PMC 1 次超时；OpenAIRE Graph v2 200 次全部 ok/empty（无错误）。
- 所有业务请求仍返回 HTTP 200（800/800），以上失败均按来源隔离并如实记为失败/超时/限流，不计为命中；但会减少候选数量并增加延迟（200 篇测试从约 15:31 运行至 16:21 CST，约 50 分钟，全局限速 19 次/分钟）。

**元数据检索（200 标题+200 关键词=400 查询/来源）**

| 来源 | 状态/事件计数 |
| --- | --- |
| arxiv | `{"status_ok": 78, "status_empty": 65, "status_rate_limited": 255, "event_429": 255, "status_timeout": 2, "event_timeout": 2}` |
| core | `{"status_not_configured": 400}` |
| crossref | `{"status_ok": 297, "status_rate_limited": 89, "event_429": 89, "status_timeout": 14, "event_timeout": 14}` |
| doaj | `{"status_empty": 172, "status_ok": 217, "status_error": 10, "status_forbidden": 1, "event_403": 1}` |
| europepmc | `{"status_ok": 245, "status_empty": 127, "status_error": 21, "status_timeout": 7, "event_timeout": 7}` |
| openaire | `{"status_ok": 399, "status_error": 1}` |
| openalex | `{"status_ok": 51, "status_rate_limited": 349, "event_429": 349}` |
| pubmed | `{"status_ok": 268, "status_empty": 132}` |
| semantic_scholar | `{"status_rate_limited": 387, "event_429": 387, "status_timeout": 2, "event_timeout": 2, "status_ok": 11}` |

**DOI 全文发现（200 查询/来源）**

| 来源 | 状态/事件计数 |
| --- | --- |
| arxiv | `{"status_ok": 7, "status_empty": 60, "status_error": 132, "event_429": 132, "status_timeout": 1, "event_timeout": 1}` |
| biorxiv | `{"status_empty": 200}` |
| core | `{"status_skipped": 200}` |
| doaj | `{"status_empty": 170, "status_ok": 27, "status_timeout": 3, "event_timeout": 3}` |
| europepmc | `{"status_ok": 30, "status_empty": 165, "status_error": 4, "status_timeout": 1, "event_timeout": 1}` |
| figshare | `{"status_empty": 186, "status_ok": 14}` |
| hal | `{"status_empty": 183, "status_timeout": 2, "event_timeout": 2, "status_ok": 15}` |
| openaire | `{"status_ok": 145, "status_empty": 55}` |
| openaire_graph | `{"status_ok": 123, "status_empty": 77}` |
| openalex | `{"status_ok": 137, "status_empty": 63}` |
| openalex_content | `{"status_skipped": 200}` |
| osf_preprints | `{"status_empty": 197, "status_ok": 1, "status_timeout": 2, "event_timeout": 2}` |
| pmc | `{"status_empty": 154, "status_ok": 36, "status_error": 10, "event_429": 10}` |
| semantic_scholar | `{"status_ok": 194, "status_empty": 6}` |
| unpaywall | `{"status_ok": 137, "status_empty": 63}` |
| zenodo | `{"status_empty": 107, "status_timeout": 92, "event_timeout": 92, "status_ok": 1}` |

## 四、分类、国家、年份分布

### 按学科大类

| 分组 | 总篇数 | DOI元数据 | 标题前10 | 关键词前10 | 非DOI匹配目标DOI | 全文候选 | 严格身份免费全文 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 信息安全 | 31 | 31 | 31 | 13 | 30 | 31 | 10 |
| 医学 | 36 | 36 | 36 | 17 | 36 | 36 | 9 |
| 工程 | 35 | 35 | 35 | 10 | 34 | 35 | 8 |
| 经济与社会科学 | 36 | 36 | 35 | 13 | 32 | 36 | 12 |
| 计算机与人工智能 | 62 | 62 | 62 | 24 | 60 | 62 | 13 |

### 按队列（原50回归/新增150）

| 分组 | 总篇数 | DOI元数据 | 标题前10 | 关键词前10 | 非DOI匹配目标DOI | 全文候选 | 严格身份免费全文 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原50篇回归 | 50 | 50 | 49 | 22 | 44 | 50 | 20 |
| 新增150篇 | 150 | 150 | 150 | 55 | 148 | 150 | 32 |

### 按国家

| 分组 | 总篇数 | DOI元数据 | 标题前10 | 关键词前10 | 非DOI匹配目标DOI | 全文候选 | 严格身份免费全文 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Australia | 9 | 9 | 9 | 4 | 9 | 9 | 1 |
| Belgium | 11 | 11 | 11 | 6 | 11 | 11 | 1 |
| Canada | 9 | 9 | 9 | 3 | 9 | 9 | 1 |
| Denmark | 11 | 11 | 11 | 3 | 11 | 11 | 5 |
| France | 15 | 15 | 14 | 5 | 15 | 15 | 6 |
| Germany | 17 | 17 | 17 | 10 | 16 | 17 | 4 |
| Italy | 10 | 10 | 10 | 2 | 10 | 10 | 3 |
| Japan | 9 | 9 | 9 | 4 | 9 | 9 | 2 |
| Netherlands | 12 | 12 | 12 | 5 | 12 | 12 | 5 |
| Singapore | 8 | 8 | 8 | 3 | 8 | 8 | 0 |
| South Korea | 10 | 10 | 10 | 2 | 10 | 10 | 1 |
| Spain | 11 | 11 | 11 | 2 | 10 | 11 | 2 |
| Sweden | 11 | 11 | 11 | 3 | 9 | 11 | 1 |
| Switzerland | 11 | 11 | 11 | 7 | 11 | 11 | 3 |
| USA | 26 | 26 | 26 | 10 | 24 | 26 | 10 |
| United Kingdom | 20 | 20 | 20 | 8 | 18 | 20 | 7 |

### 按年份段

| 分组 | 总篇数 | DOI元数据 | 标题前10 | 关键词前10 | 非DOI匹配目标DOI | 全文候选 | 严格身份免费全文 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2010-2013 | 30 | 30 | 30 | 9 | 30 | 30 | 5 |
| 2014-2017 | 45 | 45 | 45 | 13 | 44 | 45 | 11 |
| 2018-2020 | 55 | 55 | 55 | 20 | 53 | 55 | 13 |
| 2021-2023 | 41 | 41 | 40 | 14 | 38 | 41 | 12 |
| 2024-2025 | 29 | 29 | 29 | 21 | 27 | 29 | 11 |

### 按原始 category 字段

| category | 总篇数 | DOI元数据 | 标题前10 | 关键词前10 | 非DOI匹配目标DOI | 全文候选 | 严格身份免费全文 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| artificial_intelligence | 25 | 25 | 25 | 10 | 25 | 25 | 6 |
| computer_science | 25 | 25 | 25 | 8 | 25 | 25 | 3 |
| cs_ai | 12 | 12 | 12 | 6 | 10 | 12 | 4 |
| cybersecurity | 31 | 31 | 31 | 13 | 30 | 31 | 10 |
| economics_social | 36 | 36 | 35 | 13 | 32 | 36 | 12 |
| engineering | 35 | 35 | 35 | 10 | 34 | 35 | 8 |
| medicine | 36 | 36 | 36 | 17 | 36 | 36 | 9 |

## 五、新增来源的参与贡献与独占贡献

- **200 篇整体**：新增来源 ['openaire_graph', 'osf_preprints'] 参与 24 篇；独占（全部严格验证仅来自新来源）8 篇；按来源独占：OpenAIRE Graph v2=8，OSF Preprints=0。
- **新增 150 篇**：新增来源 ['openaire_graph', 'osf_preprints'] 参与 15 篇；独占（全部严格验证仅来自新来源）7 篇；按来源独占：OpenAIRE Graph v2=7，OSF Preprints=0。
- **原 50 篇回归**：新增来源 ['openaire_graph', 'osf_preprints'] 参与 9 篇；独占（全部严格验证仅来自新来源）1 篇；按来源独占：OpenAIRE Graph v2=1，OSF Preprints=0。
- 参与但非独占的论文列表：`["F50-015", "F50-017", "F50-035", "F50-037", "F50-040", "F50-041", "F50-046", "F50-047", "R3-036", "R3-042", "R3-043", "R3-074", "R3-085", "R3-092", "R3-104", "R3-135"]`
- 口径澄清：200 篇整体“独占 8 篇”包含原 50 篇中的 F50-005（它在第二轮已由新来源 OpenAIRE Graph v2 验证）；**新增 150 篇中由新来源独占的论文为 7 篇**（R3-020、R3-079、R3-082、R3-114、R3-115、R3-123、R3-136，均为 OpenAIRE Graph v2），这 7 篇是本轮真正“新增且仅靠新增来源验证”的论文。

**全部来源的严格验证参与/独占统计（200 篇）**：

| 来源 | 已验证候选条目 | 参与论文数 | 独占论文数 |
| --- | ---: | ---: | ---: |
| arxiv | 3 | 3 | 0 |
| doaj | 3 | 3 | 0 |
| hal | 2 | 2 | 0 |
| openaire | 21 | 16 | 0 |
| openaire_graph | 25 | 23 | 8 |
| openalex | 52 | 43 | 18 |
| osf_preprints | 1 | 1 | 0 |

- 新增元数据来源净新增目标论文：标题前 10 = `['F50-031', 'F50-035', 'F50-036', 'F50-038', 'F50-050', 'R3-003', 'R3-010', 'R3-013', 'R3-015', 'R3-018', 'R3-024', 'R3-029', 'R3-033', 'R3-038', 'R3-039', 'R3-044', 'R3-046', 'R3-054', 'R3-058', 'R3-059', 'R3-061', 'R3-064', 'R3-065', 'R3-067', 'R3-071', 'R3-072', 'R3-078', 'R3-096', 'R3-103', 'R3-107', 'R3-108', 'R3-110', 'R3-120', 'R3-130', 'R3-150']`；关键词前 10 = `['F50-044', 'R3-018', 'R3-049', 'R3-073', 'R3-095', 'R3-096', 'R3-098', 'R3-100', 'R3-111', 'R3-113', 'R3-141', 'R3-149']`。

## 六、PDF 身份验证与失效链接检查

- 已验证候选身份状态分布：`{"match": 107}`；`is_verified_pdf=true` 但 `identity_status!=match` 的数量应为 0。
- 严格身份确认 PDF 原始链接抽检：抽样论文 20 篇 / URL 20 个；复核最终有效匹配 20 个；渠道分布 {"local": 14, "online_api": 6}；未解决 0 个。详细见 `phase8_round3_strict_pdf_recheck.json`。
- 说明：`is_verified_pdf` 由线上 PDF 验证服务返回，已包含文件结构、文件头/EOF、危险动作、正文身份核验；不存在 `identity_status=mismatch` 被计入 verified 的情况。已验证候选 107 条全部为 `identity_status=match`；抽检 20 篇的 20 个原始已验证 URL 全部重新取得有效 PDF 并匹配身份（本地 14、线上 API 兜底 6），未解决 0、危险动作 0；未观察到错误 PDF 被误判为 verified 或失效链接被误判为可下载。未对全部 107 条已验证候选逐一重新下载复核，这是本次抽检范围的限制。

## 七、失败用例与限制（如实披露）

- 业务请求 HTTP 非 200 的论文：0 篇 []。
- 严格身份确认免费全文未命中的 200 篇中：148 篇（landing_only 125、no_free_fulltext 16、pdf_unverified 7）。
- 标题检索前 10 未命中：1 篇 ['F50-040']（F50-040《Evaluating education systems》进入第 10 名之后；其余 199 篇均命中）。
- 身份待确认（B 类 `pdf_unverified`，不计严格免费全文）：7 篇 ['F50-031', 'F50-032', 'F50-039', 'R3-031', 'R3-050', 'R3-102', 'R3-108']。
- 暂未找到合法免费全文（D 类 `no_free_fulltext`）：16 篇 ['F50-002', 'F50-012', 'F50-018', 'R3-002', 'R3-008', 'R3-025', 'R3-027', 'R3-056', 'R3-060', 'R3-072', 'R3-078', 'R3-081', 'R3-103', 'R3-121', 'R3-139', 'R3-143']。
- 新增 150 篇内部严格身份免费全文率：按类别 artificial_intelligence 6/25；computer_science 3/25；cybersecurity 5/25；economics_social 6/25；engineering 6/25；medicine 6/25。
- 新增 150 篇内部严格身份免费全文率：按年份段 2010-2013 5/30；2014-2017 7/36；2018-2020 9/42；2021-2023 7/30；2024-2025 4/12。
- 关键词检索为标题前 3 个英文词派生查询，不代表完整主题检索质量；其命中率单列，不与标题前 10 指标混淆。
- 本轮未修改业务代码/API、未新增数据库迁移，未清空现有用户数据；使用当前线上部署版本（功能代码 `82a2faa`，文档部署 `9dfe308`）的真实公开 API，所有原始响应、失败、超时、限流和未命中均保留在 JSON 中，没有用 Mock 或替换样本。
- API Key 状态沿用线上实际：`CORE_API_KEY`、`OPENALEX_API_KEY`、`SEMANTIC_SCHOLAR_API_KEY` 未配置；CORE/OpenAlex 全文存档按 `not_configured` 跳过，未伪装为已检索。

## 八、交付文件

- `phase8_round3_papers_200.json`：200 篇完整测试集及分布/构建说明/真实 Crossref 查询次数。
- `phase8_round3_online_200_results.json`：200 篇 × 4 类真实线上请求的完整原始结果、summary、回归 50 对比与新增 150 子集统计。
- `phase8_round3_online_source_diagnostics.json`：测试后 `/api/sources/status` 原始快照。
- `phase8_round3_paper_by_paper.csv`：200 篇逐篇指标（元数据、标题、关键词、非 DOI、严格身份免费全文、来源、版本、许可、独占来源）。
- `phase8_round3_source_incremental.json`：新增来源参与/独占贡献、所有来源参与/独占统计与错误摘要。
- `phase8_round3_strict_pdf_recheck.json`：严格身份 PDF 原始链接抽检原始结果（若已执行）。
- `data/phase8_round3_dataset_build.log`、`data/phase8_round3_online_200.log`：本地数据构建与线上执行日志（原始过程证据，位于 gitignored data）。
- 本报告：`phase8_round3_test_report.md`。
