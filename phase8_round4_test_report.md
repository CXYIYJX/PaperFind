# PaperFind 第八阶段第四轮测试报告

- 报告生成时间（UTC）：2026-12-22T13:04:09.420620+00:00
- 测试集：`phase8_round4_papers_200.json`（与第三轮 `phase8_round3_papers_200.json` 完全相同的 200 篇，未替换样本；SHA-256 `f8c22696d1716bd19108176334b83520f845756ed7874b8f56d96146f3a8ff0c`）
- 线上部署版本：Commit `1a299ca`，Deployment `3454353c-315b-40b4-bb18-c62ffc52b2bd`；测试前已确认 `/health` 与部署状态 SUCCESS。
- 统计口径：严格遵守既有身份验证标准；`verified` 必须同时满足 `verification_status=verified`、`is_verified_pdf=true`、`identity_status=match`；同一论文多个版本仅按独立论文计 1 篇；来源“参与”与“独占”分开统计。

## 1. 本地自动化测试（与线上测试分开）

- 结果：**200 passed, 0 failed**，耗时约 116.95 秒（完整日志 `data/phase8_round4_local_pytest.txt`）。
- 范围：pytest 单元/集成回归（MockTransport、SQLite 临时数据库），含新增 `tests/test_phase8_round4.py`：PDF 直链识别、J-STAGE 直链、eLife 官方 API 回退、`multipart/form-data` PDF 载荷剥离、严格身份证据字段、OpenAIRE Graph 实例上限、Semantic Scholar arXiv 外部标识、机构库 resolver 提取与内部主机过滤。
- 说明：本地测试只证明代码逻辑和回归，不代表线上真实上游命中率；线上结果单独在第 2 节。

## 2. 线上真实 API 测试

- 执行时间（UTC）：2026-12-22T13:01:32Z
- 方式：真实请求 `https://paperfind-production.up.railway.app`，200 篇 × 4 类请求（标题、关键词、DOI 全文发现、非 DOI 全文发现），共 800 次；pacing=3.15s，并发 workers=16；未使用 Mock 数据。
- 复测说明：主测试中 6 篇 DOI 全文发现请求在客户端 180 秒读超时（title/keyword/non-DOI 均返回 200）；主测试完成后按原 DOI 参数逐篇重新请求 1 次（最长 300 秒），仅更新对应 `doi_fulltext` 字段，原始首次结果保存在 `phase8_round4_online_results.initial.json`，重试记录保存在 `phase8_round4_timeout_recheck.json`。该处理不改变验证口径或样本。
- 完成数量：200/200；HTTP 200 计数：{"title_search": 200, "keyword_search": 197, "doi_fulltext": 200, "non_doi_discovery": 199}。

### 2.1 核心指标：第三轮 vs 第四轮 vs 目标

| 指标 | 第三轮 | 第四轮 | 目标 | 结论 |
|---|---:|---:|---:|---|
| DOI 元数据命中率 | 200/200 (100.0%) | 200/200 (100.0%) | ≥95% | 达标 |
| 标题前 10 命中率 | 199/200 (99.5%) | 200/200 (100.0%) | ≥95% | 达标 |
| 全文候选覆盖率 | 200/200 (100.0%) | 200/200 (100.0%) | ≥90% | 达标 |
| 严格身份确认免费全文率（200篇） | 52/200 (26.0%) | 72/200 (36.0%) | ≥35% | 达标 |
| 新增 150 篇严格免费全文率 | 32/150 (21.3%) | 53/150 (35.3%) | ≥30% | 达标 |
| 原 50 篇回归 | 20/50 (40.0%) | 19/50 (38.0%) | 不明显退化（基准 20/50） | 未达标 |
| PDF 候选独立论文 | 142/200 | 145/200 | 保持/提升 | 达标 |
| 严格 verified 候选条目 | 107 | 188 | 不虚增重复 | 达标 |

- 原50篇回归说明：本轮 19/50（38.0%），较第三轮 20/50 轻微退化 1 篇；丢失项为 F50-005, F50-011, F50-046。其中 F50-005、F50-011 的 MIT DSpace 页面在 Railway 网络下持续返回 HTTP 405（未绕过访问控制）；F50-046 主测试中候选瞬时 unavailable（其原 PDF 链接随后经 `/api/pdf/verify` 单链复核为 verified，主测试搜索记录未人工改写）。按第三轮基线 20/50 如实标记为未达标。
- 严格身份确认独立论文：第三轮 52 篇 → 第四轮 72 篇（净增 20 篇）。
- 新恢复论文：23 篇；相对第三轮丢失：3 篇（F50-005, F50-011, F50-046）。
- 第四轮非 DOI 发现匹配目标 DOI：196/200；关键词前 10 命中：86/200。

### 2.2 本轮新恢复论文清单（只列真实严格 evaluated 记录）

| 编号 | 第三轮状态 | 第四轮状态 | 来源 | 验证依据（identity_basis） | 版本类型 | 许可证分类 |
|---|---|---|---|---|---|---|
| F50-036 | landing_only | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | CC BY NC |
| F50-036 | landing_only | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | CC BY NC |
| F50-036 | landing_only | free_pdf | openalex | pdf_text_title_exact+author | preprint | cc-by-sa |
| F50-036 | landing_only | free_pdf | openalex | pdf_text_title_exact+author | preprint | cc-by-nc |
| F50-036 | landing_only | free_pdf | arxiv | pdf_text_title_exact+author | preprint | None |
| F50-036 | landing_only | free_pdf | openaire | pdf_text_title_exact+author | preprint | None |
| F50-044 | landing_only | free_pdf | openaire_graph | pdf_text_doi_exact | accepted_manuscript | CC BY |
| F50-044 | landing_only | free_pdf | openalex | pdf_text_doi_exact | preprint | other-oa |
| F50-044 | landing_only | free_pdf | openalex | pdf_text_doi_exact | preprint | other-oa |
| R3-002 | no_free_fulltext | free_pdf | openalex | pdf_text_title_exact+author | published_pdf | cc-by |
| R3-002 | no_free_fulltext | free_pdf | doaj | pdf_text_title_exact+author | version_of_record | None |
| R3-002 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | https://about.hal.science/hal-authorisation-v1/ |
| R3-002 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | CC BY |
| R3-002 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | None |
| R3-002 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | None |
| R3-002 | no_free_fulltext | free_pdf | openalex | pdf_text_title_exact+author | preprint | other-oa |
| R3-007 | landing_only | free_pdf | openalex | pdf_text_doi_exact | published_pdf | cc-by |
| R3-007 | landing_only | free_pdf | openaire_graph | pdf_text_doi_exact | version_of_record | CC BY |
| R3-007 | landing_only | free_pdf | doaj | pdf_text_doi_exact | version_of_record | None |
| R3-007 | landing_only | free_pdf | openaire_graph | pdf_text_doi_exact | accepted_manuscript | https://about.hal.science/hal-authorisation-v1/ |
| R3-007 | landing_only | free_pdf | openaire_graph | pdf_text_doi_exact | accepted_manuscript | None |
| R3-007 | landing_only | free_pdf | openalex | pdf_text_doi_exact | preprint | other-oa |
| R3-007 | landing_only | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-008 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_title_exact+author | version_of_record | None |
| R3-008 | no_free_fulltext | free_pdf | openalex | pdf_text_title_exact+author | preprint | None |
| R3-008 | no_free_fulltext | free_pdf | arxiv | pdf_text_title_exact+author | preprint | None |
| R3-008 | no_free_fulltext | free_pdf | openaire | pdf_text_title_exact+author | preprint | None |
| R3-010 | landing_only | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | None |
| R3-013 | landing_only | free_pdf | openalex | pdf_text_doi_exact | version_of_record | cc-by-nc-nd |
| R3-014 | landing_only | free_pdf | openalex | pdf_text_title_similar+author | preprint | None |
| R3-016 | landing_only | free_pdf | openalex | pdf_text_doi_exact | preprint | other-oa |
| R3-016 | landing_only | free_pdf | arxiv | pdf_text_title_exact+author | preprint | None |
| R3-016 | landing_only | free_pdf | openalex | pdf_text_title_exact+author | preprint | None |
| R3-016 | landing_only | free_pdf | openalex | pdf_text_doi_exact | unknown | None |
| R3-019 | landing_only | free_pdf | openalex | pdf_text_title_exact+author | version_of_record | other-oa |
| R3-031 | pdf_unverified | free_pdf | openalex | pdf_text_doi_exact | published_pdf | cc-by |
| R3-031 | pdf_unverified | free_pdf | openaire_graph | pdf_text_doi_exact | version_of_record | CC BY |
| R3-031 | pdf_unverified | free_pdf | doaj | pdf_text_doi_exact | version_of_record | None |
| R3-031 | pdf_unverified | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | None |
| R3-031 | pdf_unverified | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-031 | pdf_unverified | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-031 | pdf_unverified | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-035 | landing_only | free_pdf | arxiv | pdf_text_title+year | preprint | None |
| R3-037 | landing_only | free_pdf | openalex | pdf_text_doi_exact | version_of_record | cc-by |
| R3-037 | landing_only | free_pdf | openaire_graph | pdf_text_doi_exact | accepted_manuscript | CC BY |
| R3-037 | landing_only | free_pdf | openalex | pdf_text_doi_exact | unknown | cc-by |
| R3-037 | landing_only | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-037 | landing_only | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-038 | landing_only | free_pdf | openaire_graph | pdf_text_doi_exact | accepted_manuscript | CC BY |
| R3-038 | landing_only | free_pdf | openalex | pdf_text_doi_exact | unknown | cc-by |
| R3-038 | landing_only | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-041 | landing_only | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | https://about.hal.science/hal-authorisation-v1/ |
| R3-041 | landing_only | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | None |
| R3-041 | landing_only | free_pdf | openalex | pdf_text_title_exact+author | preprint | other-oa |
| R3-041 | landing_only | free_pdf | arxiv | pdf_text_title_exact+author | preprint | None |
| R3-041 | landing_only | free_pdf | openalex | pdf_text_title_exact+author | preprint | None |
| R3-050 | pdf_unverified | free_pdf | openalex | pdf_text_title_similar+author | preprint | cc-by-nc-nd |
| R3-056 | no_free_fulltext | free_pdf | openalex | pdf_text_doi_exact | published_pdf | None |
| R3-056 | no_free_fulltext | free_pdf | openaire | pdf_text_doi_exact | unknown | None |
| R3-060 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | None |
| R3-060 | no_free_fulltext | free_pdf | openalex | pdf_text_title_exact+author | preprint | other-oa |
| R3-062 | landing_only | free_pdf | openalex | pdf_text_doi_exact | version_of_record | cc-by |
| R3-072 | no_free_fulltext | free_pdf | openalex | pdf_text_doi_exact | published_pdf | cc-by |
| R3-072 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_title_exact+author | accepted_manuscript | None |
| R3-072 | no_free_fulltext | free_pdf | openalex | pdf_text_title_exact+author | preprint | cc-by |
| R3-072 | no_free_fulltext | free_pdf | arxiv | pdf_text_title_exact+author | preprint | None |
| R3-072 | no_free_fulltext | free_pdf | openaire | pdf_text_title_exact+author | preprint | None |
| R3-078 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_doi_exact | accepted_manuscript | None |
| R3-078 | no_free_fulltext | free_pdf | openaire_graph | pdf_text_doi_exact | accepted_manuscript | None |
| R3-078 | no_free_fulltext | free_pdf | openalex | pdf_text_doi_exact | preprint | other-oa |
| R3-117 | landing_only | free_pdf | openalex | pdf_text_title_exact+author | preprint | other-oa |
| R3-120 | landing_only | free_pdf | openalex | pdf_text_doi_exact | published_pdf | cc-by |
| R3-120 | landing_only | free_pdf | openaire_graph | pdf_text_doi_exact | published_pdf | CC BY |
| R3-120 | landing_only | free_pdf | doaj | pdf_text_doi_exact | version_of_record | None |

### 2.3 来源贡献与独占贡献（全 200 篇，严格口径）

| 来源 | 严格 verified 条目 | 覆盖独立论文 | 独占独立论文 | 本轮新增严格论文参与数 | 本轮新增严格论文独占数 |
|---|---:|---:|---:|---:|---:|
| arxiv | 14 | 14 | 1 | 6 | 1 |
| doaj | 8 | 8 | 0 | 4 | 0 |
| openaire | 27 | 21 | 0 | 8 | 0 |
| openaire_graph | 52 | 35 | 8 | 14 | 1 |
| openalex | 85 | 62 | 21 | 21 | 6 |
| semantic_scholar | 2 | 2 | 0 | 0 | 0 |

说明：参与贡献＝该来源出现了至少一条严格 verified 条目；独占贡献＝该论文全部严格 verified 条目仅来自该来源。两者不混淆。

### 2.4 线上来源诊断与失败情况（本轮测试后 GET /api/sources/status）

- 诊断接口 HTTP 状态：200，抓取时间：2026-12-22T12:58:31Z
- API Key 配置布尔值：[{"env_var": "CORE_API_KEY", "configured": false, "required_for": "CORE 元数据检索与机构知识库全文候选", "official_url": "https://core.ac.uk/services/api", "note": "未配置时 CORE 来源明确标记 not_configured，不计为零命中。"}, {"env_var": "OPENALEX_API_KEY", "configured": false, "required_for": "OpenAlex 全文存档（PDF/TEI）下载与更高 API 额度", "official_url": "https://help.openalex.org/quickstart/", "note": "OpenAlex 元数据检索无需 Key；免费账户有每日额度，超出不会由代码自动购买。"}, {"env_var": "SEMANTIC_SCHOLAR_API_KEY", "configured": false, "required_for": "Semantic Scholar 更高请求配额（减少匿名池 429）", "official_url": "https://www.semanticscholar.org/product/api", "note": "未配置时仍遵守公开限流并可能返回 429，不作为成功命中统计。"}, {"env_var": "UNPAYWALL_EMAIL", "configured": true, "required_for": "Unpaywall DOI 开放获取查询", "official_url": "https://unpaywall.org/products/api", "note": "仅用于合法联系邮箱参数，不输出具体值。"}]

元数据来源（最近统计窗口）：

| 来源 | 状态 | attempts | error_count | 429/限流 | matched_papers | 最近错误 |
|---|---|---:|---:|---:|---:|---|
| crossref | degraded | 1701 | 1 | 312 | 27813 | Crossref 返回异常状态（HTTP 429）。 |
| openalex | degraded | 1703 | 0 | 110 | 14357 | OpenAlex 每日 API 预算耗尽（HTTP 429，Insufficient budget），请稍后重试或检查账户预算。 |
| pubmed | degraded | 1156 | 0 | 0 | 15604 | NCBI PubMed 响应超时，部分检索结果可能缺失。 |
| arxiv | degraded | 1699 | 0 | 422 | 13057 | arXiv API 请求频率受限（HTTP 429）。 |
| semantic_scholar | degraded | 1698 | 2 | 1567 | 1618 | Semantic Scholar 请求频率受限（HTTP 429），处于退避冷却期，请约 1 秒后重试。 |
| openaire | degraded | 1698 | 4 | 0 | 14961 | OpenAIRE 上游服务错误（HTTP 500）。 |
| europepmc | degraded | 1699 | 30 | 0 | 15357 | Europe PMC 暂时不可用：Europe PMC 上游服务暂时不可用（HTTP 503）。 |
| doaj | degraded | 1699 | 63 | 0 | 13560 | DOAJ 返回异常状态（HTTP 400）。 |
| core | not_configured | None | 0 | 0 | None |  |

全文来源（最近统计窗口）：

| 来源 | 状态 | enabled | api_key_configured | err/timeout/rate | 备注 |
|---|---|---|---|---|---|
| OpenAlex | normal | True | True | 0/0/0 |  |
| Unpaywall | normal | True | True | 0/0/0 |  |
| Europe PMC | degraded | True | True | 6/17/0 | Europe PMC 暂时不可用：Europe PMC 返回异常状态（HTTP 503）。 |
| PubMed Central | degraded | True | True | 0/0/19 | PubMed Central 暂时不可用：PubMed Central ID 转换服务返回异常状态（HTTP 429）。 |
| DOAJ | degraded | True | True | 0/4/0 | DOAJ 响应超时。 |
| CORE | not_configured | False | False | 0/0/0 | 未配置 CORE_API_KEY，已跳过 CORE 来源。 |
| OpenAlex | not_configured | False | False | 0/0/0 | 未配置 OPENALEX_API_KEY，已跳过 OpenAlex 全文存档（PDF / TEI XML）下载。 |
| OpenAIRE | degraded | True | True | 0/74/0 | OpenAIRE 响应超时。 |
| OpenAIRE Graph v2 | normal | True | True | 0/0/0 |  |
| Semantic Scholar | degraded | True | False | 1/4/0 | Semantic Scholar 响应超时。 |
| HAL | degraded | True | True | 0/12/0 | HAL 响应超时。 |
| Zenodo | degraded | True | True | 5/194/0 | Zenodo 响应超时。 |
| Figshare | degraded | True | True | 0/9/0 | Figshare 响应超时。 |
| OSF Preprints | degraded | True | True | 1/49/0 | OSF Preprints 响应超时。 |
| arXiv | degraded | True | True | 0/3/146 | arXiv 暂时不可用：arXiv API 请求频率受限（HTTP 429）。 |
| bioRxiv / medRxiv | normal | True | True | 0/0/0 |  |
| BASE | manual_only | False | True | 0/0/0 | 该来源无开放公开检索 API 或限制自动访问，仅提供官方检索入口。 |
| SSRN | manual_only | False | True | 0/0/0 | 该来源无开放公开检索 API 或限制自动访问，仅提供官方检索入口。 |

### 2.5 失败案例与未达标项（如实记录）

- 未严格成功的 128 篇中，分布为：{"free_pdf": 72, "landing_only": 106, "no_free_fulltext": 16, "pdf_unverified": 6}；仍有大量论文属于出版社 403/付费墙/登录受限、无合法公开 PDF、或来源只给落地页；没有绕过访问控制。
- `pdf_unverified` 类（文件有效但身份证据不足）共 6 篇；身份验证字段缺失/异常 0 条。
- 逐篇明细、候选状态、身份依据见 `phase8_round4_paper_by_paper.csv` 与 `phase8_round4_pdf_identity_audit.json`。
- 未达标项（如存在）已在 2.1 表中逐项标注为“未达标”，未修改统计口径或样本。

身份待确认（pdf_unverified）论文：

- F50-025（10.1080/21582041.2023.2188486）：openalex → unverified / pdf_text_error；openalex → unverified / pdf_text_error；openaire → unverified / pdf_text_error；openalex → unverified / doi_query；openalex → unverified / doi_query
- F50-031（10.1093/eurpub/ckaf161.331）：figshare → unverified / pdf_text_weak_evidence
- F50-032（10.1002/eng2.12390）：figshare → unverified / pdf_text_weak_evidence；openaire → unverified / openaire_doi_exact；openaire → unverified / openaire_doi_exact；openaire → unverified / openaire_doi_exact
- F50-039（10.3233/bme-171629）：hal → unverified / pdf_text_insufficient_evidence；semantic_scholar → unverified / semantic_scholar_doi_exact
- R3-015（10.1002/rcs.2108）：figshare → unverified / pdf_text_weak_evidence；semantic_scholar → unverified / semantic_scholar_doi_exact
- R3-102（10.4028/www.scientific.net/msf.753.97）：figshare → unverified / pdf_text_weak_evidence；semantic_scholar → unverified / semantic_scholar_doi_exact；hal → unverified / hal_doi_exact

### 2.6 本轮代码修改与统计口径

- 保持原有 200 篇样本与编号不变，保持 `verified` 严格标准不变。
- 修改：统一明显 PDF 直链识别（HAL `/document`、文章 `/download`、`viewcontent.cgi`、`/doi/pdf/`、`/pdfdirect/`、J-STAGE `/_pdf` 等）；OpenAIRE Graph 实例上限 2→6 并优先直链；机构库落地页扫描 128 KB→512 KB、增加 405/416 无 Range 重试、内部主机过滤；PDF 身份下载上限 10 MB→32 MB、身份解析 24 MB→40 MB、前 3 页 45k 字符；剥离合法 multipart MIME 包装；输出 `doi_match/title_match/author_match/year_match/source_metadata_match/verification_evidence`；Semantic Scholar `externalIds.ArXiv` 追加 arXiv 公开 PDF 候选；eLife 文章页被阻断/无 PDF 链接时通过官方 `api.elifesciences.org/articles/{id}` 获取版本并定位官方 CDN PDF；arXiv 元数据与全文共享 3 秒最小间隔（不使用跨请求冷却阻断）；Crossref/OpenAlex 轻量间隔与 Zenodo 超时/熔断；PDF 全局身份下载并发信号量、候选超时 35 秒；搜索/PDF 缓存键版本升级强制第四轮重新验证。
- 数据库无迁移；未删除或重建任何用户表、文献表或历史数据。
- 未购买任何 API 额度；CORE_API_KEY、OPENALEX_API_KEY、SEMANTIC_SCHOLAR_API_KEY 仍未配置。

### 2.7 交付原始文件

- `phase8_round4_analysis.md`
- `phase8_round4_test_report.md`
- `phase8_round4_comparison.json`
- `phase8_round4_papers_200.json`
- `phase8_round4_online_results.json`
- `phase8_round4_online_results.initial.json`
- `phase8_round4_timeout_recheck.json`
- `phase8_round4_source_diagnostics.json`
- `phase8_round4_pdf_identity_audit.json`
- `phase8_round4_source_incremental.json`
- `phase8_round4_paper_by_paper.csv`
- `phase8_round4_deployment.md`
- `phase8_round4_local_results.json`