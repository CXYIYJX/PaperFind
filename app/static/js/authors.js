(() => {
  "use strict";

  const form = document.getElementById("author-search-form");
  const qInput = document.getElementById("author-q");
  const orcidInput = document.getElementById("author-orcid");
  const affiliationInput = document.getElementById("author-affiliation");
  const fieldInput = document.getElementById("author-field");
  const pageSizeSelect = document.getElementById("author-page-size");
  const resetBtn = document.getElementById("author-reset-btn");
  const errorBox = document.getElementById("author-error");
  const loadingBox = document.getElementById("author-loading");
  const panel = document.getElementById("author-results-panel");
  const summaryBox = document.getElementById("author-summary");
  const coverageBox = document.getElementById("author-coverage");
  const statusBox = document.getElementById("author-statuses");
  const resultsBox = document.getElementById("author-results");
  const paginationBox = document.getElementById("author-pagination");

  if (!form || !resultsBox || !panel) return;

  const state = {
    loading: false,
    controller: null,
    lastParams: null,
    page: 1,
    response: null,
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

  function showError(message) {
    if (!errorBox) return;
    errorBox.textContent = message || "";
    errorBox.hidden = !message;
  }

  function setLoading(value) {
    state.loading = value;
    if (loadingBox) loadingBox.hidden = !value;
  }

  function collectParams(page = 1) {
    const params = new URLSearchParams();
    const q = (qInput?.value || "").trim();
    const orcid = (orcidInput?.value || "").trim();
    const affiliation = (affiliationInput?.value || "").trim();
    const field = (fieldInput?.value || "").trim();
    const pageSize = Number(pageSizeSelect?.value || 10);
    if (q) params.set("q", q);
    if (orcid) params.set("orcid", orcid);
    if (affiliation) params.set("affiliation", affiliation);
    if (field) params.set("field", field);
    params.set("page", String(page));
    params.set("page_size", String(pageSize));
    return params;
  }

  async function search(page = 1) {
    const params = collectParams(page);
    if (params.toString().split("&").length <= 2) {
      showError("请至少填写作者姓名、ORCID、所属机构或研究领域中的一个条件。");
      return;
    }
    showError("");
    if (state.controller) state.controller.abort();
    const controller = new AbortController();
    state.controller = controller;
    const timeout = window.setTimeout(() => controller.abort(), 45000);
    setLoading(true);
    try {
      const response = await fetch(`/api/authors/search?${params.toString()}`, {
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
        const message = data?.error?.message || `作者检索暂时不可用（HTTP ${response.status}）。`;
        throw new Error(message);
      }
      state.lastParams = params;
      state.page = page;
      state.response = data;
      panel.hidden = false;
      render(data);
    } catch (error) {
      if (error && error.name === "AbortError") {
        showError("作者检索请求超时，请稍后重试；如果 OpenAlex 或 ORCID 正忙，可缩小查询条件。");
      } else {
        showError(error?.message || "作者检索请求失败，请检查网络后重试。");
      }
    } finally {
      window.clearTimeout(timeout);
      if (state.controller === controller) state.controller = null;
      setLoading(false);
    }
  }

  function statusVariant(status) {
    if (status === "ok") return "ok";
    if (status === "error" || status === "timeout") return "err";
    if (status === "empty") return "warn";
    return "muted";
  }

  function renderSummary(data) {
    clear(summaryBox);
    const total = Number(data.total || 0);
    const parts = [];
    if (data.query) parts.push(`姓名：${data.query}`);
    if (data.orcid) parts.push(`ORCID：${data.orcid}`);
    if (data.affiliation) parts.push(`机构：${data.affiliation}`);
    if (data.field) parts.push(`研究领域：${data.field}`);
    summaryBox.append(
      el("h2", { className: "p3-summary__title", text: `共找到 ${total} 条作者候选（第 ${data.page} / ${data.total_pages || 1} 页）` }),
      el("div", { className: "p3-summary__meta" }, [
        parts.length ? el("span", { text: parts.join(" · ") }) : null,
        el("span", { text: `数据更新时间：${formatDateTime(data.updated_at)}` }),
      ]),
      el("div", { className: "p3-tag-row" }, [
        tag("OpenAlex Authors API", "ok"),
        tag("ORCID 公共检索 API", "ok"),
      ])
    );

    clear(coverageBox);
    const banners = [];
    if (data.disambiguation_note) banners.push(el("p", { text: data.disambiguation_note }));
    if (data.coverage_note) banners.push(el("p", { text: data.coverage_note }));
    (data.warnings || []).forEach((warning) => banners.push(el("p", { text: `提示：${warning}` })));
    if (banners.length) {
      coverageBox.append(el("div", { className: "p3-banner" }, banners));
    }

    clear(statusBox);
    (data.source_statuses || []).forEach((item) => {
      const variant = statusVariant(item.status);
      const detail = [];
      if (item.fetched !== null && item.fetched !== undefined) detail.push(`抓取 ${item.fetched} 条`);
      if (item.duration_ms !== null && item.duration_ms !== undefined) detail.push(`${item.duration_ms} ms`);
      statusBox.append(
        el("span", { className: "p3-status-item", title: item.message || "" }, [
          el("span", { className: `p3-status-dot p3-status-dot--${variant === "err" ? "error" : variant}` }),
          el("span", { text: `${item.source} · ${statusLabel(item.status)}${detail.length ? `（${detail.join(" / ")}）` : ""}` }),
        ])
      );
    });
  }

  function statusLabel(status) {
    const labels = { ok: "正常", empty: "暂无结果", error: "请求失败", timeout: "超时", skipped: "已跳过" };
    return labels[status] || status || "未知";
  }

  function formatDateTime(value) {
    if (!value) return "暂无数据";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function renderCard(item) {
    const card = el("article", { className: "author-card" });
    const detailId = item.openalex_id || item.orcid || item.id;
    const detailHref = `/authors/${encodeURIComponent(detailId || "")}`;
    const nameLink = el("a", { href: detailHref, text: item.name || "姓名暂缺" });

    const badges = el("div", { className: "p3-tag-row" });
    badges.append(tag(item.openalex_id ? "OpenAlex 作者记录" : "ORCID 公开记录", "ok"));
    (item.sources || []).forEach((source) => badges.append(tag(`来源 · ${source}`, "muted")));
    if (item.same_name_possible) badges.append(tag("存在同名作者，请核对机构/ORCID", "warn"));

    const ids = el("div", { className: "author-card__ids" });
    if (item.openalex_id) {
      ids.append(el("span", { text: `OpenAlex ID：${item.openalex_id}` }));
      const oaUrl = safeHttpUrl(`https://openalex.org/${encodeURIComponent(item.openalex_id)}`);
      if (oaUrl) ids.append(el("a", { href: oaUrl, target: "_blank", rel: "noopener noreferrer", text: "OpenAlex 主页 ↗" }));
    }
    if (item.orcid) {
      const orcidUrl = safeHttpUrl(`https://orcid.org/${encodeURIComponent(item.orcid)}`);
      ids.append(el("span", { text: `ORCID：${item.orcid}` }));
      if (orcidUrl) ids.append(el("a", { href: orcidUrl, target: "_blank", rel: "noopener noreferrer", text: "ORCID 主页 ↗" }));
    }

    const institutions = Array.isArray(item.institutions) ? item.institutions.filter(Boolean) : [];
    const instNode = el("p", {
      className: "author-card__inst",
      text: institutions.length ? `所属机构：${institutions.join("；")}` : "所属机构：暂无数据",
    });

    const metrics = el("div", { className: "author-card__metrics" });
    metrics.append(
      el("span", { text: item.works_count !== null && item.works_count !== undefined ? `论文数：${item.works_count}` : "论文数：暂无数据" }),
      el("span", {
        text: item.cited_by_count !== null && item.cited_by_count !== undefined
          ? `被引：${item.cited_by_count} 次（${item.cited_by_source || "来源未标注"}）`
          : "被引：暂无数据",
      }),
      item.updated_at ? el("span", { text: `数据更新：${formatDateTime(item.updated_at)}` }) : null
    );

    const topics = Array.isArray(item.topics) ? item.topics.filter(Boolean).slice(0, 6) : [];
    const topicRow = el("div", { className: "p3-tag-row" });
    topics.forEach((topic) => topicRow.append(tag(topic)));

    const actions = el("div", { className: "author-card__actions" }, [
      el("a", { className: "btn btn--primary btn--sm", href: detailHref, text: "查看作者详情" }),
    ]);
    if (item.orcid) {
      const orcidUrl = safeHttpUrl(`https://orcid.org/${encodeURIComponent(item.orcid)}`);
      if (orcidUrl) actions.append(el("a", { className: "btn btn--ghost btn--sm", href: orcidUrl, target: "_blank", rel: "noopener noreferrer", text: "ORCID 公开记录 ↗" }));
    }
    const homepage = safeHttpUrl(item.homepage_url);
    if (homepage) {
      actions.append(el("a", { className: "btn btn--ghost btn--sm", href: homepage, target: "_blank", rel: "noopener noreferrer", text: "作者公开主页 ↗" }));
    }
    if (!item.orcid) {
      actions.append(el("span", { className: "author-card__hint", text: "OpenAlex 未提供可验证 ORCID" }));
    }

    card.append(
      el("div", { className: "author-card__head" }, [
        el("h3", { className: "author-card__name" }, [nameLink]),
        badges,
      ]),
      ids,
      instNode,
      metrics
    );
    if (topics.length) card.append(topicRow);
    card.append(actions);
    return card;
  }

  function renderPagination(data) {
    clear(paginationBox);
    const totalPages = Number(data.total_pages || 1);
    if (!data.total || totalPages <= 1) return;
    const prev = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "上一页" });
    prev.disabled = data.page <= 1;
    prev.addEventListener("click", () => search(Math.max(1, data.page - 1)));
    const next = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "下一页" });
    next.disabled = data.page >= totalPages;
    next.addEventListener("click", () => search(Math.min(totalPages, data.page + 1)));
    paginationBox.append(prev, el("span", { className: "p3-pagination__info", text: `第 ${data.page} / ${totalPages} 页 · 共 ${data.total} 条` }), next);
  }

  function render(data) {
    renderSummary(data);
    clear(resultsBox);
    const results = Array.isArray(data.results) ? data.results : [];
    if (!results.length) {
      resultsBox.append(
        el("div", { className: "p3-empty" }, [
          el("h3", { text: "没有找到匹配的作者候选" }),
          el("p", { text: "可以尝试只填写姓名或 ORCID；机构与领域过滤依赖 OpenAlex 解析，条件过窄可能没有结果。" }),
        ])
      );
    } else {
      results.forEach((item) => resultsBox.append(renderCard(item)));
    }
    renderPagination(data);
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    search(1);
  });

  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      if (qInput) qInput.value = "";
      if (orcidInput) orcidInput.value = "";
      if (affiliationInput) affiliationInput.value = "";
      if (fieldInput) fieldInput.value = "";
      if (pageSizeSelect) pageSizeSelect.value = "10";
      showError("");
      panel.hidden = true;
      if (state.controller) state.controller.abort();
      setLoading(false);
    });
  }

  // 支持从论文卡片/作者链接进入：/authors?q=... 或 ?orcid=...
  const initial = new URLSearchParams(window.location.search);
  const initialQ = (initial.get("q") || "").trim();
  const initialOrcid = (initial.get("orcid") || "").trim();
  if (initialQ && qInput) qInput.value = initialQ;
  if (initialOrcid && orcidInput) orcidInput.value = initialOrcid;
  if (initialQ || initialOrcid) search(1);
})();