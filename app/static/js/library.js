(() => {
  "use strict";

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key === "text") node.textContent = String(value);
      else if (key === "className") node.className = value;
      else if (key === "value") node.value = value;
      else if (key === "checked") node.checked = Boolean(value);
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

  function safeInternalPath(value) {
    if (typeof value !== "string") return "";
    const text = value.trim();
    if (!text.startsWith("/") || text.startsWith("//")) return "";
    return text;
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

  function formatDateTime(value) {
    if (!value) return "暂无时间";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function ensureToastHost() {
    let host = document.querySelector(".p4-toast-host");
    if (!host) {
      host = el("div", { className: "p4-toast-host", "aria-live": "polite" });
      document.body.append(host);
    }
    return host;
  }

  function showToast(message, variant = "") {
    if (!message) return;
    const toast = el("div", { className: `p4-toast${variant ? ` p4-toast--${variant}` : ""}`, text: message });
    ensureToastHost().append(toast);
    window.setTimeout(() => toast.remove(), 4200);
  }

  async function apiJson(url, options = {}) {
    const opts = { credentials: "same-origin", ...options };
    opts.headers = { Accept: "application/json", ...(options.headers || {}) };
    if (options.body && typeof options.body !== "string" && !(options.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.body);
    }
    let response;
    try {
      response = await fetch(url, opts);
    } catch (error) {
      const err = new Error("网络请求失败，请检查网络连接后重试。");
      err.status = 0;
      throw err;
    }
    let data = null;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
    }
    if (!response.ok) {
      const message = data?.error?.message || `请求失败（HTTP ${response.status}）`;
      const err = new Error(message);
      err.status = response.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  // ------------------------------------------------------------------
  // Global search-result actions: favorite + on-demand fulltext check
  // ------------------------------------------------------------------
  async function handleFavoriteClick(button) {
    if (!button || button.disabled) return;
    const doi = (button.dataset.favoriteDoi || "").trim();
    if (!doi) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "收藏中…";
    try {
      await apiJson("/api/library/favorites", { method: "POST", body: { doi } });
      document.querySelectorAll(".js-favorite-btn").forEach((btn) => {
        if ((btn.dataset.favoriteDoi || "").toLowerCase() === doi.toLowerCase()) {
          btn.classList.add("is-active");
          btn.textContent = "已收藏 ✓";
        }
      });
      showToast("已加入我的文献");
      document.dispatchEvent(new CustomEvent("paperfind:favorite-added", { detail: { doi } }));
    } catch (error) {
      button.disabled = false;
      button.textContent = original;
      if (error && error.status === 401) {
        const next = encodeURIComponent(`${window.location.pathname}${window.location.search}`);
        window.location.href = `/library?next=${next}`;
        return;
      }
      showToast(error?.message || "收藏失败，请稍后重试。", "error");
    }
  }

  function renderFulltextCheckResult(container, data) {
    clear(container);
    const status = String(data.status || "C");
    const badge = el("span", { className: `p4-status-badge p4-status-badge--${status.toLowerCase()}`, text: data.status_label || `状态 ${status}` });
    container.append(badge, el("span", { text: data.reason || "" }));
    if (data.cached) container.append(el("span", { className: "p4-tag", text: "来自缓存" }));
    if (data.verified_pdf_count > 0 && Array.isArray(data.pdf_sources)) {
      const verified = data.pdf_sources.find((c) => c.direct_access && c.pdf_url) || null;
      if (verified) {
        const preview = safeInternalPath(verified.preview_path);
        const download = safeInternalPath(verified.download_path);
        if (preview) container.append(el("a", { href: preview, target: "_blank", rel: "noopener", text: "在线预览" }));
        if (download) container.append(el("a", { href: download, text: "下载 PDF" }));
      }
    }
    if (data.doi) {
      container.append(el("a", { href: `/?doi=${encodeURIComponent(data.doi)}`, text: "查看论文详情 →" }));
    }
  }

  async function handleCheckFulltextClick(button) {
    if (!button || button.disabled) return;
    const doi = (button.dataset.checkFulltext || "").trim();
    if (!doi) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "检查中…";
    let resultBox = button.parentElement ? button.parentElement.querySelector(".js-fulltext-result") : null;
    if (!resultBox) {
      resultBox = el("div", { className: "js-fulltext-result", role: "status" });
      button.insertAdjacentElement("afterend", resultBox);
    }
    resultBox.textContent = "正在检查合法开放获取全文与 PDF 文件头…";
    try {
      const data = await apiJson("/api/fulltext/check", {
        method: "POST",
        body: { doi, force_refresh: button.dataset.forceRefresh === "1" },
      });
      renderFulltextCheckResult(resultBox, data);
    } catch (error) {
      clear(resultBox);
      resultBox.append(el("span", { text: error?.message || "检查全文失败，请稍后重试。" }));
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const favoriteBtn = target.closest(".js-favorite-btn");
    if (favoriteBtn) {
      event.preventDefault();
      handleFavoriteClick(favoriteBtn);
      return;
    }
    const checkBtn = target.closest(".js-check-fulltext");
    if (checkBtn) {
      event.preventDefault();
      handleCheckFulltextClick(checkBtn);
    }
  });

  window.PaperFindLibrary = {
    showToast,
    addFavorite: async (doi) => {
      await apiJson("/api/library/favorites", { method: "POST", body: { doi } });
      showToast("已加入我的文献");
    },
    checkFulltext: async (doi) => apiJson("/api/fulltext/check", { method: "POST", body: { doi, force_refresh: false } }),
  };

  // ------------------------------------------------------------------
  // Personal library page
  // ------------------------------------------------------------------
  const app = document.getElementById("library-app");
  if (!app) return;

  const loadingBox = document.getElementById("library-loading");
  const authPanel = document.getElementById("library-auth");
  const dashboard = document.getElementById("library-dashboard");
  const messageBox = document.getElementById("library-message");
  const overviewBox = document.getElementById("library-overview");
  const tabsBox = document.getElementById("library-tabs");
  const authForm = document.getElementById("library-auth-form");
  const authError = document.getElementById("library-auth-error");
  const emailInput = document.getElementById("auth-email");
  const passwordInput = document.getElementById("auth-password");
  const nameInput = document.getElementById("auth-name");
  const nameWrap = document.getElementById("auth-name-wrap");
  const authTitle = document.getElementById("library-auth-title");
  const authHint = document.getElementById("library-auth-hint");
  const authSubmit = document.getElementById("auth-submit");
  const usernameInput = document.getElementById("auth-username");
  const usernameWrap = document.getElementById("auth-username-wrap");
  const invitationInput = document.getElementById("auth-invitation");
  const invitationWrap = document.getElementById("auth-invite-wrap");

  const state = {
    user: null,
    tab: "favorites",
    authMode: "login",
    favorites: [],
    collections: [],
    notes: [],
    history: [],
    overview: {},
    favoriteDois: new Set(),
    dbConfigured: true,
    dataLoaded: false,
  };

  const READING_LABELS = { unread: "未阅读", reading: "阅读中", read: "已读", key: "重点文献" };
  const HISTORY_LABELS = {
    doi: "DOI 检索",
    title: "标题检索",
    keywords: "关键词检索",
    author: "作者检索",
    pmid: "PMID 检索",
    arxiv: "arXiv 检索",
    advanced: "高级检索",
    author_search: "作者搜索",
    author_detail: "作者详情",
    citation: "引文检索",
    fulltext_check: "全文检查",
  };

  function showPageMessage(message, warn = false) {
    if (!messageBox) return;
    messageBox.textContent = message || "";
    messageBox.hidden = !message;
    messageBox.className = `p4-message${warn ? " p4-message--warn" : ""}`;
  }

  function showInlineError(node, message) {
    if (!node) return;
    node.textContent = message || "";
    node.hidden = !message;
  }

  function setLoading(show) {
    if (loadingBox) loadingBox.hidden = !show;
  }

  function setAuthMode(mode) {
    state.authMode = mode === "register" ? "register" : "login";
    authPanel?.querySelectorAll(".p4-auth-tab").forEach((tab) => {
      const active = tab.dataset.authTab === state.authMode;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });
    if (nameWrap) nameWrap.hidden = state.authMode !== "register";
    if (usernameWrap) usernameWrap.hidden = state.authMode !== "register";
    if (invitationWrap) invitationWrap.hidden = state.authMode !== "register";
    if (usernameInput) usernameInput.required = state.authMode === "register";
    if (invitationInput) invitationInput.required = state.authMode === "register";
    if (authTitle) authTitle.textContent = state.authMode === "register" ? "邀请码注册 PaperFind 账户" : "登录 PaperFind";
    if (authSubmit) authSubmit.textContent = state.authMode === "register" ? "注册并登录" : "登录";
    if (authHint) authHint.textContent = state.authMode === "register"
      ? "注册需要管理员提供的邀请码，成功后默认分配普通用户角色。"
      : "登录后可在检索结果中直接点击“收藏”或上传私人 PDF。";
    if (passwordInput) passwordInput.setAttribute("autocomplete", state.authMode === "register" ? "new-password" : "current-password");
    showInlineError(authError, "");
  }

  function showAuthPanel() {
    if (loadingBox) loadingBox.hidden = true;
    if (dashboard) dashboard.hidden = true;
    if (authPanel) authPanel.hidden = false;
    setAuthMode(state.authMode);
    document.dispatchEvent(new CustomEvent("paperfind:auth-changed", { detail: { user: state.user } }));
  }

  function renderOverview() {
    clear(overviewBox);
    const items = [
      [state.overview.favorites ?? state.favorites.length, "收藏论文"],
      [state.overview.collections ?? state.collections.length, "文献分类"],
      [state.overview.notes ?? state.notes.length, "阅读笔记"],
      [state.overview.history ?? state.history.length, "检索历史"],
    ];
    items.forEach(([num, label]) => {
      overviewBox.append(el("div", { className: "p4-stat" }, [
        el("div", { className: "p4-stat__num", text: String(num) }),
        el("div", { className: "p4-stat__label", text: label }),
      ]));
    });
  }

  function fillSelect(select, options, defaultLabel, defaultExists = true) {
    if (!select) return;
    const previous = select.value;
    clear(select);
    const first = el("option", { value: "", text: defaultLabel });
    select.append(first);
    options.forEach(([value, label]) => select.append(el("option", { value: String(value), text: label })));
    if (defaultExists && [...select.options].some((opt) => opt.value === previous)) {
      select.value = previous;
    }
  }

  function populateSelects() {
    const collectionOptions = state.collections.map((c) => [String(c.id), c.name]);
    const favFilter = document.getElementById("fav-collection-filter");
    if (favFilter) {
      const prev = favFilter.value;
      clear(favFilter);
      favFilter.append(el("option", { value: "", text: "全部分类" }));
      favFilter.append(el("option", { value: "0", text: "未分类" }));
      collectionOptions.forEach(([value, label]) => favFilter.append(el("option", { value, text: label })));
      if ([...favFilter.options].some((opt) => opt.value === prev)) favFilter.value = prev;
    }
    fillSelect(document.getElementById("import-collection"), collectionOptions, "不指定分类");
    fillSelect(document.getElementById("export-collection"), collectionOptions, "全部收藏");
  }

  function collectionOptionsNode(selectedId) {
    const select = el("select", { "aria-label": "文献分类" });
    select.append(el("option", { value: "", text: "未分类" }));
    state.collections.forEach((c) => {
      const opt = el("option", { value: String(c.id), text: c.name });
      if (selectedId !== null && selectedId !== undefined && Number(selectedId) === Number(c.id)) opt.selected = true;
      select.append(opt);
    });
    return select;
  }

  function readingStatusNode(status) {
    const select = el("select", { "aria-label": "阅读状态" });
    Object.entries(READING_LABELS).forEach(([value, label]) => {
      const opt = el("option", { value, text: label });
      if (value === status) opt.selected = true;
      select.append(opt);
    });
    return select;
  }

  async function updateFavorite(favoriteId, payload) {
    try {
      await apiJson(`/api/library/favorites/${favoriteId}`, { method: "PATCH", body: payload });
      showToast("已更新收藏");
      await loadAll();
    } catch (error) {
      showToast(error?.message || "更新收藏失败。", "error");
    }
  }

  async function deleteFavorite(favoriteId) {
    try {
      await apiJson(`/api/library/favorites/${favoriteId}`, { method: "DELETE" });
      showToast("已删除收藏（公共论文元数据保留）");
      await loadAll();
    } catch (error) {
      showToast(error?.message || "删除收藏失败。", "error");
    }
  }

  async function saveNoteByDoi(doi, content) {
    if (!content.trim()) {
      showToast("笔记内容不能为空。", "warn");
      return false;
    }
    try {
      await apiJson("/api/library/notes", { method: "POST", body: { doi, content } });
      showToast("笔记已保存");
      return true;
    } catch (error) {
      showToast(error?.message || "保存笔记失败。", "error");
      return false;
    }
  }

  function paperTitleLink(paper) {
    const title = paper?.title || "标题暂缺";
    if (paper?.doi) {
      return el("a", { href: `/?doi=${encodeURIComponent(paper.doi)}`, text: title });
    }
    return title;
  }

  function paperMetaText(paper) {
    const authors = (paper?.authors || []).map((a) => a.name).filter(Boolean);
    const parts = [];
    if (authors.length) parts.push(authors.length > 6 ? `${authors.slice(0, 6).join(" · ")} 等` : authors.join(" · "));
    if (paper?.journal) parts.push(paper.journal);
    if (paper?.year) parts.push(String(paper.year));
    if (paper?.doi) parts.push(`DOI：${paper.doi}`);
    return parts.join(" · ") || "元数据暂缺";
  }

  function renderFavorites() {
    const list = document.getElementById("fav-list");
    if (!list) return;
    clear(list);
    const keyword = (document.getElementById("fav-search")?.value || "").trim().toLowerCase();
    const items = state.favorites.filter((fav) => {
      if (!keyword) return true;
      const paper = fav.paper || {};
      const hay = [
        paper.title || "",
        paper.doi || "",
        paper.journal || "",
        ...(paper.authors || []).map((a) => a.name || ""),
      ].join(" ").toLowerCase();
      return hay.includes(keyword);
    });
    if (!items.length) {
      list.append(el("div", { className: "p4-empty" }, [
        el("strong", { text: state.favorites.length ? "没有符合当前筛选的收藏" : "还没有收藏论文" }),
        el("span", { text: state.favorites.length ? "可以清空筛选条件或调整阅读状态/分类筛选。" : "在首页、高级检索、作者详情或引文页面点击“收藏”，也可以在上方输入 DOI 添加。" }),
      ]));
      return;
    }
    items.forEach((fav) => {
      const paper = fav.paper || {};
      const card = el("article", { className: "p4-card", dataset: { favoriteId: String(fav.id) } });
      card.append(
        el("h3", { className: "p4-card__title" }, [paperTitleLink(paper)]),
        el("p", { className: "p4-card__meta", text: paperMetaText(paper) })
      );
      const tags = el("div", { className: "p4-card__row" });
      tags.append(el("span", { className: "p4-tag", text: `阅读状态：${READING_LABELS[fav.reading_status] || fav.reading_status}` }));
      if (fav.collection_name) tags.append(el("span", { className: "p4-tag", text: `分类：${fav.collection_name}` }));
      tags.append(el("span", { className: "p4-tag", text: `收藏于 ${formatDateTime(fav.created_at)}` }));
      card.append(tags);

      const statusSelect = readingStatusNode(fav.reading_status);
      statusSelect.addEventListener("change", () => updateFavorite(fav.id, { reading_status: statusSelect.value }));
      const collectionSelect = collectionOptionsNode(fav.collection_id);
      collectionSelect.addEventListener("change", () => {
        const value = collectionSelect.value;
        updateFavorite(fav.id, { collection_id: value ? Number(value) : null });
      });
      card.append(el("div", { className: "p4-card__row" }, [
        el("label", {}, ["阅读状态", statusSelect]),
        el("label", {}, ["文献分类", collectionSelect]),
      ]));

      if (paper.doi) {
        const noteArea = el("textarea", {
          rows: "3",
          maxlength: "10000",
          placeholder: "写下阅读笔记（仅自己可见）…",
          "aria-label": `论文笔记：${paper.title || paper.doi}`,
        });
        noteArea.value = fav.note?.content || "";
        const noteBox = el("div", { className: "p4-note-box" }, [
          el("div", { className: "p4-card__meta", text: fav.note ? `笔记最后更新：${formatDateTime(fav.note.updated_at)}` : "还没有个人笔记" }),
          noteArea,
        ]);
        const saveNoteBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "保存笔记" });
        saveNoteBtn.addEventListener("click", async () => {
          saveNoteBtn.disabled = true;
          const ok = await saveNoteByDoi(paper.doi, noteArea.value);
          saveNoteBtn.disabled = false;
          if (ok) await loadAll();
        });
        const actions = el("div", { className: "p4-card__actions" }, [
          saveNoteBtn,
          el("a", { href: `/reader/${paper.id}`, text: "PDF 阅读器 →" }),
          el("a", { href: `/paper/${paper.id}/analysis`, text: "AI 解析 →" }),
          el("a", { href: `/?doi=${encodeURIComponent(paper.doi)}`, text: "查看论文与全文 →" }),
          el("a", { href: `/citations?doi=${encodeURIComponent(paper.doi)}`, text: "引文网络 →" }),
        ]);
        const checkBtn = el("button", {
          type: "button",
          className: "btn btn--ghost btn--sm js-check-fulltext",
          text: "检查全文",
          dataset: { checkFulltext: paper.doi },
        });
        actions.append(checkBtn);
        const deleteBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "删除收藏" });
        deleteBtn.addEventListener("click", () => deleteFavorite(fav.id));
        actions.append(deleteBtn);
        noteBox.append(actions);
        card.append(noteBox);
      } else {
        const deleteBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "删除收藏" });
        deleteBtn.addEventListener("click", () => deleteFavorite(fav.id));
        card.append(el("div", { className: "p4-card__actions" }, [deleteBtn]));
      }
      list.append(card);
    });
  }

  async function loadFavorites() {
    const params = new URLSearchParams();
    const collectionVal = document.getElementById("fav-collection-filter")?.value || "";
    const statusVal = document.getElementById("fav-status-filter")?.value || "";
    if (collectionVal !== "") params.set("collection_id", collectionVal);
    if (statusVal) params.set("reading_status", statusVal);
    try {
      const data = await apiJson(`/api/library/favorites?${params.toString()}`);
      state.favorites = data.items || [];
      showInlineError(document.getElementById("fav-error"), "");
      renderFavorites();
    } catch (error) {
      showInlineError(document.getElementById("fav-error"), error?.message || "读取收藏失败。");
      if (error?.status === 401) showAuthPanel();
    }
  }

  function renderCollections() {
    const list = document.getElementById("collection-list");
    if (!list) return;
    clear(list);
    if (!state.collections.length) {
      list.append(el("div", { className: "p4-empty" }, [
        el("strong", { text: "还没有文献分类" }),
        el("span", { text: "可以在上方创建“毕业论文、研究背景、研究方法、实验数据、参考文献、待阅读”等分类。" }),
      ]));
      return;
    }
    state.collections.forEach((collection) => {
      const nameInput = el("input", { type: "text", maxlength: "80", value: collection.name, "aria-label": "分类名称" });
      const descInput = el("input", { type: "text", maxlength: "500", value: collection.description || "", placeholder: "分类说明（可选）", "aria-label": "分类说明" });
      const saveBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "保存修改" });
      saveBtn.addEventListener("click", async () => {
        try {
          await apiJson(`/api/library/collections/${collection.id}`, {
            method: "PATCH",
            body: { name: nameInput.value.trim(), description: descInput.value.trim() },
          });
          showToast("分类已更新");
          await loadAll();
        } catch (error) {
          showInlineError(document.getElementById("collection-error"), error?.message || "保存分类失败。");
        }
      });
      const deleteBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "删除分类" });
      deleteBtn.addEventListener("click", async () => {
        try {
          await apiJson(`/api/library/collections/${collection.id}`, { method: "DELETE" });
          showToast("分类已删除，其中收藏已转为未分类");
          await loadAll();
        } catch (error) {
          showInlineError(document.getElementById("collection-error"), error?.message || "删除分类失败。");
        }
      });
      const card = el("article", { className: "p4-card" }, [
        el("div", { className: "p4-card__row" }, [
          el("span", { className: "p4-tag", text: `收藏 ${collection.favorite_count || 0} 篇` }),
          el("span", { className: "p4-card__meta", text: `创建于 ${formatDateTime(collection.created_at)}` }),
        ]),
        el("div", { className: "p4-note-box" }, [
          el("label", { className: "p4-field" }, ["分类名称", nameInput]),
          el("label", { className: "p4-field" }, ["分类说明", descInput]),
          el("div", { className: "p4-card__actions" }, [saveBtn, deleteBtn]),
        ]),
      ]);
      list.append(card);
    });
  }

  function renderNotes() {
    const list = document.getElementById("notes-list");
    if (!list) return;
    clear(list);
    if (!state.notes.length) {
      list.append(el("div", { className: "p4-empty" }, [
        el("strong", { text: "还没有阅读笔记" }),
        el("span", { text: "在“我的收藏”中为已收藏论文填写笔记即可保存到这里。" }),
      ]));
      return;
    }
    state.notes.forEach((note) => {
      const paper = note.paper || {};
      const textarea = el("textarea", { rows: "3", maxlength: "10000", "aria-label": `笔记内容：${paper.title || ""}` });
      textarea.value = note.content || "";
      const saveBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "保存笔记" });
      saveBtn.addEventListener("click", async () => {
        try {
          await apiJson(`/api/library/notes/${note.id}`, { method: "PATCH", body: { content: textarea.value } });
          showToast("笔记已保存");
          await loadAll();
        } catch (error) {
          showToast(error?.message || "保存笔记失败。", "error");
        }
      });
      const deleteBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "删除笔记" });
      deleteBtn.addEventListener("click", async () => {
        try {
          await apiJson(`/api/library/notes/${note.id}`, { method: "DELETE" });
          showToast("笔记已删除");
          await loadAll();
        } catch (error) {
          showToast(error?.message || "删除笔记失败。", "error");
        }
      });
      list.append(el("article", { className: "p4-card" }, [
        el("h3", { className: "p4-card__title" }, [paperTitleLink(paper)]),
        el("p", { className: "p4-card__meta", text: `笔记更新时间：${formatDateTime(note.updated_at)} · ${paperMetaText(paper)}` }),
        el("div", { className: "p4-note-box" }, [
          textarea,
          el("div", { className: "p4-card__actions" }, [saveBtn, deleteBtn]),
        ]),
      ]));
    });
  }

  function historyLink(item) {
    const q = item.query_text || "";
    const type = item.query_type || "";
    if (type === "doi" || type === "fulltext_check") return `/?doi=${encodeURIComponent(q)}`;
    if (type === "citation") return `/citations?doi=${encodeURIComponent(q)}`;
    if (type === "author_search") return `/authors?q=${encodeURIComponent(q)}`;
    if (type === "author_detail") return `/authors/${encodeURIComponent(q)}`;
    if (["title", "keywords", "author", "pmid", "arxiv"].includes(type)) {
      return `/?mode=${encodeURIComponent(type)}&q=${encodeURIComponent(q)}`;
    }
    return "";
  }

  function renderHistory() {
    const list = document.getElementById("history-list");
    if (!list) return;
    clear(list);
    if (!state.history.length) {
      list.append(el("div", { className: "p4-empty" }, [
        el("strong", { text: "还没有检索历史" }),
        el("span", { text: "登录状态下使用 DOI、标题、作者或引文检索后，会在这里记录。" }),
      ]));
      return;
    }
    state.history.forEach((item) => {
      const link = safeInternalPath(historyLink(item));
      const queryNode = link
        ? el("a", { href: link, text: item.query_text || "（空）" })
        : el("span", { text: item.query_text || "（空）" });
      const delBtn = el("button", { type: "button", className: "btn btn--ghost btn--sm", text: "删除" });
      delBtn.addEventListener("click", async () => {
        try {
          await apiJson(`/api/library/history/${item.id}`, { method: "DELETE" });
          showToast("已删除该条历史");
          await loadAll();
        } catch (error) {
          showToast(error?.message || "删除历史失败。", "error");
        }
      });
      list.append(el("article", { className: "p4-card" }, [
        el("div", { className: "p4-card__row" }, [
          el("span", { className: "p4-tag", text: HISTORY_LABELS[item.query_type] || item.query_type || "检索" }),
          el("span", { className: "p4-card__meta", text: formatDateTime(item.created_at) }),
          item.result_count !== null && item.result_count !== undefined
            ? el("span", { className: "p4-tag", text: `结果：${item.result_count}` })
            : null,
        ]),
        el("h3", { className: "p4-card__title" }, [queryNode]),
        el("div", { className: "p4-card__actions" }, [delBtn]),
      ]));
    });
  }

  async function loadAll() {
    try {
      const [overviewData, favoritesData, collectionsData, notesData, historyData, doisData] = await Promise.all([
        apiJson("/api/library/overview"),
        apiJson("/api/library/favorites"),
        apiJson("/api/library/collections"),
        apiJson("/api/library/notes"),
        apiJson("/api/library/history?limit=100"),
        apiJson("/api/library/favorite-dois"),
      ]);
      state.overview = overviewData.overview || {};
      state.favorites = favoritesData.items || [];
      state.collections = collectionsData.items || [];
      state.notes = notesData.items || [];
      state.history = historyData.items || [];
      state.favoriteDois = new Set((doisData.dois || []).map((d) => d.toLowerCase()));
      state.dataLoaded = true;
      populateSelects();
      renderOverview();
      renderFavorites();
      renderCollections();
      renderNotes();
      renderHistory();
      markFavoriteButtons();
      document.dispatchEvent(new CustomEvent("paperfind:library-loaded", { detail: { overview: state.overview } }));
    } catch (error) {
      if (error?.status === 401) {
        state.user = null;
        showAuthPanel();
        return;
      }
      showPageMessage(error?.message || "读取个人文献数据失败，请稍后重试。", true);
    }
  }

  function markFavoriteButtons() {
    document.querySelectorAll(".js-favorite-btn").forEach((btn) => {
      const doi = (btn.dataset.favoriteDoi || "").toLowerCase();
      if (doi && state.favoriteDois.has(doi)) {
        btn.classList.add("is-active");
        btn.textContent = "已收藏 ✓";
      }
    });
  }

  async function loadSession() {
    setLoading(true);
    try {
      const session = await apiJson("/api/auth/me");
      state.dbConfigured = session.database_configured !== false;
      setLoading(false);
      if (!state.dbConfigured) {
        authPanel.hidden = false;
        dashboard.hidden = true;
        showInlineError(authError, "数据库尚未配置（缺少 DATABASE_URL），个人文献管理与登录暂不可用。");
        if (authSubmit) authSubmit.disabled = true;
        return;
      }
      if (session.authenticated && session.user) {
        state.user = session.user;
        showDashboard();
        await loadAll();
      } else {
        showAuthPanel();
      }
    } catch (error) {
      setLoading(false);
      showAuthPanel();
      showInlineError(authError, error?.message || "读取登录状态失败，请检查后端服务是否正常。");
    }
  }

  function showDashboard() {
    if (loadingBox) loadingBox.hidden = true;
    if (authPanel) authPanel.hidden = true;
    if (dashboard) dashboard.hidden = false;
    const nameNode = document.getElementById("library-user-name");
    const emailNode = document.getElementById("library-user-email");
    if (nameNode) nameNode.textContent = state.user?.username || state.user?.display_name || "PaperFind 用户";
    if (emailNode) emailNode.textContent = `${state.user?.email || ""}${state.user?.role_label ? ` · ${state.user.role_label}` : ""}`;
    document.dispatchEvent(new CustomEvent("paperfind:auth-changed", { detail: { user: state.user } }));
  }

  async function handleAuthSubmit(event) {
    event.preventDefault();
    if (!state.dbConfigured) return;
    showInlineError(authError, "");
    const email = (emailInput?.value || "").trim();
    const password = passwordInput?.value || "";
    const displayName = (nameInput?.value || "").trim();
    const username = (usernameInput?.value || "").trim();
    const invitationCode = (invitationInput?.value || "").trim();
    if (!email || !password) {
      showInlineError(authError, "请输入邮箱和密码。");
      return;
    }
    if (state.authMode === "register") {
      if (!email || password.length < 8) {
        showInlineError(authError, "请输入有效邮箱，密码长度至少为 8 个字符。");
        return;
      }
      if (!username) {
        showInlineError(authError, "请输入用户名（3–40 个字符）。");
        return;
      }
      if (!invitationCode) {
        showInlineError(authError, "请输入管理员提供的邀请码。");
        return;
      }
    } else if (password.length < 8) {
      showInlineError(authError, "密码长度至少为 8 个字符。");
      return;
    }
    const original = authSubmit ? authSubmit.textContent : "";
    if (authSubmit) {
      authSubmit.disabled = true;
      authSubmit.textContent = state.authMode === "register" ? "注册中…" : "登录中…";
    }
    try {
      const endpoint = state.authMode === "register" ? "/api/auth/register" : "/api/auth/login";
      const body = state.authMode === "register"
        ? { email, password, username, invitation_code: invitationCode, display_name: displayName || null }
        : { email, password };
      const data = await apiJson(endpoint, { method: "POST", body });
      state.user = data.user;
      if (passwordInput) passwordInput.value = "";
      const next = new URLSearchParams(window.location.search).get("next");
      if (next && next.startsWith("/") && !next.startsWith("//")) {
        window.location.href = next;
        return;
      }
      showDashboard();
      showToast(state.authMode === "register" ? "注册成功，已自动登录" : "登录成功");
      await loadAll();
    } catch (error) {
      showInlineError(authError, error?.message || "操作失败，请稍后重试。");
    } finally {
      if (authSubmit) {
        authSubmit.disabled = false;
        authSubmit.textContent = original || (state.authMode === "register" ? "注册并登录" : "登录");
      }
    }
  }

  function switchTab(tab) {
    state.tab = tab;
    tabsBox.querySelectorAll(".p4-tab").forEach((btn) => {
      const active = btn.dataset.libraryTab === tab;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".p4-tab-panel").forEach((panel) => {
      panel.hidden = panel.dataset.panel !== tab;
    });
  }

  // ---- event bindings ----
  authPanel?.querySelectorAll(".p4-auth-tab").forEach((tab) => {
    tab.addEventListener("click", () => setAuthMode(tab.dataset.authTab || "login"));
  });
  authForm?.addEventListener("submit", handleAuthSubmit);

  document.getElementById("library-logout")?.addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/logout", { method: "POST" });
    } catch (error) {
      // even if logout request fails, fall back to local state
    }
    state.user = null;
    state.dataLoaded = false;
    showAuthPanel();
    showToast("已退出登录");
  });

  tabsBox?.querySelectorAll(".p4-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.libraryTab || "favorites"));
  });

  document.getElementById("fav-add-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = document.getElementById("fav-add-doi");
    const btn = document.getElementById("fav-add-submit");
    const doi = (input?.value || "").trim();
    if (!doi) {
      showInlineError(document.getElementById("fav-error"), "请输入 DOI。");
      return;
    }
    showInlineError(document.getElementById("fav-error"), "");
    if (btn) { btn.disabled = true; btn.textContent = "添加中…"; }
    try {
      await apiJson("/api/library/favorites", { method: "POST", body: { doi } });
      if (input) input.value = "";
      showToast("已加入我的文献");
      await loadAll();
    } catch (error) {
      showInlineError(document.getElementById("fav-error"), error?.message || "添加收藏失败。");
      if (error?.status === 401) showAuthPanel();
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "通过 DOI 添加"; }
    }
  });

  ["fav-status-filter", "fav-collection-filter"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", loadFavorites);
  });
  document.getElementById("fav-search")?.addEventListener("input", renderFavorites);

  document.getElementById("collection-create-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const nameInputEl = document.getElementById("collection-name");
    const descInputEl = document.getElementById("collection-desc");
    const btn = document.getElementById("collection-create-submit");
    const name = (nameInputEl?.value || "").trim();
    if (!name) {
      showInlineError(document.getElementById("collection-error"), "请输入分类名称。");
      return;
    }
    showInlineError(document.getElementById("collection-error"), "");
    if (btn) { btn.disabled = true; btn.textContent = "创建中…"; }
    try {
      await apiJson("/api/library/collections", {
        method: "POST",
        body: { name, description: (descInputEl?.value || "").trim() || null },
      });
      if (nameInputEl) nameInputEl.value = "";
      if (descInputEl) descInputEl.value = "";
      showToast("分类已创建");
      await loadAll();
    } catch (error) {
      showInlineError(document.getElementById("collection-error"), error?.message || "创建分类失败。");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "新建分类"; }
    }
  });

  document.getElementById("history-clear")?.addEventListener("click", async () => {
    try {
      await apiJson("/api/library/history", { method: "DELETE" });
      showToast("检索历史已清空");
      await loadAll();
    } catch (error) {
      showToast(error?.message || "清空历史失败。", "error");
    }
  });

  document.getElementById("import-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = document.getElementById("import-dois")?.value || "";
    const collectionVal = document.getElementById("import-collection")?.value || "";
    const btn = document.getElementById("import-submit");
    const resultsBox = document.getElementById("import-results");
    showInlineError(document.getElementById("import-error"), "");
    if (!text.trim()) {
      showInlineError(document.getElementById("import-error"), "请输入至少一个 DOI。");
      return;
    }
    if (btn) { btn.disabled = true; btn.textContent = "导入中…"; }
    try {
      const data = await apiJson("/api/library/import", {
        method: "POST",
        body: { text, collection_id: collectionVal ? Number(collectionVal) : null },
      });
      clear(resultsBox);
      (data.results || []).forEach((item) => {
        resultsBox.append(el("article", { className: "p4-card" }, [
          el("div", { className: "p4-card__row" }, [
            el("span", { className: "p4-tag", text: item.status === "ok" ? "导入成功" : "导入失败" }),
            el("span", { className: "p4-card__meta", text: item.doi || item.input || "" }),
          ]),
          el("p", { className: "p4-card__meta", text: `${item.title || ""}${item.title ? " · " : ""}${item.message || ""}` }),
        ]));
      });
      showToast(`导入完成：成功 ${data.succeeded} 条，失败 ${data.failed} 条`, data.failed ? "warn" : "");
      document.getElementById("import-dois").value = "";
      await loadAll();
    } catch (error) {
      showInlineError(document.getElementById("import-error"), error?.message || "导入失败，请稍后重试。");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "开始导入"; }
    }
  });

  document.querySelectorAll("[data-export-format]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const format = btn.dataset.exportFormat || "bibtex";
      const collectionVal = document.getElementById("export-collection")?.value || "";
      showInlineError(document.getElementById("export-error"), "");
      btn.disabled = true;
      try {
        const params = new URLSearchParams({ format });
        if (collectionVal) params.set("collection_id", collectionVal);
        const response = await fetch(`/api/library/export?${params.toString()}`, { credentials: "same-origin" });
        if (!response.ok) {
          let message = `导出失败（HTTP ${response.status}）`;
          try {
            const data = await response.json();
            message = data?.error?.message || message;
          } catch (error) {
            // ignore parse error
          }
          throw new Error(message);
        }
        const blob = await response.blob();
        const ext = format === "bibtex" ? "bib" : format === "ris" ? "ris" : "json";
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = `paperfind-favorites.${ext}`;
        document.body.append(anchor);
        anchor.click();
        anchor.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 2000);
        showToast(`已导出 ${format.toUpperCase()}`);
      } catch (error) {
        showInlineError(document.getElementById("export-error"), error?.message || "导出失败，请稍后重试。");
      } finally {
        btn.disabled = false;
      }
    });
  });

  if (window.location.search) {
    const params = new URLSearchParams(window.location.search);
    if (params.get("tab")) {
      const wanted = params.get("tab");
      if (tabsBox?.querySelector(`[data-library-tab="${wanted}"]`)) state.tab = wanted;
    }
  }
  switchTab(state.tab);
  loadSession();
})();