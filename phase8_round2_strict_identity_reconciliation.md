# PaperFind 第八阶段第二轮：严格身份确认与合法免费全文口径核对

## 一、结论先行

- 第一轮报告中的 **12/50“已验证/合法免费”** 是旧口径：只要 PDF 文件有效且不是 mismatch 就计入 verified；其中只有 **2/50** 满足严格 `identity_status=match`（PDF 正文/头部出现足够身份证据）。
- 第二轮采用严格口径：`is_verified_pdf=true` 与 `identity_status=match` 等价，因此第二轮 **20/50** 同时是“严格身份确认 20/50”和“合法免费全文 20/50”。
- 因此 **2 → 20（+18）** 与 **净增 9 篇**并不矛盾，它们的分母/集合不同：
  - **2 → 20（+18）= 9 篇“第一轮已验证但身份未确认、第二轮升级为严格确认” + 9 篇“两轮严格确认集合中完全新增的论文”**。
  - **12 → 20（净增 8）= 20 篇第二轮已验证集合 − 12 篇第一轮旧口径已验证集合：+9 篇全新 + 保留 11 篇 − 丢失 1 篇（F50-044）**。
  - 把第一轮也按严格身份口径重算，则第一轮为 **2/50**，第二轮为 **20/50**，严格口径下净增 **18 篇**（无丢失，F50-045/046 保留，其余 18 篇均为第二轮的严格确认）。

## 二、集合分解（50 篇全集）

| 集合 | 数量 | 论文 ID |
| --- | ---: | --- |
| 第一轮旧口径 verified（`phase8_online_50_results.json`） | 12 | F50-001, F50-003, F50-005, F50-011, F50-017, F50-019, F50-022, F50-044, F50-045, F50-046, F50-047, F50-050 |
| 第一轮严格身份 match | 2 | F50-045, F50-046 |
| 第二轮严格身份 match（等于第二轮 verified/free） | 20 | F50-001, F50-003, F50-005, F50-006, F50-011, F50-014, F50-015, F50-017, F50-019, F50-022, F50-030, F50-035, F50-037, F50-040, F50-041, F50-042, F50-045, F50-046, F50-047, F50-050 |
| 两轮旧口径 verified 交集（均保留） | 11 | F50-001, F50-003, F50-005, F50-011, F50-017, F50-019, F50-022, F50-045, F50-046, F50-047, F50-050 |
| 第一轮严格、第二轮严格（保留严格） | 2 | F50-045, F50-046 |
| 第一轮旧 verified 但非严格 → 第二轮严格（升级） | 9 | F50-001, F50-003, F50-005, F50-011, F50-017, F50-019, F50-022, F50-047, F50-050 |
| 第一轮未 verified → 第二轮严格（全新） | 9 | F50-006, F50-014, F50-015, F50-030, F50-035, F50-037, F50-040, F50-041, F50-042 |
| 第一轮 verified → 第二轮未 verified（丢失） | 1 | F50-044 |
| 两轮均未 verified | 29 | F50-002, F50-004, F50-007, F50-008, F50-009, F50-010, F50-012, F50-013, F50-016, F50-018, F50-020, F50-021, F50-023, F50-024, F50-025, F50-026, F50-027, F50-028, F50-029, F50-031, F50-032, F50-033, F50-034, F50-036, F50-038, F50-039, F50-043, F50-048, F50-049 |

**等式校验**：
- 第一轮 verified = 保留严格 2 + 升级 9 + 丢失 1 = 12。
- 第二轮严格 = 保留严格 2 + 升级 9 + 全新 9 = 20。
- 严格身份增量 2→20 = 升级 9 + 全新 9 = 18。
- 旧 verified 增量 12→20 = 全新 9 − 丢失 1 = 8。
- 50 = 第二轮严格 20 + 两轮均未 29 + 丢失 1 = 50。

## 三、第一轮 12 篇“已验证”逐篇状态与身份依据（旧口径原始 JSON，不修改）

| 编号 | DOI | 第一轮结果状态 | 第一轮 verified 条目/唯一文件 | 第一轮 identity_status / 依据 | 第二轮分类 | 第二轮依据 | 第二轮来源/版本 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F50-001 | `10.59275/j.melba.2022-16cc` | free_pdf | 2 / 2 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_title_exact+author | arXiv; OpenAlex; OpenAIRE / preprint |
| F50-003 | `10.1039/c7sc03542j` | free_pdf | 2 / 2 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_title_exact+author | arXiv; OpenAlex; OpenAIRE / preprint |
| F50-005 | `10.1093/cybsec/tyab024` | free_pdf | 1 / 1 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_doi_exact | OpenAIRE Graph v2 / accepted_manuscript |
| F50-011 | `10.1080/10429247.2020.1860414` | free_pdf | 1 / 1 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_doi_exact | OpenAlex / preprint |
| F50-017 | `10.1029/2025jh000864` | free_pdf | 1 / 1 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_doi_exact | OpenAlex; OpenAIRE Graph v2 / version_of_record; accepted_manuscript |
| F50-019 | `10.1093/cybsec/tyac004` | free_pdf | 1 / 1 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_doi_exact | OpenAlex / version_of_record |
| F50-022 | `10.1080/23311916.2018.1477448` | free_pdf | 1 / 1 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_doi_exact | OpenAlex / version_of_record |
| F50-044 | `10.1002/adhm.202501014` | free_pdf | 3 / 2 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | lost_old_verified | — | — / — |
| F50-045 | `10.1080/13504851.2017.1403555` | free_pdf | 1 / 1 | match；PDF 文件头出现目标 DOI（10.1080/13504851.2017.1403555） | retained_strict | pdf_text_doi_exact | OpenAlex; OpenAIRE / version_of_record; unknown |
| F50-046 | `10.1080/09537325.2017.1313405` | free_pdf | 1 / 1 | match；PDF 文件头出现目标 DOI（10.1080/09537325.2017.1313405） | retained_strict | pdf_text_doi_exact | OpenAIRE Graph v2; OpenAlex / accepted_manuscript; preprint |
| F50-047 | `10.1080/00036846.2019.1588949` | free_pdf | 2 / 1 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_title_exact+author | OpenAlex; OpenAIRE Graph v2 / accepted_manuscript |
| F50-050 | `10.28925/2663-4023.2024.23.310317` | free_pdf | 2 / 2 | unverified；PDF 文件头未出现可用于身份核验的 DOI/标题证据（不代表不匹配） | upgraded_verified_to_strict | pdf_text_doi_exact | OpenAlex / published_pdf |

## 四、第一轮严格 → 第二轮严格：保留严格（2 篇）

| 编号 | DOI | 国家/类别 | 第一轮状态 | 第二轮状态 | 第二轮身份依据 | 第二轮来源 | 第二轮版本类型 | 本轮复核成功/URL |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F50-045 | `10.1080/13504851.2017.1403555` | other_europe/economics_social | verified / strict=True | strict | pdf_text_doi_exact | OpenAlex; OpenAIRE | version_of_record; unknown | 1/1 |
| F50-046 | `10.1080/09537325.2017.1313405` | other_europe/economics_social | verified / strict=True | strict | pdf_text_doi_exact | OpenAIRE Graph v2; OpenAlex | accepted_manuscript; preprint | 1/1 |

## 五、第一轮旧口径 verified 但身份未确认 → 第二轮严格确认（升级 9 篇）

这些论文第一轮 PDF 文件本身有效，但第一轮只查文件头、没有正文证据，因此 `identity_status=unverified`；第二轮提取 PDF 正文后确认了 DOI 或标题+作者。第一轮原始 JSON 保留不改。

| 编号 | DOI | 国家/类别 | 第一轮状态 | 第二轮状态 | 第二轮身份依据 | 第二轮来源 | 第二轮版本类型 | 本轮复核成功/URL |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F50-001 | `10.59275/j.melba.2022-16cc` | US/cs_ai | verified / strict=False | strict | pdf_text_title_exact+author | arXiv; OpenAlex; OpenAIRE | preprint | 2/2 |
| F50-003 | `10.1039/c7sc03542j` | US/cs_ai | verified / strict=False | strict | pdf_text_title_exact+author | arXiv; OpenAlex; OpenAIRE | preprint | 2/2 |
| F50-005 | `10.1093/cybsec/tyab024` | US/cybersecurity | verified / strict=False | strict | pdf_text_doi_exact | OpenAIRE Graph v2 | accepted_manuscript | 1/1 |
| F50-011 | `10.1080/10429247.2020.1860414` | US/engineering | verified / strict=False | strict | pdf_text_doi_exact | OpenAlex | preprint | 1/1 |
| F50-017 | `10.1029/2025jh000864` | GB/cs_ai | verified / strict=False | strict | pdf_text_doi_exact | OpenAlex; OpenAIRE Graph v2 | version_of_record; accepted_manuscript | 1/1 |
| F50-019 | `10.1093/cybsec/tyac004` | GB/cybersecurity | verified / strict=False | strict | pdf_text_doi_exact | OpenAlex | version_of_record | 1/1 |
| F50-022 | `10.1080/23311916.2018.1477448` | GB/engineering | verified / strict=False | strict | pdf_text_doi_exact | OpenAlex | version_of_record | 1/1 |
| F50-047 | `10.1080/00036846.2019.1588949` | other_europe/economics_social | verified / strict=False | strict | pdf_text_title_exact+author | OpenAlex; OpenAIRE Graph v2 | accepted_manuscript | 1/1 |
| F50-050 | `10.28925/2663-4023.2024.23.310317` | other_europe/cybersecurity | verified / strict=False | strict | pdf_text_doi_exact | OpenAlex | published_pdf | 2/2 |

## 六、第一轮未 verified → 第二轮严格确认（全新 9 篇 = “净增 9”的来源）

| 编号 | DOI | 国家/类别 | 第一轮状态 | 第二轮状态 | 第二轮身份依据 | 第二轮来源 | 第二轮版本类型 | 本轮复核成功/URL |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F50-006 | `10.28925/2663-4023.2019.4.8589` | US/cybersecurity | no / strict=False | strict | pdf_text_doi_exact | OpenAlex | published_pdf | 2/2 |
| F50-014 | `10.3982/te436` | US/economics_social | no / strict=False | strict | pdf_text_doi_exact | OpenAlex | preprint | 2/2 |
| F50-015 | `10.1177/19485506241248271` | US/economics_social | no / strict=False | strict | pdf_text_title_exact+author | OpenAlex; OSF Preprints | preprint | 2/2 |
| F50-030 | `10.3390/jcm13113295` | DE/medicine | no / strict=False | strict | pdf_text_doi_exact | OpenAlex; OpenAIRE | published_pdf; unknown | 2/2 |
| F50-035 | `10.1029/2024jh000264` | FR/cs_ai | no / strict=False | strict | pdf_text_doi_exact; pdf_text_title_exact+author | OpenAIRE Graph v2; OpenAlex; OpenAIRE; HAL | accepted_manuscript; preprint; unknown | 5/5 |
| F50-037 | `10.3390/jcp5020015` | FR/cybersecurity | no / strict=False | strict | pdf_text_doi_exact | OpenAIRE | unknown | 1/1 |
| F50-040 | `10.1080/00036846.2021.1922586` | FR/economics_social | no / strict=False | strict | pdf_text_title_exact+author | OpenAIRE Graph v2; OpenAlex; OpenAIRE | accepted_manuscript; preprint | 4/4 |
| F50-041 | `10.3390/jcm9072078` | other_europe/medicine | no / strict=False | strict | pdf_text_doi_exact | OpenAlex; OpenAIRE Graph v2; OpenAIRE | published_pdf; version_of_record; unknown | 3/3 |
| F50-042 | `10.1109/jbhi.2025.3577328` | other_europe/medicine | no / strict=False | strict | pdf_text_title_exact+author | OpenAlex; arXiv | preprint | 2/2 |

## 七、第一轮 verified → 第二轮未 verified（丢失 1 篇：F50-044）

| 编号 | DOI | 第一轮状态与候选 | 第二轮状态与候选 | 审计结论 |
| --- | --- | --- | --- | --- |
| F50-044 | `10.1002/adhm.202501014` | `free_pdf`；3 条 OpenAlex 候选（Zenodo 2 条 + 1 条 Zenodo API）全部 `identity_status=unverified`；无正文身份证据 | `landing_only`；OpenAlex/OpenAIRE Graph/OpenAIRE 候选均未通过正文身份/访问核验（Zenodo 链接 unavailable，Wiley/EuropePMC blocked 等） | **历史误判被严格口径纠正**：第一轮将“文件可下但身份未确认”计为 verified，第二轮不再计入；不是有效全文丢失，而是旧口径假阳性剔除。 |

## 八、合法免费全文 12→20 的核实

| 口径 | 第一轮 | 第二轮 | 差值 | 说明 |
| --- | ---: | ---: | ---: | --- |
| 原报告口径（旧 verified = 文件有效即计；第二轮严格） | 12 | 20 | +8 | 12→20 表面 +8 = +9 全新 −1 丢失，同时有 9 篇“升级”不改变旧 verified 计数 |
| 同一严格身份口径重算两轮（`identity_status=match`） | **2** | **20** | **+18** | 严格口径下第一轮 12 篇旧 verified 中仅 F50-045、F50-046 满足 match；第二轮 20 篇全部满足 match；无丢失 |
| 第一轮旧 verified 中无身份确认依据 | 10 | — | — | 含 F50-044（后丢失）与 9 篇升级论文；不能把它们计作“身份确认 PDF” |
| 第一轮 verified 中历史误判 | 1（F50-044） | 0 已在 verified | — | 旧口径把身份 `unverified` 的 Zenodo 链接计 verified；第二轮剔除 |
| 第一轮严格身份确认 | 2 | — | — | F50-045、F50-046 |

**结论**：
1. **2→20（+18）是严格身份口径的增量**，来源是“9 篇升级 + 9 篇全新”；不是 18 篇新论文。
2. **净增 9 篇**是第二轮 20 篇严格验证论文相对于第一轮旧 verified 集合（12 篇）的新论文数量；因为第一轮旧 verified 集合更宽，包含 9 篇后来升级的论文。
3. **12→20（+8）** 是“旧 verified 集合→新严格 verified 集合”的差：+9 全新、−1 历史误判（F50-044）、9 篇升级不改变集合成员。
4. 没有为让数据好看修改第一轮原始 JSON；第一轮原始 JSON 保留 `verified_pdf_count`/`is_verified_pdf` 旧值，报告中同时给出旧口径原值和严格口径重算值。若统一采用严格口径，两轮分别为 2/50 与 20/50。
