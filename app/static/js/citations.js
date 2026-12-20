(() => {
  "use strict";

  const form = document.getElementById("citation-form");
  const doiInput = document.getElementById("citation-doi");
  const yearFromInput = document.getElementById("citation-year-from");
  const yearToInput = document.getElementById("citation-year-to");
  const pageSizeSelect = document.getElementById("citation-page-size");
  const resetBtn = document.getElementById("citation-reset-btn");
  const errorBox = document.getElementById("citation-error");
  const loadingBox = document.getElementById("citation-loading");
  const panel = document.getElementById("citation-results-panel");
  const summaryBox = document.getElementById("citation-summary");
  const warningsBox = document.getElementById("citation-warnings");
  const tabsBox = document.getElementById("citation-tabs");
  const tabPanel = document.getElementById("citation-tab-panel");
  const statusesBox = document.getElementById("citation-statuses");
  const sourceNoteBox = document.getElementById("citation-source-note");

  if (!form || !panel || !tabPanel) return;

  const TABS = [
    ["overview", "概览"],
    ["references", "参考文献"],
    ["cited_by", "被引论文"],
    ["similar", "相似论文"],
    ["coauthors", "共同作者"],
    ["graph", "引文关系图"],
  ];
  const SVG_NS = "http://www.w3.org/2000/svg";

  const state = {
    loading: false,
    controller: null,
    data: null,
    tab: "overview",
    page: 1,
    doi: "",
    yearFrom: "",
    yearTo: "",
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

  function svgEl(tag, attrs = {}, text) {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      node.setAttribute(key, String(value));
    });
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function clear(node) {
    if (node) node.replaceChildren();
  }

  function safeHttpUrl(value) {
    if (typeof value !== "string" || !value.trim()) return "";
    try {
      const url = new URL(value.trim());
      if (url.protocol === "http:" || url.protocol === "https:") return url.href;
    } catch (error) {
      return "";
    }
    return "";
  }

  function tag(text, variant) {
    return el("span", { className: `p3-tag${variant ? ` p3-tag--${variant}` : ""}`, text });
  }

  function formatDateTime(value) {
    if (!value) return "暂无数据";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function statusLabel(status) {
    const labels = { ok: "正常", empty: "暂无结果", error: "请求失败", timeout: "超时", skipped: "已跳过" };
    return labels[status] || status || "未知";
  }

  function statusVariant(status) {
    if (status === "ok") return "ok";
    if (status === "error" || status === "timeout") return "err";
    if (status === "empty") return "warn";
    return "muted";
  }

  function showError(message) {
    if (!errorBox) return;
    errorBox.textContent = message || "";
    errorBox.hidden = !message;
  }

  function setLoading(value) {
    state.loading = value;
    if (loadingBox) loadingBox.hidden = !value;
  }

  function updateUrl() {
    const params = new URLSearchParams();
    if (state.doi) params.set("doi", state.doi);
    if (state.yearFrom) params.set("year_from", state.yearFrom);
    if (state.yearTo) params.set("year_to", state.yearTo);
    if (state.tab && state.tab !== "overview") params.set("tab", state.tab);
    const query = params.toString();
    const next = query ? `${window.location.pathname}?${query}` : window.location.pathname;
    window.history.replaceState(null, "", next);
  }

  async function fetchCitations({ page = 1, tab = null, signal } = {}) {
    const doi = (doiInput?.value || "").trim();
    const yearFrom = (yearFromInput?.value || "").trim();
    const yearTo = (yearToInput?.value || "").trim();
    if (!doi) {
      showError("请输入论文 DOI，例如 10.1145/3065386。");
      return;
    }
    if (yearFrom && yearTo && Number(yearFrom) > Number(yearTo)) {
      showError("起始年份不能大于结束年份。");
      return;
    }
    const params = new URLSearchParams();
    params.set("doi", doi);
    if (yearFrom) params.set("year_from", yearFrom);
    if (yearTo) params.set("year_to", yearTo);
    params.set("page", String(page));
    params.set("page_size", String(Number(pageSizeSelect?.value || 10)));

    showError("");
    if (state.controller) state.controller.abort();
    const controller = signal || new AbortController();
    state.controller = controller;
    const timeout = window.setTimeout(() => controller.abort(), 60000);
    setLoading(true);
    try {
      const response = await fetch(`/api/citations/paper?${params.toString()}`, {
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      if (!response.ok) {
        const message = data?.error?.message || `引文检索暂时不可用（HTTP ${response.status}）。`;
        throw new Error(message);
      }
      state.data = data;
      state.page = page;
      state.doi = doi;
      state.yearFrom = yearFrom;
      state.yearTo = yearTo;
      if (tab) state.tab = tab;
      panel.hidden = false;
      renderAll();
      updateUrl();
    } catch (error) {
      if (error && error.name === "AbortError") {
        showError("引文检索请求超时，请稍后重试；OpenAlex 引用量较大的论文首次查询可能需要更久。");
      } else {
        showError(error?.message || "引文检索请求失败，请检查网络后重试。");
      }
    } finally {
      window.clearTimeout(timeout);
      if (state.controller === controller) state.controller = null;
      setLoading(false);
    }
  }

  function countForTab(data, key) {
    if (key === "references") return (data.references || []).length;
    if (key === "cited_by") return Number(data.cited_by_total || 0);
    if (key === "similar") return (data.similar || []).length;
    if (key === "coauthors") return (data.coauthors || []).length;
    return null;
  }

  function renderSummary(data) {
    clear(summaryBox);
    const meta = [];
    if (data.authors && data.authors.length) {
      meta.push(el("span", { text: data.authors.length > 8 ? `${data.authors.slice(0, 8).join(" · ")} 等` : data.authors.join(" · ") }));
    }
    if (data.journal) meta.push(el("span", { text: data.journal }));
    if (data.year) meta.push(el("span", { text: String(data.year) }));
    const doiUrl = safeHttpUrl(`https://doi.org/${encodeURIComponent(data.doi)}`);
    meta.push(el("span", {}, [
      "DOI：",
      doiUrl ? el("a", { href: doiUrl, target: "_blank", rel: "noopener noreferrer", text: data.doi }) : data.doi,
    ]));
    if (data.openalex_id) meta.push(el("span", { text: `OpenAlex：${data.openalex_id}` }));

    const sources = el("div", { className: "p3-tag-row" });
    (data.data_sources || []).forEach((source) => sources.append(tag(`数据来源 · ${source}`, "ok")));
    sources.append(tag(`检索时间：${formatDateTime(data.retrieved_at)}`, "muted"));

    const counts = el("div", { className: "cite-count-grid" });
    (data.citation_counts || []).forEach((item) => {
      const hasCount = item.count !== null && item.count !== undefined;
      counts.append(
        el("div", { className: "cite-count-card" }, [
          el("div", { className: "cite-count-card__top" }, [
            el("span", { className: "cite-count-card__label", text: item.label || `${item.source} 被引次数` }),
            tag(item.source, item.source === "OpenAlex" ? "ok" : "muted"),
          ]),
          el("div", {
            className: `cite-count-card__num${hasCount ? "" : " cite-count-card__num--empty"}`,
            text: hasCount ? String(item.count) : "暂无数据",
          }),
          el("p", {
            className: "cite-count-card__meta",
            text: `${item.note || ""}${item.updated_at ? ` · 数据更新：${formatDateTime(item.updated_at)}` : ""}`,
          }),
        ])
      );
    });

    summaryBox.append(
      el("h2", { className: "cite-summary__title", text: data.title || `DOI：${data.doi}` }),
      el("div", { className: "p3-summary__meta" }, meta),
      sources,
      el("div", { className: "p4-card__actions" }, [
        el("button", { type: "button", className: "btn btn--ghost btn--sm js-favorite-btn", "data-favorite-doi": data.doi, text: "收藏" }),
        el("button", { type: "button", className: "btn btn--ghost btn--sm js-check-fulltext", "data-check-fulltext": data.doi, text: "检查全文" }),
      ]),
      counts,
      el("p", { className: "cite-source-note", text: "说明：OpenAlex 与 Crossref 的引用统计口径不同，不能把两个数字直接相加；页面分别展示并标注来源与更新时间。" })
    );

    clear(warningsBox);
    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (warnings.length) {
      warningsBox.append(
        el("div", { className: "p3-banner p3-banner--warn" }, warnings.map((w) => el("p", { text: `提示：${w}` })))
      );
    }
  }

  function renderTabs(data) {
    clear(tabsBox);
    TABS.forEach(([key, label]) => {
      const count = countForTab(data, key);
      const button = el("button", {
        type: "button",
        role: "tab",
        className: `cite-tab${state.tab === key ? " is-active" : ""}`,
        "aria-selected": state.tab === key ? "true" : "false",
      }, [label]);
      if (count !== null) button.append(el("span", { className: "cite-tab__count", text: `(${count})` }));
      button.addEventListener("click", () => {
        state.tab = key;
        renderTabs(state.data);
        renderTabPanel(state.data);
        updateUrl();
      });
      tabsBox.append(button);
    });
  }

  function renderEmpty(message, hint) {
    return el("div", { className: "p3-empty" }, [
      el("h3", { text: message }),
      hint ? el("p", { text: hint }) : null,
    ]);
  }

  function renderOverview(data) {
    const wrap = el("div", { className: "p3-two-col" });
    const left = el("div", { className: "p3-panel" });
    left.append(el("h3", { className: "p3-section__title", text: "引用与参考文献覆盖" }));
    const refCounts = data.references_count_by_source || {};
    const rows = [];
    rows.push(`被引论文匹配数（当前筛选）：${data.cited_by_total || 0} 条（OpenAlex 分页统计）`);
    if (data.cited_by_total_unfiltered !== null && data.cited_by_total_unfiltered !== undefined) {
      rows.push(`OpenAlex 作品对象被引次数（未筛选）：${data.cited_by_total_unfiltered} 次`);
    }
    rows.push(`当前展示参考文献：${(data.references || []).length} 条`);
    Object.entries(refCounts).forEach(([source, count]) => rows.push(`${source} 参考文献计数：${count} 条`));
    rows.push(`相似论文：${(data.similar || []).length} 条（OpenAlex related_works，最多展示 10 条）`);
    rows.push(`共同作者：${(data.coauthors || []).length} 位（来自本文作者列表）`);
    left.append(el("div", { className: "p3-banner" }, rows.map((text) => el("p", { text }))));

    const updated = [];
    if (data.updated_at) {
      Object.entries(data.updated_at).forEach(([source, value]) => updated.push(`${source} 更新：${formatDateTime(value)}`));
    }
    left.append(el("p", { className: "p3-note", text: updated.join(" · ") || "来源更新时间暂无数据" }));
    left.append(el("p", { className: "p3-note", text: "参考文献列表按来源分组展示：OpenAlex 与 Crossref 的记录可能不同或重复，不做跨来源合并，也不把外部引用记录当作已获取全文。" }));

    const right = el("div", { className: "p3-panel" });
    right.append(el("h3", { className: "p3-section__title", text: "引用趋势（OpenAlex 按发表年份）" }));
    const trend = Array.isArray(data.citation_trend) ? data.citation_trend : [];
    if (!trend.length) {
      right.append(el("p", { className: "p3-note", text: "暂无引用趋势数据（OpenAlex 未返回该论文的按年份引用分组，或该论文未被收录）。" }));
    } else {
      const maxCount = Math.max(...trend.map((point) => Number(point.count) || 0), 1);
      const list = el("div", { className: "cite-trend-list" });
      trend.forEach((point) => {
        const width = Math.max(2, Math.round((Number(point.count || 0) / maxCount) * 100));
        list.append(
          el("div", { className: "trend-row", title: `${point.year} 年：${point.count} 条被引论文（OpenAlex）` }, [
            el("span", { text: String(point.year) }),
            el("div", { className: "trend-row__bar-track" }, [
              el("div", { className: "trend-row__bar", style: `width:${width}%` }),
            ]),
            el("span", { className: "trend-row__count", text: String(point.count) }),
          ])
        );
      });
      right.append(list);
      right.append(el("p", { className: "cite-source-note", text: "趋势来自 OpenAlex `group_by=publication_year` 对被引作品的统计；若设置了起止年份，趋势与筛选范围一致。" }));
    }
    wrap.append(left, right);
    return wrap;
  }

  function renderReferenceItem(ref) {
    const item = el("article", { className: "cite-item" });
    const titleText = ref.title || ref.unstructured || (ref.doi ? `DOI：${ref.doi}` : (ref.openalex_id ? `OpenAlex 记录 ${ref.openalex_id}` : "题名暂缺"));
    const doiUrl = safeHttpUrl(ref.doi ? `https://doi.org/${encodeURIComponent(ref.doi)}` : ref.url);
    const title = doiUrl && ref.title
      ? el("a", { href: doiUrl, target: "_blank", rel: "noopener noreferrer", text: titleText })
      : titleText;
    item.append(el("h3", { className: "cite-item__title" }, [title]));
    const meta = [ref.source || "来源未标注"];
    if (ref.authors && ref.authors.length) meta.push(ref.authors.slice(0, 6).join(", "));
    if (ref.journal) meta.push(ref.journal);
    if (ref.year) meta.push(String(ref.year));
    item.append(el("p", { className: "cite-item__meta", text: meta.join(" · ") }));
    if (ref.title && ref.unstructured) {
      item.append(el("p", { className: "cite-item__abstract", text: `原始引用文本：${ref.unstructured}` }));
    }
    const actions = el("div", { className: "cite-item__actions" }, [tag(ref.source || "来源未标注", ref.source === "OpenAlex" ? "ok" : "muted")]);
    if (doiUrl) actions.append(el("a", { href: doiUrl, target: "_blank", rel: "noopener noreferrer", text: "DOI / 来源页 ↗" }));
    if (ref.openalex_id) {
      const oaUrl = safeHttpUrl(`https://openalex.org/${encodeURIComponent(ref.openalex_id)}`);
      if (oaUrl) actions.append(el("a", { href: oaUrl, target: "_blank", rel: "noopener noreferrer", text: "OpenAlex 记录 ↗" }));
    }
    if (actions.childNodes.length > 1) item.append(actions);
    return item;
  }

  function renderReferences(data) {
    const refs = Array.isArray(data.references) ? data.references : [];
    if (!refs.length) {
      return renderEmpty("暂无参考文献记录", "OpenAlex 与 Crossref 均未返回该论文的参考文献列表；这不代表论文没有参考文献。");
    }
    const wrap = el("div", {});
    const counts = data.references_count_by_source || {};
    ["OpenAlex", "Crossref"].forEach((source) => {
      const group = refs.filter((ref) => (ref.source || "") === source);
      if (!group.length) return;
      const section = el("div", { className: "cite-ref-group" });
      section.append(
        el("div", { className: "cite-ref-group__head" }, [
          el("h3", { className: "cite-ref-group__title", text: `${source} 参考文献 · 展示 ${group.length} 条` }),
          el("span", {
            className: "cite-ref-group__hint",
            text: counts[source] !== undefined ? `${source} 计数：${counts[source]} 条（展示受单次上限限制）` : "",
          }),
        ])
      );
      const list = el("div", { className: "cite-list" });
      group.forEach((ref) => list.append(renderReferenceItem(ref)));
      section.append(list);
      wrap.append(section);
    });
    if (!wrap.childNodes.length) {
      const list = el("div", { className: "cite-list" });
      refs.forEach((ref) => list.append(renderReferenceItem(ref)));
      wrap.append(list);
    }
    return wrap;
  }

  function renderCitationWorkItem(item, extraLabel) {
    const card = el("article", { className: "cite-item" });
    const doiUrl = safeHttpUrl(item.doi ? `https://doi.org/${encodeURIComponent(item.doi)}` : item.url);
    const title = doiUrl
      ? el("a", { href: doiUrl, target: "_blank", rel: "noopener noreferrer", text: item.title || "标题暂缺" })
      : (item.title || "标题暂缺");
    card.append(el("h3", { className: "cite-item__title" }, [title]));
    const metaParts = [];
    if (item.authors && item.authors.length) metaParts.push(item.authors.slice(0, 6).join(" · "));
    if (item.journal) metaParts.push(item.journal);
    if (item.year) metaParts.push(String(item.year));
    card.append(el("p", { className: "cite-item__meta", text: metaParts.join(" · ") || "作者/期刊信息暂缺" }));
    const tags = el("div", { className: "p3-tag-row" });
    if (item.source) tags.append(tag(`来源 · ${item.source}`, item.source === "OpenAlex" ? "ok" : "muted"));
    if (item.cited_by_count !== null && item.cited_by_count !== undefined) {
      tags.append(tag(`被引 ${item.cited_by_count} 次（${item.cited_by_source || "来源未标注"}）`));
    }
    if (extraLabel) tags.append(tag(extraLabel, "muted"));
    card.append(tags);
    const actions = el("div", { className: "cite-item__actions" });
    if (item.doi) {
      actions.append(el("a", { href: `/?doi=${encodeURIComponent(item.doi)}`, text: "查看论文与免费全文 →" }));
      actions.append(el("a", { href: `/citations?doi=${encodeURIComponent(item.doi)}`, text: "查看它的引文网络 →" }));
      actions.append(el("button", {
        type: "button",
        className: "btn btn--ghost btn--sm js-favorite-btn",
        "data-favorite-doi": item.doi,
        text: "收藏",
      }));
      actions.append(el("button", {
        type: "button",
        className: "btn btn--ghost btn--sm js-check-fulltext",
        "data-check-fulltext": item.doi,
        text: "检查全文",
      }));
    }
    if (item.openalex_id) {
      const oaUrl = safeHttpUrl(`https://openalex.org/${encodeURIComponent(item.openalex_id)}`);
      if (oaUrl) actions.append(el("a", { href: oaUrl, target: "_blank", rel: "noopener noreferrer", text: "OpenAlex 记录 ↗" }));
    }
    if (actions.childNodes.length) card.append(actions);
    return card;
  }

  function renderCitedBy(data) {
    const wrap = el("div", {});
    const formRow = el("form", { className: "cite-year-form" });
    const fromInput = el("input", { type: "number", min: "1400", max: "2200", placeholder: "起始年份", value: state.yearFrom || "" });
    const toInput = el("input", { type: "number", min: "1400", max: "2200", placeholder: "结束年份", value: state.yearTo || "" });
    const applyBtn = el("button", { type: "submit", className: "btn btn--primary btn--sm", text: "筛选被引论文" });
    formRow.append(
      el("label", { className: "p3-field" }, ["起始年份", fromInput]),
      el("label", { className: "p3-field" }, ["结束年份", toInput]),
      applyBtn
    );
    formRow.addEventListener("submit", (event) => {
      event.preventDefault();
      if (yearFromInput) yearFromInput.value = fromInput.value;
      if (yearToInput) yearToInput.value = toInput.value;
      fetchCitations({ page: 1, tab: "cited_by" });
    });
    wrap.append(formRow);

    const notes = [];
    notes.push(`当前筛选条件下 OpenAlex 匹配 ${data.cited_by_total || 0} 条被引论文（第 ${data.cited_by_page} / ${data.cited_by_total_pages || 1} 页，每页 ${data.cited_by_page_size} 条）。`);
    if (data.cited_by_total_unfiltered !== null && data.cited_by_total_unfiltered !== undefined) {
      notes.push(`OpenAlex 作品对象记录的被引次数为 ${data.cited_by_total_unfiltered} 次（未筛选）；分页计数来自 filter=cites 查询的 meta.count，二者口径可能因索引更新或统计范围略有差异，不混用。`);
    }
    if (data.year_from || data.year_to) {
      notes.push(`年份筛选：${data.year_from || "不限"} 至 ${data.year_to || "不限"}（按被引论文的发表年份）。`);
    }
    wrap.append(el("div", { className: "p3-banner" }, notes.map((line) => el("p", { text: line }))));

    const cited = Array.isArray(data.cited_by) ? data.cited_by : [];
    if (!cited.length) {
      wrap.append(renderEmpty("当前条件下暂无被引论文记录", "可以尝试放宽年份筛选，或该论文暂未被 OpenAlex 收录到可查询的被引作品。"));
      return wrap;
    }
    const list = el("div", { className: "cite-list" });
    cited.forEach((item) => list.append(renderCitationWorkItem(item)));
    wrap.append(list);

    const totalPages = Number(data.cited_by_total_pages || 1);
    if (totalPages > 1) {
      const pag = el("div", { className: "cite-pagination" });
      const prev = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "上一页" });
      prev.disabled = data.cited_by_page <= 1;
      prev.addEventListener("click", () => fetchCitations({ page: Math.max(1, data.cited_by_page - 1), tab: "cited_by" }));
      const next = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "下一页" });
      next.disabled = data.cited_by_page >= totalPages;
      next.addEventListener("click", () => fetchCitations({ page: Math.min(totalPages, data.cited_by_page + 1), tab: "cited_by" }));
      pag.append(prev, el("span", { className: "p3-pagination__info", text: `第 ${data.cited_by_page} / ${totalPages} 页` }), next);
      wrap.append(pag);
    }
    return wrap;
  }

  function renderSimilar(data) {
    const similar = Array.isArray(data.similar) ? data.similar : [];
    const wrap = el("div", {});
    wrap.append(el("div", { className: "p3-banner" }, [
      el("p", { text: "相似论文来自 OpenAlex 作品的 related_works 字段（由 OpenAlex 根据引用与主题相似度计算），最多展示 10 条；不是随机推荐，也不代表全文一定可免费获取。" }),
    ]));
    if (!similar.length) {
      wrap.append(renderEmpty("暂无相似论文记录", "OpenAlex 未返回该论文的相似论文列表。"));
      return wrap;
    }
    const list = el("div", { className: "cite-list" });
    similar.forEach((item) => list.append(renderCitationWorkItem(item, "OpenAlex related_works")));
    wrap.append(list);
    return wrap;
  }

  function renderCoauthors(data) {
    const coauthors = Array.isArray(data.coauthors) ? data.coauthors : [];
    if (!coauthors.length) {
      return renderEmpty("暂无共同作者记录", "当前论文的作者列表未被 OpenAlex 返回，或作者记录缺少公开标识符。");
    }
    const grid = el("div", { className: "coauthor-grid" });
    coauthors.forEach((co) => {
      const profileHref = co.openalex_id
        ? `/authors/${encodeURIComponent(co.openalex_id)}`
        : (co.orcid ? `/authors/${encodeURIComponent(co.orcid)}` : "");
      const name = profileHref ? el("a", { href: profileHref, text: co.name || "姓名暂缺" }) : (co.name || "姓名暂缺");
      const metaParts = [];
      if (co.institutions && co.institutions.length) metaParts.push(co.institutions.slice(0, 2).join("；"));
      if (co.orcid) metaParts.push(`ORCID：${co.orcid}`);
      if (co.openalex_id) metaParts.push(`OpenAlex：${co.openalex_id}`);
      grid.append(el("div", { className: "coauthor-card" }, [
        el("h3", { className: "coauthor-card__name" }, [name]),
        el("p", { className: "coauthor-card__meta", text: metaParts.join(" · ") || "暂无机构数据" }),
      ]));
    });
    return grid;
  }

  function renderGraph(data) {
    const nodes = Array.isArray(data.graph_nodes) ? data.graph_nodes : [];
    const edges = Array.isArray(data.graph_edges) ? data.graph_edges : [];
    const wrap = el("div", {});
    if (!nodes.length) {
      return renderEmpty("暂无可展示的引文关系图", "OpenAlex 未返回足够的真实关系数据，因此不生成图形。");
    }
    const width = 1100;
    const height = 620;
    const cx = width / 2;
    const cy = 310;
    const rx = 350;
    const ry = 225;
    const center = nodes.find((node) => node.type === "paper") || nodes[0];
    const positions = new Map();
    positions.set(center.id, { x: cx, y: cy });
    const groupConfig = {
      reference: { base: Math.PI, spread: 0.72 },
      citing: { base: 0, spread: 0.72 },
      similar: { base: Math.PI / 2, spread: 0.78 },
      author: { base: -Math.PI / 2, spread: 1.1 },
    };
    const groups = { reference: [], citing: [], similar: [], author: [] };
    nodes.forEach((node) => {
      if (node.id === center.id) return;
      const key = groups[node.type] ? node.type : "similar";
      groups[key].push(node);
    });
    Object.entries(groups).forEach(([type, list]) => {
      const cfg = groupConfig[type];
      const count = list.length;
      list.forEach((node, index) => {
        const t = count === 1 ? 0 : (index / (count - 1)) * 2 - 1;
        const angle = cfg.base + t * cfg.spread;
        positions.set(node.id, {
          x: cx + rx * Math.cos(angle),
          y: cy + ry * Math.sin(angle),
        });
      });
    });

    const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "论文引文关系图，使用 OpenAlex 真实关系数据" });
    const defs = svgEl("defs");
    const marker = svgEl("marker", { id: "p3-arrow", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "6", markerHeight: "6", orient: "auto-start-reverse" });
    marker.append(svgEl("path", { d: "M 0 0 L 10 5 L 0 10 z", fill: "#9fb0a8" }));
    defs.append(marker);
    svg.append(defs);

    edges.forEach((edge) => {
      const from = positions.get(edge.source);
      const to = positions.get(edge.target);
      if (!from || !to) return;
      const line = svgEl("line", {
        x1: from.x, y1: from.y, x2: to.x, y2: to.y,
        stroke: "#b8c7c0", "stroke-width": edge.relation === "related" ? "1.3" : "1.7",
        "stroke-dasharray": edge.relation === "related" ? "5 4" : "0",
        "marker-end": "url(#p3-arrow)",
      });
      line.append(svgEl("title", {}, `${edge.label || edge.relation}：${edge.source} → ${edge.target}`));
      svg.append(line);
    });

    const nodeColors = { paper: "#123c34", reference: "#4e7299", citing: "#ad6238", similar: "#5d8955", author: "#7f5f93" };
    nodes.forEach((node) => {
      const pos = positions.get(node.id);
      if (!pos) return;
      const isCenter = node.id === center.id;
      const color = nodeColors[node.type] || "#72807a";
      const group = svgEl("g", { class: "cite-graph-node", "data-type": node.type });
      const radius = isCenter ? 18 : 10;
      const circle = svgEl("circle", { cx: pos.x, cy: pos.y, r: radius, fill: color, stroke: isCenter ? "#f6f1e7" : "#ffffff", "stroke-width": isCenter ? "3" : "1.5" });
      circle.append(svgEl("title", {}, `${node.label}${node.year ? ` (${node.year})` : ""}${node.doi ? ` · DOI: ${node.doi}` : ""}`));
      group.append(circle);
      const anchor = node.type === "reference" ? "end" : (node.type === "citing" ? "start" : "middle");
      const labelY = node.type === "reference" || node.type === "citing"
        ? pos.y + 4
        : (node.type === "author" ? pos.y - 16 : pos.y + 25);
      const labelX = node.type === "reference" ? pos.x - 15 : (node.type === "citing" ? pos.x + 15 : pos.x);
      let text = node.label || "未命名";
      if (text.length > 24) text = `${text.slice(0, 23)}…`;
      const label = svgEl("text", {
        x: labelX, y: labelY, "text-anchor": anchor,
        "font-size": isCenter ? "13" : "11",
        "font-weight": isCenter ? "700" : "500",
        fill: isCenter ? "#123c34" : "#33453d",
      }, text);
      label.append(svgEl("title", {}, node.label || "未命名"));
      group.append(label);
      svg.append(group);
    });

    const graphWrap = el("div", { className: "cite-graph-wrap" });
    graphWrap.append(svg);
    const legend = el("div", { className: "cite-graph-legend" }, [
      el("span", {}, [el("span", { className: "legend-dot", style: "background:#123c34" }), "中心论文"]),
      el("span", {}, [el("span", { className: "legend-dot", style: "background:#4e7299" }), "参考文献（前 5）"]),
      el("span", {}, [el("span", { className: "legend-dot", style: "background:#ad6238" }), "被引论文（前 5）"]),
      el("span", {}, [el("span", { className: "legend-dot", style: "background:#5d8955" }), "相似论文（前 5）"]),
      el("span", {}, [el("span", { className: "legend-dot", style: "background:#7f5f93" }), "作者（前 8）"]),
    ]);
    wrap.append(graphWrap, legend, el("p", { className: "cite-source-note", text: "关系图使用 OpenAlex 返回的真实节点与边（references / cites / related / authored）；仅展示部分节点以避免拥挤。虚线表示相似关系，箭头表示引用方向。" }));
    return wrap;
  }

  function renderTabPanel(data) {
    clear(tabPanel);
    if (!data) return;
    let content = null;
    if (state.tab === "references") content = renderReferences(data);
    else if (state.tab === "cited_by") content = renderCitedBy(data);
    else if (state.tab === "similar") content = renderSimilar(data);
    else if (state.tab === "coauthors") content = renderCoauthors(data);
    else if (state.tab === "graph") content = renderGraph(data);
    else content = renderOverview(data);
    tabPanel.append(content);
  }

  function renderStatuses(data) {
    clear(statusesBox);
    (data.source_statuses || []).forEach((item) => {
      const variant = statusVariant(item.status);
      const extras = [];
      if (item.fetched !== null && item.fetched !== undefined) extras.push(`抓取 ${item.fetched} 条`);
      if (item.duration_ms !== null && item.duration_ms !== undefined) extras.push(`${item.duration_ms} ms`);
      statusesBox.append(
        el("span", { className: "p3-status-item", title: item.message || "" }, [
          el("span", { className: `p3-status-dot p3-status-dot--${variant === "err" ? "error" : variant}` }),
          el("span", { text: `${item.source} · ${statusLabel(item.status)}${extras.length ? `（${extras.join(" / ")}）` : ""}` }),
        ])
      );
    });
    if (sourceNoteBox) {
      const updated = [];
      if (data.updated_at) {
        Object.entries(data.updated_at).forEach(([source, value]) => updated.push(`${source} 数据更新：${formatDateTime(value)}`));
      }
      const notes = [
        `检索时间：${formatDateTime(data.retrieved_at)}`,
        updated.length ? updated.join("；") : "来源更新时间暂无数据",
        "OpenAlex 与 Crossref 的引用次数、参考文献计数口径不同，本页分来源展示，不做相加或混合。",
        "参考文献详情最多解析 OpenAlex 20 条、Crossref 30 条；超出部分会在提示中说明。",
      ];
      sourceNoteBox.textContent = notes.join(" · ");
    }
  }

  function renderAll() {
    const data = state.data;
    if (!data) return;
    renderSummary(data);
    renderTabs(data);
    renderTabPanel(data);
    renderStatuses(data);
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    fetchCitations({ page: 1 });
  });

  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      if (doiInput) doiInput.value = "";
      if (yearFromInput) yearFromInput.value = "";
      if (yearToInput) yearToInput.value = "";
      if (pageSizeSelect) pageSizeSelect.value = "10";
      showError("");
      state.data = null;
      state.tab = "overview";
      state.doi = "";
      state.yearFrom = "";
      state.yearTo = "";
      panel.hidden = true;
      if (state.controller) state.controller.abort();
      setLoading(false);
      updateUrl();
    });
  }

  // Initial state from URL (?doi=...&tab=...&year_from=...&year_to=...)
  const initial = new URLSearchParams(window.location.search);
  const initialDoi = (initial.get("doi") || "").trim();
  const initialTab = initial.get("tab") || "overview";
  if (TABS.some(([key]) => key === initialTab)) state.tab = initialTab;
  if (initialDoi) {
    if (doiInput) doiInput.value = initialDoi;
    if (initial.get("year_from") && yearFromInput) yearFromInput.value = initial.get("year_from");
    if (initial.get("year_to") && yearToInput) yearToInput.value = initial.get("year_to");
    fetchCitations({ page: 1, tab: state.tab });
  }
})();