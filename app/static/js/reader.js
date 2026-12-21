(() => {
  "use strict";
  const app = document.getElementById("reader-app");
  if (!app) return;

  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(window.location.search);
  const routePaperId = (app.dataset.paperId || "").trim();
  const routeDoi = (app.dataset.doi || "").trim();
  const urlToken = params.get("token") || "";
  const urlPage = parseInt(params.get("page") || "0", 10) || 0;
  const urlQuery = (params.get("q") || "").trim();

  const stageWrap = $("reader-stage-wrap");
  const pageLoading = $("reader-page-loading");
  const errorBox = $("reader-error");

  const state = {
    bootstrap: null,
    paper: null,
    pdfDoc: null,
    pdfLoadingTask: null,
    currentPage: 1,
    totalPages: 0,
    scale: 1,
    fitMode: "width",
    rotation: 0,
    renderToken: 0,
    renderTask: null,
    progressTimer: null,
    progressSavedPage: 0,
    thumbObserver: null,
    thumbQueue: [],
    thumbBusy: false,
    thumbsRendered: new Set(),
    searchToken: 0,
    searchQuery: urlQuery,
    searchHits: [],
    fulltextPollTimer: null,
    fulltextReady: false,
    fulltextStatus: null,
    token: urlToken,
    noteDirty: false,
    savingProgress: false,
  };

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key === "text") node.textContent = String(value);
      else if (key === "className") node.className = value;
      else if (key === "value") node.value = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key === "htmlFor") node.htmlFor = value;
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
    if (!errorBox) return;
    errorBox.textContent = message || "";
    errorBox.hidden = !message;
  }

  function pageLink(page, label) {
    return el("a", {
      className: "reader-page-link",
      href: `/reader/${state.paper.id}?page=${encodeURIComponent(page)}`,
      text: label || `第${page}页`,
      title: `跳转到第 ${page} 页`,
    });
  }

  function extractTokenFromPreview(path) {
    if (!path || typeof path !== "string") return "";
    const query = path.split("?")[1] || "";
    return new URLSearchParams(query).get("token") || "";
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
      const err = new Error("网络请求失败，请检查网络连接后重试。");
      err.status = 0;
      throw err;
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

  // ------------------------------------------------------------------
  // Bootstrap
  // ------------------------------------------------------------------
  async function loadBootstrap() {
    const query = new URLSearchParams();
    if (routePaperId) query.set("paper_id", routePaperId);
    else if (routeDoi) query.set("doi", routeDoi);
    if (urlToken) query.set("token", urlToken);
    if (urlPage) query.set("page", String(urlPage));
    if (urlQuery) query.set("q", urlQuery);
    try {
      const data = await apiJson(`/api/reader/bootstrap?${query.toString()}`);
      state.bootstrap = data;
      state.paper = data.paper;
      applyBootstrap(data);
      if (data.pdf?.preview_path) {
        state.token = state.token || extractTokenFromPreview(data.pdf.preview_path);
      }
      if (data.pdf?.available) {
        await loadPdf(data.pdf.preview_path);
      } else {
        const message = data.pdf?.message || "当前没有可加载的合法开放获取 PDF。";
        const publisher = data.pdf?.publisher_url;
        if (publisher) {
          showError(`${message} 出版社/来源页面：${publisher}`);
        } else {
          showError(message);
        }
      }
    } catch (error) {
      showError(error?.message || "阅读器初始化失败，请返回检索页稍后重试。");
    }
  }

  function applyBootstrap(data) {
    const paper = data.paper;
    document.title = `${paper.title || "论文"} · PDF 阅读器 · PaperFind`;
    $("reader-paper-title").textContent = paper.title || "标题暂缺";
    const metaParts = [];
    const authorNames = (paper.authors || []).map((a) => a.name).filter(Boolean);
    if (authorNames.length) metaParts.push(authorNames.length > 8 ? `${authorNames.slice(0, 8).join(" · ")} 等` : authorNames.join(" · "));
    if (paper.journal) metaParts.push(paper.journal);
    if (paper.year) metaParts.push(String(paper.year));
    $("reader-info-title").textContent = paper.title || "标题暂缺";
    $("reader-info-meta").textContent = metaParts.join(" · ") || "作者/期刊/年份暂缺";
    $("reader-info-doi").textContent = paper.doi ? `DOI：${paper.doi}` : "DOI：暂无";
    $("reader-analysis-link").href = `/paper/${paper.id}/analysis`;
    $("reader-structured-link").href = `/paper/${paper.id}/analysis`;

    const pdf = data.pdf || {};
    const sourceParts = [];
    sourceParts.push(`PDF 来源：${pdf.source_provider || "已验证开放获取来源"}`);
    if (pdf.pdf_version) sourceParts.push(`版本：${pdf.pdf_version}`);
    if (pdf.license) sourceParts.push(`许可：${pdf.license}`);
    if (!pdf.available) sourceParts.push("当前无可加载 PDF");
    $("reader-source-label").textContent = sourceParts.join(" · ");

    const user = data.user || {};
    const loggedIn = Boolean(user.authenticated);
    $("reader-login-hint").hidden = loggedIn;
    const noteArea = $("reader-note-text");
    const noteSave = $("reader-note-save");
    const statusSelect = $("reader-reading-status");
    if (loggedIn) {
      noteArea.disabled = false;
      noteSave.disabled = false;
      statusSelect.disabled = false;
      noteArea.value = user.note?.content || "";
      statusSelect.value = user.reading_status || "unread";
      $("reader-note-status").textContent = user.note?.updated_at ? `最后保存：${new Date(user.note.updated_at).toLocaleString("zh-CN", { hour12: false })}` : "尚未保存笔记";
      renderFavoriteButton();
    } else {
      noteArea.disabled = true;
      noteSave.disabled = true;
      statusSelect.disabled = true;
      noteArea.placeholder = "登录后可在此记录阅读笔记…";
      $("reader-favorite-wrap").replaceChildren(el("span", { className: "reader-note", text: "登录后可收藏、" }));
      $("reader-note-status").textContent = "请先登录后保存笔记";
    }
    const progress = user.progress;
    if (progress) {
      $("reader-progress-label").textContent = `上次阅读：第 ${progress.current_page} / ${progress.total_pages} 页（${Math.round(progress.progress_percent)}%）`;
    }
    applyFulltextStatus(data.fulltext, data.latest_job);
    if (data.query) {
      $("reader-search-input").value = data.query;
    }
  }

  function renderFavoriteButton() {
    const wrap = $("reader-favorite-wrap");
    clear(wrap);
    const paper = state.paper;
    const user = state.bootstrap?.user || {};
    if (!user.authenticated) return;
    if (!paper?.doi) {
      wrap.append(el("span", { className: "reader-note", text: "该论文缺少 DOI，无法加入收藏。" }));
      return;
    }
    const isFav = Boolean(user.favorite_id);
    const btn = el("button", {
      type: "button",
      className: "btn btn--ghost btn--sm",
      text: isFav ? "已收藏 ✓" : "收藏论文",
    });
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        if (state.bootstrap.user.favorite_id) {
          await apiJson(`/api/library/favorites/${state.bootstrap.user.favorite_id}`, { method: "DELETE" });
          state.bootstrap.user.favorite_id = null;
          state.bootstrap.user.favorite_reading_status = null;
          window.PaperFindLibrary?.showToast?.("已取消收藏");
        } else {
          const fav = await apiJson("/api/library/favorites", { method: "POST", body: { doi: paper.doi, reading_status: $("reader-reading-status").value || "reading" } });
          state.bootstrap.user.favorite_id = fav.id;
          state.bootstrap.user.favorite_reading_status = fav.reading_status;
          window.PaperFindLibrary?.showToast?.("已加入我的文献");
        }
        renderFavoriteButton();
      } catch (error) {
        showError(error?.message || "收藏操作失败。");
      } finally {
        btn.disabled = false;
      }
    });
    wrap.append(btn);
  }

  // ------------------------------------------------------------------
  // PDF.js loading & rendering
  // ------------------------------------------------------------------
  async function loadPdf(previewPath) {
    if (!window.pdfjsLib) {
      showError("PDF.js 资源加载失败，无法显示 PDF。请刷新页面重试。");
      return;
    }
    window.pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.js";
    pageLoading.hidden = false;
    pageLoading.textContent = "正在加载 PDF（支持 HTTP Range 分段读取）…";
    try {
      const task = window.pdfjsLib.getDocument({
        url: previewPath,
        cMapUrl: "/static/vendor/pdfjs/cmaps/",
        cMapPacked: true,
        standardFontDataUrl: "/static/vendor/pdfjs/standard_fonts/",
        rangeChunkSize: 65536,
        disableAutoFetch: true,
        disableStream: false,
      });
      state.pdfLoadingTask = task;
      const doc = await task.promise;
      state.pdfDoc = doc;
      state.totalPages = doc.numPages || 0;
      $("reader-page-total").textContent = String(state.totalPages);
      if (!state.totalPages) {
        showError("该 PDF 没有可显示的页面。");
        return;
      }
      const desired = Math.min(Math.max(1, state.bootstrap?.desired_page || urlPage || 1), state.totalPages);
      state.currentPage = desired;
      $("reader-page-input").max = String(state.totalPages);
      $("reader-page-input").value = String(desired);
      setupOutline();
      setupThumbnails();
      await renderCurrentPage();
      if (state.searchQuery) {
        $("reader-search-input").value = state.searchQuery;
        runPdfSearch(state.searchQuery);
      }
    } catch (error) {
      pageLoading.hidden = true;
      const name = error?.name || "";
      if (name === "PasswordException") {
        showError("该 PDF 受密码保护，阅读器无法打开。");
      } else if (String(error?.message || "").includes("Unexpected server response") || String(error?.message || "").includes("Missing PDF")) {
        showError("PDF 加载失败：链接可能已过期或来源暂时不可用。请返回检索页重新检查全文，或点击右侧“提取全文并建立索引”刷新来源。");
      } else {
        showError(`PDF 加载失败：${error?.message || "未知错误"}。请稍后重试或返回检索页重新获取。`);
      }
    }
  }

  function computeFitScale(page) {
    const rotation = (page.rotate + state.rotation) % 360;
    const base = page.getViewport({ scale: 1, rotation });
    if (state.fitMode === "width") {
      const available = Math.max(240, stageWrap.clientWidth - 44);
      return Math.min(3.5, Math.max(0.35, available / base.width));
    }
    if (state.fitMode === "height") {
      const available = Math.max(220, stageWrap.clientHeight - 42);
      return Math.min(3.5, Math.max(0.35, available / base.height));
    }
    return Math.min(3.5, Math.max(0.35, state.scale));
  }

  async function renderCurrentPage() {
    if (!state.pdfDoc) return;
    const renderId = ++state.renderToken;
    if (state.renderTask) {
      try {
        state.renderTask.cancel();
      } catch (error) {
        /* ignore */
      }
      state.renderTask = null;
    }
    pageLoading.hidden = false;
    pageLoading.textContent = `正在渲染第 ${state.currentPage} 页…`;
    try {
      const page = await state.pdfDoc.getPage(state.currentPage);
      if (renderId !== state.renderToken) return;
      const rotation = (page.rotate + state.rotation) % 360;
      const scale = computeFitScale(page);
      state.scale = scale;
      const viewport = page.getViewport({ scale, rotation });
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const canvas = el("canvas");
      canvas.width = Math.floor(viewport.width * dpr);
      canvas.height = Math.floor(viewport.height * dpr);
      canvas.style.width = `${Math.floor(viewport.width)}px`;
      canvas.style.height = `${Math.floor(viewport.height)}px`;
      canvas.setAttribute("aria-label", `PDF 第 ${state.currentPage} 页`);
      const textLayer = el("div", { className: "textLayer" });
      textLayer.style.width = `${viewport.width}px`;
      textLayer.style.height = `${viewport.height}px`;
      textLayer.style.setProperty("--scale-factor", String(viewport.scale));
      const pageEl = el("div", { className: "reader-page", id: "reader-page" }, [canvas, textLayer]);
      pageEl.style.width = `${Math.floor(viewport.width)}px`;
      pageEl.style.height = `${Math.floor(viewport.height)}px`;
      clear(stageWrap);
      stageWrap.append(pageEl);
      const ctx = canvas.getContext("2d", { alpha: false });
      const transform = dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null;
      const task = page.render({ canvasContext: ctx, viewport, transform });
      state.renderTask = task;
      await task.promise;
      if (renderId !== state.renderToken) return;
      state.renderTask = null;
      // Text layer for selection + in-page search highlights.
      try {
        const textContent = await page.getTextContent();
        if (window.pdfjsLib.renderTextLayer && renderId === state.renderToken) {
          const textTask = window.pdfjsLib.renderTextLayer({
            textContentSource: textContent,
            container: textLayer,
            viewport,
            textDivs: [],
          });
          await textTask.promise;
        }
      } catch (error) {
        // Text layer failure must not block canvas reading.
      }
      applySearchHighlight();
      $("reader-zoom-label").textContent = `${Math.round(state.scale * 100)}%`;
      $("reader-page-input").value = String(state.currentPage);
      updateProgressLabel();
      markActiveThumb();
      pageLoading.hidden = true;
      scheduleProgressSave();
    } catch (error) {
      if (error?.name === "RenderingCancelledException") return;
      pageLoading.hidden = true;
      showError(`第 ${state.currentPage} 页渲染失败：${error?.message || "未知错误"}`);
    }
  }

  async function goToPage(target, options = {}) {
    if (!state.pdfDoc) return;
    const pageNumber = Math.min(Math.max(1, parseInt(target, 10) || 1), state.totalPages);
    if (pageNumber === state.currentPage && !options.force) {
      return;
    }
    state.currentPage = pageNumber;
    $("reader-page-input").value = String(pageNumber);
    if (options.scrollTop !== false) stageWrap.scrollTop = 0;
    await renderCurrentPage();
  }

  // ------------------------------------------------------------------
  // Progress + notes + reading status
  // ------------------------------------------------------------------
  function updateProgressLabel() {
    if (!state.totalPages) return;
    const percent = Math.round((state.currentPage / state.totalPages) * 100);
    $("reader-progress-label").textContent = `第 ${state.currentPage} / ${state.totalPages} 页（${percent}%）`;
  }

  function scheduleProgressSave() {
    const user = state.bootstrap?.user;
    if (!user?.authenticated || !state.paper || !state.totalPages) return;
    if (state.progressSavedPage === state.currentPage && !state.progressTimer) return;
    updateProgressLabel();
    clearTimeout(state.progressTimer);
    state.progressTimer = setTimeout(() => saveProgress(false), 700);
  }

  async function saveProgress(forceStatus = false) {
    const user = state.bootstrap?.user;
    if (!user?.authenticated || !state.paper || !state.totalPages) return;
    if (state.savingProgress) return;
    const percent = Math.round((state.currentPage / state.totalPages) * 1000) / 10;
    const readingStatus = $("reader-reading-status").value || "reading";
    if (!forceStatus && state.progressSavedPage === state.currentPage) return;
    state.savingProgress = true;
    try {
      const data = await apiJson(`/api/reader/${state.paper.id}/progress`, {
        method: "POST",
        body: {
          current_page: state.currentPage,
          total_pages: state.totalPages,
          progress_percent: percent,
          reading_status: readingStatus,
        },
      });
      state.progressSavedPage = state.currentPage;
      state.bootstrap.user.progress = data.progress;
      state.bootstrap.user.reading_status = data.progress?.reading_status || readingStatus;
    } catch (error) {
      if (error?.status === 401) {
        state.bootstrap.user.authenticated = false;
        $("reader-login-hint").hidden = false;
      }
    } finally {
      state.savingProgress = false;
    }
  }

  // ------------------------------------------------------------------
  // Outline + thumbnails
  // ------------------------------------------------------------------
  async function setupOutline() {
    const box = $("reader-outline");
    clear(box);
    try {
      const outline = await state.pdfDoc.getOutline();
      if (!outline || !outline.length) {
        box.append(el("p", { className: "reader-note", text: "该 PDF 没有内嵌目录书签；可使用左侧缩略图或页码跳转。" }));
        return;
      }
      const renderItems = (items, depth) => {
        items.forEach((item) => {
          const link = el("a", { href: "#", text: item.title || "未命名目录项", className: depth > 0 ? "is-child" : "" });
          link.addEventListener("click", async (event) => {
            event.preventDefault();
            try {
              let dest = item.dest;
              if (typeof dest === "string") dest = await state.pdfDoc.getDestination(dest);
              if (!Array.isArray(dest) || !dest.length) return;
              const ref = dest[0];
              let pageIndex = null;
              if (typeof ref === "number") pageIndex = ref;
              else if (ref && typeof ref === "object") pageIndex = await state.pdfDoc.getPageIndex(ref);
              if (pageIndex !== null && pageIndex !== undefined) {
                await goToPage(pageIndex + 1);
                closeMobilePanels();
              }
            } catch (error) {
              showError("无法跳转到该目录项。");
            }
          });
          box.append(link);
          if (Array.isArray(item.items) && item.items.length) renderItems(item.items, depth + 1);
        });
      };
      renderItems(outline, 0);
    } catch (error) {
      box.append(el("p", { className: "reader-note", text: "目录读取失败。" }));
    }
  }

  function setupThumbnails() {
    const box = $("reader-thumbs");
    clear(box);
    if (state.thumbObserver) state.thumbObserver.disconnect();
    state.thumbsRendered.clear();
    state.thumbQueue = [];
    const pageCount = state.totalPages;
    const firstRatio = 1.414;
    for (let index = 1; index <= pageCount; index += 1) {
      const btn = el("button", {
        type: "button",
        className: `reader-thumb${index === state.currentPage ? " is-active" : ""}`,
        dataset: { page: String(index) },
        title: `跳转到第 ${index} 页`,
      }, [el("span", { text: `第 ${index} 页` })]);
      btn.style.minHeight = `${Math.round(150 * firstRatio)}px`;
      btn.addEventListener("click", () => {
        goToPage(index);
        closeMobilePanels();
      });
      box.append(btn);
    }
    if (typeof IntersectionObserver === "undefined") {
      state.thumbQueue = Array.from(box.children).map((node) => parseInt(node.dataset.page, 10));
      processThumbQueue();
      return;
    }
    state.thumbObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        const btn = entry.target;
        const pageNo = parseInt(btn.dataset.page, 10);
        if (!state.thumbsRendered.has(pageNo) && !state.thumbQueue.includes(pageNo)) {
          state.thumbQueue.push(pageNo);
          processThumbQueue();
        }
        state.thumbObserver.unobserve(btn);
      });
    }, { root: box.parentElement || null, rootMargin: "200px 0px" });
    Array.from(box.children).forEach((node) => state.thumbObserver.observe(node));
    // Seed the first visible thumbnails immediately so the sidebar is not blank
    // while IntersectionObserver settles (some browsers clip non-scroll roots).
    state.thumbQueue = Array.from(box.children).slice(0, 5).map((node) => parseInt(node.dataset.page, 10));
    processThumbQueue();
  }

  async function processThumbQueue() {
    if (state.thumbBusy || !state.pdfDoc) return;
    state.thumbBusy = true;
    try {
      while (state.thumbQueue.length) {
        const pageNo = state.thumbQueue.shift();
        if (state.thumbsRendered.has(pageNo)) continue;
        const btn = document.querySelector(`.reader-thumb[data-page="${pageNo}"]`);
        if (!btn) continue;
        try {
          const page = await state.pdfDoc.getPage(pageNo);
          const base = page.getViewport({ scale: 1 });
          const scale = Math.min(0.28, 170 / Math.max(base.width, 1));
          const viewport = page.getViewport({ scale });
          const canvas = el("canvas");
          canvas.width = Math.floor(viewport.width);
          canvas.height = Math.floor(viewport.height);
          const ctx = canvas.getContext("2d", { alpha: false });
          await page.render({ canvasContext: ctx, viewport }).promise;
          const label = btn.querySelector("span");
          btn.insertBefore(canvas, label);
          btn.style.minHeight = "0";
          state.thumbsRendered.add(pageNo);
        } catch (error) {
          /* ignore thumbnail errors for individual pages */
        }
        await new Promise((resolve) => setTimeout(resolve, 0));
      }
    } finally {
      state.thumbBusy = false;
    }
  }

  function markActiveThumb() {
    document.querySelectorAll(".reader-thumb").forEach((btn) => {
      btn.classList.toggle("is-active", parseInt(btn.dataset.page, 10) === state.currentPage);
    });
    const active = document.querySelector(".reader-thumb.is-active");
    if (active && active.scrollIntoView) active.scrollIntoView({ block: "nearest" });
  }

  // ------------------------------------------------------------------
  // Search in PDF
  // ------------------------------------------------------------------
  function applySearchHighlight() {
    const query = (state.searchQuery || "").trim().toLowerCase();
    const layer = document.querySelector(".textLayer");
    if (!layer || !query) return;
    layer.querySelectorAll("span").forEach((span) => {
      if ((span.textContent || "").toLowerCase().includes(query)) span.classList.add("reader-hit");
      else span.classList.remove("reader-hit");
    });
  }

  async function runPdfSearch(query) {
    const cleaned = (query || "").trim();
    const summary = $("reader-search-summary");
    const resultsBox = $("reader-search-results");
    clear(resultsBox);
    if (!cleaned) {
      summary.textContent = "请输入要搜索的关键词。";
      return;
    }
    if (!state.pdfDoc) return;
    state.searchQuery = cleaned;
    const token = ++state.searchToken;
    summary.textContent = "正在逐页搜索 PDF 文本层…";
    state.searchHits = [];
    const hits = [];
    const lowerQuery = cleaned.toLowerCase();
    for (let pageNo = 1; pageNo <= state.totalPages; pageNo += 1) {
      if (token !== state.searchToken) return;
      try {
        const page = await state.pdfDoc.getPage(pageNo);
        const content = await page.getTextContent();
        const text = (content.items || []).map((item) => item.str || "").join(" ").replace(/\s+/g, " ").trim();
        const lower = text.toLowerCase();
        let from = 0;
        let perPage = 0;
        while (from < lower.length && perPage < 4) {
          const idx = lower.indexOf(lowerQuery, from);
          if (idx < 0) break;
          const start = Math.max(0, idx - 42);
          const end = Math.min(text.length, idx + cleaned.length + 90);
          hits.push({ page: pageNo, snippet: `${start > 0 ? "…" : ""}${text.slice(start, end)}${end < text.length ? "…" : ""}` });
          from = idx + Math.max(1, cleaned.length);
          perPage += 1;
          if (hits.length >= 80) break;
        }
      } catch (error) {
        /* skip page */
      }
      if (hits.length >= 80) break;
    }
    if (token !== state.searchToken) return;
    state.searchHits = hits;
    if (!hits.length) {
      summary.textContent = `在 PDF 文本层中未找到“${cleaned}”。扫描版 PDF 可能没有可搜索文本层。`;
      return;
    }
    summary.textContent = `找到 ${hits.length} 处匹配（按页码排列，点击定位）。`;
    hits.forEach((hit) => {
      const item = el("button", { type: "button", className: "reader-search-hit" }, [
        el("strong", { text: `第 ${hit.page} 页` }),
        el("span", { text: hit.snippet }),
      ]);
      item.addEventListener("click", async () => {
        await goToPage(hit.page);
        applySearchHighlight();
        closeMobilePanels();
      });
      resultsBox.append(item);
    });
    applySearchHighlight();
  }

  // ------------------------------------------------------------------
  // Fulltext extraction
  // ------------------------------------------------------------------
  function jobStatusText(job) {
    if (!job) return "";
    const logs = Array.isArray(job.logs) ? job.logs.slice(-3).map((item) => item.message).filter(Boolean) : [];
    return `${job.message || ""}${logs.length ? ` ｜ ${logs.join(" ／ ")}` : ""}`;
  }

  function applyFulltextStatus(fulltext, job) {
    const statusBox = $("reader-fulltext-status");
    const jobBox = $("reader-fulltext-job");
    const bar = $("reader-fulltext-progress");
    const processBtn = $("reader-process-fulltext");
    const structuredLink = $("reader-structured-link");
    state.fulltextStatus = fulltext || null;
    state.fulltextReady = Boolean(fulltext && fulltext.status === "ready");
    if (state.fulltextReady) {
      statusBox.textContent = `已提取全文并建立索引：${fulltext.page_count} 页，${fulltext.char_count} 字符；OCR 状态：${fulltext.ocr_status === "not_required" ? "无需 OCR（存在文本层）" : fulltext.ocr_status}；解析版本：${fulltext.parser_version}。`;
      processBtn.textContent = "重新提取全文（强制刷新）";
      structuredLink.hidden = false;
    } else if (fulltext && fulltext.status === "needs_ocr") {
      statusBox.textContent = `该 PDF 被识别为扫描版/无文本层 PDF，需要 OCR，第一版暂不执行 OCR，因此未建立全文索引。${fulltext.error_message || ""}`;
      processBtn.textContent = "重新尝试提取";
      structuredLink.hidden = true;
    } else if (fulltext && fulltext.status === "failed") {
      statusBox.textContent = `上次全文提取失败：${fulltext.error_message || "未知原因"}`;
      processBtn.textContent = "重试提取全文";
      structuredLink.hidden = true;
    } else {
      statusBox.textContent = "尚未提取全文。点击“提取全文并建立索引”后，后台队列会下载已验证 PDF、提取文本与页码，并生成全文搜索索引与结构化解析。";
      processBtn.textContent = "提取全文并建立索引";
      structuredLink.hidden = true;
    }
    if (job) {
      jobBox.textContent = `任务 #${job.id} · 状态：${job.status} · 进度：${job.progress || 0}% · 尝试 ${job.attempts}/${job.max_attempts} ｜ ${jobStatusText(job)}`;
      bar.hidden = job.status === "succeeded" || job.status === "failed";
      bar.querySelector("span").style.width = `${Math.max(0, Math.min(100, job.progress || 0))}%`;
    } else {
      jobBox.textContent = "";
      bar.hidden = true;
    }
    if (!state.bootstrap?.user?.authenticated) {
      processBtn.disabled = false;
      processBtn.title = "提取全文需要登录，点击后会提示登录";
    }
  }

  async function refreshFulltextStatus() {
    try {
      const data = await apiJson(`/api/papers/${state.paper.id}/fulltext/status`);
      const job = data.latest_job;
      state.bootstrap.fulltext = data.fulltext;
      state.bootstrap.latest_job = job;
      applyFulltextStatus(data.fulltext, job);
      return data;
    } catch (error) {
      $("reader-fulltext-job").textContent = error?.message || "读取全文提取状态失败。";
      return null;
    }
  }

  function pollJob(jobId) {
    clearTimeout(state.fulltextPollTimer);
    const tick = async () => {
      try {
        const job = await apiJson(`/api/fulltext/jobs/${jobId}`);
        state.bootstrap.latest_job = job;
        applyFulltextStatus(state.bootstrap.fulltext, job);
        if (job.status === "queued" || job.status === "running") {
          state.fulltextPollTimer = setTimeout(tick, 1500);
        } else {
          await refreshFulltextStatus();
          if (state.fulltextReady && job.status === "succeeded") {
            window.PaperFindLibrary?.showToast?.("全文提取完成，已建立全文搜索索引");
          }
        }
      } catch (error) {
        $("reader-fulltext-job").textContent = error?.message || "轮询任务状态失败。";
      }
    };
    tick();
  }

  async function processFulltext() {
    const btn = $("reader-process-fulltext");
    if (!state.bootstrap?.user?.authenticated) {
      showError("提取全文需要登录 PaperFind 账户。请先登录后再试。");
      window.setTimeout(() => {
        window.location.href = `/library?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
      }, 1200);
      return;
    }
    btn.disabled = true;
    const originalText = btn.textContent;
    btn.textContent = "正在提交任务…";
    try {
      const force = state.fulltextReady || Boolean(state.fulltextStatus && state.fulltextStatus.status === "ready");
      const payload = { force, token: state.token || null };
      const data = await apiJson(`/api/papers/${state.paper.id}/fulltext/process`, { method: "POST", body: payload });
      const job = data.job;
      state.bootstrap.latest_job = job;
      applyFulltextStatus(state.bootstrap.fulltext, job);
      if (job && (job.status === "queued" || job.status === "running")) {
        pollJob(job.id);
      } else if (data.already_processed) {
        await refreshFulltextStatus();
        window.PaperFindLibrary?.showToast?.("已复用现有全文解析结果");
      }
    } catch (error) {
      showError(error?.message || "提交全文提取任务失败。");
    } finally {
      btn.disabled = false;
      try {
        await refreshFulltextStatus();
      } catch (error) {
        /* ignore */
      }
      if (!state.bootstrap?.latest_job) btn.textContent = originalText;
    }
  }

  // ------------------------------------------------------------------
  // AI summary in reader side panel
  // ------------------------------------------------------------------
  function renderReaderSummary(data) {
    const box = $("reader-ai-result");
    clear(box);
    const one = data.one_sentence_summary || {};
    box.append(
      el("div", { className: "reader-ai-item" }, [
        el("strong", { text: "一句话总结" }),
        el("span", { text: one.text || "未识别" }),
        ...(Array.isArray(one.pages) ? one.pages.slice(0, 3).map((p) => pageLink(p)) : []),
      ])
    );
    (data.key_points || []).slice(0, 5).forEach((point) => {
      const item = el("div", { className: "reader-ai-item" }, [
        el("strong", { text: point.field || "要点" }),
        el("span", { text: point.text || "" }),
      ]);
      (point.pages || []).slice(0, 3).forEach((p) => item.append(pageLink(p)));
      box.append(item);
    });
    box.append(
      el("div", { className: "reader-ai-item" }, [
        el("strong", { text: "生成方式与核对提示" }),
        el("span", { text: data.notice || "请点页码回读原文核对。" }),
      ])
    );
    const detailLink = el("a", { className: "btn btn--ghost btn--sm", href: `/paper/${state.paper.id}/analysis`, text: "查看完整 AI 分析、结构解析与引用 →" });
    box.append(detailLink);
    $("reader-ai-regenerate").hidden = false;
  }

  async function generateReaderSummary(force) {
    if (!state.bootstrap?.user?.authenticated) {
      $("reader-ai-result").replaceChildren(el("p", { className: "reader-note", text: "请先登录后再使用 AI 总结。" }));
      return;
    }
    if (!state.fulltextReady) {
      $("reader-ai-result").replaceChildren(el("p", { className: "reader-note", text: "请先点击“提取全文并建立索引”，提取完成后才能基于原文生成 AI 总结。" }));
      return;
    }
    const btn = force ? $("reader-ai-regenerate") : $("reader-ai-generate");
    btn.disabled = true;
    $("reader-ai-result").replaceChildren(el("p", { className: "reader-note", text: "正在基于已提取的 PDF 原文生成总结…" }));
    try {
      const data = await apiJson(`/api/papers/${state.paper.id}/analysis`, {
        method: "POST",
        body: { analysis_type: "summary", force: Boolean(force) },
      });
      renderReaderSummary(data);
    } catch (error) {
      $("reader-ai-result").replaceChildren(el("p", { className: "reader-note", text: error?.message || "生成 AI 总结失败。" }));
    } finally {
      btn.disabled = false;
    }
  }

  // ------------------------------------------------------------------
  // Event bindings
  // ------------------------------------------------------------------
  $("reader-prev").addEventListener("click", () => goToPage(state.currentPage - 1));
  $("reader-next").addEventListener("click", () => goToPage(state.currentPage + 1));
  $("reader-page-input").addEventListener("change", (event) => {
    goToPage(parseInt(event.target.value, 10) || 1);
  });
  $("reader-page-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      const target = parseInt(event.target.value, 10) || 1;
      event.target.blur();
      goToPage(target);
    }
  });
  $("reader-zoom-in").addEventListener("click", () => {
    state.fitMode = "manual";
    state.scale = Math.min(3.5, state.scale * 1.2);
    renderCurrentPage();
  });
  $("reader-zoom-out").addEventListener("click", () => {
    state.fitMode = "manual";
    state.scale = Math.max(0.35, state.scale / 1.2);
    renderCurrentPage();
  });
  $("reader-fit-width").addEventListener("click", () => {
    state.fitMode = "width";
    renderCurrentPage();
  });
  $("reader-fit-height").addEventListener("click", () => {
    state.fitMode = "height";
    renderCurrentPage();
  });
  $("reader-rotate").addEventListener("click", () => {
    state.rotation = (state.rotation + 90) % 360;
    renderCurrentPage();
  });
  $("reader-fullscreen").addEventListener("click", async () => {
    try {
      if (!document.fullscreenElement) await $("reader-app").requestFullscreen();
      else await document.exitFullscreen();
    } catch (error) {
      showError("当前浏览器不支持或不允许全屏显示。");
    }
  });
  document.addEventListener("fullscreenchange", () => {
    $("reader-fullscreen").textContent = document.fullscreenElement ? "退出全屏" : "全屏";
    if (state.fitMode !== "manual") renderCurrentPage();
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (state.pdfDoc && state.fitMode !== "manual") renderCurrentPage();
    }, 160);
  });

  document.addEventListener("keydown", (event) => {
    const tag = (event.target?.tagName || "").toLowerCase();
    if (["input", "textarea", "select"].includes(tag) || event.target?.isContentEditable) return;
    if (event.key === "ArrowLeft" || event.key === "PageUp") {
      event.preventDefault();
      goToPage(state.currentPage - 1);
    } else if (event.key === "ArrowRight" || event.key === "PageDown") {
      event.preventDefault();
      goToPage(state.currentPage + 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      goToPage(1);
    } else if (event.key === "End") {
      event.preventDefault();
      goToPage(state.totalPages);
    } else if (event.key === "+" || event.key === "=") {
      state.fitMode = "manual";
      state.scale = Math.min(3.5, state.scale * 1.2);
      renderCurrentPage();
    } else if (event.key === "-") {
      state.fitMode = "manual";
      state.scale = Math.max(0.35, state.scale / 1.2);
      renderCurrentPage();
    }
  });

  document.querySelectorAll("[data-left-tab]").forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.dataset.leftTab;
      document.querySelectorAll("[data-left-tab]").forEach((t) => t.classList.toggle("is-active", t === tab));
      document.querySelectorAll("[data-left-panel]").forEach((panel) => {
        panel.hidden = panel.dataset.leftPanel !== target;
      });
      if (target === "thumbs" && state.thumbQueue.length) processThumbQueue();
    });
  });
  document.querySelectorAll("[data-right-tab]").forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.dataset.rightTab;
      document.querySelectorAll("[data-right-tab]").forEach((t) => t.classList.toggle("is-active", t === tab));
      document.querySelectorAll("[data-right-panel]").forEach((panel) => {
        panel.hidden = panel.dataset.rightPanel !== target;
      });
    });
  });

  function closeMobilePanels() {
    if (window.matchMedia("(max-width: 860px)").matches) {
      $("reader-left").classList.remove("is-open");
      $("reader-right").classList.remove("is-open");
    }
  }
  $("reader-toggle-left").addEventListener("click", () => {
    $("reader-right").classList.remove("is-open");
    $("reader-left").classList.toggle("is-open");
  });
  $("reader-toggle-right").addEventListener("click", () => {
    $("reader-left").classList.remove("is-open");
    $("reader-right").classList.toggle("is-open");
  });

  $("reader-search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    runPdfSearch($("reader-search-input").value);
  });

  $("reader-reading-status").addEventListener("change", () => saveProgress(true));

  $("reader-note-save").addEventListener("click", async () => {
    if (!state.bootstrap?.user?.authenticated) {
      $("reader-note-status").textContent = "请先登录后保存笔记。";
      return;
    }
    if (!state.paper?.doi) {
      $("reader-note-status").textContent = "该论文缺少 DOI，无法保存笔记。";
      return;
    }
    const btn = $("reader-note-save");
    btn.disabled = true;
    $("reader-note-status").textContent = "正在保存笔记…";
    try {
      const note = await apiJson("/api/library/notes", {
        method: "POST",
        body: { doi: state.paper.doi, content: $("reader-note-text").value },
      });
      state.bootstrap.user.note = note;
      $("reader-note-status").textContent = "笔记已保存";
      window.PaperFindLibrary?.showToast?.("笔记已保存");
    } catch (error) {
      $("reader-note-status").textContent = error?.message || "保存笔记失败。";
    } finally {
      btn.disabled = false;
    }
  });

  $("reader-process-fulltext").addEventListener("click", processFulltext);
  $("reader-ai-generate").addEventListener("click", () => generateReaderSummary(false));
  $("reader-ai-regenerate").addEventListener("click", () => generateReaderSummary(true));

  loadBootstrap();
})();