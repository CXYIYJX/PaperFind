(() => {
  "use strict";

  const conditionsRoot = document.getElementById("adv-conditions");
  const addConditionBtn = document.getElementById("adv-add-condition");
  const searchBtn = document.getElementById("adv-search");
  const resetBtn = document.getElementById("adv-reset");
  const errorBox = document.getElementById("adv-error");
  const summaryBox = document.getElementById("adv-summary");
  const coverageBox = document.getElementById("adv-coverage");
  const resultsList = document.getElementById("adv-results-list");
  const paginationBox = document.getElementById("adv-pagination");
  const refineForm = document.getElementById("adv-refine-form");
  const secondaryInput = document.getElementById("adv-secondary");
  const secondaryClearBtn = document.getElementById("adv-secondary-clear");
  const sortSelect = document.getElementById("adv-sort");
  const pageSizeSelect = document.getElementById("adv-page-size");
  const selectAll = document.getElementById("adv-select-all");
  const selectedCount = document.getElementById("adv-selected-count");
  const exportFormat = document.getElementById("adv-export-format");
  const exportBtn = document.getElementById("adv-export-btn");
  const sourceStatusBox = document.getElementById("adv-source-status");
  const capabilitiesList = document.getElementById("adv-capabilities-list");

  if (!conditionsRoot || !searchBtn || !resultsList) return;

  const FIELD_OPTIONS = [
    ["topic", "主题"],
    ["title", "篇名"],
    ["keywords", "关键词"],
    ["author", "作者"],
    ["first_author", "第一作者"],
    ["corresponding_author", "通讯作者"],
    ["affiliation", "作者单位"],
    ["abstract", "摘要"],
    ["journal", "期刊名称"],
    ["doi", "DOI"],
  ];
  const OPERATOR_OPTIONS = [["AND", "AND（同时满足）"], ["OR", "OR（满足其一）"], ["NOT", "NOT（排除）"]];
  const MATCH_OPTIONS = [["contains", "包含"], ["exact", "精确"], ["fuzzy", "模糊"]];

  const state = {
    conditions: [{ field: "topic", operator: "AND", match: "contains", value: "" }],
    filters: {},
    secondary: "",
    sort: "relevance",
    page: 1,
    pageSize: 10,
    response: null,
    selected: new Set(),
    loading: false,
  };

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key === "text") node.textContent = value;
      else if (key === "className") node.className = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : String(value));
    });
    (Array.isArray(children) ? children : [children]).forEach((child) => {
      if (child === null || child === undefined || child === false) return;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    });
    return node;
  }

  function showError(message) {
    if (!errorBox) return;
    errorBox.textContent = message || "";
    errorBox.hidden = !message;
  }

  function selectNode(options, value, onChange, ariaLabel) {
    const select = el("select", { className: "adv-select", "aria-label": ariaLabel || "" });
    options.forEach(([val, label]) => {
      const option = el("option", { value: val, text: label });
      if (val === value) option.selected = true;
      select.append(option);
    });
    select.addEventListener("change", () => onChange(select.value));
    return select;
  }

  function renderConditions() {
    conditionsRoot.replaceChildren();
    state.conditions.forEach((condition, index) => {
      const operator = selectNode(
        OPERATOR_OPTIONS,
        condition.operator,
        (value) => {
          condition.operator = value;
        },
        "逻辑关系"
      );
      const field = selectNode(
        FIELD_OPTIONS,
        condition.field,
        (value) => {
          condition.field = value;
          const input = row.querySelector(".adv-condition__value");
          if (input) input.placeholder = placeholderFor(value);
        },
        "检索字段"
      );
      const match = selectNode(
        MATCH_OPTIONS,
        condition.match,
        (value) => {
          condition.match = value;
        },
        "匹配方式"
      );
      const valueInput = el("input", {
        type: "text",
        className: "adv-condition__value",
        value: condition.value,
        placeholder: placeholderFor(condition.field),
        maxlength: "300",
        "aria-label": `${FIELD_OPTIONS.find(([v]) => v === condition.field)?.[1] || "条件"}值`,
      });
      valueInput.addEventListener("input", () => {
        condition.value = valueInput.value;
      });
      const removeBtn = el("button", {
        type: "button",
        className: "adv-remove",
        text: "删除",
        title: "删除该条件",
        onclick: () => {
          if (state.conditions.length <= 1) {
            state.conditions[0] = { field: "topic", operator: "AND", match: "contains", value: "" };
            renderConditions();
            return;
          }
          state.conditions.splice(index, 1);
          renderConditions();
        },
      });
      const row = el("div", { className: "adv-condition", dataset: { index } }, [
        el("span", { className: "adv-condition__num", text: String(index + 1) }),
        operator,
        field,
        match,
        valueInput,
        removeBtn,
      ]);
      conditionsRoot.append(row);
    });
    updateSecondaryUi();
  }

  function placeholderFor(field) {
    return {
      topic: "例如 artificial intelligence",
      title: "例如 Deep Residual Learning",
      keywords: "例如 information security",
      author: "例如 Geoffrey Hinton",
      first_author: "例如 Geoffrey Hinton",
      corresponding_author: "例如 Hongyan Wan",
      affiliation: "例如 Tsinghua University",
      abstract: "例如 cognitive load",
      journal: "例如 Nature",
      doi: "例如 10.1371/journal.pone.0000308",
    }[field] || "请输入条件值";
  }

  function numberOrNull(value) {
    const cleaned = String(value || "").trim();
    if (!cleaned) return null;
    const parsed = Number.parseInt(cleaned, 10);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function boolOrNull(value) {
    if (value === "true") return true;
    if (value === "false") return false;
    return null;
  }

  function collectFilters() {
    return {
      year_from: numberOrNull(document.getElementById("adv-year-from")?.value),
      year_to: numberOrNull(document.getElementById("adv-year-to")?.value),
      author: (document.getElementById("adv-author")?.value || "").trim() || null,
      journal: (document.getElementById("adv-journal")?.value || "").trim() || null,
      affiliation: (document.getElementById("adv-affiliation")?.value || "").trim() || null,
      subject: (document.getElementById("adv-subject")?.value || "").trim() || null,
      doc_type: document.getElementById("adv-doc-type")?.value || null,
      language: document.getElementById("adv-language")?.value || null,
      is_oa: boolOrNull(document.getElementById("adv-is-oa")?.value),
      has_pdf: boolOrNull(document.getElementById("adv-has-pdf")?.value),
    };
  }

  function buildPayload({ resetSecondary = false } = {}) {
    const filters = collectFilters();
    state.filters = filters;
    if (resetSecondary) {
      state.secondary = "";
      if (secondaryInput) secondaryInput.value = "";
    }
    return {
      conditions: state.conditions
        .map((item) => ({
          field: item.field,
          operator: item.operator,
          match: item.match,
          value: (item.value || "").trim(),
        }))
        .filter((item) => item.value),
      ...filters,
      secondary_query: state.secondary || null,
      sort: state.sort,
      page: state.page,
      page_size: state.pageSize,
    };
  }

  function updateSecondaryUi() {
    if (!secondaryClearBtn) return;
    secondaryClearBtn.hidden = !state.secondary;
  }

  function tagNode(label, variant = "neutral") {
    return el("span", { className: `tag tag--${variant}`, text: label });
  }

  function safeHttpUrl(value) {
    try {
      const url = new URL(value, window.location.origin);
      return url.protocol === "http:" || url.protocol === "https:" ? url.href : "";
    } catch {
      return "";
    }
  }

  function matchVariant(matchType) {
    if (matchType === "exact") return "ok";
    if (matchType === "high") return "info";
    return "neutral";
  }

  function freePdfVariant(status) {
    if (status === "likely") return "ok";
    if (status === "landing_only") return "info";
    if (status === "none") return "fail";
    return "neutral";
  }

  function renderSummary(data) {
    summaryBox.replaceChildren();
    const matchCounts = data.match_counts || {};
    const sortLabel = { relevance: "相关性", year: "发表时间", cited_by: "被引次数" }[data.sort] || data.sort;
    const title = el("div", { className: "adv-summary__title", text: `候选结果共 ${data.total} 条` });
    const meta = el("div", { className: "adv-summary__meta" }, [
      el("span", { text: `第 ${data.page} / ${data.total_pages} 页` }),
      el("span", { text: `排序：${sortLabel}` }),
      el("span", { text: `精确匹配 ${matchCounts.exact || 0} · 高相似度 ${matchCounts.high || 0} · 关键词相关 ${matchCounts.keyword || 0}` }),
    ]);
    const tags = el("div", { className: "adv-summary__tags" });
    if (data.secondary_query) tags.append(tagNode(`二次检索：${data.secondary_query}`, "info"));
    if (data.result_state_label) tags.append(tagNode(data.result_state_label, data.result_state === "source_error" ? "fail" : "neutral"));
    summaryBox.append(title, meta);
    if (tags.childNodes.length) summaryBox.append(tags);
    if (data.warnings && data.warnings.length) {
      const warnBox = el("div", { className: "adv-warnings" });
      data.warnings.forEach((w) => warnBox.append(el("p", { text: `提示：${w}` })));
      summaryBox.append(warnBox);
    }
    coverageBox.replaceChildren();
    if (data.coverage) {
      coverageBox.append(
        el("p", { className: "adv-coverage__note", text: data.coverage.note }),
        el(
          "p",
          {
            className: "adv-coverage__sources",
            text: `候选抓取：${Object.entries(data.coverage.fetched_by_source || {})
              .map(([source, count]) => `${source} ${count}`)
              .join(" · ")}`,
          }
        )
      );
    }
    if (capabilitiesList) {
      capabilitiesList.replaceChildren();
      (data.filter_capabilities || []).forEach((cap) => {
        capabilitiesList.append(
          el("div", { className: "adv-capability" }, [
            el("strong", { text: `${cap.label}（${cap.applied_mode}）` }),
            el("span", { text: cap.note }),
          ])
        );
      });
    }
  }

  function authorLine(item) {
    const names = (item.authors || []).map((a) => a.name).filter(Boolean);
    if (!names.length) return "作者暂缺";
    const shown = names.slice(0, 8).join(" · ");
    return names.length > 8 ? `${shown} 等 ${names.length} 位作者` : shown;
  }

  function renderResultCard(item) {
    const card = el("article", { className: "adv-card", dataset: { key: item.key } });
    const checkbox = el("input", {
      type: "checkbox",
      className: "adv-card__checkbox",
      "aria-label": `选择论文：${item.title}`,
      checked: state.selected.has(item.key),
    });
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) state.selected.add(item.key);
      else state.selected.delete(item.key);
      updateSelectionUi();
    });
    const head = el("div", { className: "adv-card__head" }, [
      el("label", { className: "adv-card__check-wrap" }, [checkbox]),
      el("div", { className: "adv-card__badges" }, [
        tagNode(item.match_label || "关键词相关匹配", matchVariant(item.match_type)),
        tagNode(item.open_access?.status_label || "开放获取状态未知", item.open_access?.is_oa === true ? "ok" : "neutral"),
        tagNode(item.free_pdf_label || "免费全文状态未知", freePdfVariant(item.free_pdf_status)),
        item.pdf_verified === true ? tagNode("已验证 PDF", "ok") : null,
      ]),
    ]);
    const title = el("h3", { className: "adv-card__title", text: item.title });
    const authors = el("p", { className: "adv-card__authors" });
    const authorObjs = Array.isArray(item.authors) ? item.authors.filter((a) => a && a.name) : [];
    if (!authorObjs.length) {
      authors.textContent = "作者暂缺";
    } else {
      const shownAuthors = authorObjs.length > 8 ? authorObjs.slice(0, 8) : authorObjs;
      shownAuthors.forEach((author, index) => {
        if (index > 0) authors.append(" · ");
        const authorId = author.openalex_id || author.orcid;
        if (authorId) {
          authors.append(el("a", {
            href: `/authors/${encodeURIComponent(authorId)}`,
            title: "查看作者详情",
            text: author.name,
          }));
        } else {
          authors.append(document.createTextNode(author.name));
        }
      });
      if (authorObjs.length > 8) authors.append(` 等 ${authorObjs.length} 位作者`);
    }
    const metaParts = [];
    if (item.journal) metaParts.push(item.journal);
    if (item.year) metaParts.push(String(item.year));
    if (item.document_type_label) metaParts.push(item.document_type_label);
    if (item.language) metaParts.push(item.language === "zh" ? "中文" : item.language === "en" ? "英文" : item.language);
    if (item.cited_by_count !== null && item.cited_by_count !== undefined) {
      metaParts.push(`被引 ${item.cited_by_count} 次（${item.cited_by_source || "来源未标注"}）`);
    }
    const meta = el("p", { className: "adv-card__meta", text: metaParts.join(" · ") || "期刊/年份信息暂缺" });

    const ids = el("div", { className: "adv-card__ids" });
    if (item.doi) {
      ids.append(
        el("a", {
          href: `https://doi.org/${encodeURIComponent(item.doi)}`,
          target: "_blank",
          rel: "noopener",
          text: `DOI: ${item.doi}`,
        })
      );
    }
    if (item.pmid) {
      ids.append(
        el("a", {
          href: item.pubmed_url || `https://pubmed.ncbi.nlm.nih.gov/${item.pmid}/`,
          target: "_blank",
          rel: "noopener",
          text: `PMID: ${item.pmid}`,
        })
      );
    }
    if (item.arxiv_id) {
      ids.append(
        el("a", {
          href: item.arxiv_url || `https://arxiv.org/abs/${item.arxiv_id}`,
          target: "_blank",
          rel: "noopener",
          text: `arXiv: ${item.arxiv_id}`,
        })
      );
    }

    const abstract = el("p", {
      className: `adv-card__abstract${item.abstract ? "" : " adv-card__abstract--empty"}`,
      text: item.abstract || "摘要暂缺（该来源未提供摘要）。",
    });

    const extraLine = [];
    if (item.first_author) extraLine.push(`第一作者：${item.first_author}`);
    if (item.corresponding_authors && item.corresponding_authors.length) {
      extraLine.push(`通讯作者：${item.corresponding_authors.join("、")}`);
    }
    if (item.affiliations && item.affiliations.length) {
      extraLine.push(`机构：${item.affiliations.slice(0, 3).join("；")}`);
    }
    if (item.sources && item.sources.length) extraLine.push(`数据来源：${item.sources.join("、")}`);
    if (item.pdf_source) extraLine.push(`PDF 来源：${item.pdf_source}`);
    if (item.pdf_version_label) extraLine.push(`版本：${item.pdf_version_label}`);
    if (item.license) extraLine.push(`许可：${item.license}`);
    const extra = el("p", { className: "adv-card__extra", text: extraLine.join(" · ") });

    const subjectBox = el("div", { className: "adv-card__subjects" });
    (item.subjects || []).slice(0, 6).forEach((subject) => subjectBox.append(tagNode(subject, "neutral")));

    const actions = el("div", { className: "adv-card__actions" });
    if (item.doi) {
      actions.append(
        el("a", {
          className: "btn btn--primary btn--sm",
          href: `/?doi=${encodeURIComponent(item.doi)}`,
          text: "查看免费全文",
        }),
        el("a", {
          className: "btn btn--ghost btn--sm",
          href: `/citations?doi=${encodeURIComponent(item.doi)}`,
          text: "引文网络",
        }),
        el("button", {
          type: "button",
          className: "btn btn--ghost btn--sm js-favorite-btn",
          "data-favorite-doi": item.doi,
          text: "收藏",
        }),
        el("button", {
          type: "button",
          className: "btn btn--ghost btn--sm js-check-fulltext",
          "data-check-fulltext": item.doi,
          text: "检查全文",
        })
      );
    }
    if (item.pdf_verified === true && item.pdf_url) {
      const pdfHref = safeHttpUrl(item.pdf_url);
      if (pdfHref) {
        actions.append(
          el("a", {
            className: "btn btn--ghost btn--sm",
            href: pdfHref,
            target: "_blank",
            rel: "noopener",
            text: "打开已验证 PDF",
          })
        );
      }
    }
    const landing = safeHttpUrl(item.landing_page_url);
    if (landing) {
      actions.append(
        el("a", {
          className: "btn btn--ghost btn--sm",
          href: landing,
          target: "_blank",
          rel: "noopener",
          text: "来源页面",
        })
      );
    }
    if (!item.doi && !item.arxiv_url && !item.pubmed_url) {
      actions.append(el("span", { className: "adv-card__hint", text: "该记录暂无 DOI，可打开来源页面查看。" }));
    }

    card.append(head, title, authors, meta);
    if (ids.childNodes.length) card.append(ids);
    if (subjectBox.childNodes.length) card.append(subjectBox);
    card.append(abstract, extra, actions);
    return card;
  }

  function renderResults(data) {
    resultsList.replaceChildren();
    if (!data.results || !data.results.length) {
      resultsList.append(
        el("div", { className: "adv-empty" }, [
          el("h3", { text: data.result_state === "source_error" ? "数据源暂时请求失败，无法判断" : "没有找到符合条件的结果" }),
          el("p", { text: "可以放宽年份、文献类型、语言、OA 或 PDF 筛选，或减少 NOT 排除条件后重试。" }),
        ])
      );
      return;
    }
    data.results.forEach((item) => resultsList.append(renderResultCard(item)));
  }

  function renderPagination(data) {
    paginationBox.replaceChildren();
    if (!data.total || data.total_pages <= 1) return;
    const prev = el("button", {
      type: "button",
      className: "btn btn--ghost btn--sm",
      text: "上一页",
      disabled: data.page <= 1 || state.loading,
      onclick: () => runSearch({ page: data.page - 1 }),
    });
    const next = el("button", {
      type: "button",
      className: "btn btn--ghost btn--sm",
      text: "下一页",
      disabled: data.page >= data.total_pages || state.loading,
      onclick: () => runSearch({ page: data.page + 1 }),
    });
    const info = el("span", { className: "adv-pagination__info", text: `第 ${data.page} / ${data.total_pages} 页` });
    const numbers = el("div", { className: "adv-pagination__numbers" });
    const start = Math.max(1, data.page - 2);
    const end = Math.min(data.total_pages, data.page + 2);
    for (let page = start; page <= end; page += 1) {
      const btn = el("button", {
        type: "button",
        className: `adv-page-num${page === data.page ? " is-active" : ""}`,
        text: String(page),
        onclick: () => runSearch({ page }),
      });
      numbers.append(btn);
    }
    paginationBox.append(prev, numbers, info, next);
  }

  function updateSelectionUi() {
    if (selectedCount) selectedCount.textContent = `已选 ${state.selected.size} 篇`;
    if (exportBtn) exportBtn.disabled = state.selected.size === 0;
    if (selectAll) {
      const items = state.response?.results || [];
      selectAll.checked = items.length > 0 && items.every((item) => state.selected.has(item.key));
      selectAll.indeterminate = items.some((item) => state.selected.has(item.key)) && !selectAll.checked;
    }
  }

  async function runSearch({ page = 1, resetSecondary = false } = {}) {
    if (state.loading) return;
    showError("");
    state.page = page;
    state.sort = sortSelect?.value || "relevance";
    state.pageSize = Number.parseInt(pageSizeSelect?.value || "10", 10);
    const payload = buildPayload({ resetSecondary });
    state.loading = true;
    searchBtn.disabled = true;
    searchBtn.textContent = "检索中…";
    summaryBox.replaceChildren(el("p", { text: "正在并发查询 Crossref、OpenAlex、NCBI PubMed、arXiv 并执行真实条件与筛选…" }));
    resultsList.replaceChildren();
    paginationBox.replaceChildren();
    try {
      const response = await fetch("/api/search/advanced", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(120000),
      });
      let data = null;
      try {
        data = await response.json();
      } catch {
        data = null;
      }
      if (!response.ok) {
        const message = data?.error?.message || `请求失败（HTTP ${response.status}）`;
        throw new Error(message);
      }
      state.response = data;
      state.selected = new Set();
      if (selectAll) selectAll.checked = false;
      renderSummary(data);
      renderResults(data);
      renderPagination(data);
      updateSelectionUi();
      updateSecondaryUi();
    } catch (error) {
      summaryBox.replaceChildren();
      resultsList.replaceChildren();
      paginationBox.replaceChildren();
      const message = error?.name === "TimeoutError" ? "检索请求超时，请稍后重试。" : error?.message || "检索失败";
      showError(message);
      summaryBox.append(el("p", { text: message }));
    } finally {
      state.loading = false;
      searchBtn.disabled = false;
      searchBtn.textContent = "开始检索";
    }
  }

  function updateAfterFilterChange() {
    if (state.response) runSearch({ page: 1 });
  }

  function bindFilterEvents() {
    [
      "adv-year-from",
      "adv-year-to",
      "adv-author",
      "adv-journal",
      "adv-affiliation",
      "adv-subject",
      "adv-doc-type",
      "adv-language",
      "adv-is-oa",
      "adv-has-pdf",
    ].forEach((id) => {
      const node = document.getElementById(id);
      if (!node) return;
      node.addEventListener("change", updateAfterFilterChange);
      if (node.tagName === "INPUT") {
        node.addEventListener("keydown", (event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            runSearch({ page: 1, resetSecondary: true });
          }
        });
      }
    });
  }

  function selectedItems() {
    const results = state.response?.results || [];
    return results.filter((item) => state.selected.has(item.key));
  }

  function exportBibtex(items) {
    return items
      .map((item) => {
        const authors = (item.authors || []).map((a) => a.name).join(" and ");
        const key = (item.doi || item.key || "paper").replace(/[^A-Za-z0-9_:-]+/g, "_");
        const fields = [
          `title = {${item.title || ""}}`,
          authors ? `author = {${authors}}` : null,
          item.journal ? `journal = {${item.journal}}` : null,
          item.year ? `year = {${item.year}}` : null,
          item.doi ? `doi = {${item.doi}}` : null,
          item.pdf_url ? `url = {${item.pdf_url}}` : null,
        ].filter(Boolean);
        return `@article{${key},\n  ${fields.join(",\n  ")}\n}`;
      })
      .join("\n\n");
  }

  function exportRis(items) {
    return items
      .map((item) => {
        const lines = ["TY  - JOUR", `TI  - ${item.title || ""}`];
        (item.authors || []).forEach((author) => lines.push(`AU  - ${author.name}`));
        if (item.journal) lines.push(`JO  - ${item.journal}`);
        if (item.year) lines.push(`PY  - ${item.year}`);
        if (item.doi) lines.push(`DO  - ${item.doi}`);
        if (item.abstract) lines.push(`AB  - ${item.abstract.replace(/\s+/g, " ")}`);
        if (item.pdf_url) lines.push(`UR  - ${item.pdf_url}`);
        else if (item.landing_page_url) lines.push(`UR  - ${item.landing_page_url}`);
        lines.push("ER  - ");
        return lines.join("\n");
      })
      .join("\n\n");
  }

  function exportGbt7714(items) {
    const typeCode = {
      journal: "J",
      conference: "C",
      thesis: "D",
      book: "M",
      newspaper: "N",
      patent: "P",
      standard: "S",
      preprint: "EB/OL",
      report: "R",
    };
    return items
      .map((item) => {
        const authors = (item.authors || []).map((a) => a.name).join(", ");
        const code = typeCode[item.document_type] || "J";
        const parts = [
          authors ? `${authors}. ` : "",
          `${item.title || ""}[${code}]`,
          item.journal ? `. ${item.journal}` : "",
          item.year ? `, ${item.year}` : "",
          item.doi ? `. DOI: ${item.doi}` : "",
          ".",
        ];
        return parts.join("");
      })
      .join("\n");
  }

  function downloadExport() {
    const items = selectedItems();
    if (!items.length) return;
    const format = exportFormat?.value || "bibtex";
    const content =
      format === "ris" ? exportRis(items) : format === "gbt7714" ? exportGbt7714(items) : exportBibtex(items);
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = el("a", {
      href: url,
      download: `paperfind-export-${format}.txt`,
    });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  function renderSourceStatus(data) {
    if (!sourceStatusBox) return;
    sourceStatusBox.replaceChildren();
    (data.sources || []).forEach((source) => {
      const line = el("div", { className: `adv-source-item adv-source-item--${source.status || "unknown"}` }, [
        el("div", { className: "adv-source-item__head" }, [
          el("strong", { text: source.provider_label || source.provider }),
          tagNode(
            source.status === "skipped" ? "已跳过" : source.used_in_search ? "高级检索来源" : "全文/增强来源",
            source.status === "skipped" ? "warn" : "neutral"
          ),
        ]),
        el(
          "p",
          {
            text: [
              `启用：${source.enabled ? "是" : "否"}`,
              `配置：${source.configured ? "是" : "否"}`,
              source.status === "skipped" ? "命中：不计为零（已跳过）" : source.hits !== null && source.hits !== undefined ? `命中/验证：${source.hits}` : "命中：暂无记录",
              source.attempts ? `历史尝试：${source.attempts}` : null,
              source.errors ? `历史错误：${source.errors}` : null,
              source.average_duration_ms ? `平均耗时：${source.average_duration_ms} ms` : null,
            ]
              .filter(Boolean)
              .join(" · "),
          }
        ),
        source.skip_reason ? el("p", { className: "adv-source-item__reason", text: `跳过原因：${source.skip_reason}` }) : null,
        source.message ? el("p", { className: "adv-source-item__note", text: source.message }) : null,
      ]);
      sourceStatusBox.append(line);
    });
    if (data.notes && data.notes.length) {
      const note = el("div", { className: "adv-source-notes" });
      data.notes.forEach((text) => note.append(el("p", { text: `说明：${text}` })));
      sourceStatusBox.append(note);
    }
  }

  async function loadSourceStatus() {
    try {
      const response = await fetch("/api/sources/status", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      renderSourceStatus(await response.json());
    } catch {
      if (sourceStatusBox) sourceStatusBox.textContent = "数据源状态暂时无法读取。";
    }
  }

  addConditionBtn?.addEventListener("click", () => {
    if (state.conditions.length >= 10) {
      showError("最多支持 10 个高级检索条件。");
      return;
    }
    state.conditions.push({ field: "title", operator: "AND", match: "contains", value: "" });
    renderConditions();
  });

  searchBtn.addEventListener("click", () => runSearch({ page: 1, resetSecondary: true }));

  resetBtn?.addEventListener("click", () => {
    state.conditions = [{ field: "topic", operator: "AND", match: "contains", value: "" }];
    state.secondary = "";
    state.page = 1;
    state.response = null;
    state.selected = new Set();
    ["adv-year-from", "adv-year-to", "adv-author", "adv-journal", "adv-affiliation", "adv-subject"].forEach((id) => {
      const node = document.getElementById(id);
      if (node) node.value = "";
    });
    ["adv-doc-type", "adv-language", "adv-is-oa", "adv-has-pdf"].forEach((id) => {
      const node = document.getElementById(id);
      if (node) node.value = "";
    });
    if (secondaryInput) secondaryInput.value = "";
    if (sortSelect) sortSelect.value = "relevance";
    if (pageSizeSelect) pageSizeSelect.value = "10";
    renderConditions();
    summaryBox.replaceChildren(el("p", { text: "已重置。请填写检索条件或筛选条件后点击“开始检索”。" }));
    coverageBox.replaceChildren();
    resultsList.replaceChildren();
    paginationBox.replaceChildren();
    updateSecondaryUi();
    updateSelectionUi();
    showError("");
  });

  refineForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    state.secondary = (secondaryInput?.value || "").trim();
    if (!state.response) {
      showError("请先进行一次高级检索，再使用二次检索。");
      return;
    }
    runSearch({ page: 1, resetSecondary: false });
  });

  secondaryClearBtn?.addEventListener("click", () => {
    state.secondary = "";
    if (secondaryInput) secondaryInput.value = "";
    updateSecondaryUi();
    if (state.response) runSearch({ page: 1, resetSecondary: false });
  });

  sortSelect?.addEventListener("change", () => {
    state.sort = sortSelect.value;
    if (state.response) runSearch({ page: 1 });
  });

  pageSizeSelect?.addEventListener("change", () => {
    state.pageSize = Number.parseInt(pageSizeSelect.value, 10);
    if (state.response) runSearch({ page: 1 });
  });

  selectAll?.addEventListener("change", () => {
    const items = state.response?.results || [];
    if (selectAll.checked) items.forEach((item) => state.selected.add(item.key));
    else items.forEach((item) => state.selected.delete(item.key));
    renderResults(state.response);
    updateSelectionUi();
  });

  exportBtn?.addEventListener("click", downloadExport);

  window.__paperfindAdvanced = { state, runSearch, buildPayload };

  renderConditions();
  bindFilterEvents();
  updateSecondaryUi();
  updateSelectionUi();
  loadSourceStatus();
})();