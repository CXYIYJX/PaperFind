(() => {
  "use strict";
  const app = document.getElementById("analysis-app");
  if (!app) return;

  const $ = (id) => document.getElementById(id);
  const paperId = parseInt(app.dataset.paperId, 10);
  const state = { paper: null, fulltext: null, structure: null, jobTimer: null };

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

  function showError(message, withLogin = false) {
    const box = $("analysis-error");
    clear(box);
    if (!message) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.append(el("span", { text: message }));
    if (withLogin) {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      box.append(" ", el("a", { href: `/library?next=${next}`, text: "去登录 / 注册 →" }));
    }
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

  function pageLink(page, text) {
    return el("a", { className: "p5-page-link", href: `/reader/${paperId}?page=${page}`, text: text || `第${page}页`, title: `打开阅读器第 ${page} 页` });
  }

  function pagesNodes(pages) {
    return (pages || []).slice(0, 4).map((p) => pageLink(p));
  }

  function renderPaper(paper) {
    state.paper = paper;
    $("analysis-title").textContent = paper.title || "标题暂缺";
    const names = (paper.authors || []).map((a) => a.name).filter(Boolean);
    const parts = [];
    if (names.length) parts.push(names.length > 8 ? `${names.slice(0, 8).join(" · ")} 等` : names.join(" · "));
    if (paper.journal) parts.push(paper.journal);
    if (paper.year) parts.push(String(paper.year));
    if (paper.doi) parts.push(`DOI：${paper.doi}`);
    $("analysis-meta").textContent = parts.join(" · ") || "元数据暂缺";
    $("analysis-reader-link").href = `/reader/${paper.id}`;
  }

  function renderFulltextBox(fulltext, job) {
    const box = $("analysis-fulltext-box");
    clear(box);
    box.className = "p5-status-box";
    if (fulltext && fulltext.status === "ready") {
      box.classList.add("p5-status-box--ok");
      box.textContent = `全文已提取：${fulltext.page_count} 页，${fulltext.char_count} 字符，解析版本 ${fulltext.parser_version}，来源 ${fulltext.source_provider || "已验证开放获取来源"}。`;
      $("analysis-generate").disabled = false;
      $("analysis-structure-panel").hidden = false;
      $("analysis-sections-panel").hidden = false;
    } else if (fulltext && fulltext.status === "needs_ocr") {
      box.classList.add("p5-status-box--warn");
      box.textContent = `该 PDF 没有可用文本层，已标记为需要 OCR（第一版暂不执行 OCR），尚未建立全文索引。${fulltext.error_message || ""}`;
      $("analysis-generate").disabled = true;
    } else if (fulltext && fulltext.status === "failed") {
      box.classList.add("p5-status-box--warn");
      box.textContent = `上次全文提取失败：${fulltext.error_message || "未知原因"}`;
      $("analysis-generate").disabled = true;
    } else {
      box.textContent = "该论文尚未提取全文。AI 总结和结构化解析只能基于真实 PDF 提取文本，不能凭标题编造内容。";
      $("analysis-generate").disabled = true;
    }
    if (job && (job.status === "queued" || job.status === "running")) {
      box.append(el("p", { className: "reader-note", text: `全文提取任务 #${job.id}：${job.status} · ${job.progress || 0}% · ${job.message || ""}` }));
    } else if (job && job.status === "failed" && !fulltext) {
      box.append(el("p", { className: "reader-note", text: `任务 #${job.id} 失败：${job.error_message || job.message || ""}` }));
    }
    $("analysis-ai-status").textContent = "未配置 AI_API_KEY 时使用可追溯抽取式摘要；配置后调用 AI 模型但同样附来源页码。";
  }

  function renderStructuredStructure(bundle) {
    const structured = bundle?.fulltext?.structured;
    const fields = structured && typeof structured === "object" ? structured : null;
    const grid = $("analysis-structure");
    clear(grid);
    if (!fields) {
      grid.append(el("p", { className: "reader-note", text: "暂无结构化解析结果。" }));
    } else {
      const order = [
        ["abstract", "摘要"], ["keywords", "关键词"], ["research_background", "研究背景"], ["research_question", "研究问题"],
        ["methods", "研究方法"], ["experimental_design", "实验设计"], ["datasets", "数据集"], ["results", "实验结果"],
        ["discussion", "讨论"], ["conclusion", "研究结论"], ["limitations", "局限性"], ["future_work", "未来研究方向"], ["references", "参考文献"],
      ];
      order.forEach(([key, label]) => {
        const raw = fields[key] || {};
        const missing = raw.status !== "extracted" || !raw.value || raw.value === "未识别";
        const item = el("div", { className: `p5-struct-item${missing ? " is-missing" : ""}` });
        const head = el("h3", { text: label });
        if (!missing && Array.isArray(raw.pages) && raw.pages.length) {
          raw.pages.slice(0, 3).forEach((p) => head.append(pageLink(p)));
        }
        item.append(head, el("p", { text: missing ? "未识别" : raw.value }));
        if (!missing && raw.confidence !== undefined) {
          item.append(el("p", { className: "reader-note", text: `提取方式：启发式章节识别；置信度 ${Math.round((raw.confidence || 0) * 100)}%${raw.section ? `；来源章节：${raw.section}` : ""}` }));
        }
        grid.append(item);
      });
    }
    const sectionsBox = $("analysis-sections");
    clear(sectionsBox);
    const sections = bundle?.sections || [];
    if (!sections.length) {
      sectionsBox.append(el("p", { className: "reader-note", text: "暂无章节结构。" }));
    } else {
      sections.forEach((sec) => {
        const details = el("details", { className: "p5-section-item" }, [
          el("summary", { text: `${sec.section_name}（${sec.section_type}，第 ${sec.start_page}–${sec.end_page} 页，置信度 ${Math.round((sec.confidence || 0) * 100)}%）` }),
          el("p", { text: (sec.section_text || "").slice(0, 6000) + ((sec.section_text || "").length > 6000 ? "…" : "") }),
        ]);
        sectionsBox.append(details);
      });
    }
  }

  function renderSummary(data) {
    const box = $("analysis-result");
    clear(box);
    box.hidden = false;
    const card = el("div", { className: "p5-summary-card" });
    const generated = data.generated_by || "extractive";
    const badges = el("div", { className: "p5-badges" }, [
      el("span", { className: "p5-badge p5-badge--ok", text: generated.startsWith("llm:") ? `AI 模型：${data.model_name}` : "可追溯抽取式摘要" }),
      el("span", { className: "p5-badge", text: data.cached ? "缓存结果" : "本次生成" }),
      el("span", { className: "p5-badge", text: `来源全文 ID：${data.source_fulltext_id || "—"}` }),
    ]);
    card.append(badges, el("h2", { text: "AI 单篇论文总结" }));
    const one = data.one_sentence_summary || {};
    const lead = el("p", { className: "p5-summary-lead" });
    lead.append(el("strong", { text: "一句话总结：" }), one.text || "未识别");
    if (Array.isArray(one.pages)) one.pages.slice(0, 4).forEach((p) => lead.append(" ", pageLink(p)));
    card.append(lead);
    card.append(el("h3", { className: "reader-panel-subtitle", text: "关键要点（带来源页码）" }));
    const points = el("ul", { className: "p5-point-list" });
    (data.key_points || []).forEach((point) => {
      const li = el("li");
      li.append(el("strong", { text: `[${point.field || "要点"}] ` }), point.text || "");
      (point.pages || []).slice(0, 4).forEach((p) => li.append(" ", pageLink(p)));
      points.append(li);
    });
    if (!(data.key_points || []).length) points.append(el("li", { text: "未能从已提取全文中识别出关键要点。" }));
    card.append(points);
    card.append(el("h3", { className: "reader-panel-subtitle", text: "结构化字段" }));
    const fieldGrid = el("div", { className: "p5-structure-grid" });
    (data.fields || []).forEach((field) => {
      const missing = field.status !== "extracted" || !field.value || field.value === "未识别";
      const item = el("div", { className: `p5-struct-item${missing ? " is-missing" : ""}` });
      const head = el("h3", { text: field.label || field.key });
      if (!missing && Array.isArray(field.pages)) field.pages.slice(0, 3).forEach((p) => head.append(pageLink(p)));
      item.append(head, el("p", { text: missing ? "未识别" : field.value }));
      fieldGrid.append(item);
    });
    card.append(fieldGrid);
    card.append(el("h3", { className: "reader-panel-subtitle", text: "原文引用与页码定位" }));
    const citations = el("div", { className: "p5-citation-list" });
    (data.citations || []).slice(0, 12).forEach((cite) => {
      const row = el("div", { className: "p5-citation" });
      row.append(el("strong", { text: `${cite.field || "内容"} · 第 ${cite.page} 页 · ${cite.section_name || "正文"} ` }), pageLink(cite.page, "打开阅读器定位 →"));
      row.append(el("div", { text: cite.quote || "" }));
      citations.append(row);
    });
    if (!(data.citations || []).length) citations.append(el("p", { className: "reader-note", text: "未能生成可定位到页码的引用。" }));
    card.append(citations);
    card.append(el("p", { className: "p5-notice", text: data.notice || "请点击页码回到阅读器核对原文。" }));
    if (data.fallback_reason) card.append(el("p", { className: "reader-note", text: `说明：${data.fallback_reason}` }));
    box.append(card);
  }

  async function loadStructure() {
    try {
      const bundle = await apiJson(`/api/papers/${paperId}/fulltext`);
      state.structure = bundle;
      if (bundle.paper) renderPaper(bundle.paper);
      const fulltext = bundle.fulltext;
      state.fulltext = fulltext;
      renderFulltextBox(fulltext, bundle.latest_job);
      if (fulltext && fulltext.status === "ready") {
        renderStructuredStructure(bundle);
      }
      return bundle;
    } catch (error) {
      if (error?.status === 401) {
        showError("查看结构化解析需要登录 PaperFind 账户。", true);
      } else {
        showError(error?.message || "读取全文解析状态失败。");
      }
      return null;
    }
  }

  async function loadInitial() {
    try {
      const data = await apiJson(`/api/papers/${paperId}/analysis`);
      if (data.paper) renderPaper(data.paper);
      if (data.analysis) {
        renderSummary(data.analysis);
        $("analysis-regenerate").hidden = false;
      }
      const bundle = await loadStructure();
      renderFulltextBox(bundle?.fulltext || null, bundle?.latest_job || null);
    } catch (error) {
      if (error?.status === 401) {
        showError("AI 论文分析与结构化解析需要登录。登录后会基于你阅读的论文真实全文生成带页码的结果。", true);
        $("analysis-generate").disabled = true;
      } else if (error?.status === 404) {
        showError("论文不存在，无法分析。");
      } else {
        showError(error?.message || "加载论文分析页面失败。");
      }
    }
  }

  async function generateSummary(force) {
    showError("");
    $("analysis-generate").disabled = true;
    $("analysis-regenerate").disabled = true;
    $("analysis-ai-status").textContent = "正在基于已提取 PDF 原文生成总结（带页码引用）…";
    try {
      const data = await apiJson(`/api/papers/${paperId}/analysis`, {
        method: "POST",
        body: { analysis_type: "summary", force: Boolean(force) },
      });
      renderSummary(data);
      $("analysis-regenerate").hidden = false;
      $("analysis-ai-status").textContent = data.cached ? "已展示缓存的可追溯总结。" : "总结已生成并保存。";
    } catch (error) {
      if (error?.status === 401) showError("请先登录后再生成 AI 总结。", true);
      else if (error?.status === 409) showError(error?.message || "全文尚未提取完成，请先到阅读器执行全文提取。");
      else showError(error?.message || "生成 AI 总结失败，请稍后重试。");
      $("analysis-ai-status").textContent = "";
    } finally {
      $("analysis-generate").disabled = !(state.fulltext && state.fulltext.status === "ready");
      $("analysis-regenerate").disabled = false;
    }
  }

  $("analysis-generate").addEventListener("click", () => generateSummary(false));
  $("analysis-regenerate").addEventListener("click", () => generateSummary(true));
  loadInitial();
})();