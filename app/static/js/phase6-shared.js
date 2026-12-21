(() => {
  "use strict";

  const P6 = window.PaperFindP6 || {};
  const safePath = P6.safeInternalPath || ((v) => (typeof v === "string" && v.startsWith("/") && !v.startsWith("//") ? v.trim() : ""));
  const fmtDate = P6.formatDate || ((v) => String(v || "—"));
  const fmtBytes = P6.formatBytes || ((v) => `${v || 0} B`);

  const listBox = document.getElementById("shared-list");
  const summaryBox = document.getElementById("shared-summary");
  const pagerBox = document.getElementById("shared-pager");
  const messageBox = document.getElementById("shared-message");
  const noticeBox = document.getElementById("shared-notice");
  const requestsBox = document.getElementById("my-requests");
  const requestsMsg = document.getElementById("my-requests-message");
  const searchForm = document.getElementById("shared-search-form");
  if (!listBox) return;

  const state = { page: 1, pageSize: 9, q: "", year: null };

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
  function clear(node) { if (node) node.replaceChildren(); }
  function showMessage(node, message, ok = true) {
    if (!node) return;
    clear(node);
    if (!message) return;
    const div = el("div", { className: ok ? "p6-success" : "p6-error", text: message });
    div.setAttribute("role", ok ? "status" : "alert");
    node.append(div);
  }
  function badge(text, variant = "") { return el("span", { className: `p6-badge${variant ? ` p6-badge--${variant}` : ""}`, text }); }
  const STATUS_LABELS = {
    pending: ["待审核", "warn"], approved: ["已通过", "ok"], rejected: ["已驳回", "bad"],
    withdrawn: ["已撤回", ""], disabled: ["已暂停", "bad"], not_shared: ["未共享", ""],
  };

  async function api(url, options = {}) {
    const opts = { credentials: "same-origin", ...options };
    opts.headers = { Accept: "application/json", ...(options.headers || {}) };
    if (options.body && typeof options.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.body);
    }
    const response = await fetch(url, opts);
    let data = null;
    try { data = await response.json(); } catch (error) { data = null; }
    if (!response.ok) {
      const err = new Error(data?.error?.message || `请求失败（HTTP ${response.status}）`);
      err.status = response.status;
      throw err;
    }
    return data;
  }

  function reportPanel(item) {
    const select = el("select", { className: "p6-select" }, [
      el("option", { value: "copyright", text: "版权或许可问题" }),
      el("option", { value: "wrong_file", text: "文件错误 / 无法打开" }),
      el("option", { value: "quality", text: "内容质量问题" }),
      el("option", { value: "other", text: "其他问题" }),
    ]);
    const details = el("textarea", { className: "p6-textarea", maxlength: 2000, placeholder: "补充说明（可选）" });
    const submit = el("button", { type: "button", className: "p6-btn p6-btn--sm p6-btn--danger", text: "提交举报" });
    const box = el("details", { className: "p6-report-box" }, [
      el("summary", { text: "举报错误或版权问题" }),
      el("div", { className: "p6-form", style: "margin-top:8px" }, [
        select, details,
        el("div", { className: "p6-actions" }, [submit]),
      ]),
    ]);
    submit.addEventListener("click", async () => {
      clear(messageBox);
      submit.disabled = true;
      try {
        await api(`/api/shared-library/${item.id}/report`, { method: "POST", body: { reason: select.value, details: details.value.trim() || null } });
        showMessage(messageBox, "举报已提交，管理员会处理。", true);
        box.open = false;
      } catch (error) {
        showMessage(messageBox, error.message || "举报失败", false);
      } finally {
        submit.disabled = false;
      }
    });
    return box;
  }

  function renderShared(items) {
    clear(listBox);
    if (!items.length) {
      listBox.append(el("div", { className: "p6-empty" }, [
        el("strong", { text: "共享文献库暂时没有匹配的文献" }),
        el("span", { text: "只有审核通过且当前处于共享状态的文献会显示在这里。你可以上传自己有权共享的 PDF 并提交审核。" }),
      ]));
      return;
    }
    items.forEach((item) => {
      const preview = safePath(item.preview_path);
      const download = safePath(item.download_path);
      const actions = el("div", { className: "p6-actions" });
      if (preview) actions.append(el("a", { className: "p6-btn p6-btn--sm", href: preview, target: "_blank", rel: "noopener", text: "在线预览" }));
      if (download) actions.append(el("a", { className: "p6-btn p6-btn--ghost p6-btn--sm", href: download, text: "下载 PDF" }));
      else if (!item.download_allowed) actions.append(badge("仅限在线预览", "warn"));
      const favBtn = el("button", { type: "button", className: `p6-btn p6-btn--ghost p6-btn--sm`, text: item.favorite ? "已收藏 ★" : "收藏到我的文献" });
      favBtn.addEventListener("click", async () => {
        clear(messageBox);
        favBtn.disabled = true;
        try {
          if (item.favorite) await api(`/api/shared-library/${item.id}/favorite`, { method: "DELETE" });
          else await api(`/api/shared-library/${item.id}/favorite`, { method: "POST" });
          await loadLibrary();
        } catch (error) { showMessage(messageBox, error.message || "收藏操作失败", false); }
        finally { favBtn.disabled = false; }
      });
      actions.append(favBtn);
      const authors = Array.isArray(item.authors) && item.authors.length ? item.authors.join(" · ") : "作者未知";
      const card = el("article", { className: "p6-card" }, [
        el("div", { className: "p6-actions", style: "justify-content:space-between;margin-bottom:4px" }, [
          badge(item.version_label || "其他公开版本", "ok"),
          item.favorite ? badge("已收藏", "ok") : null,
        ]),
        el("h3", { text: item.title || "未命名文献" }),
        el("p", { className: "p6-muted", text: `${authors} · ${item.year || "年份未知"} · 上传者 ${item.owner_username || "—"}` }),
        el("p", { className: "p6-muted", text: `DOI：${item.doi || "—"} · 来源：${item.source_info || "—"}` }),
        el("div", { className: "p6-pdf-meta" }, [
          el("span", { text: `许可：${item.license_info || "—"}` }),
          el("span", { text: `文件：${fmtBytes(item.file_size)}` }),
          el("span", { text: `共享时间：${fmtDate(item.shared_at)}` }),
        ]),
        actions,
        reportPanel(item),
      ]);
      listBox.append(card);
    });
  }

  function renderPager(data) {
    clear(pagerBox);
    const totalPages = data.total_pages || 1;
    if (totalPages <= 1) return;
    const prev = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: "上一页" });
    prev.disabled = data.page <= 1;
    prev.addEventListener("click", () => { state.page = Math.max(1, data.page - 1); loadLibrary(); });
    const next = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: "下一页" });
    next.disabled = data.page >= totalPages;
    next.addEventListener("click", () => { state.page = Math.min(totalPages, data.page + 1); loadLibrary(); });
    pagerBox.append(prev, el("span", { className: "p6-muted", text: `第 ${data.page} / ${totalPages} 页` }), next);
  }

  async function loadLibrary() {
    clear(messageBox);
    try {
      const params = new URLSearchParams({ page: String(state.page), page_size: String(state.pageSize) });
      if (state.q) params.set("q", state.q);
      if (state.year) params.set("year", String(state.year));
      const data = await api(`/api/shared-library?${params.toString()}`);
      if (data.notice) {
        noticeBox.hidden = false;
        noticeBox.textContent = `站点公告：${data.notice}`;
      } else {
        noticeBox.hidden = true;
      }
      summaryBox.textContent = `共 ${data.total} 篇审核通过的共享文献（当前候选结果，不代表全互联网资源总量）。`;
      renderShared(data.items || []);
      renderPager(data);
    } catch (error) {
      summaryBox.textContent = "";
      clear(listBox);
      showMessage(messageBox, error.message || "加载共享文献库失败", false);
      if (error.status === 403) {
        listBox.append(el("div", { className: "p6-empty", text: "共享文献库当前已由管理员暂停访问。" }));
      }
    }
  }

  async function withdrawRequest(requestId) {
    if (!window.confirm("确认撤回这条共享申请？")) return;
    showMessage(requestsMsg);
    try {
      await api(`/api/shared-library/requests/${requestId}/withdraw`, { method: "POST" });
      showMessage(requestsMsg, "共享申请已撤回。", true);
      await Promise.all([loadMyRequests(), loadLibrary()]);
    } catch (error) { showMessage(requestsMsg, error.message || "撤回失败", false); }
  }

  async function withdrawShared(sharedPaperId) {
    if (!window.confirm("确认撤回共享？撤回后其他成员将无法继续访问该文献。")) return;
    showMessage(requestsMsg);
    try {
      await api(`/api/shared-library/${sharedPaperId}/withdraw`, { method: "POST" });
      showMessage(requestsMsg, "共享文献已撤回。", true);
      await Promise.all([loadMyRequests(), loadLibrary()]);
    } catch (error) { showMessage(requestsMsg, error.message || "撤回失败", false); }
  }

  async function loadMyRequests() {
    clear(requestsBox);
    try {
      const data = await api("/api/shared-library/requests?scope=mine");
      if (!data.items || !data.items.length) {
        requestsBox.append(el("div", { className: "p6-empty", text: "你还没有提交过共享申请。请到“我的文献 → 我的 PDF”上传文件并填写来源与许可信息后申请共享。" }));
        return;
      }
      data.items.forEach((item) => {
        const [label, variant] = STATUS_LABELS[item.status] || [item.status, ""];
        const actions = el("div", { className: "p6-actions", style: "margin-top:8px" });
        if (item.preview_path) actions.append(el("a", { className: "p6-btn p6-btn--ghost p6-btn--sm", href: safePath(item.preview_path), target: "_blank", rel: "noopener", text: "查看我的 PDF" }));
        if (item.status === "pending" && item.id) {
          const wd = el("button", { type: "button", className: "p6-btn p6-btn--danger p6-btn--sm", text: "撤回申请" });
          wd.addEventListener("click", () => withdrawRequest(item.id));
          actions.append(wd);
        }
        if (item.shared_paper_id && (item.status === "approved" || item.shared_status === "disabled")) {
          const wd = el("button", { type: "button", className: "p6-btn p6-btn--danger p6-btn--sm", text: "撤回共享" });
          wd.addEventListener("click", () => withdrawShared(item.shared_paper_id));
          actions.append(wd);
        }
        if (item.status === "rejected" || item.status === "withdrawn") {
          actions.append(el("a", { className: "p6-btn p6-btn--ghost p6-btn--sm", href: "/library?tab=pdfs", text: "返回我的 PDF 修改后重新申请" }));
        }
        requestsBox.append(el("article", { className: "p6-request-card" }, [
          el("div", { className: "p6-actions", style: "justify-content:space-between" }, [
            el("strong", { text: item.title || "未命名文献" }),
            badge(label, variant),
          ]),
          el("p", { className: "p6-muted", text: `申请时间：${fmtDate(item.created_at)} · 版本：${item.version_label || item.version_type || "—"} · 许可：${item.license_info || "—"}` }),
          el("p", { className: "p6-muted", text: `来源：${item.source_info || "—"}` }),
          item.review_note ? el("p", { className: "p6-muted", text: `审核/驳回说明：${item.review_note}` }) : null,
          actions,
        ]));
      });
    } catch (error) {
      showMessage(requestsMsg, error.message || "加载我的共享申请失败", false);
    }
  }

  searchForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    state.q = (document.getElementById("shared-search-q")?.value || "").trim();
    const yearValue = (document.getElementById("shared-search-year")?.value || "").trim();
    state.year = yearValue ? Number(yearValue) : null;
    state.page = 1;
    loadLibrary();
  });

  loadLibrary();
  loadMyRequests();
})();