(() => {
  "use strict";
  const app = document.getElementById("fulltext-app");
  if (!app) return;

  const $ = (id) => document.getElementById(id);
  const state = { scope: "fulltext", page: 1, pageSize: 10, totalPages: 0, loading: false, lastQuery: null };

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key === "text") node.textContent = String(value);
      else if (key === "className") node.className = value;
      else if (key === "value") node.value = value;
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

  function showError(message) {
    const box = $("ft-error");
    box.textContent = message || "";
    box.hidden = !message;
  }

  function escapeRegExp(text) {
    return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function highlightedSnippet(text, terms) {
    const wrap = el("div", { className: "p5-card__snippet" });
    const source = text || "";
    const cleaned = (terms || []).filter((t) => t && t.length >= 1).sort((a, b) => b.length - a.length);
    if (!cleaned.length) {
      wrap.textContent = source;
      return wrap;
    }
    const regex = new RegExp(`(${cleaned.map(escapeRegExp).join("|")})`, "gi");
    let lastIndex = 0;
    let match;
    while ((match = regex.exec(source)) !== null) {
      if (match.index > lastIndex) wrap.append(document.createTextNode(source.slice(lastIndex, match.index)));
      wrap.append(el("mark", { text: match[0] }));
      lastIndex = match.index + match[0].length;
      if (match[0].length === 0) regex.lastIndex += 1;
    }
    if (lastIndex < source.length) wrap.append(document.createTextNode(source.slice(lastIndex)));
    return wrap;
  }

  async function apiJson(url) {
    let response;
    try {
      response = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
    } catch (error) {
      throw new Error("网络请求失败，请检查网络连接后重试。");
    }
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (!response.ok) {
      const err = new Error(data?.error?.message || `请求失败（HTTP ${response.status}）`);
      err.status = response.status;
      throw err;
    }
    return data;
  }

  function setScope(scope) {
    state.scope = scope === "metadata" ? "metadata" : "fulltext";
    document.querySelectorAll(".p5-scope-tab").forEach((tab) => {
      tab.classList.toggle("is-active", tab.dataset.scope === state.scope);
    });
    $("ft-scope-note").textContent = state.scope === "metadata"
      ? "当前范围：仅搜索 PaperFind 已保存的论文元数据（标题、摘要、作者、期刊、DOI），不会搜索 PDF 正文；结果会标记论文是否已提取全文。"
      : "当前范围：只搜索已成功提取全文并建立索引的论文页面；扫描版或无文本层 PDF 会标记为需要 OCR，不参与正文检索。";
    $("ft-submit").textContent = state.scope === "metadata" ? "搜索元数据" : "搜索全文";
  }

  async function loadIndexStatus() {
    try {
      const data = await apiJson("/api/fulltext/status");
      const idx = data.index || {};
      const worker = data.worker || {};
      $("ft-index-status").textContent = `已索引 ${idx.indexed_papers || 0} 篇论文 · ${idx.pages || 0} 页 · ${idx.sections || 0} 个章节 · 需要 OCR ${idx.needs_ocr || 0} 篇 · 排队任务 ${idx.queued_jobs || 0} · 处理中 ${idx.running_jobs || 0}${worker.running ? " · 后台 Worker 运行中" : ""}`;
    } catch (error) {
      $("ft-index-status").textContent = "全文索引状态暂不可用（数据库尚未配置或服务暂不可用）。";
    }
  }

  function collectParams() {
    const params = new URLSearchParams();
    const q = $("ft-q").value.trim();
    const doi = $("ft-doi").value.trim();
    const title = $("ft-title").value.trim();
    const author = $("ft-author").value.trim();
    const section = $("ft-section").value.trim();
    const yearFrom = $("ft-year-from").value.trim();
    const yearTo = $("ft-year-to").value.trim();
    const docType = $("ft-doc-type").value;
    const favoritesOnly = $("ft-favorites-only").checked;
    if (q) params.set("q", q);
    if (doi) params.set("doi", doi);
    if (title) params.set("title", title);
    if (author) params.set("author", author);
    if (section) params.set("section", section);
    if (yearFrom) params.set("year_from", yearFrom);
    if (yearTo) params.set("year_to", yearTo);
    if (docType) params.set("doc_type", docType);
    if (favoritesOnly) params.set("favorites_only", "true");
    params.set("scope", state.scope);
    params.set("page", String(state.page));
    params.set("page_size", String(state.pageSize));
    return params;
  }

  function addPageLinks(container, pages) {
    (pages || []).slice(0, 5).forEach((page) => {
      container.append(el("a", {
        className: "p5-page-link",
        href: `/reader/${state.lastPaperId || ""}?page=${page}`,
        text: `第${page}页`,
      }));
    });
  }

  function renderResultCard(item) {
    const isFulltext = item.result_scope === "fulltext";
    const card = el("article", { className: "p5-card" });
    const badges = el("div", { className: "p5-badges" });
    if (isFulltext) {
      badges.append(
        el("span", { className: "p5-badge p5-badge--ok", text: "全文匹配" }),
        el("span", { className: "p5-badge p5-badge--info", text: `第 ${item.page_number} 页` }),
        el("span", { className: "p5-badge", text: `章节：${item.section_name || "正文"}` })
      );
      if (item.source_provider) badges.append(el("span", { className: "p5-badge p5-badge--muted", text: `来源：${item.source_provider}` }));
      if (item.pdf_version) badges.append(el("span", { className: "p5-badge p5-badge--muted", text: `版本：${item.pdf_version}` }));
    } else {
      badges.append(el("span", { className: "p5-badge p5-badge--warn", text: "仅元数据匹配" }));
      if (item.fulltext_status === "ready") badges.append(el("span", { className: "p5-badge p5-badge--ok", text: "该论文已提取全文（可切换全文范围）" }));
      else if (item.fulltext_status === "needs_ocr") badges.append(el("span", { className: "p5-badge p5-badge--warn", text: "需要 OCR，暂无全文索引" }));
      else badges.append(el("span", { className: "p5-badge p5-badge--muted", text: "尚未提取全文" }));
    }
    const titleLink = el("a", { href: item.reader_url || `/reader/${item.paper_id}`, text: item.title || "标题暂缺" });
    card.append(badges, el("h3", { className: "p5-card__title" }, [titleLink]));
    const authorNames = (item.authors || []).map((a) => a.name).filter(Boolean);
    const metaParts = [];
    if (authorNames.length) metaParts.push(authorNames.length > 6 ? `${authorNames.slice(0, 6).join(" · ")} 等` : authorNames.join(" · "));
    if (item.journal) metaParts.push(item.journal);
    if (item.year) metaParts.push(String(item.year));
    if (item.doi) metaParts.push(`DOI：${item.doi}`);
    card.append(el("p", { className: "p5-card__meta", text: metaParts.join(" · ") || "元数据暂缺" }));
    card.append(highlightedSnippet(item.snippet || "", item.matched_terms || []));
    if (!isFulltext && item.scope_note) card.append(el("p", { className: "p5-card__meta", text: item.scope_note }));
    const actions = el("div", { className: "p5-card__actions" });
    if (isFulltext) {
      actions.append(el("a", { className: "btn btn--primary btn--sm", href: item.reader_url, text: `打开阅读器并定位到第 ${item.page_number} 页 →` }));
    } else {
      actions.append(el("a", { className: "btn btn--primary btn--sm", href: `/reader/${item.paper_id}`, text: "打开阅读器 →" }));
    }
    if (item.doi) actions.append(el("a", { href: `https://doi.org/${encodeURIComponent(item.doi)}`, target: "_blank", rel: "noopener noreferrer", text: "DOI 来源页" }));
    actions.append(el("a", { href: `/paper/${item.paper_id}/analysis`, text: "论文解析 / AI 总结 →" }));
    card.append(actions);
    return card;
  }

  function renderCoverage(coverage) {
    const box = $("ft-coverage");
    if (!coverage) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const parts = [coverage.note];
    if (coverage.scope === "fulltext") {
      parts.push(`已索引论文 ${coverage.indexed_papers} 篇 / ${coverage.indexed_pages} 页；本次命中 ${coverage.matched_pages} 个页面片段，涉及 ${coverage.matched_papers} 篇论文。`);
      if (coverage.needs_ocr_fulltexts) parts.push(`另有 ${coverage.needs_ocr_fulltexts} 篇 PDF 需要 OCR，未纳入全文检索。`);
      if (coverage.candidate_truncated) parts.push(`匹配页超过候选上限 ${coverage.candidate_limit}，排序仅基于前 ${coverage.candidate_limit} 个匹配页。`);
    } else {
      parts.push(`已保存元数据候选上限 ${coverage.candidate_limit}；当前结果 ${state.lastResult?.total ?? 0} 条。`);
      if (coverage.candidate_truncated) parts.push("元数据候选超过上限，仅展示前一部分匹配结果。");
    }
    box.textContent = parts.join(" ");
  }

  function renderPagination() {
    const box = $("ft-pagination");
    clear(box);
    if (!state.totalPages || state.totalPages <= 1) return;
    const prev = el("button", { type: "button", text: "上一页" });
    prev.disabled = state.page <= 1;
    prev.addEventListener("click", () => runSearch(state.page - 1));
    box.append(prev);
    const start = Math.max(1, state.page - 2);
    const end = Math.min(state.totalPages, start + 4);
    for (let p = start; p <= end; p += 1) {
      const btn = el("button", { type: "button", text: String(p), className: p === state.page ? "is-active" : "" });
      btn.addEventListener("click", () => runSearch(p));
      box.append(btn);
    }
    const next = el("button", { type: "button", text: "下一页" });
    next.disabled = state.page >= state.totalPages;
    next.addEventListener("click", () => runSearch(state.page + 1));
    box.append(next);
  }

  function renderResults(data) {
    state.lastResult = data;
    state.totalPages = data.total_pages || 0;
    const box = $("ft-results");
    clear(box);
    renderCoverage(data.coverage);
    if (!data.results || !data.results.length) {
      const empty = el("div", { className: "p5-empty" }, [
        el("strong", { text: data.scope === "fulltext" ? "没有找到匹配的全文页面" : "没有找到匹配的论文元数据" }),
        el("span", {
          text: data.scope === "fulltext"
            ? "可能原因：相关论文尚未提取全文、全文索引不包含该关键词，或关键词过于具体。可在阅读器中打开论文并点击“提取全文并建立索引”，或切换到“仅元数据”范围。"
            : "请调整标题、作者、年份等筛选条件，或切换到“全文内容”范围检索已提取全文。",
        }),
      ]);
      box.append(empty);
    } else {
      data.results.forEach((item) => {
        state.lastPaperId = item.paper_id;
        box.append(renderResultCard(item));
        state.lastPaperId = null;
      });
    }
    renderPagination();
  }

  async function runSearch(page = 1) {
    if (state.loading) return;
    showError("");
    const params = collectParams();
    if (page !== state.page) {
      state.page = page;
      params.set("page", String(state.page));
    }
    if (![...params.keys()].some((key) => !["scope", "page", "page_size"].includes(key))) {
      showError("请至少输入全文关键词、DOI、标题、作者、章节或年份筛选条件。");
      return;
    }
    state.loading = true;
    $("ft-loading").hidden = false;
    $("ft-submit").disabled = true;
    try {
      const data = await apiJson(`/api/fulltext/search?${params.toString()}`);
      renderResults(data);
      const url = new URL(window.location.href);
      url.search = params.toString();
      window.history.replaceState(null, "", url.toString());
    } catch (error) {
      showError(error?.message || "全文检索失败，请稍后重试。");
      if (error?.status === 401) showError("“只搜索我的收藏”需要先登录，请前往“我的文献”登录后再试。");
    } finally {
      state.loading = false;
      $("ft-loading").hidden = true;
      $("ft-submit").disabled = false;
    }
  }

  document.querySelectorAll(".p5-scope-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      setScope(tab.dataset.scope);
      if (state.lastResult) runSearch(1);
    });
  });
  $("fulltext-form").addEventListener("submit", (event) => {
    event.preventDefault();
    runSearch(1);
  });
  $("ft-page-size").addEventListener("change", () => {
    state.pageSize = parseInt($("ft-page-size").value, 10) || 10;
    runSearch(1);
  });

  const initialParams = new URLSearchParams(window.location.search);
  if (initialParams.get("scope")) setScope(initialParams.get("scope"));
  else setScope("fulltext");
  if (initialParams.get("q")) $("ft-q").value = initialParams.get("q");
  if (initialParams.get("doi")) $("ft-doi").value = initialParams.get("doi");
  if (initialParams.get("title")) $("ft-title").value = initialParams.get("title");
  if (initialParams.get("author")) $("ft-author").value = initialParams.get("author");
  if (initialParams.get("section")) $("ft-section").value = initialParams.get("section");
  if (initialParams.get("year_from")) $("ft-year-from").value = initialParams.get("year_from");
  if (initialParams.get("year_to")) $("ft-year-to").value = initialParams.get("year_to");
  if (initialParams.get("doc_type")) $("ft-doc-type").value = initialParams.get("doc_type");
  if (initialParams.get("page_size")) {
    state.pageSize = parseInt(initialParams.get("page_size"), 10) || 10;
    $("ft-page-size").value = String(state.pageSize);
  }
  if (initialParams.get("page")) state.page = parseInt(initialParams.get("page"), 10) || 1;
  loadIndexStatus();
  runSearch(state.page);
})();