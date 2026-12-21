(() => {
  "use strict";
  const app = document.getElementById("ai-app");
  if (!app) return;

  const $ = (id) => document.getElementById(id);
  const state = { tab: "compare", favorites: [], readyIds: new Set(), selected: new Set(), loading: false };

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key === "text") node.textContent = String(value);
      else if (key === "className") node.className = value;
      else if (key === "value") node.value = value;
      else if (key === "checked") node.checked = Boolean(value);
      else if (key === "disabled") node.disabled = Boolean(value);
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
    const box = $("ai-error");
    box.textContent = message || "";
    box.hidden = !message;
  }

  function setLoading(show) {
    $("ai-loading").hidden = !show;
    state.loading = Boolean(show);
  }

  async function apiJson(url, options = {}) {
    const opts = { credentials: "same-origin", ...options };
    opts.headers = { Accept: "application/json", ...(options.headers || {}) };
    if (options.body && typeof options.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.body);
    }
    let response;
    try {
      response = await fetch(url, opts);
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
      err.data = data;
      throw err;
    }
    return data;
  }

  function pageLink(paperId, page, label) {
    return el("a", {
      className: "p5-page-link",
      href: `/reader/${paperId}?page=${page}`,
      text: label || `第${page}页`,
    });
  }

  function pagesNodes(paperId, pages) {
    return (pages || []).slice(0, 5).map((p) => pageLink(paperId, p));
  }

  function generatedBadge(data) {
    const generated = data.generated_by || "extractive";
    return el("span", {
      className: "p5-badge p5-badge--ok",
      text: generated.startsWith("llm:") ? `AI 模型：${data.model_name}` : generated === "retrieval_only" ? "仅检索（证据不足）" : "可追溯抽取式结果",
    });
  }

  // ------------------------------------------------------------------
  // Paper picker
  // ------------------------------------------------------------------
  async function loadFavorites() {
    showError("");
    clear($("ai-paper-list"));
    $("ai-paper-list").append(el("p", { className: "reader-note", text: "正在读取收藏列表与全文提取状态…" }));
    try {
      const data = await apiJson("/api/library/favorites");
      state.favorites = data.items || [];
      state.readyIds = new Set();
      state.selected = new Set();
      const listBox = $("ai-paper-list");
      clear(listBox);
      if (!state.favorites.length) {
        listBox.append(el("div", { className: "p5-empty" }, [
          el("strong", { text: "收藏夹里还没有论文" }),
          el("span", { text: "请先到首页检索论文并收藏，或到 /library 通过 DOI 添加；然后在阅读器中完成全文提取，再回来使用 AI 对比、问答与综述。" }),
        ]));
        updateSelectionSummary();
        return;
      }
      const statuses = await Promise.all(
        state.favorites.map(async (fav) => {
          try {
            const st = await apiJson(`/api/papers/${fav.paper.id}/fulltext/status`);
            return { id: fav.paper.id, ready: Boolean(st.ready), status: st.fulltext?.status || "none", pageCount: st.fulltext?.page_count || null };
          } catch (error) {
            return { id: fav.paper.id, ready: false, status: "unknown", pageCount: null };
          }
        })
      );
      const statusMap = new Map(statuses.map((s) => [s.id, s]));
      state.favorites.forEach((fav) => {
        const paper = fav.paper || {};
        const st = statusMap.get(paper.id) || { ready: false, status: "unknown" };
        if (st.ready) state.readyIds.add(paper.id);
        const checkbox = el("input", { type: "checkbox", value: String(paper.id), disabled: !st.ready });
        checkbox.addEventListener("change", () => {
          if (checkbox.checked) state.selected.add(paper.id);
          else state.selected.delete(paper.id);
          updateSelectionSummary();
        });
        const titleLine = el("strong", { text: paper.title || "标题暂缺" });
        const badge = st.ready
          ? el("span", { className: "p5-badge p5-badge--ok", text: `全文已提取${st.pageCount ? ` · ${st.pageCount} 页` : ""}` })
          : el("span", { className: "p5-badge p5-badge--warn", text: st.status === "needs_ocr" ? "需要 OCR，暂无全文索引" : "尚未提取全文（请先到阅读器提取）" });
        const small = el("small", {}, [
          `${paper.year || "年份未知"} · ${paper.journal || "期刊未知"} · DOI：${paper.doi || "无"}`,
          " ",
          st.ready ? el("a", { href: `/reader/${paper.id}`, text: "打开阅读器 →" }) : el("a", { href: `/reader/${paper.id}`, text: "去阅读器提取全文 →" }),
        ]);
        const option = el("label", { className: "p5-paper-option" }, [
          checkbox,
          el("div", {}, [titleLine, el("div", { className: "p5-badges", style: "margin-top:5px" }, [badge]), small]),
        ]);
        listBox.append(option);
      });
      updateSelectionSummary();
    } catch (error) {
      if (error?.status === 401) {
        $("ai-auth-gate").hidden = false;
        $("ai-workspace").hidden = true;
        return;
      }
      clear($("ai-paper-list"));
      $("ai-paper-list").append(el("p", { className: "p4-error", text: error?.message || "读取收藏失败。" }));
    }
  }

  function updateSelectionSummary() {
    const count = state.selected.size;
    const readyCount = state.readyIds.size;
    $("ai-selection-summary").textContent = `已选择 ${count} 篇（可参与分析 ${readyCount} 篇）。多篇对比需要 2–6 篇；文献问答需要 1–10 篇；文献综述需要 2–10 篇。`;
    const compareBtn = $("ai-compare-btn");
    const qaBtn = $("ai-qa-btn");
    const reviewBtn = $("ai-review-btn");
    if (compareBtn) compareBtn.disabled = count < 2 || count > 6;
    if (qaBtn) qaBtn.disabled = count < 1 || count > 10;
    if (reviewBtn) reviewBtn.disabled = count < 2 || count > 10;
  }

  function selectedIds() {
    return Array.from(state.selected);
  }

  // ------------------------------------------------------------------
  // Renderers
  // ------------------------------------------------------------------
  function renderCitations(citations) {
    const list = el("div", { className: "p5-citation-list" });
    (citations || []).slice(0, 12).forEach((cite) => {
      const row = el("div", { className: "p5-citation" });
      row.append(
        el("strong", { text: `《${cite.paper_title || "论文"}》 第 ${cite.page}${cite.page_end && cite.page_end !== cite.page ? `–${cite.page_end}` : ""} 页 · ${cite.section_name || "正文"} ` }),
        pageLink(cite.paper_id, cite.page, "打开阅读器定位 →")
      );
      row.append(el("div", { text: cite.quote || cite.snippet || "" }));
      list.append(row);
    });
    if (!(citations || []).length) list.append(el("p", { className: "reader-note", text: "没有可引用的原文片段。" }));
    return list;
  }

  function renderCompare(data) {
    const box = $("ai-result");
    clear(box);
    const card = el("div", { className: "p5-summary-card" });
    card.append(
      el("div", { className: "p5-badges" }, [
        generatedBadge(data),
        el("span", { className: "p5-badge", text: `${(data.papers || []).length} 篇论文` }),
        ...(data.focus ? [el("span", { className: "p5-badge", text: `对比重点：${data.focus}` })] : []),
      ]),
      el("h2", { text: "多篇论文对比（基于真实全文提取）" })
    );
    const wrap = el("div", { className: "p5-compare-wrap" });
    const table = el("table", { className: "p5-compare-table" });
    const headRow = el("tr", {}, [el("th", { text: "对比维度" }), ...(data.papers || []).map((p) => el("th", { text: p.title || `论文 ${p.paper_id}` }))]);
    table.append(el("thead", {}, headRow));
    const tbody = el("tbody");
    (data.dimensions || []).forEach((dim) => {
      const row = el("tr", {}, [el("th", { text: dim.label })]);
      (dim.cells || []).forEach((cell) => {
        const td = el("td");
        if (cell.status === "extracted" && cell.value && cell.value !== "未识别") {
          td.append(el("span", { text: cell.value }));
          pagesNodes(cell.paper_id, cell.pages).forEach((link) => td.append(" ", link));
          if (cell.confidence !== null && cell.confidence !== undefined) {
            td.append(el("div", { className: "reader-note", text: `置信度 ${Math.round((cell.confidence || 0) * 100)}%` }));
          }
        } else {
          td.append(el("span", { text: "未识别" }));
        }
        row.append(td);
      });
      tbody.append(row);
    });
    table.append(tbody);
    wrap.append(table);
    card.append(wrap);
    if (data.narrative) {
      const narrativeBox = el("div", { className: "p5-status-box" });
      narrativeBox.append(el("strong", { text: "AI 对比综述" }));
      if (Array.isArray(data.narrative.narrative)) {
        data.narrative.narrative.forEach((item) => narrativeBox.append(el("div", { text: `${item.dimension || ""}：${item.summary || ""}` })));
      } else if (typeof data.narrative.narrative === "string") {
        narrativeBox.append(el("div", { text: data.narrative.narrative }));
      }
      if (data.narrative.conclusion) narrativeBox.append(el("div", { text: `结论：${data.narrative.conclusion}` }));
      card.append(narrativeBox);
    }
    card.append(el("h3", { className: "reader-panel-subtitle", text: "原文页码引用" }), renderCitations(data.citations));
    (data.caveats || []).forEach((note) => card.append(el("p", { className: "p5-notice", text: note })));
    if (data.fallback_reason) card.append(el("p", { className: "reader-note", text: `说明：${data.fallback_reason}` }));
    box.append(card);
  }

  function renderQA(data) {
    const box = $("ai-result");
    clear(box);
    const card = el("div", { className: "p5-summary-card" });
    card.append(
      el("div", { className: "p5-badges" }, [
        generatedBadge(data),
        ...(data.insufficient_evidence ? [el("span", { className: "p5-badge p5-badge--warn", text: "证据不足，不凭空回答" })] : []),
        el("span", { className: "p5-badge", text: `参考 ${(data.papers_used || []).length} 篇论文` }),
      ]),
      el("h2", { text: `文献问答：${data.question || ""}` })
    );
    card.append(el("div", { className: "p5-qa-answer", text: data.answer || "" }));
    card.append(el("h3", { className: "reader-panel-subtitle", text: "回答依据（原文片段与页码）" }), renderCitations(data.citations));
    card.append(el("p", { className: "p5-notice", text: data.notice || "回答仅基于真实 PDF 原文片段。" }));
    if (data.fallback_reason) card.append(el("p", { className: "reader-note", text: `说明：${data.fallback_reason}` }));
    box.append(card);
  }

  function renderReview(data) {
    const box = $("ai-result");
    clear(box);
    const wrap = el("div", { className: "p5-analysis-result" });
    const headCard = el("div", { className: "p5-summary-card" });
    headCard.append(
      el("div", { className: "p5-badges" }, [
        generatedBadge(data),
        el("span", { className: "p5-badge", text: `基于 ${(data.papers || []).length} 篇所选论文` }),
      ]),
      el("h2", { text: `文献综述辅助：${data.topic || "所选题录论文综述"}` }),
      el("p", { className: "p5-notice", text: (data.caveats || []).join(" ") })
    );
    if (data.narrative) {
      const narr = el("div", { className: "p5-status-box" });
      narr.append(el("strong", { text: "AI 综述提纲" }));
      if (data.narrative.overview) narr.append(el("div", { text: `概述：${data.narrative.overview}` }));
      (data.narrative.themes || []).forEach((theme) => narr.append(el("div", { text: `${theme.title || "主题"}：${theme.content || ""}` })));
      if (Array.isArray(data.narrative.gaps) && data.narrative.gaps.length) narr.append(el("div", { text: `研究空白：${data.narrative.gaps.join("；")}` }));
      if (data.narrative.conclusion) narr.append(el("div", { text: `结论：${data.narrative.conclusion}` }));
      headCard.append(narr);
    }
    wrap.append(headCard);
    (data.sections || []).forEach((sec) => {
      const section = el("div", { className: "p5-review-section" }, [el("h3", { text: sec.title || "章节" }), el("p", { className: "reader-note", text: sec.summary || "" })]);
      const list = el("ul");
      (sec.items || []).forEach((item) => {
        const li = el("li");
        li.append(el("strong", { text: `《${item.paper_title || "论文"}》${item.field ? `· ${item.field}` : ""}：` }), item.text || "");
        pagesNodes(item.paper_id, item.pages).forEach((link) => li.append(" ", link));
        list.append(li);
      });
      if (!(sec.items || []).length) list.append(el("li", { text: "所选论文中未识别到该维度的内容，不会推测生成。" }));
      section.append(list);
      wrap.append(section);
    });
    const citeCard = el("div", { className: "p5-summary-card" }, [
      el("h2", { text: "原文页码引用" }),
      renderCitations(data.citations),
    ]);
    wrap.append(citeCard);
    if (data.fallback_reason) wrap.append(el("p", { className: "p5-notice", text: `说明：${data.fallback_reason}` }));
    box.append(wrap);
  }

  // ------------------------------------------------------------------
  // Actions
  // ------------------------------------------------------------------
  function setTab(tab) {
    state.tab = tab;
    document.querySelectorAll(".p5-scope-tab").forEach((btn) => btn.classList.toggle("is-active", btn.dataset.aiTab === tab));
    document.querySelectorAll("[data-ai-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.aiPanel !== tab;
    });
  }

  async function runAction(action) {
    if (state.loading) return;
    showError("");
    const ids = selectedIds();
    if (action === "compare" && (ids.length < 2 || ids.length > 6)) {
      showError("多篇论文对比请选择 2–6 篇已完成全文提取的论文。");
      return;
    }
    if (action === "qa" && (ids.length < 1 || ids.length > 10)) {
      showError("文献问答请选择 1–10 篇已完成全文提取的论文。");
      return;
    }
    if (action === "review" && (ids.length < 2 || ids.length > 10)) {
      showError("文献综述辅助请选择 2–10 篇已完成全文提取的论文。");
      return;
    }
    clear($("ai-result"));
    setLoading(true);
    try {
      if (action === "compare") {
        const data = await apiJson("/api/ai/compare", {
          method: "POST",
          body: { paper_ids: ids, focus: $("ai-compare-focus").value.trim() || null },
        });
        renderCompare(data);
      } else if (action === "qa") {
        const question = $("ai-qa-question").value.trim();
        if (question.length < 2) throw new Error("请输入要询问论文内容的问题。");
        const data = await apiJson("/api/ai/qa", {
          method: "POST",
          body: { question, paper_ids: ids, top_k: 4 },
        });
        renderQA(data);
      } else if (action === "review") {
        const data = await apiJson("/api/ai/review", {
          method: "POST",
          body: { paper_ids: ids, topic: $("ai-review-topic").value.trim() || null },
        });
        renderReview(data);
      }
    } catch (error) {
      if (error?.status === 401) showError("登录状态已失效，请重新登录后再使用 AI 研究助手。");
      else if (error?.status === 409) showError(error?.message || "所选论文尚未全部完成全文提取，请先到阅读器提取全文。");
      else showError(error?.message || "AI 分析失败，请稍后重试。");
    } finally {
      setLoading(false);
    }
  }

  document.querySelectorAll(".p5-scope-tab").forEach((btn) => {
    btn.addEventListener("click", () => setTab(btn.dataset.aiTab));
  });
  $("ai-compare-btn").addEventListener("click", () => runAction("compare"));
  $("ai-qa-btn").addEventListener("click", () => runAction("qa"));
  $("ai-review-btn").addEventListener("click", () => runAction("review"));
  $("ai-refresh-favorites").addEventListener("click", loadFavorites);

  async function init() {
    try {
      const me = await apiJson("/api/auth/me");
      if (!me.database_configured) {
        $("ai-auth-gate").hidden = false;
        $("ai-workspace").hidden = true;
        return;
      }
      if (!me.authenticated) {
        $("ai-auth-gate").hidden = false;
        $("ai-workspace").hidden = true;
        return;
      }
      $("ai-auth-gate").hidden = true;
      $("ai-workspace").hidden = false;
      setTab("compare");
      loadFavorites();
    } catch (error) {
      $("ai-auth-gate").hidden = false;
      $("ai-workspace").hidden = true;
    }
  }
  init();
})();