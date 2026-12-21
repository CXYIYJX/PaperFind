(() => {
  "use strict";

  const app = document.getElementById("library-app");
  if (!app) return;

  const P6 = window.PaperFindP6 || {};
  const safePath = P6.safeInternalPath || ((v) => (typeof v === "string" && v.startsWith("/") && !v.startsWith("//") ? v.trim() : ""));
  const fmtDate = P6.formatDate || ((v) => String(v || "—"));
  const fmtBytes = P6.formatBytes || ((v) => `${v || 0} B`);

  const uploadForm = document.getElementById("pdf-upload-form");
  const uploadMessage = document.getElementById("pdf-upload-message");
  const pdfList = document.getElementById("my-pdf-list");
  const sharedFavList = document.getElementById("shared-favorites-list");
  if (!uploadForm || !pdfList) return;

  const state = { user: null, pdfs: [], loaded: false };

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key === "text") node.textContent = String(value);
      else if (key === "className") node.className = value;
      else if (key === "value") node.value = value;
      else if (key === "checked") node.checked = Boolean(value);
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
  function toast(message, variant = "") {
    if (window.PaperFindLibrary && typeof window.PaperFindLibrary.showToast === "function") {
      window.PaperFindLibrary.showToast(message, variant);
    }
  }

  async function api(url, options = {}) {
    const opts = { credentials: "same-origin", ...options };
    opts.headers = { Accept: "application/json", ...(options.headers || {}) };
    if (options.body && typeof options.body !== "string" && !(options.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.body);
    }
    const response = await fetch(url, opts);
    let data = null;
    try { data = await response.json(); } catch (error) { data = null; }
    if (!response.ok) {
      const err = new Error(data?.error?.message || `请求失败（HTTP ${response.status}）`);
      err.status = response.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  const SHARE_LABELS = {
    not_shared: ["未共享", ""], pending: ["共享待审核", "warn"], approved: ["已通过共享审核", "ok"],
    rejected: ["共享申请被驳回", "bad"], withdrawn: ["共享已撤回", ""], disabled: ["共享已被管理员暂停", "bad"],
  };
  const VERSION_LABELS = {
    publishedVersion: "出版社正式版", acceptedVersion: "作者接受稿", preprint: "预印本", submittedVersion: "预印本", other: "其他公开版本",
  };

  async function withdrawRequest(requestId, messageNode) {
    if (!window.confirm("确认撤回待审核的共享申请？")) return;
    showMessage(messageNode);
    try {
      await api(`/api/shared-library/requests/${requestId}/withdraw`, { method: "POST" });
      toast("共享申请已撤回");
      await loadPdfs();
    } catch (error) { showMessage(messageNode, error.message || "撤回失败", false); }
  }

  async function withdrawShared(sharedPaperId, messageNode) {
    if (!window.confirm("确认撤回共享？撤回后其他成员将无法访问该文献。")) return;
    showMessage(messageNode);
    try {
      await api(`/api/shared-library/${sharedPaperId}/withdraw`, { method: "POST" });
      toast("共享文献已撤回");
      await loadPdfs();
    } catch (error) { showMessage(messageNode, error.message || "撤回失败", false); }
  }

  function shareBox(item, messageNode) {
    const status = item.share_status || "not_shared";
    const [label, variant] = SHARE_LABELS[status] || [status, ""];
    const box = el("div", { className: "p6-share-box" }, [
      el("h4", {}, [el("span", { text: "共享状态：" }), badge(label, variant)]),
    ]);
    if (item.sharing_review_note) {
      box.append(el("p", { className: "p6-muted", text: `审核说明：${item.sharing_review_note}` }));
    }
    if (status === "pending" && item.latest_sharing_request_id) {
      box.append(el("p", { className: "p6-muted", text: "管理员审核通过前，其他成员看不到该文件。你可以撤回申请。" }));
      const withdraw = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: "撤回待审核申请" });
      withdraw.addEventListener("click", () => withdrawRequest(item.latest_sharing_request_id, messageNode));
      box.append(el("div", { className: "p6-actions" }, [withdraw]));
      return box;
    }
    if ((status === "approved" || status === "disabled") && item.shared_paper_id) {
      box.append(el("p", { className: "p6-muted", text: status === "approved" ? "该文献正在共享文献库中展示；成员可按共享权限在线预览或下载。" : "管理员已暂停该文献的共享；其他成员暂时无法访问。你可以选择撤回共享。" }));
      const actions = el("div", { className: "p6-actions" }, [el("a", { className: "p6-btn p6-btn--ghost p6-btn--sm", href: "/shared-library", text: "查看共享文献库" })]);
      const withdraw = el("button", { type: "button", className: "p6-btn p6-btn--danger p6-btn--sm", text: "撤回共享" });
      withdraw.addEventListener("click", () => withdrawShared(item.shared_paper_id, messageNode));
      actions.append(withdraw);
      box.append(actions);
      return box;
    }
    const sourceInput = el("input", { className: "p6-input", maxlength: 1000, value: item.source_info || "", placeholder: "例如 作者个人主页公开存档 / 机构知识库公开记录" });
    const licenseInput = el("input", { className: "p6-input", maxlength: 500, value: item.license_info || "", placeholder: "例如 CC BY 4.0 / 作者授权 / 机构开放获取" });
    const versionSelect = el("select", { className: "p6-select" }, Object.entries(VERSION_LABELS).filter(([key]) => key !== "submittedVersion").map(([key, text]) => el("option", { value: key, text })));
    versionSelect.value = item.version_type || "other";
    const confirm = el("input", { type: "checkbox" });
    const submit = el("button", { type: "button", className: "p6-btn p6-btn--sm", text: "提交共享申请" });
    submit.addEventListener("click", async () => {
      showMessage(messageNode);
      if (!sourceInput.value.trim() || !licenseInput.value.trim()) {
        showMessage(messageNode, "请填写文件来源和许可信息后再提交共享申请。", false);
        return;
      }
      if (!confirm.checked) {
        showMessage(messageNode, "请先确认你拥有该 PDF 的共享/传播权限。", false);
        return;
      }
      submit.disabled = true;
      try {
        await api("/api/shared-library/requests", {
          method: "POST",
          body: {
            user_pdf_id: item.id,
            source_info: sourceInput.value.trim(),
            license_info: licenseInput.value.trim(),
            version_type: versionSelect.value,
            copyright_confirmed: true,
          },
        });
        toast("共享申请已提交，等待管理员审核");
        await loadPdfs();
      } catch (error) { showMessage(messageNode, error.message || "提交共享申请失败", false); }
      finally { submit.disabled = false; }
    });
    box.append(
      el("p", { className: "p6-muted", text: "个人上传不等于获得公开传播授权。只有来源与许可明确、且你确实有权分享的文件才可提交；来源不明、版权不明或禁止传播的文件不会通过审核。" }),
      el("div", { className: "p6-form-row" }, [
        el("label", { className: "p4-field" }, ["文件来源", sourceInput]),
        el("label", { className: "p4-field" }, ["版权 / 许可信息", licenseInput]),
        el("label", { className: "p4-field" }, ["版本类型", versionSelect]),
      ]),
      el("label", { className: "p6-inline" }, [confirm, el("span", { text: "我确认拥有该 PDF 的共享/传播权限，且来源与许可信息真实" })]),
      el("div", { className: "p6-actions", style: "margin-top:8px" }, [submit]),
    );
    return box;
  }

  function renderPdfs() {
    clear(pdfList);
    if (!state.pdfs.length) {
      pdfList.append(el("div", { className: "p6-empty" }, [
        el("strong", { text: "还没有上传私人 PDF" }),
        el("span", { text: "使用上方表单上传 PDF；文件只会进入你的私人文献库，申请共享并审核通过后其他成员才可见。" }),
      ]));
      return;
    }
    state.pdfs.forEach((item) => {
      const messageNode = el("div");
      const preview = safePath(item.preview_path);
      const download = safePath(item.download_path);
      const actions = el("div", { className: "p6-actions" });
      if (preview) actions.append(el("a", { className: "p6-btn p6-btn--sm", href: preview, target: "_blank", rel: "noopener", text: "在线预览" }));
      if (download) actions.append(el("a", { className: "p6-btn p6-btn--ghost p6-btn--sm", href: download, text: "下载 PDF" }));
      const deleteBtn = el("button", { type: "button", className: "p6-btn p6-btn--danger p6-btn--sm", text: "删除" });
      deleteBtn.addEventListener("click", async () => {
        if (!window.confirm(`确认删除“${item.title}”？该操作不可恢复。`)) return;
        showMessage(messageNode);
        try {
          await api(`/api/files/${item.id}`, { method: "DELETE" });
          toast("PDF 已删除");
          await loadPdfs();
        } catch (error) { showMessage(messageNode, error.message || "删除失败", false); }
      });
      actions.append(deleteBtn);

      const readingSelect = el("select", {}, [
        el("option", { value: "unread", text: "未阅读" }),
        el("option", { value: "reading", text: "阅读中" }),
        el("option", { value: "read", text: "已读" }),
        el("option", { value: "key", text: "重点文献" }),
      ]);
      readingSelect.value = item.reading_status || "unread";
      readingSelect.style.border = "1px solid #d7d0c2";
      readingSelect.style.borderRadius = "8px";
      readingSelect.style.padding = "6px 8px";
      readingSelect.style.fontSize = "12px";
      readingSelect.style.background = "#fff";
      const noteArea = el("textarea", { className: "p4-note-box", maxlength: 10000, placeholder: "私人笔记（仅自己可见）", value: item.private_note || "" });
      noteArea.style.width = "100%";
      noteArea.style.border = "1px solid #d7d0c2";
      noteArea.style.borderRadius = "9px";
      noteArea.style.padding = "8px 10px";
      noteArea.style.fontSize = "13px";
      noteArea.style.minHeight = "60px";
      noteArea.style.lineHeight = "1.6";
      noteArea.style.boxSizing = "border-box";
      noteArea.style.fontFamily = "inherit";
      const saveBtn = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: "保存状态与笔记" });
      saveBtn.addEventListener("click", async () => {
        showMessage(messageNode);
        saveBtn.disabled = true;
        try {
          await api(`/api/files/${item.id}`, { method: "PATCH", body: { reading_status: readingSelect.value, private_note: noteArea.value } });
          showMessage(messageNode, "已保存阅读状态与私人笔记。", true);
          await loadPdfs();
        } catch (error) { showMessage(messageNode, error.message || "保存失败", false); }
        finally { saveBtn.disabled = false; }
      });

      const authors = Array.isArray(item.authors) && item.authors.length ? item.authors.join(" · ") : "作者未填写";
      const sharedStatus = item.share_status || "not_shared";
      const statusMap = { not_shared: ["未共享", ""], pending: ["待审核", "warn"], approved: ["已共享", "ok"], rejected: ["已驳回", "bad"], withdrawn: ["已撤回", ""], disabled: ["已暂停", "bad"] };
      const [statusText, statusVariant] = statusMap[sharedStatus] || [sharedStatus, ""];
      pdfList.append(el("article", { className: "p6-card" }, [
        el("div", { className: "p6-actions", style: "justify-content:space-between;align-items:flex-start" }, [
          el("div", {}, [
            el("h3", { text: item.title }),
            el("p", { className: "p6-muted", text: `${authors} · ${item.year || "年份未知"} · DOI：${item.doi || "—"}` }),
            el("div", { className: "p6-pdf-meta" }, [
              badge(statusText, statusVariant),
              el("span", { text: `版本：${VERSION_LABELS[item.version_type] || item.version_type}` }),
              el("span", { text: `大小：${fmtBytes(item.file_size)} · ${item.page_count} 页` }),
              el("span", { text: `SHA-256：${String(item.sha256 || "").slice(0, 16)}…` }),
              el("span", { text: `上传：${fmtDate(item.created_at)}` }),
              el("span", { text: `文件名：${item.original_filename}` }),
            ]),
          ]),
          badge(statusText, statusVariant),
        ]),
        actions,
        el("div", { className: "p4-card__row", style: "margin-top:8px" }, [
          el("label", { className: "p6-inline" }, [el("span", { text: "阅读状态" }), readingSelect]),
          saveBtn,
        ]),
        noteArea,
        shareBox(item, messageNode),
        messageNode,
      ]));
    });
  }

  async function loadPdfs() {
    if (!state.user) {
      clear(pdfList);
      pdfList.append(el("div", { className: "p6-empty", text: "请先登录后管理私人 PDF。" }));
      return;
    }
    try {
      const data = await api("/api/files");
      state.pdfs = data.items || [];
      state.loaded = true;
      renderPdfs();
    } catch (error) {
      clear(pdfList);
      showMessage(pdfList, error.message || "加载私人 PDF 失败", false);
    }
  }

  async function loadSharedFavorites() {
    if (!sharedFavList) return;
    clear(sharedFavList);
    if (!state.user) {
      sharedFavList.append(el("div", { className: "p6-empty", text: "请先登录后查看共享收藏。" }));
      return;
    }
    try {
      const data = await api("/api/library/shared-favorites");
      const items = data.items || [];
      if (!items.length) {
        sharedFavList.append(el("div", { className: "p6-empty" }, [
          el("strong", { text: "还没有收藏共享文献" }),
          el("span", { text: "在共享文献库中点击“收藏到我的文献”后，会显示在这里。" }),
        ]));
        return;
      }
      items.forEach((item) => {
        const preview = safePath(item.preview_path);
        const download = safePath(item.download_path);
        const actions = el("div", { className: "p6-actions" });
        if (preview) actions.append(el("a", { className: "p6-btn p6-btn--sm", href: preview, target: "_blank", rel: "noopener", text: "在线预览" }));
        if (download) actions.append(el("a", { className: "p6-btn p6-btn--ghost p6-btn--sm", href: download, text: "下载 PDF" }));
        const remove = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: "取消收藏" });
        remove.addEventListener("click", async () => {
          try {
            await api(`/api/shared-library/${item.id}/favorite`, { method: "DELETE" });
            toast("已取消共享收藏");
            await loadSharedFavorites();
          } catch (error) { toast(error.message || "操作失败", "error"); }
        });
        actions.append(remove);
        sharedFavList.append(el("article", { className: "p6-card" }, [
          el("h3", { text: item.title }),
          el("p", { className: "p6-muted", text: `${(item.authors || []).join(" · ") || "作者未知"} · ${item.year || "年份未知"} · 许可：${item.license_info || "—"}` }),
          el("p", { className: "p6-muted", text: `来源：${item.source_info || "—"} · 版本：${item.version_label || item.version_type}` }),
          actions,
        ]));
      });
    } catch (error) {
      showMessage(sharedFavList, error.message || "加载共享收藏失败", false);
    }
  }

  uploadForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    showMessage(uploadMessage);
    const fileInput = document.getElementById("pdf-upload-file");
    const file = fileInput?.files?.[0];
    if (!file) {
      showMessage(uploadMessage, "请选择要上传的 PDF 文件。", false);
      return;
    }
    const title = (document.getElementById("pdf-upload-title")?.value || "").trim();
    if (!title) {
      showMessage(uploadMessage, "请填写论文标题。", false);
      return;
    }
    const requestShare = Boolean(document.getElementById("pdf-upload-request-share")?.checked);
    const copyrightConfirmed = Boolean(document.getElementById("pdf-upload-copyright-confirm")?.checked);
    const sourceInfo = (document.getElementById("pdf-upload-source")?.value || "").trim();
    const licenseInfo = (document.getElementById("pdf-upload-license")?.value || "").trim();
    const versionType = document.getElementById("pdf-upload-version")?.value || "other";
    if (requestShare && !copyrightConfirmed) {
      showMessage(uploadMessage, "已勾选申请共享，请同时勾选版权/共享权限确认；或取消申请共享仅上传为私人 PDF。", false);
      return;
    }
    if (requestShare && (!sourceInfo || !licenseInfo)) {
      showMessage(uploadMessage, "申请共享前请填写文件来源和版权/许可信息。", false);
      return;
    }
    const submitBtn = document.getElementById("pdf-upload-submit");
    submitBtn.disabled = true;
    submitBtn.textContent = "上传中…";
    try {
      const form = new FormData();
      form.append("file", file, file.name);
      form.append("title", title);
      form.append("doi", (document.getElementById("pdf-upload-doi")?.value || "").trim());
      form.append("authors", (document.getElementById("pdf-upload-authors")?.value || "").trim());
      form.append("year", (document.getElementById("pdf-upload-year")?.value || "").trim());
      form.append("source_info", sourceInfo);
      form.append("license_info", licenseInfo);
      form.append("version_type", versionType);
      form.append("reading_status", document.getElementById("pdf-upload-reading-status")?.value || "unread");
      form.append("private_note", document.getElementById("pdf-upload-note")?.value || "");
      const uploaded = await api("/api/files/upload", { method: "POST", body: form });
      const pdf = uploaded.pdf;
      let shareNote = "";
      if (requestShare) {
        try {
          await api("/api/shared-library/requests", {
            method: "POST",
            body: { user_pdf_id: pdf.id, source_info: sourceInfo, license_info: licenseInfo, version_type: versionType, copyright_confirmed: true },
          });
          shareNote = "；共享申请已提交，等待管理员审核";
        } catch (shareError) {
          shareNote = `；但共享申请未提交：${shareError.message}`;
        }
      }
      showMessage(uploadMessage, `PDF 已上传到你的私人文献库${shareNote}。`, true);
      toast("私人 PDF 已上传");
      uploadForm.reset();
      await loadPdfs();
    } catch (error) {
      showMessage(uploadMessage, error.message || "上传失败", false);
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "上传 PDF";
    }
  });

  function setUser(user) {
    state.user = user;
    if (user) {
      loadPdfs();
      loadSharedFavorites();
    } else {
      state.pdfs = [];
      clear(pdfList);
      clear(sharedFavList);
    }
  }

  document.addEventListener("paperfind:auth-changed", (event) => {
    setUser(event.detail?.user || null);
  });
  document.addEventListener("click", (event) => {
    const tab = event.target instanceof Element ? event.target.closest("[data-library-tab]") : null;
    if (!tab) return;
    const name = tab.dataset.libraryTab;
    if (name === "pdfs") loadPdfs();
    if (name === "shared-favorites") loadSharedFavorites();
  });
  document.addEventListener("paperfind:library-loaded", () => {
    if (state.user) loadSharedFavorites();
  });

  // Initial session check in case library.js already fired auth-changed before this script registered.
  api("/api/auth/me").then((session) => {
    if (session.authenticated && session.user) {
      state.user = session.user;
      loadPdfs();
      loadSharedFavorites();
    }
  }).catch(() => {});
})();