(() => {
  "use strict";

  const form = document.getElementById("doi-form");
  const input = document.getElementById("doi-input");
  const submitButton = document.getElementById("search-button");
  const submitLabel = submitButton ? submitButton.querySelector(".btn__label") : null;
  const inlineError = document.getElementById("search-error");
  const resultsSection = document.getElementById("results");
  const resultsContent = document.getElementById("results-content");
  const modeButtons = Array.from(document.querySelectorAll(".search-mode"));
  const searchLabel = document.querySelector(".search-card__label");
  const searchHint = document.getElementById("doi-hint");

  const pdfModal = document.getElementById("pdf-modal");
  const pdfFrame = document.getElementById("pdf-frame");
  const pdfModalLoading = document.getElementById("pdf-modal-loading");
  const pdfModalTitle = document.getElementById("pdf-modal-title");
  const pdfModalSource = document.getElementById("pdf-modal-source");
  const pdfModalNewTab = document.getElementById("pdf-modal-newtab");
  const pdfModalDownload = document.getElementById("pdf-modal-download");
  const pdfModalClose = document.getElementById("pdf-modal-close");

  if (!form || !input || !resultsSection || !resultsContent) {
    return;
  }

  const state = {
    controller: null,
    stageTimer: null,
    modalLoadTimer: null,
    modalTrigger: null,
    activeData: null,
    lastDoi: "",
    previewTarget: "",
    mode: "doi",
    lastQuery: "",
    lastSearchMode: "title",
    lastPage: 1,
    multiFilters: {},
  };

  const MODE_CONFIG = {
    doi: {
      label: "DOI / 论文标识符",
      shortLabel: "DOI",
      placeholder: "10.1016/j.ins.2021.06.071",
      hint: "支持直接粘贴 DOI，或粘贴 https://doi.org/... 链接",
      button: "搜索文献",
    },
    title: {
      label: "论文标题",
      shortLabel: "标题",
      placeholder: "例如：webpage layout aesthetic evaluation",
      hint: "支持完整标题或部分标题，自动处理大小写、标点和部分匹配",
      button: "检索标题",
    },
    keywords: {
      label: "关键词",
      shortLabel: "关键词",
      placeholder: "例如：webpage layout evaluation",
      hint: "支持多个关键词，用空格或逗号分隔",
      button: "检索关键词",
    },
    author: {
      label: "作者姓名",
      shortLabel: "作者",
      placeholder: "例如：Hongyan Wan",
      hint: "输入作者姓名，例如 Hongyan Wan 或 Wan Hongyan",
      button: "检索作者",
    },
    pmid: {
      label: "PMID（PubMed ID）",
      shortLabel: "PMID",
      placeholder: "例如：17520017",
      hint: "输入 PubMed 数字编号，例如 17520017",
      button: "检索 PMID",
    },
    arxiv: {
      label: "arXiv ID",
      shortLabel: "arXiv",
      placeholder: "例如：1706.03762",
      hint: "支持 1706.03762、arXiv:1706.03762 或 arxiv.org 链接",
      button: "检索 arXiv",
    },
    orcid: {
      label: "作者 ORCID",
      shortLabel: "ORCID",
      placeholder: "例如：0000-0002-1825-0097",
      hint: "输入作者 ORCID，支持带或不带 https://orcid.org/ 前缀",
      button: "检索 ORCID",
    },
    issn: {
      label: "期刊 ISSN",
      shortLabel: "ISSN",
      placeholder: "例如：0020-0255",
      hint: "输入期刊 ISSN，例如 0020-0255",
      button: "检索 ISSN",
    },
  };

  const CHECK_LABELS = {
    verified_pdf: "已验证 PDF（身份已确认）",
    unverified_pdf: "找到 PDF，论文身份待确认",
    landing_page_only: "仅来源页面",
    not_pdf: "不是 PDF 文件",
    blocked: "需要登录或受限",
    unreachable: "链接无法访问",
    timeout: "检查超时",
    unchecked: "尚未检查",
  };

  const CHECK_VARIANTS = {
    verified_pdf: "ok",
    unverified_pdf: "warn",
    landing_page_only: "info",
    not_pdf: "fail",
    blocked: "warn",
    unreachable: "fail",
    timeout: "fail",
    unchecked: "neutral",
  };

  const CHECK_ICONS = {
    verified_pdf: "check",
    unverified_pdf: "shield",
    landing_page_only: "link",
    not_pdf: "alert",
    blocked: "lock",
    unreachable: "alert",
    timeout: "clock",
    unchecked: "alert",
  };

  const STAGES = [
    "正在校验 DOI 格式…",
    "正在并行查询 Crossref 与 OpenAlex…",
    "正在聚合开放获取来源并自动去重…",
    "正在检查 PDF 状态、重定向与文件头…",
    "正在整理来源、版本与开放获取状态…",
  ];

  class ApiError extends Error {
    constructor(status, code, message) {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.code = code;
    }
  }

  function make(tag, options = {}, children = []) {
    const node = document.createElement(tag);
    if (options.className) node.className = options.className;
    if (options.text !== undefined && options.text !== null) node.textContent = String(options.text);
    if (options.attrs) {
      for (const [name, value] of Object.entries(options.attrs)) {
        if (value === null || value === undefined || value === false) continue;
        node.setAttribute(name, value === true ? "" : String(value));
      }
    }
    if (options.props) Object.assign(node, options.props);
    const list = Array.isArray(children) ? children : [children];
    for (const child of list) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function icon(name, className = "") {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", `icon ${className}`.trim());
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", `#icon-${name}`);
    svg.append(use);
    return svg;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function tag(label, variant = "neutral") {
    return make("span", { className: `tag tag--${variant}`, text: label });
  }

  function safeHttpUrl(value) {
    if (typeof value !== "string" || !value.trim()) return null;
    try {
      const parsed = new URL(value.trim(), window.location.origin);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href;
    } catch (error) {
      return null;
    }
    return null;
  }

  function safeInternalPath(value) {
    if (typeof value !== "string") return null;
    if (!value.startsWith("/api/pdf/")) return null;
    return value;
  }

  function appendDoiParam(path, doi) {
    if (!path || !doi) return path;
    const separator = path.includes("?") ? "&" : "?";
    return `${path}${separator}name=${encodeURIComponent(doi)}`;
  }

  function externalLink(url, text, options = {}) {
    const safe = safeHttpUrl(url);
    const label = text || url || "";
    if (!safe) {
      return make("span", { className: options.className || "", text: label });
    }
    const link = make("a", {
      className: options.className || "",
      text: label,
      attrs: {
        href: safe,
        target: "_blank",
        rel: "noopener noreferrer",
      },
    });
    if (options.title) link.title = options.title;
    return link;
  }

  function formatDateTime(iso) {
    if (!iso) return "刚刚";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso);
    try {
      return new Intl.DateTimeFormat("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(date);
    } catch (error) {
      return date.toLocaleString();
    }
  }

  function shortLicense(value) {
    if (!value) return "";
    try {
      const parsed = new URL(value);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        const compact = `${parsed.hostname}${parsed.pathname === "/" ? "" : parsed.pathname}`;
        return compact.length > 34 ? `${compact.slice(0, 31)}…` : compact;
      }
    } catch (error) {
      // Not a URL; show the raw value below.
    }
    return value.length > 34 ? `${value.slice(0, 31)}…` : value;
  }

  function prefersReducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function scrollToTop() {
    const behavior = prefersReducedMotion() ? "auto" : "smooth";
    const headerOffset = 88;
    const top = Math.max(0, resultsSection.getBoundingClientRect().top + window.scrollY - headerOffset);
    window.scrollTo({ top, behavior });
  }

  function showInlineError(message) {
    if (!inlineError) return;
    inlineError.textContent = message;
    inlineError.hidden = false;
  }

  function clearInlineError() {
    if (!inlineError) return;
    inlineError.textContent = "";
    inlineError.hidden = true;
  }

  function setLoadingState(isLoading) {
    if (!submitButton) return;
    submitButton.disabled = isLoading;
    submitButton.setAttribute("aria-busy", isLoading ? "true" : "false");
    if (submitLabel) {
      const config = MODE_CONFIG[state.mode] || MODE_CONFIG.doi;
      submitLabel.textContent = isLoading ? "检索中…" : config.button;
    }
  }

  function setMode(mode, options = {}) {
    const normalized = MODE_CONFIG[mode] ? mode : "doi";
    state.mode = normalized;
    const config = MODE_CONFIG[normalized];
    modeButtons.forEach((button) => {
      const active = button.getAttribute("data-mode") === normalized;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    if (searchLabel) searchLabel.textContent = config.label;
    if (searchHint) searchHint.textContent = config.hint;
    if (input) {
      input.placeholder = config.placeholder;
      input.setAttribute("inputmode", normalized === "pmid" ? "numeric" : "text");
      if (options.focus) input.focus();
    }
    if (submitLabel && submitButton && !submitButton.disabled) {
      submitLabel.textContent = config.button;
    }
  }

  function stopStageTimer() {
    if (state.stageTimer) {
      window.clearInterval(state.stageTimer);
      state.stageTimer = null;
    }
  }

  async function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const helper = document.createElement("textarea");
    helper.value = text;
    helper.setAttribute("readonly", "");
    helper.style.position = "fixed";
    helper.style.opacity = "0";
    helper.style.pointerEvents = "none";
    document.body.append(helper);
    helper.select();
    const ok = document.execCommand("copy");
    helper.remove();
    if (!ok) throw new Error("copy failed");
  }

  function copyButton(text) {
    const label = make("span", { text: "复制" });
    const button = make(
      "button",
      { className: "copy-button", attrs: { type: "button", "aria-label": "复制 DOI" } },
      [icon("copy"), label]
    );
    button.addEventListener("click", async () => {
      try {
        await copyToClipboard(text);
        label.textContent = "已复制";
      } catch (error) {
        label.textContent = "复制失败";
      }
      window.setTimeout(() => {
        label.textContent = "复制";
      }, 1600);
    });
    return button;
  }

  function copyActionButton(text, labelText, ariaLabel) {
    const label = make("span", { text: labelText });
    const button = make(
      "button",
      {
        className: "btn btn--outline btn--sm",
        attrs: { type: "button", "aria-label": ariaLabel || labelText },
      },
      [icon("copy"), label]
    );
    button.addEventListener("click", async () => {
      try {
        await copyToClipboard(text);
        label.textContent = "已复制求助信息";
      } catch (error) {
        label.textContent = "复制失败";
      }
      window.setTimeout(() => {
        label.textContent = labelText;
      }, 1800);
    });
    return button;
  }

  function isVerified(candidate) {
    return Boolean(
      candidate &&
        candidate.check_status === "verified_pdf" &&
        candidate.direct_access === true &&
        safeInternalPath(candidate.preview_path) &&
        safeInternalPath(candidate.download_path)
    );
  }

  /* ------------------------------------------------------------------ *
   * Loading / error views
   * ------------------------------------------------------------------ */

  function renderLoading(doi) {
    clear(resultsContent);
    resultsSection.setAttribute("aria-busy", "true");

    const bar = make("div", { className: "result-bar" }, [
      make("div", { className: "result-bar__left" }, [
        make("span", { className: "result-bar__label", text: "正在检索" }),
        make("span", { className: "result-bar__doi", text: doi }),
      ]),
    ]);

    const stageText = make("span", { text: STAGES[0] });
    const stage = make("div", { className: "loading-stage" }, [
      make("span", { className: "spinner", attrs: { "aria-hidden": "true" } }),
      stageText,
    ]);

    const panel = make("div", { className: "loading-panel" }, [
      make("div", { className: "loading-panel__head" }, [
        make("span", { className: "loading-orbit", attrs: { "aria-hidden": "true" } }),
        make("div", {}, [
          make("h2", { text: "正在检索这篇论文" }),
          make("p", {}, [
            "正在核对文献信息与合法开放获取来源 ",
            make("span", { className: "loading-panel__doi", text: doi }),
          ]),
        ]),
      ]),
      stage,
      make("div", { className: "loading-skeleton", attrs: { "aria-hidden": "true" } }, [
        make("div", { className: "skeleton-line skeleton-line--lg" }),
        make("div", { className: "skeleton-line skeleton-line--md" }),
        make("div", { className: "skeleton-line" }),
        make("div", { className: "skeleton-line" }),
        make("div", { className: "skeleton-line skeleton-line--sm" }),
        make("div", { className: "skeleton-card" }),
      ]),
    ]);

    resultsContent.append(bar, panel);

    let index = 0;
    stopStageTimer();
    state.stageTimer = window.setInterval(() => {
      index = Math.min(index + 1, STAGES.length - 1);
      stageText.textContent = STAGES[index];
    }, 1300);
  }

  function renderError(error, doi) {
    clear(resultsContent);
    resultsSection.removeAttribute("aria-busy");

    const isApi = error instanceof ApiError;
    const status = isApi ? error.status : 0;
    const rawMessage = error && error.message ? error.message : "";
    let title = "检索没有完成";
    let message = rawMessage || "请稍后重试。";
    let tips = ["请稍后点击“重试”。"];
    let codeLabel = isApi ? `错误代码 ${error.code || "error"}` : "网络连接错误";

    if (status === 400) {
      title = "DOI 格式不正确";
      codeLabel = "HTTP 400 · DOI 格式错误";
      const detail = rawMessage.replace(/^DOI 格式不正确[。：:]?\s*/, "");
      message = detail || "请检查 DOI 是否完整，例如 10.1016/j.ins.2021.06.071。";
      tips = [
        "DOI 通常以 10. 开头，例如 10.1016/j.ins.2021.06.071",
        "可以直接粘贴 https://doi.org/... 链接",
        "检查复制时是否带入了多余文字或缺少字符",
      ];
    } else if (status === 404) {
      title = "没有找到这篇论文";
      codeLabel = "HTTP 404 · DOI 未收录";
      message = rawMessage || "没有查询到该 DOI 对应的论文，请检查 DOI 是否正确。";
      tips = [
        "确认 DOI 是否完整，尤其是斜杠后的字符",
        "新发表或未被 Crossref / OpenAlex 收录的论文可能暂时查不到",
        "可以复制 DOI 到 doi.org 或出版社页面核对",
      ];
    } else if (status === 429) {
      title = "请求有点频繁";
      codeLabel = "HTTP 429 · 已触发限流";
      message = rawMessage || "请稍等片刻后再试。";
      tips = ["等待提示的时间后再点击重试", "避免连续快速点击搜索按钮"];
    } else if (status === 502 || status === 503 || status === 504) {
      title = "文献服务暂时不可用";
      codeLabel = `HTTP ${status} · 上游服务异常`;
      message = rawMessage || "Crossref、OpenAlex 或 Unpaywall 暂时没有正常响应，请稍后重试。";
      tips = [
        "外部文献服务可能正在限流或短暂维护",
        "稍等几十秒后点击“重试”",
        "如果只缺少部分信息，稍后重新检索通常可以恢复",
      ];
    } else if (!isApi) {
      title = "网络连接失败";
      codeLabel = "NETWORK ERROR";
      message = rawMessage || "无法连接到 PaperFind 检索服务，请检查网络连接后重试。";
      tips = ["确认设备已经联网", "如果正在本地运行，请确认服务窗口仍在运行", "稍后点击“重试”"];
    }

    const panel = make("div", { className: "error-panel", attrs: { role: "alert" } });
    panel.append(
      make("div", { className: "error-panel__code" }, [icon("alert"), codeLabel]),
      make("h2", { text: title }),
      make("p", { text: message })
    );
    if (doi) panel.append(make("span", { className: "error-panel__doi", text: doi }));
    panel.append(
      make(
        "ul",
        { className: "error-panel__tips" },
        tips.map((tip) => make("li", { text: tip }))
      )
    );

    const retryButton = make(
      "button",
      { className: "btn btn--primary", attrs: { type: "button" } },
      [icon("refresh"), "重试"]
    );
    retryButton.addEventListener("click", () => {
      runSearch(state.lastDoi || doi || input.value, { pushHistory: true });
    });

    const editButton = make(
      "button",
      { className: "btn btn--ghost", attrs: { type: "button" } },
      [icon("search"), "修改 DOI"]
    );
    editButton.addEventListener("click", () => {
      input.focus();
      input.select();
      window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    });

    const actions = make("div", { className: "error-panel__actions" }, [retryButton, editButton]);
    if (status === 400) {
      // A syntactically invalid DOI cannot succeed by simply retrying it.
      actions.replaceChildren(editButton);
    } else if (status === 404) {
      actions.replaceChildren(editButton, retryButton);
    }
    panel.append(actions);
    resultsContent.append(panel);
  }

  /* ------------------------------------------------------------------ *
   * Result rendering
   * ------------------------------------------------------------------ */

  function renderResultBar(data) {
    const left = make("div", { className: "result-bar__left" }, [
      make("span", { className: "result-bar__label", text: "检索结果" }),
      make("span", { className: "result-bar__doi", text: data.query_doi }),
    ]);
    if (data.result_state_label) {
      left.append(tag(data.result_state_label, resultStateVariant(data.result_state)));
    }

    const retry = make(
      "button",
      { className: "text-button", attrs: { type: "button" } },
      [icon("refresh"), "重新检索"]
    );
    retry.addEventListener("click", () => {
      input.focus();
      input.select();
      window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    });

    const right = make("div", { className: "result-bar__right" }, [
      make("span", { className: "result-bar__time" }, [
        icon("clock"),
        `最后检查 ${formatDateTime(data.scanned_at)}`,
      ]),
      retry,
    ]);

    return make("div", { className: "result-bar" }, [left, right]);
  }

  function renderPaperCard(data) {
    const meta = data.metadata || {};
    const oa = data.open_access || {};
    const card = make("article", { className: "paper-card", attrs: { "aria-label": "论文信息" } });

    const oaVariant = oa.is_oa === true ? "ok" : oa.is_oa === false ? "neutral" : "neutral";
    const badges = make("div", { className: "paper-card__badges" }, [
      tag(oa.status_label || "开放获取状态未知", oaVariant),
    ]);

    const sources = make("div", { className: "paper-card__sources", attrs: { "aria-label": "元数据来源" } });
    const metadataSources = Array.isArray(meta.metadata_sources) ? meta.metadata_sources : [];
    metadataSources.forEach((source) => {
      sources.append(make("span", { className: "source-chip", text: `元数据 · ${source}` }));
    });
    if (oa.source) {
      sources.append(make("span", { className: "source-chip", text: `OA · ${oa.source}` }));
    }

    card.append(
      make("div", { className: "paper-card__top" }, [badges, sources]),
      make("h2", { className: "paper-title", text: meta.title || "标题暂缺" })
    );

    const authorObjs = Array.isArray(meta.authors) ? meta.authors.filter((item) => item && item.name) : [];
    const authors = authorObjs.map((item) => item.name);
    if (authors.length) {
      const fullText = authors.join(" · ");
      const shownObjs = authorObjs.length > 14 ? authorObjs.slice(0, 14) : authorObjs;
      const authorNode = make("p", { className: "paper-authors" });
      shownObjs.forEach((item, index) => {
        if (index > 0) authorNode.append(" · ");
        const targetId = item.openalex_id || item.orcid;
        if (targetId) {
          authorNode.append(
            make("a", {
              text: item.name,
              attrs: {
                href: `/authors/${encodeURIComponent(targetId)}`,
                title: "查看作者详情",
              },
            })
          );
        } else {
          authorNode.append(document.createTextNode(item.name));
        }
      });
      if (authorObjs.length > 14) authorNode.append(` 等 ${authorObjs.length} 位作者`);
      authorNode.title = fullText;
      card.append(authorNode);
    }

    const journalParts = [];
    if (meta.journal) journalParts.push(make("span", { className: "paper-journal__name", text: meta.journal }));
    if (meta.year) journalParts.push(make("span", { text: String(meta.year) }));
    if (meta.volume) journalParts.push(make("span", { text: `Vol. ${meta.volume}${meta.issue ? ` (${meta.issue})` : ""}` }));
    else if (meta.issue) journalParts.push(make("span", { text: `Issue ${meta.issue}` }));
    if (meta.pages) journalParts.push(make("span", { text: `pp. ${meta.pages}` }));
    if (meta.publisher) journalParts.push(make("span", { text: meta.publisher }));

    const journalRow = make("div", { className: "paper-journal" });
    if (journalParts.length) {
      journalParts.forEach((part, index) => {
        if (index > 0) journalRow.append(make("span", { className: "paper-journal__dot", attrs: { "aria-hidden": "true" } }));
        journalRow.append(part);
      });
    } else {
      journalRow.append(make("span", { text: "期刊与出版信息暂缺" }));
    }
    card.append(journalRow);

    const doiRow = make("div", { className: "paper-doi-row" }, [
      make("span", { className: "paper-doi-row__label", text: "DOI" }),
    ]);
    const publisherHref = safeHttpUrl(meta.publisher_url || data.publisher_url);
    if (publisherHref) {
      doiRow.append(
        make("a", {
          className: "paper-doi-row__value",
          text: meta.doi || data.query_doi,
          attrs: { href: publisherHref, target: "_blank", rel: "noopener noreferrer", title: "打开出版社 / DOI 页面" },
        })
      );
    } else {
      doiRow.append(make("span", { className: "paper-doi-row__value", text: meta.doi || data.query_doi }));
    }
    doiRow.append(copyButton(meta.doi || data.query_doi));
    card.append(doiRow);

    const abstractBlock = make("div", { className: "abstract-block" });
    const abstractHead = make("div", { className: "abstract-block__head" }, [
      make("h3", { text: "ABSTRACT / 摘要" }),
    ]);
    const abstractText = typeof meta.abstract === "string" ? meta.abstract.trim() : "";
    if (abstractText) {
      const paragraph = make("p", { className: "abstract-text", text: abstractText });
      if (abstractText.length > 380) {
        paragraph.classList.add("is-clamped");
        const toggle = make("button", {
          className: "abstract-toggle",
          text: "展开摘要",
          attrs: { type: "button", "aria-expanded": "false" },
        });
        toggle.addEventListener("click", () => {
          const expanded = paragraph.classList.toggle("is-clamped") === false;
          toggle.textContent = expanded ? "收起摘要" : "展开摘要";
          toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
        });
        abstractHead.append(toggle);
      }
      abstractBlock.append(abstractHead, paragraph);
    } else {
      abstractBlock.append(
        abstractHead,
        make("p", { className: "abstract-empty", text: "当前文献来源未提供摘要。" })
      );
    }
    card.append(abstractBlock);

    const relationDoi = meta.doi || data.query_doi;
    if (relationDoi) {
      const encodedDoi = encodeURIComponent(relationDoi);
      const relations = make("div", { className: "paper-relations", attrs: { "aria-label": "论文关系入口" } }, [
        make("span", { className: "paper-relations__label", text: "论文关系：" }),
        make("a", { text: "引文网络", attrs: { href: `/citations?doi=${encodedDoi}` } }),
        make("a", { text: "参考文献", attrs: { href: `/citations?doi=${encodedDoi}&tab=references` } }),
        make("a", { text: "被引论文", attrs: { href: `/citations?doi=${encodedDoi}&tab=cited_by` } }),
        make("a", { text: "相似论文", attrs: { href: `/citations?doi=${encodedDoi}&tab=similar` } }),
      ]);
      const firstAuthor = authorObjs.length ? authorObjs[0] : null;
      if (firstAuthor && firstAuthor.name) {
        const firstId = firstAuthor.openalex_id || firstAuthor.orcid;
        const authorHref = firstId
          ? `/authors/${encodeURIComponent(firstId)}`
          : `/authors?q=${encodeURIComponent(firstAuthor.name)}`;
        relations.append(
          make("a", {
            text: firstId ? `作者详情：${firstAuthor.name}` : `查找作者：${firstAuthor.name}`,
            attrs: { href: authorHref },
          })
        );
      }
      card.append(relations);
    }

    const actionDoi = meta.doi || data.query_doi;
    if (actionDoi) {
      card.append(
        make("div", { className: "paper-actions-row" }, [
          make("button", {
            className: "btn btn--ghost btn--sm js-favorite-btn",
            text: "收藏",
            attrs: { type: "button", "data-favorite-doi": actionDoi, title: "加入我的文献" },
          }),
          make("button", {
            className: "btn btn--ghost btn--sm js-check-fulltext",
            text: "检查全文",
            attrs: { type: "button", "data-check-fulltext": actionDoi, title: "按需重新检查开放获取全文" },
          }),
          make("a", {
            className: "btn btn--ghost btn--sm",
            text: "PDF 阅读器 →",
            attrs: { href: `/reader/doi/${encodeURIComponent(actionDoi)}` },
          }),
        ])
      );
    }

    return card;
  }

  function renderFulltextHead(verifiedCount, data) {
    const hasVerified = verifiedCount > 0;
    const state = (data && data.result_state) || (hasVerified ? "free_pdf" : "no_free_fulltext");
    const heading = hasVerified
      ? `找到 ${verifiedCount} 个身份已确认的合法免费全文`
      : state === "pdf_unverified"
      ? "找到 PDF 文件，论文身份待确认"
      : state === "landing_only"
      ? "已找到论文来源页面，暂未找到可验证 PDF"
      : "暂未找到合法免费全文";
    const description = hasVerified
      ? "以下全文来自公开的开放获取来源。推荐结果已同时通过 PDF 结构检查与论文身份核验（正文标题/DOI/作者等证据），请核对来源与版本信息。"
      : state === "pdf_unverified"
      ? "找到了有效的 PDF 文件，但正文中没有足够证据确认它属于目标论文，因此不显示为已验证全文、不提供直接下载。可打开原始链接人工核对，或使用下方正规获取入口。"
      : state === "landing_only"
      ? "公开来源返回了论文页面或尚未完成验证的候选，但没有找到身份确认的 PDF 直链。可通过出版社页面、科研通或学校图书馆等正规渠道获取。"
      : "当前公开来源没有找到可验证且身份确认的合法免费全文；这不代表全球不存在免费版本，可查看下方来源记录与正规获取入口。";
    const left = make("div", {}, [
      make("div", { className: "eyebrow" }, [
        make("span", { className: "eyebrow__line", attrs: { "aria-hidden": "true" } }),
        "FREE FULL TEXT",
      ]),
      make("h2", { text: heading }),
      make("p", { text: description }),
    ]);

    const status = make(
      "span",
      {
        className: `section-mini-head__status${hasVerified ? " section-mini-head__status--ok" : ""}`,
      },
      [
        icon(hasVerified ? "check" : state === "pdf_unverified" ? "shield" : "alert"),
        hasVerified ? "结构与论文身份均已核验" : state === "pdf_unverified" ? "身份证据不足，未计为已验证" : "未发现身份已确认的 PDF",
      ]
    );

    return make("div", { className: "section-mini-head" }, [left, status]);
  }

  function buildPreviewButton(candidate, doi, options = {}) {
    const variant = options.primary ? "btn--primary" : "btn--outline";
    const size = options.large ? "btn--lg" : "btn--sm";
    const button = make(
      "button",
      { className: `btn ${variant} ${size}`, attrs: { type: "button" } },
      [icon("file"), "在线预览"]
    );
    button.addEventListener("click", () => openPreview(candidate, doi, button));
    return button;
  }

  function buildDownloadLink(candidate, doi, options = {}) {
    const path = safeInternalPath(candidate.download_path);
    if (!path) return null;
    const variant = options.primary ? "btn--primary" : "btn--outline";
    const size = options.large ? "btn--lg" : "btn--sm";
    return make(
      "a",
      {
        className: `btn ${variant} ${size}`,
        attrs: {
          href: appendDoiParam(path, doi),
          target: "_blank",
          rel: "noopener",
        },
      },
      [icon("download"), "下载 PDF"]
    );
  }

  function renderUrlRow(label, url) {
    const safe = safeHttpUrl(url);
    if (!safe) return null;
    const link = externalLink(safe, safe, { title: safe });
    return make("div", { className: "url-row" }, [
      make("span", { className: "url-row__label", text: label }),
      link,
    ]);
  }

  function metaItem(label, value, options = {}) {
    const valueNode = make("span", {
      className: `pdf-meta__value${options.ok ? " pdf-meta__value--ok" : ""}`,
      text: value,
    });
    if (options.title) valueNode.title = options.title;
    return make("div", { className: "pdf-meta" }, [
      make("span", { className: "pdf-meta__label", text: label }),
      valueNode,
    ]);
  }

  function sourceMetaItem(label, value, options = {}) {
    const valueNode = make("span", { className: "source-meta__value", text: value });
    if (options.title) valueNode.title = options.title;
    return make("div", { className: "source-meta" }, [
      make("span", { className: "source-meta__label", text: label }),
      valueNode,
    ]);
  }

  function renderPdfHero(candidate, data) {
    const hero = make("article", { className: "pdf-hero", attrs: { "aria-label": "推荐免费全文" } });
    const top = make("div", { className: "pdf-hero__top" }, [
      make("span", { className: "tag tag--recommended", text: candidate.is_conference_abstract ? "会议摘要（非完整论文）" : "推荐全文" }),
      tag("已验证 PDF", "ok"),
      tag(candidate.version_label || "版本未知", "neutral"),
      candidate.document_type_label ? tag(candidate.document_type_label, candidate.is_conference_abstract ? "warn" : "neutral") : null,
    ].filter(Boolean));
    const sourceLine = candidate.host_name
      ? `${candidate.provider_label} · ${candidate.host_name}`
      : `${candidate.provider_label} · 开放获取来源`;

    hero.append(
      top,
      make("h3", { className: "pdf-hero__title", text: sourceLine }),
      make("p", {
        className: "pdf-hero__sub",
        text: [
          candidate.host_type_label,
          candidate.oa_status_label,
          `内容类型：${candidate.document_type_label || "无法确定内容类型"}`,
          `许可证状态：${candidate.license_status_label || "其他情况无法判断"}`,
          candidate.license ? `许可：${shortLicense(candidate.license)}` : null,
        ]
          .filter(Boolean)
          .join(" · "),
      })
    );

    const metaItems = [
      metaItem("来源名称", sourceLine),
      metaItem("论文版本", candidate.version_label || "其他公开版本"),
      metaItem("内容类型", candidate.document_type_label || "无法确定内容类型"),
      metaItem("开放获取状态", candidate.oa_status_label || "开放获取状态未知"),
      metaItem("许可证状态", candidate.license_status_label || "其他情况无法判断", {
        title: candidate.license_evidence || candidate.license || "来源未标注许可证",
      }),
      metaItem("可直接访问", candidate.is_conference_abstract ? "是，已验证 PDF（会议摘要，非完整论文）" : "是，已验证 PDF", { ok: true }),
    ];
    if (candidate.published_date) {
      metaItems.push(metaItem("发表日期", String(candidate.published_date)));
    }
    if (candidate.has_tei) {
      metaItems.push(metaItem("TEI XML", "可获取（用于文本分析）"));
    }
    const metaGrid = make("div", { className: "pdf-meta-grid" }, metaItems);
    hero.append(metaGrid);

    const pdfRow = renderUrlRow("PDF 地址", candidate.pdf_url);
    if (pdfRow) hero.append(pdfRow);
    const landingRow =
      candidate.landing_page_url && candidate.landing_page_url !== candidate.pdf_url
        ? renderUrlRow("来源页面", candidate.landing_page_url)
        : null;
    if (landingRow) hero.append(landingRow);

    const actions = make("div", { className: "pdf-hero__actions" }, [
      buildPreviewButton(candidate, data.query_doi, { primary: true, large: true }),
      buildDownloadLink(candidate, data.query_doi, { primary: false, large: true }),
      make("span", { className: "pdf-hero__checked" }, [
        icon("shield"),
        `最后检查：${formatDateTime(candidate.last_checked_at)}`,
      ]),
    ]);
    hero.append(actions);
    return hero;
  }

  function messageVariant(status) {
    if (status === "verified_pdf") return "ok";
    if (status === "unverified_pdf") return "warn";
    if (status === "blocked") return "warn";
    if (status === "landing_page_only" || status === "unchecked") return "info";
    return "fail";
  }

  function identityConfidenceLabel(value) {
    if (value === "high") return "高可信";
    if (value === "medium") return "中等可信";
    if (value === "low") return "低可信 / 证据不足";
    return "未评估";
  }

  function renderSourceCard(candidate, data) {
    const verified = isVerified(candidate);
    const checkStatus = candidate.check_status || "unchecked";
    const variant = CHECK_VARIANTS[checkStatus] || "neutral";
    const card = make("article", {
      className: `source-card${verified || checkStatus === "landing_page_only" ? "" : " source-card--failed"}`,
      attrs: { "aria-label": "全文来源与检查结果" },
    });

    const displayName =
      candidate.host_name ||
      (candidate.host_type === "publisher" ? "出版社开放获取版本" : `${candidate.provider_label} 开放获取来源`);
    const identity = make("div", { className: "source-card__identity" }, [
      make("h3", { className: "source-card__title", text: displayName }),
      make("div", { className: "source-card__sub" }, [
        make("span", { className: "source-chip", text: candidate.provider_label || candidate.provider }),
        make("span", { text: candidate.host_type_label || "其他来源" }),
      ]),
    ]);
    const head = make("div", { className: "source-card__head" }, [
      identity,
      tag(CHECK_LABELS[checkStatus] || "检查状态未知", variant),
    ]);

    const accessText = verified
      ? (candidate.is_conference_abstract ? "是，已验证 PDF（会议摘要，非完整论文）" : "是，已验证 PDF")
      : candidate.check_status === "unverified_pdf" ? "PDF 文件有效，但论文身份待确认" : "否";
    const licenseText = candidate.license ? shortLicense(candidate.license) : "未标注（不代表非法，仅许可证信息不足）";
    const licenseStatusText = candidate.license_status_label || "其他情况无法判断";
    const identityText = candidate.identity_status === "match"
      ? `${identityConfidenceLabel(candidate.identity_confidence)}${candidate.identity_match_basis ? " · " + candidate.identity_match_basis : ""}`
      : candidate.check_status === "unverified_pdf"
      ? `身份待确认${candidate.identity_confidence ? " · " + identityConfidenceLabel(candidate.identity_confidence) : ""}`
      : candidate.identity_match_basis || "来源记录匹配，PDF 正文未确认";
    const metaItems = [
      sourceMetaItem("来源名称", `${candidate.provider_label || candidate.provider}${candidate.host_name ? " · " + candidate.host_name : ""}`),
      sourceMetaItem("论文版本", candidate.version_label || "其他公开版本"),
      sourceMetaItem("内容类型", candidate.document_type_label || "无法确定内容类型", { title: candidate.document_type || "" }),
      sourceMetaItem("开放获取状态", candidate.oa_status_label || "开放获取状态未知"),
      sourceMetaItem("可直接访问", accessText, { title: candidate.check_message || "" }),
      sourceMetaItem("论文身份", identityText, { title: (candidate.identity_evidence || []).join("；") || candidate.check_message || "" }),
      sourceMetaItem("最后检查", formatDateTime(candidate.last_checked_at)),
      sourceMetaItem("许可证", licenseText, { title: candidate.license_evidence || candidate.license || "来源未标注许可证" }),
      sourceMetaItem("许可证状态", licenseStatusText, { title: candidate.license_evidence || candidate.license || "许可证信息不足" }),
    ];
    if (candidate.is_conference_abstract) {
      metaItems.push(sourceMetaItem("完整性提示", "该文件为会议摘要/短文，不能当作完整论文全文"));
    }
    if (Array.isArray(candidate.identity_evidence) && candidate.identity_evidence.length) {
      metaItems.push(sourceMetaItem("身份核验依据", candidate.identity_evidence.slice(0, 3).join("；")));
    }
    if (candidate.published_date) {
      metaItems.push(sourceMetaItem("发表日期", String(candidate.published_date)));
    }
    if (candidate.is_cached) {
      metaItems.push(sourceMetaItem("获取方式", "OpenAlex 存档，通过 PaperFind 按需代理"));
    }
    if (candidate.has_tei) {
      metaItems.push(sourceMetaItem("TEI XML", "有（OpenAlex 解析文本）"));
    }
    const metaGrid = make("div", { className: "source-card__meta-grid" }, metaItems);

    const msgVariant = messageVariant(checkStatus);
    const message = make("div", { className: `source-card__message source-card__message--${msgVariant}` }, [
      icon(CHECK_ICONS[checkStatus] || "alert"),
      make("span", { text: candidate.check_message || "尚未检查" }),
    ]);

    card.append(head, metaGrid, message);

    const urls = make("div", { className: "source-card__urls" });
    if (candidate.pdf_url) {
      if (candidate.is_cached) {
        urls.append(
          make("div", { className: "url-row" }, [
            make("span", { className: "url-row__label", text: "PDF 地址" }),
            make("span", { className: "url-row__note", text: "OpenAlex 存档接口（需要 API Key，由 PaperFind 服务端代理访问）" }),
          ])
        );
      } else {
        const pdfLabel = checkStatus === "unverified_pdf" ? "PDF 地址（论文身份待确认）" : "PDF 地址（未通过检查）";
        const pdfRow = renderUrlRow(verified ? "PDF 地址" : pdfLabel, candidate.pdf_url);
        if (pdfRow) urls.append(pdfRow);
      }
    }
    if (candidate.landing_page_url && candidate.landing_page_url !== candidate.pdf_url) {
      const landingRow = renderUrlRow("来源页面", candidate.landing_page_url);
      if (landingRow) urls.append(landingRow);
    }
    if (urls.childNodes.length) card.append(urls);

    const actions = make("div", { className: "source-card__actions" });
    if (verified) {
      actions.append(buildPreviewButton(candidate, data.query_doi));
      const download = buildDownloadLink(candidate, data.query_doi);
      if (download) actions.append(download);
    }
    if (candidate.landing_page_url && candidate.landing_page_url !== candidate.pdf_url) {
      actions.append(
        externalLink(candidate.landing_page_url, "打开来源页面", {
          className: "btn btn--ghost btn--sm",
        })
      );
      const lastLink = actions.lastElementChild;
      if (lastLink && lastLink.tagName === "A") {
        lastLink.prepend(icon("external"));
      }
    } else if (!verified && candidate.pdf_url) {
      actions.append(
        externalLink(
          candidate.pdf_url,
          checkStatus === "unverified_pdf" ? "打开原始 PDF 链接（身份待确认）" : "查看原始链接（未通过校验）",
          {
            className: "btn btn--ghost btn--sm",
          }
        )
      );
      const lastLink = actions.lastElementChild;
      if (lastLink && lastLink.tagName === "A") {
        lastLink.prepend(icon("external"));
      }
    }
    if (actions.childNodes.length) card.append(actions);

    return card;
  }

  function renderEmptyFulltext(data, pdfs) {
    const oa = data.open_access || {};
    const state = data.result_state || "";
    const reasons = [];
    if (state === "pdf_unverified" || pdfs.some((item) => item.check_status === "unverified_pdf")) {
      reasons.push("找到有效 PDF 文件，但正文中没有足够证据确认属于目标论文");
    }
    if (state === "landing_only" || pdfs.some((item) => item.check_status === "landing_page_only")) {
      reasons.push("来源只提供论文页面，没有找到可验证的 PDF 直链");
    }
    if (oa.is_oa === false) reasons.push("论文未被索引为开放获取");
    if (pdfs.some((item) => ["blocked", "restricted"].includes(item.check_status) || item.verification_status === "restricted")) {
      reasons.push("部分来源需要登录、订阅或存在许可/访问限制");
    }
    if (pdfs.some((item) => ["not_pdf", "invalid_pdf", "unreachable", "timeout", "mismatch"].includes(item.check_status))) {
      reasons.push("部分链接不是 PDF、与目标论文不匹配或已经失效");
    }
    if (!pdfs.length) reasons.push("公开 API 中没有返回开放获取全文记录");
    if (!reasons.length) reasons.push("未发现可用的合法免费 PDF");

    const heading =
      state === "pdf_unverified"
        ? "找到 PDF 文件，论文身份待确认"
        : state === "landing_only"
        ? "已找到论文来源页面，暂未找到可验证 PDF"
        : "暂未找到合法免费全文";
    const body = make("div", { className: "empty-fulltext__body" });
    body.append(
      make("h3", { text: heading }),
      make("p", {
        text:
          data.fallback_message ||
          "暂未发现合法的开放获取全文记录。可通过出版社页面或学校图书馆等正规渠道获取。",
      }),
      make(
        "div",
        { className: "reason-chips" },
        reasons.slice(0, 4).map((text) => make("span", { className: "reason-chip", text }))
      )
    );

    const actions = make("div", { className: "empty-fulltext__actions" });
    const publisherHref = safeHttpUrl(data.publisher_url || data.metadata?.publisher_url);
    if (publisherHref) {
      const publisherLink = make(
        "a",
        {
          className: "btn btn--primary btn--lg",
          attrs: { href: publisherHref, target: "_blank", rel: "noopener noreferrer" },
        },
        [icon("external"), "前往出版社页面（DOI）"]
      );
      actions.append(publisherLink);
    }
    const retryButton = make(
      "button",
      { className: "btn btn--ghost btn--lg", attrs: { type: "button" } },
      [icon("search"), "重新检索"]
    );
    retryButton.addEventListener("click", () => {
      input.focus();
      input.select();
      window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    });
    actions.append(retryButton);
    body.append(
      actions,
      make("p", {
        className: "empty-fulltext__legal",
        text: "如果你所在学校或机构订阅了该期刊，可通过图书馆数据库或文献传递服务获取全文。",
      })
    );

    return make("article", { className: "empty-fulltext" }, [
      make("div", { className: "empty-fulltext__icon" }, [icon("file")]),
      body,
    ]);
  }

  function renderNotes(warnings, openByDefault) {
    const list = make(
      "ul",
      {},
      warnings.map((warning) => make("li", { text: warning }))
    );
    const details = make("details", { className: "result-notes" }, [
      make("summary", { text: `检索说明与提示（${warnings.length}）` }),
      list,
    ]);
    if (openByDefault) details.open = true;
    return details;
  }

  function renderVersionGroups(data) {
    const groups = Array.isArray(data.version_groups) ? data.version_groups : [];
    if (!groups.length) return null;
    const row = make("div", { className: "version-groups", attrs: { "aria-label": "全文版本分布" } }, [
      make("span", { className: "version-groups__label", text: "版本分布" }),
    ]);
    groups.forEach((group) => {
      const summary = `${group.label} · ${group.count} 个记录（已验证 ${group.verified_count || 0}）`;
      row.append(
        make("span", {
          className: "version-chip",
          text: summary,
          attrs: { title: Array.isArray(group.sources) && group.sources.length ? `来源：${group.sources.join("、")}` : "" },
        })
      );
    });
    return row;
  }

  function renderSourceStatuses(data) {
    const statuses = Array.isArray(data.source_statuses) ? data.source_statuses : [];
    if (!statuses.length) return null;
    const labels = {
      ok: "已返回",
      empty: "无公开结果",
      skipped: "已跳过",
      error: "查询失败",
      timeout: "查询超时",
    };
    const variants = { ok: "ok", empty: "neutral", skipped: "info", error: "fail", timeout: "warn" };
    const list = make("div", { className: "source-status-list" });
    statuses.forEach((status) => {
      const state = status.status || "empty";
      const meta = [];
      if (state === "ok" || state === "empty") {
        meta.push(`${status.candidates || 0} 个候选`);
        if (status.verified) meta.push(`${status.verified} 个已验证`);
        if (status.duration_ms) meta.push(`${status.duration_ms} ms`);
      }
      if (status.cached) meta.push("缓存命中");
      list.append(
        make("div", { className: `source-status-row source-status-row--${state}` }, [
          make("div", { className: "source-status-row__head" }, [
            make("strong", { text: status.provider_label || status.provider }),
            tag(labels[state] || state, variants[state] || "neutral"),
          ]),
          make("span", {
            className: "source-status-row__detail",
            text: [status.message, meta.join(" · ")].filter(Boolean).join(" — "),
          }),
        ])
      );
    });
    const details = make("details", { className: "source-statuses" }, [
      make("summary", { text: `来源检索状态（${statuses.length} 个来源）` }),
      list,
    ]);
    if (statuses.some((item) => ["error", "timeout"].includes(item.status))) details.open = true;
    return details;
  }

  function renderAccessOptions(data) {
    const options = data.access_options;
    if (!options || !options.help_text) return null;
    const card = make("article", { className: "access-options", attrs: { "aria-label": "正规获取渠道" } });
    const hasFreeFulltext = Number(data.verified_pdf_count || 0) > 0;
    const head = make("div", { className: "access-options__head" }, [
      make("div", {}, [
        make("div", { className: "eyebrow" }, [
          make("span", { className: "eyebrow__line", attrs: { "aria-hidden": "true" } }),
          "ACCESS ASSIST",
        ]),
        make("h3", {
          text: hasFreeFulltext
            ? "需要其他版本或机构获取渠道？"
            : "没有找到免费全文？可通过科研通等正规渠道求助",
        }),
      ]),
      tag("正规获取", "info"),
    ]);
    const desc = make("p", {
      className: "access-options__desc",
      text: hasFreeFulltext
        ? "如果当前免费版本不满足你的需要，可以复制下面的论文信息前往科研通官网，由你本人登录并发布求助。"
        : "以下求助信息根据当前论文自动整理，已包含标题、作者、期刊、年份、DOI 和出版商链接。复制后前往科研通官网，由你本人登录并发布求助。",
    });
    const pre = make("pre", { className: "access-options__text", text: options.help_text });
    const actions = make("div", { className: "access-options__actions" }, [
      copyActionButton(options.help_text, "一键复制求助信息", "复制科研通文献求助信息"),
      externalLink(options.entry_url, options.entry_label || "前往科研通官网", {
        className: "btn btn--primary btn--sm",
      }),
    ]);
    const note = make("p", {
      className: "access-options__note",
      text: "PaperFind 不登录、不爬取科研通，也不保存科研通用户资料或应助文件；请遵守科研通规则和版权许可。",
    });
    card.append(head, desc, pre, actions, note);

    const outreach = make("div", { className: "p7-outreach" });
    if (options.author_email_body) {
      const contactBlock = make("div", { className: "p7-outreach-card", attrs: { id: "phase7-contact-author" } }, [
        make("div", { className: "p7-outreach-card__head" }, [
          make("h4", { text: "联系作者（英文邮件模板）" }),
          tag("由你本人发送", "info"),
        ]),
        make("p", {
          className: "p7-muted",
          text: "模板已包含论文标题和研究用途说明。PaperFind 不会冒用你的身份自动发送邮件，请核对作者公开联系方式后由你本人发送。",
        }),
        make("div", { className: "p7-outreach-subject", text: `Subject: ${options.author_email_subject || ""}` }),
        make("pre", { className: "access-options__text", attrs: { id: "phase7-author-email" }, text: options.author_email_body }),
        make("div", { className: "access-options__actions" }, [
          copyActionButton(options.author_email_body, "复制英文邮件", "复制联系作者英文邮件"),
        ]),
      ]);
      outreach.append(contactBlock);
    }
    if (options.library_request_text || (Array.isArray(options.channels) && options.channels.length)) {
      const libraryBlock = make("div", { className: "p7-outreach-card", attrs: { id: "phase7-library-request" } }, [
        make("div", { className: "p7-outreach-card__head" }, [
          make("h4", { text: "图书馆文献传递 / 馆际互借资料" }),
          tag("正规渠道", "info"),
        ]),
        make("p", {
          className: "p7-muted",
          text: "以下资料可直接复制后提交给本校图书馆或正规文献传递机构；各机构政策与费用不同，PaperFind 不承诺一定能够免费获取。",
        }),
      ]);
      if (options.library_request_text) {
        libraryBlock.append(
          make("pre", { className: "access-options__text", attrs: { id: "phase7-library-request-text" }, text: options.library_request_text }),
          make("div", { className: "access-options__actions" }, [
            copyActionButton(options.library_request_text, "复制文献传递资料", "复制图书馆文献传递申请资料"),
          ])
        );
      }
      if (Array.isArray(options.channels) && options.channels.length) {
        const channelList = make("ul", { className: "p7-channel-list" });
        options.channels.forEach((channel) => {
          const item = make("li", { className: "p7-channel-item" }, [
            make("div", { className: "p7-channel-item__head" }, [
              make("strong", { text: channel.name || "正规渠道" }),
              safeHttpUrl(channel.url) ? externalLink(channel.url, "官方入口", { className: "p7-inline-link" }) : null,
            ].filter(Boolean)),
            make("p", { className: "p7-muted", text: channel.description || "" }),
            channel.note ? make("p", { className: "p7-muted p7-muted--small", text: channel.note }) : null,
          ].filter(Boolean));
          channelList.append(item);
        });
        libraryBlock.append(channelList);
      }
      outreach.append(libraryBlock);
    }
    if (outreach.childNodes.length) card.append(outreach);
    const publisherHref = safeHttpUrl(data.publisher_url || data.metadata?.publisher_url);
    if (publisherHref) {
      card.append(
        make("div", { className: "p7-publisher-entry" }, [
          make("h4", { text: "出版社原文页面" }),
          make("p", { className: "p7-muted", text: options.publisher_note || "出版社页面可能需要订阅或付费；PaperFind 不绕过访问控制。" }),
          externalLink(publisherHref, "前往出版社官方页面（DOI）", { className: "btn btn--outline btn--sm" }),
        ])
      );
    }
    return card;
  }

  function renderDiscoverySummary(data) {
    const summary = data.fulltext_discovery;
    if (!summary) return null;
    const metrics = [
      ["已发现版本数量", summary.total_versions || 0],
      ["已验证 PDF 数量", summary.verified_pdf_count || 0],
      ["可访问全文来源", summary.accessible_source_count || 0],
      ["受限来源数量", summary.restricted_source_count || 0],
      ["未验证候选", summary.unverified_count || 0],
      ["失败/不匹配", summary.failed_count || 0],
    ];
    const grid = make("div", { className: "p7-summary-grid" }, metrics.map(([label, value]) =>
      make("div", { className: "p7-summary-metric" }, [
        make("strong", { className: "p7-summary-metric__value", text: String(value) }),
        make("span", { className: "p7-summary-metric__label", text: label }),
      ])
    ));
    const meta = make("div", { className: "p7-summary-meta" }, [
      make("span", { text: `最近更新：${formatDateTime(summary.last_updated_at)}` }),
      make("span", { text: `论文标识：${summary.paper_id || data.query_doi || "未知"}` }),
    ]);
    const note = make("p", { className: "p7-muted p7-muted--small", text: summary.note || "候选结果来自当前已启用来源，不代表全球全部学术资源总量。" });
    return make("section", { className: "p7-discovery-summary", attrs: { "aria-label": "全文发现汇总" } }, [grid, meta, note]);
  }

  function renderDiscoveryActions(data) {
    const doi = data.query_doi || data.metadata?.doi || "";
    if (!doi) return null;
    const bar = make("div", { className: "p7-action-bar", attrs: { id: "phase7-discovery-actions", "aria-label": "全文发现操作" } });
    const recheck = make("button", {
      className: "btn btn--primary btn--sm js-check-fulltext",
      attrs: { type: "button", "data-check-fulltext": doi, "data-force-refresh": "1", title: "强制刷新缓存，重新查询全部合法开放获取来源并验证 PDF" },
    }, [icon("search"), "重新搜索全文"]);
    bar.append(recheck);
    const otherVersions = make("button", { className: "btn btn--ghost btn--sm", attrs: { type: "button" } }, [icon("file"), "搜索其他版本"]);
    otherVersions.addEventListener("click", () => {
      const target = document.getElementById("phase7-versions");
      if (target) {
        target.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
      } else {
        runSearch(doi, { pushHistory: true });
      }
    });
    bar.append(otherVersions);

    const profiles = Array.isArray(data.author_profiles) ? data.author_profiles : [];
    const firstWithHome = profiles.find((p) => safeHttpUrl(p.homepage_url || p.profile_url));
    const metas = data.metadata || {};
    const firstAuthor = Array.isArray(metas.authors) && metas.authors.length ? metas.authors[0] : null;
    if (firstWithHome) {
      bar.append(externalLink(firstWithHome.homepage_url || firstWithHome.profile_url, "查看作者主页", { className: "btn btn--ghost btn--sm" }));
    } else if (firstAuthor && firstAuthor.name) {
      const authorId = firstAuthor.openalex_id || firstAuthor.orcid;
      const href = authorId ? `/authors/${encodeURIComponent(authorId)}` : `/authors?q=${encodeURIComponent(firstAuthor.name)}`;
      bar.append(make("a", { className: "btn btn--ghost btn--sm", text: "查看作者主页", attrs: { href } }));
    }
    const contactBtn = make("button", { className: "btn btn--ghost btn--sm", attrs: { type: "button" } }, [icon("mail"), "联系作者"]);
    contactBtn.addEventListener("click", () => {
      const target = document.getElementById("phase7-contact-author");
      if (target) {
        if (target.tagName === "DETAILS") target.open = true;
        target.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "center" });
      }
    });
    bar.append(contactBtn);
    const libraryBtn = make("button", { className: "btn btn--ghost btn--sm", attrs: { type: "button" } }, [icon("library"), "图书馆文献传递"]);
    libraryBtn.addEventListener("click", () => {
      const target = document.getElementById("phase7-library-request");
      if (target) {
        if (target.tagName === "DETAILS") target.open = true;
        target.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "center" });
      }
    });
    bar.append(libraryBtn);
    const favoriteBtn = make("button", {
      className: "btn btn--ghost btn--sm js-favorite-btn",
      text: "添加到个人文献库",
      attrs: { type: "button", "data-favorite-doi": doi, title: "收藏到我的文献（需登录）" },
    });
    bar.append(favoriteBtn);
    return bar;
  }

  function renderPhase7Versions(data) {
    const versions = Array.isArray(data.versions) ? data.versions : [];
    if (!versions.length) return null;
    const doi = data.query_doi || data.metadata?.doi || "";
    const section = make("section", { className: "p7-versions", attrs: { id: "phase7-versions", "aria-label": "全文版本列表" } });
    section.append(make("div", { className: "p7-section-head" }, [
      make("h3", { text: "全文版本列表（同一论文的多来源版本）" }),
      make("p", { className: "p7-muted", text: "按正式出版版、作者接收稿、预印本与未知版本分类展示；未通过验证的记录不会显示下载按钮。" }),
    ]));
    const statusVariant = (status) => {
      if (status === "verified") return "ok";
      if (status === "blocked" || status === "restricted" || status === "unverified") return "warn";
      if (status === "invalid" || status === "mismatch" || status === "unavailable") return "fail";
      return "neutral";
    };
    versions.forEach((version) => {
      const card = make("article", { className: "p7-version-card", attrs: { "data-version-type": version.version_type || "unknown" } });
      card.append(make("div", { className: "p7-version-card__head" }, [
        make("div", {}, [
          make("h4", { text: version.version_type_label || version.version_label || "未知版本（Unknown Version）" }),
          make("div", { className: "p7-muted p7-muted--small", text: `来源：${(version.sources || []).join("、") || "未标注"} · 已验证 ${version.verified_pdf_count || 0} 个` }),
        ]),
        tag(`${version.files ? version.files.length : 0} 个文件`, "neutral"),
      ]));
      const fileList = make("div", { className: "p7-version-files" });
      (version.files || []).forEach((file) => {
        const fileRow = make("div", { className: "p7-version-file" });
        const fileHead = make("div", { className: "p7-version-file__head" }, [
          make("strong", { text: file.source_name || file.provider || "开放获取来源" }),
          tag(file.verification_status_label || file.verification_status || "尚未完成验证", statusVariant(file.verification_status)),
        ]);
        const details = [
          `内容类型：${file.document_type_label || "无法确定内容类型"}`,
          file.is_conference_abstract ? "完整性提示：会议摘要/短文，不能当作完整论文全文" : null,
          `许可证状态：${file.license_status_label || "其他情况无法判断"}`,
          file.license ? `许可证证据：${shortLicense(file.license)}` : "许可证证据：未标注（不代表非法，仅信息不足）",
          file.license_note ? `许可/访问限制：${file.license_note}` : null,
          file.version_evidence ? `版本识别依据：${file.version_evidence}` : null,
          file.doi_relation ? `DOI 关系：${file.doi_relation}` : null,
          file.version_relation ? `版本关系：${file.version_relation}` : null,
          file.embargo ? `禁发期：${file.embargo}` : null,
          file.published_date ? `公开日期：${file.published_date}` : null,
          file.identity_confidence && file.identity_confidence !== "none"
            ? `身份可信度：${identityConfidenceLabel(file.identity_confidence)}${file.identity_basis ? " · " + file.identity_basis : ""}`
            : null,
          Array.isArray(file.identity_evidence) && file.identity_evidence.length
            ? `身份核验依据：${file.identity_evidence.slice(0, 3).join("；")}`
            : null,
          file.last_checked_at ? `最后检查：${formatDateTime(file.last_checked_at)}` : null,
        ].filter(Boolean);
        fileRow.append(fileHead, make("ul", { className: "p7-version-file__meta" }, details.map((text) => make("li", { text }))));
        if (file.check_message) fileRow.append(make("p", { className: "p7-muted p7-muted--small", text: file.check_message }));
        const fileActions = make("div", { className: "p7-version-file__actions" });
        const sourceHref = safeHttpUrl(file.source_url || file.pdf_url);
        if (sourceHref) fileActions.append(externalLink(sourceHref, "打开原始来源页面", { className: "btn btn--ghost btn--sm" }));
        if (file.is_verified_pdf && file.is_downloadable && file.direct_access && safeInternalPath(file.preview_path)) {
          fileActions.append(buildPreviewButton({ ...file, check_status: "verified_pdf", direct_access: true }, doi, { primary: true }));
        }
        if (file.is_verified_pdf && file.is_downloadable && file.direct_access && safeInternalPath(file.download_path)) {
          const dl = buildDownloadLink(file, doi);
          if (dl) fileActions.append(dl);
        }
        if (fileActions.childNodes.length) fileRow.append(fileActions);
        fileList.append(fileRow);
      });
      card.append(fileList);
      section.append(card);
    });
    return section;
  }

  function renderAuthorProfiles(data) {
    const profiles = Array.isArray(data.author_profiles) ? data.author_profiles : [];
    if (!profiles.length) return null;
    const section = make("section", { className: "p7-author-profiles", attrs: { "aria-label": "作者公开主页与联系线索" } });
    section.append(make("div", { className: "p7-section-head" }, [
      make("h3", { text: "作者公开主页与联系线索" }),
      make("p", { className: "p7-muted", text: "来自 OpenAlex / ORCID 官方公开记录；PaperFind 不爬取未授权个人页面，也不自动发送邮件。" }),
    ]));
    const grid = make("div", { className: "p7-profile-grid" });
    profiles.forEach((profile) => {
      const links = make("div", { className: "p7-profile-actions" });
      if (safeHttpUrl(profile.homepage_url)) links.append(externalLink(profile.homepage_url, "作者公开主页", { className: "btn btn--outline btn--sm" }));
      if (safeHttpUrl(profile.profile_url)) links.append(externalLink(profile.profile_url, "查看作者资料", { className: "btn btn--ghost btn--sm" }));
      if (profile.orcid) links.append(externalLink(`https://orcid.org/${profile.orcid}`, "ORCID", { className: "btn btn--ghost btn--sm" }));
      grid.append(make("article", { className: "p7-profile-card" }, [
        make("div", { className: "p7-profile-card__head" }, [
          make("strong", { text: profile.author_name || "作者" }),
          tag(profile.verified ? "官方记录已验证" : "待核验", profile.verified ? "ok" : "warn"),
        ]),
        make("p", { className: "p7-muted p7-muted--small", text: [profile.institution, profile.source_name].filter(Boolean).join(" · ") || "机构未标注" }),
        profile.contact_note ? make("p", { className: "p7-muted p7-muted--small", text: profile.contact_note }) : null,
        links,
      ].filter(Boolean)));
    });
    section.append(grid);
    return section;
  }

  function renderResults(data) {
    clear(resultsContent);
    state.activeData = data;

    const pdfs = Array.isArray(data.pdf_sources) ? data.pdf_sources : [];
    const verified = pdfs.filter(isVerified);
    const recommended = verified.find((item) => item.is_recommended) || verified[0] || null;
    const others = pdfs.filter((item) => item !== recommended);

    resultsContent.append(renderResultBar(data), renderPaperCard(data));

    const section = make("section", { className: "fulltext-section", attrs: { "aria-label": "免费全文检索结果" } });
    section.append(renderFulltextHead(verified.length, data));
    const discoverySummary = renderDiscoverySummary(data);
    if (discoverySummary) section.append(discoverySummary);
    const discoveryActions = renderDiscoveryActions(data);
    if (discoveryActions) section.append(discoveryActions);
    const versionGroups = renderVersionGroups(data);
    if (versionGroups) section.append(versionGroups);
    const phase7Versions = renderPhase7Versions(data);
    if (phase7Versions) section.append(phase7Versions);

    if (verified.length > 0 && recommended) {
      section.append(renderPdfHero(recommended, data));
      if (others.length) {
        section.append(make("div", { className: "source-list__heading", text: `其他来源与版本 · ${others.length}` }));
        const list = make("div", { className: "source-list" });
        others.forEach((candidate) => list.append(renderSourceCard(candidate, data)));
        section.append(list);
      }
    } else {
      section.append(renderEmptyFulltext(data, pdfs));
      if (pdfs.length) {
        section.append(make("div", { className: "source-list__heading", text: `已检查的来源 · ${pdfs.length}` }));
        const list = make("div", { className: "source-list" });
        pdfs.forEach((candidate) => list.append(renderSourceCard(candidate, data)));
        section.append(list);
      }
    }

    const accessOptions = renderAccessOptions(data);
    if (accessOptions) section.append(accessOptions);
    if (phase7Versions) {
      const authorProfiles = renderAuthorProfiles(data);
      if (authorProfiles) section.append(authorProfiles);
    }
    const orphanProfiles = phase7Versions ? null : renderAuthorProfiles(data);
    if (orphanProfiles) section.append(orphanProfiles);

    resultsContent.append(section);

    const sourceStatuses = renderSourceStatuses(data);
    if (sourceStatuses) resultsContent.append(sourceStatuses);

    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (warnings.length) {
      resultsContent.append(renderNotes(warnings, verified.length === 0));
    }
  }

  /* ------------------------------------------------------------------ *
   * Multi-mode search (title / keywords / author / PMID)
   * ------------------------------------------------------------------ */

  function modeShortLabel(mode) {
    return (MODE_CONFIG[mode] || MODE_CONFIG.doi).shortLabel;
  }

  function freePdfVariant(status) {
    if (status === "likely") return "ok";
    if (status === "landing_only") return "info";
    return "neutral";
  }

  function renderMultiLoading(query, mode) {
    clear(resultsContent);
    resultsSection.setAttribute("aria-busy", "true");
    const config = MODE_CONFIG[mode] || MODE_CONFIG.title;
    const bar = make("div", { className: "result-bar" }, [
      make("div", { className: "result-bar__left" }, [
        make("span", { className: "result-bar__label", text: `正在按${config.shortLabel}检索` }),
        make("span", { className: "result-bar__doi", text: query }),
      ]),
    ]);
    const stageText = make("span", { text: "正在同时查询 Crossref、OpenAlex 与 NCBI PubMed…" });
    const panel = make("div", { className: "loading-panel" }, [
      make("div", { className: "loading-panel__head" }, [
        make("span", { className: "loading-orbit", attrs: { "aria-hidden": "true" } }),
        make("div", {}, [
          make("h2", { text: `正在检索相关论文` }),
          make("p", {}, [`正在按${config.shortLabel}匹配、合并重复来源并检查开放获取信息 `, make("span", { className: "loading-panel__doi", text: query })]),
        ]),
      ]),
      make("div", { className: "loading-stage" }, [
        make("span", { className: "spinner", attrs: { "aria-hidden": "true" } }),
        stageText,
      ]),
      make("div", { className: "loading-skeleton", attrs: { "aria-hidden": "true" } }, [
        make("div", { className: "skeleton-line skeleton-line--lg" }),
        make("div", { className: "skeleton-line skeleton-line--md" }),
        make("div", { className: "skeleton-line" }),
        make("div", { className: "skeleton-card" }),
      ]),
    ]);
    resultsContent.append(bar, panel);
  }

  function renderMultiError(error, query, mode) {
    clear(resultsContent);
    resultsSection.removeAttribute("aria-busy");
    const isApi = error instanceof ApiError;
    const status = isApi ? error.status : 0;
    const config = MODE_CONFIG[mode] || MODE_CONFIG.title;
    let title = "检索没有完成";
    let message = error && error.message ? error.message : "请稍后重试。";
    let tips = ["请稍后点击“重试”。"];
    let codeLabel = isApi ? `错误代码 ${error.code || "error"}` : "网络连接错误";
    if (status === 400) {
      title = "检索内容需要检查";
      codeLabel = "HTTP 400 · 检索参数错误";
      tips = ["请检查输入内容是否完整", "关键词可用空格或逗号分隔", "PMID 应为 1 到 9 位数字"];
    } else if (status === 429) {
      title = "请求有点频繁";
      codeLabel = "HTTP 429 · 已触发限流";
      tips = ["等待提示的时间后再试", "避免连续快速点击检索按钮"];
    } else if (status >= 500) {
      title = "文献服务暂时不可用";
      codeLabel = `HTTP ${status} · 上游服务异常`;
      tips = ["Crossref、OpenAlex、PubMed 可能正在限流或短暂维护", "稍等几十秒后点击“重试”"];
    } else if (!isApi) {
      title = "网络连接失败";
      codeLabel = "NETWORK ERROR";
      tips = ["确认设备已经联网", "稍后点击“重试”"];
    }
    const panel = make("div", { className: "error-panel", attrs: { role: "alert" } });
    panel.append(
      make("div", { className: "error-panel__code" }, [icon("alert"), codeLabel]),
      make("h2", { text: title }),
      make("p", { text: message })
    );
    if (query) panel.append(make("span", { className: "error-panel__doi", text: `${config.shortLabel}：${query}` }));
    panel.append(make("ul", { className: "error-panel__tips" }, tips.map((tip) => make("li", { text: tip }))));
    const retryButton = make("button", { className: "btn btn--primary", attrs: { type: "button" } }, [icon("refresh"), "重试"]);
    retryButton.addEventListener("click", () => {
      runMultiSearch(state.lastQuery || query, { mode: state.lastSearchMode || mode, page: state.lastPage || 1, pushHistory: true });
    });
    const editButton = make("button", { className: "btn btn--ghost", attrs: { type: "button" } }, [icon("search"), "修改检索内容"]);
    editButton.addEventListener("click", () => {
      input.focus();
      input.select();
      window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    });
    panel.append(make("div", { className: "error-panel__actions" }, [retryButton, editButton]));
    resultsContent.append(panel);
  }

  function renderMultiResultBar(data) {
    const left = make("div", { className: "result-bar__left" }, [
      make("span", { className: "result-bar__label", text: `检索结果 · ${modeShortLabel(data.mode)}` }),
      make("span", { className: "result-bar__doi", text: data.query }),
    ]);
    const edit = make("button", { className: "text-button", attrs: { type: "button" } }, [icon("search"), "重新检索"]);
    edit.addEventListener("click", () => {
      input.focus();
      input.select();
      window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    });
    const right = make("div", { className: "result-bar__right" }, [
      make("span", { className: "result-bar__time" }, [icon("layers"), `共 ${data.total ?? 0} 条`]),
      edit,
    ]);
    return make("div", { className: "result-bar" }, [left, right]);
  }

  function renderMultiCard(item, data) {
    const oa = item.open_access || {};
    const card = make("article", { className: "multi-card", attrs: { "aria-label": `检索结果：${item.title || "论文"}` } });
    const state = item.result_state || "no_free_fulltext";
    const matchLabel = item.match_label || "关键词相关匹配";
    const matchVariant = item.match_type === "exact" ? "ok" : item.match_type === "high" ? "info" : "neutral";
    const badges = make("div", { className: "multi-card__badges" }, [
      tag(matchLabel, matchVariant),
      tag(item.result_state_label || "C · 有论文信息，暂未找到免费全文", resultStateVariant(state)),
      tag(oa.status_label || "开放获取状态未知", oa.is_oa === true ? "ok" : "neutral"),
      tag(item.free_pdf_label || "开放获取状态未知", freePdfVariant(item.free_pdf_status)),
    ]);
    const sources = make("div", { className: "multi-card__sources" });
    (Array.isArray(item.sources) ? item.sources : []).forEach((source) => {
      sources.append(make("span", { className: "source-chip", text: source }));
    });
    const head = make("div", { className: "multi-card__head" }, [badges, sources]);
    const title = make("h3", { className: "multi-card__title", text: item.title || "标题暂缺" });

    const authorNames = Array.isArray(item.authors)
      ? item.authors.map((author) => (typeof author === "string" ? author : author && author.name)).filter(Boolean)
      : [];
    const authors = authorNames.length
      ? make("p", {
          className: "multi-card__authors",
          text:
            authorNames.length > 8
              ? `${authorNames.slice(0, 8).join(" · ")} 等 ${authorNames.length} 位作者`
              : authorNames.join(" · "),
          attrs: { title: authorNames.join(" · ") },
        })
      : null;

    const journalParts = [
      item.journal,
      item.year ? String(item.year) : null,
      item.document_type_label || null,
      item.cited_by_count !== null && item.cited_by_count !== undefined
        ? `被引 ${item.cited_by_count} 次（${item.cited_by_source || "来源未标注"}）`
        : null,
    ].filter(Boolean);
    const meta = make("p", { className: "multi-card__meta", text: journalParts.join(" · ") || "期刊与年份暂缺" });

    const idRow = make("div", { className: "multi-card__ids" });
    if (item.doi) {
      const doiLink = externalLink(`https://doi.org/${item.doi}`, item.doi, { className: "multi-card__id-link" });
      idRow.append(make("span", { className: "multi-card__id-label", text: "DOI" }), doiLink);
    }
    if (item.pmid) {
      const pmidLink = externalLink(item.pubmed_url || `https://pubmed.ncbi.nlm.nih.gov/${item.pmid}/`, `PMID ${item.pmid}`, {
        className: "multi-card__id-link",
      });
      idRow.append(make("span", { className: "multi-card__id-label", text: "PMID" }), pmidLink);
    }
    if (item.arxiv_id) {
      const arxivLink = externalLink(item.arxiv_url || `https://arxiv.org/abs/${item.arxiv_id}`, `arXiv:${item.arxiv_id}`, {
        className: "multi-card__id-link",
      });
      idRow.append(make("span", { className: "multi-card__id-label", text: "arXiv" }), arxivLink);
    }

    const abstractText = typeof item.abstract === "string" ? item.abstract.trim() : "";
    const abstractNode = abstractText
      ? make("p", { className: "multi-card__abstract", text: abstractText, attrs: { title: abstractText } })
      : make("p", { className: "multi-card__abstract multi-card__abstract--empty", text: "摘要暂缺" });

    const extraBadges = [];
    if (item.pdf_verified === true) extraBadges.push(tag("已验证 PDF 可访问", "ok"));
    if (item.is_public_fulltext === true) extraBadges.push(tag("有公开全文版本", "info"));
    if (item.license_category_label) extraBadges.push(tag(item.license_category_label, "neutral"));
    if (item.license_status_label && item.license_status !== "license_confirmed") {
      extraBadges.push(tag(item.license_status_label, item.license_status === "restricted" ? "warn" : "neutral"));
    }
    if (extraBadges.length) badges.append(...extraBadges);

    let pdfMetaNode = null;
    if (item.free_pdf_status === "likely" || item.free_pdf_status === "landing_only" || item.pdf_verified === true) {
      const parts = [];
      if (item.pdf_source) parts.push(`PDF 来源：${item.pdf_source}`);
      if (item.pdf_version_label) parts.push(`版本：${item.pdf_version_label}`);
      if (item.license_status_label) parts.push(`许可证状态：${item.license_status_label}`);
      if (item.license_category_label) parts.push(`许可：${item.license_category_label}`);
      else if (item.license) parts.push(`许可：${shortLicense(item.license)}`);
      if (item.pdf_verified === true) parts.push("真实 PDF 检查：通过");
      else if (item.pdf_check_status) parts.push(`真实 PDF 检查：${item.pdf_check_status}`);
      if (parts.length) {
        pdfMetaNode = make("p", { className: "multi-card__pdf-meta", text: parts.join(" · ") });
      }
    }

    const actions = make("div", { className: "multi-card__actions" });
    if (item.doi) {
      const detailButton = make("button", { className: "btn btn--primary btn--sm", attrs: { type: "button" } }, [
        icon("file"),
        "查看免费全文",
      ]);
      detailButton.addEventListener("click", () => {
        input.value = item.doi;
        setMode("doi", { focus: false });
        runSearch(item.doi, { pushHistory: true });
      });
      actions.append(detailButton);
      actions.append(
        make("button", {
          className: "btn btn--ghost btn--sm js-favorite-btn",
          text: "收藏",
          attrs: { type: "button", "data-favorite-doi": item.doi, title: "加入我的文献" },
        }),
        make("button", {
          className: "btn btn--ghost btn--sm js-check-fulltext",
          text: "检查全文",
          attrs: { type: "button", "data-check-fulltext": item.doi, title: "按需检查开放获取全文" },
        })
      );
    } else {
      const discoverButton = make("button", { className: "btn btn--primary btn--sm", attrs: { type: "button" } }, [
        icon("search"),
        "查找免费全文",
      ]);
      discoverButton.addEventListener("click", () => runIdentityDiscovery(item, card, discoverButton));
      actions.append(
        discoverButton,
        make("span", { className: "multi-card__hint", text: "暂无 DOI：将按标题、作者与年份匹配公开来源并核验 PDF。" })
      );
    }
    if (item.pubmed_url) {
      actions.append(externalLink(item.pubmed_url, "PubMed 记录", { className: "btn btn--ghost btn--sm" }));
    }
    const landing = safeHttpUrl(item.landing_page_url);
    if (landing && landing !== item.pubmed_url && landing !== (item.doi ? `https://doi.org/${item.doi}` : "")) {
      actions.append(externalLink(landing, "来源页面", { className: "btn btn--ghost btn--sm" }));
    }

    card.append(head, title);
    if (authors) card.append(authors);
    card.append(meta);
    if (idRow.childNodes.length) card.append(idRow);
    card.append(abstractNode);
    if (pdfMetaNode) card.append(pdfMetaNode);
    card.append(actions);
    return card;
  }

  function looksLikeDoiQuery(value) {
    return /^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)?10\.\d{4,9}\/\S+/i.test(String(value || "").trim());
  }

  function looksLikeTitleQuery(value) {
    const text = String(value || "").trim();
    return /\s/.test(text) || /[\u3400-\u4dbf\u4e00-\u9fff]{3,}/.test(text);
  }

  function looksLikeArxivQuery(value) {
    return /^(?:arxiv:\s*|https?:\/\/(?:www\.)?arxiv\.org\/(?:abs|pdf)\/)?(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?(?:\.pdf)?$/i.test(
      String(value || "").trim()
    );
  }

  function resultStateVariant(state) {
    if (state === "free_pdf") return "ok";
    if (state === "pdf_unverified" || state === "landing_only") return "info";
    if (state === "source_error") return "fail";
    return "neutral";
  }

  function renderMultiEmpty(query, mode, data) {
    const config = MODE_CONFIG[mode] || MODE_CONFIG.title;
    let advice = {
      title: "请尝试缩短标题、减少词语，或检查拼写和标点。",
      keywords: "多个关键词可以用空格或逗号分隔，建议先减少关键词数量再试。",
      author: "请尝试使用作者姓名全拼，例如 Hongyan Wan。",
      pmid: "请确认 PMID 为 1 到 9 位数字，例如 17520017。",
      arxiv: "请确认 arXiv ID 类似 1706.03762，也可以直接粘贴 arXiv 链接。",
      orcid: "请确认 ORCID 类似 0000-0002-1825-0097。",
      issn: "请确认期刊 ISSN 类似 0020-0255。",
    }[mode] || "请调整检索内容后重试。";
    if (/[\u3400-\u4dbf\u4e00-\u9fff]/.test(query)) {
      advice = "当前主要索引 Crossref、OpenAlex、PubMed 等国际来源，中文文献建议改用 DOI 或英文标题检索；如果仍找不到，可使用论文 DOI 进入详情页后通过科研通求助。";
    }
    const emptyState = data && data.result_state ? String(data.result_state) : "";
    const stateLabel = data && data.result_state_label ? data.result_state_label : "";
    const body = make("div", { className: "empty-fulltext__body" }, [
      make("h3", { text: emptyState === "source_error" ? "数据源暂时请求失败，暂时无法判断" : "没有找到匹配的论文" }),
      make("p", { text: `没有找到与“${query}”匹配的${config.shortLabel}检索结果。${advice}` }),
    ]);
    if (stateLabel) body.append(make("div", { className: "multi-empty__state" }, [tag(stateLabel, resultStateVariant(emptyState))]));
    const actions = make("div", { className: "empty-fulltext__actions" });
    const edit = make("button", { className: "btn btn--primary btn--lg", attrs: { type: "button" } }, [icon("search"), "修改检索内容"]);
    edit.addEventListener("click", () => {
      input.focus();
      input.select();
      window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    });
    actions.append(edit);
    body.append(actions);
    return make("article", { className: "empty-fulltext multi-empty" }, [
      make("div", { className: "empty-fulltext__icon" }, [icon("file")]),
      body,
    ]);
  }

  async function runIdentityDiscovery(item, card, triggerButton) {
    if (!card) return;
    const existing = card.querySelector(".multi-card__discover-panel");
    if (existing) existing.remove();
    if (triggerButton) {
      triggerButton.disabled = true;
      triggerButton.dataset.originalText = triggerButton.textContent || "查找免费全文";
      triggerButton.textContent = "正在匹配并核验…";
    }
    const panel = make("div", { className: "multi-card__discover-panel" });
    panel.append(make("p", { text: "正在按标题、作者与年份匹配公开来源，并真实验证可能的 PDF 链接…" }));
    card.append(panel);

    const authors = Array.isArray(item.authors)
      ? item.authors.map((author) => (typeof author === "string" ? author : author && author.name)).filter(Boolean)
      : [];
    try {
      const response = await fetch("/api/fulltext/discover", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          title: item.title || null,
          authors,
          year: item.year || null,
          journal: item.journal || null,
          doi: item.doi || null,
        }),
      });
      let payload = null;
      try {
        payload = await response.json();
      } catch (error) {
        payload = null;
      }
      if (!response.ok) {
        const message =
          payload && payload.error && payload.error.message
            ? payload.error.message
            : `全文发现请求失败（HTTP ${response.status}）。`;
        throw new Error(message);
      }
      clear(panel);
      const mode = payload.mode || "no_match";
      const heading =
        mode === "doi_full_discovery"
          ? "已匹配 DOI，并完成多来源全文发现"
          : mode === "identity_sources_only"
          ? "已匹配论文，检查来源公开版本"
          : "未找到可确认的匹配论文";
      panel.append(make("h4", { text: heading }));
      const verifiedCount = Number(payload.verified_pdf_count) || 0;
      const candidateCount = Number(payload.candidate_count) || 0;
      panel.append(
        make("p", {
          text: `已验证 PDF：${verifiedCount} 个 · 全文候选：${candidateCount} 个${payload.matched_doi ? ` · 匹配 DOI：${payload.matched_doi}` : ""}`,
        })
      );
      if (payload.matched_doi) {
        const openButton = make("button", { className: "btn btn--primary btn--sm", attrs: { type: "button" } }, [
          icon("file"),
          "打开完整结果页",
        ]);
        openButton.addEventListener("click", () => {
          input.value = payload.matched_doi;
          setMode("doi", { focus: false });
          runSearch(payload.matched_doi, { pushHistory: true });
        });
        panel.append(openButton);
      }
      const candidates = Array.isArray(payload.pdf_sources)
        ? payload.pdf_sources
        : Array.isArray(payload.candidates)
        ? payload.candidates
        : [];
      if (candidates.length) {
        const list = make("ul");
        candidates.slice(0, 6).forEach((candidate) => {
          const source = candidate.source_name || candidate.provider_label || candidate.provider || "公开来源";
          const version = candidate.version_type_label || candidate.version_label || candidate.version || "版本未知";
          const check = candidate.verification_status_label || candidate.check_message || candidate.verification_status || "尚未验证";
          const license = candidate.license_category_label || candidate.license || "许可信息不明确";
          const li = make("li");
          li.append(make("div", { text: `${source} · ${version} · ${check} · ${license}` }));
          const links = make("div", { className: "multi-card__fulltext-meta" });
          const preview = safeInternalPath(candidate.preview_path);
          if (preview) links.append(externalLink(preview, "在线预览", { className: "btn btn--primary btn--sm" }));
          const download = safeInternalPath(candidate.download_path);
          if (download) links.append(externalLink(download, "下载 PDF", { className: "btn btn--ghost btn--sm" }));
          const pdfUrl = safeHttpUrl(candidate.pdf_url || candidate.final_url);
          if (pdfUrl) links.append(externalLink(pdfUrl, "打开 PDF 来源", { className: "btn btn--ghost btn--sm" }));
          const landing = safeHttpUrl(candidate.landing_page_url || candidate.source_url);
          if (landing && landing !== pdfUrl) links.append(externalLink(landing, "来源页面", { className: "btn btn--ghost btn--sm" }));
          if (links.childNodes.length) li.append(links);
          list.append(li);
        });
        panel.append(list);
      }
      if (payload.note) panel.append(make("p", { className: "multi-filter-panel__note", text: payload.note }));
      const warnings = Array.isArray(payload.warnings) ? payload.warnings : [];
      if (warnings.length) panel.append(renderNotes(warnings.slice(0, 4), false));
    } catch (error) {
      clear(panel);
      panel.append(make("p", { text: `全文发现失败：${error && error.message ? error.message : "请稍后重试。"}` }));
    } finally {
      if (triggerButton) {
        triggerButton.disabled = false;
        triggerButton.textContent = triggerButton.dataset.originalText || "查找免费全文";
      }
    }
  }

  function renderMultiFilterPanel(data, filters = {}) {
    const panel = make("form", { className: "multi-filter-panel", attrs: { "aria-label": "筛选与排序" } });
    const head = make("div", { className: "multi-filter-panel__head" }, [
      make("h3", { className: "multi-filter-panel__title", text: "筛选与排序" }),
      make("p", {
        className: "multi-filter-panel__note",
        text: "筛选作用于本次抓取的跨来源候选集；已验证 PDF 筛选会触发真实链接检查。",
      }),
    ]);
    panel.append(head);

    const addField = (key, label, control) => {
      control.setAttribute("data-filter-key", key);
      const field = make("div", { className: "multi-filter-field" }, [
        make("label", { text: label, attrs: { for: control.id } }),
        control,
      ]);
      panel.append(field);
    };
    const textInput = (id, placeholder, value) =>
      make("input", { attrs: { id, type: "text", placeholder, value: value || "", autocomplete: "off" } });
    const numberInput = (id, placeholder, value) =>
      make("input", { attrs: { id, type: "number", min: "1400", max: "2200", placeholder, value: value || "" } });
    const selectInput = (id, options, value) => {
      const select = make("select", { attrs: { id } });
      options.forEach(([optionValue, optionLabel]) => {
        const option = make("option", { text: optionLabel, attrs: { value: optionValue } });
        if (String(value ?? "") === String(optionValue)) option.selected = true;
        select.append(option);
      });
      return select;
    };
    const applied = filters || {};
    addField("year_from", "起始年份", numberInput("multi-filter-year-from", "如 2018", applied.year_from));
    addField("year_to", "结束年份", numberInput("multi-filter-year-to", "如 2025", applied.year_to));
    addField(
      "doc_type",
      "文献类型",
      selectInput(
        "multi-filter-doc-type",
        [
          ["", "全部类型"],
          ["journal", "学术期刊"],
          ["conference", "会议论文"],
          ["preprint", "预印本"],
          ["thesis", "学位论文"],
          ["book", "图书"],
          ["report", "研究报告"],
          ["other", "其他"],
        ],
        applied.doc_type || ""
      )
    );
    addField(
      "language",
      "语言",
      selectInput("multi-filter-language", [["", "全部语言"], ["en", "英文"], ["zh", "中文"]], applied.language || "")
    );
    addField(
      "is_oa",
      "开放获取",
      selectInput(
        "multi-filter-is-oa",
        [["", "全部"], ["true", "仅开放获取"], ["false", "仅非开放获取"]],
        applied.is_oa ?? ""
      )
    );
    addField(
      "has_public_fulltext",
      "公开全文版本",
      selectInput(
        "multi-filter-public-fulltext",
        [["", "全部"], ["true", "仅有公开全文版本"], ["false", "无公开全文版本线索"]],
        applied.has_public_fulltext ?? ""
      )
    );
    addField(
      "has_verified_pdf",
      "已验证 PDF",
      selectInput(
        "multi-filter-verified-pdf",
        [["", "全部"], ["true", "仅已验证可访问 PDF"], ["false", "不含已验证 PDF"]],
        applied.has_verified_pdf ?? ""
      )
    );
    addField(
      "pdf_version",
      "PDF 版本",
      selectInput(
        "multi-filter-pdf-version",
        [
          ["", "全部版本"],
          ["version_of_record", "正式出版版"],
          ["published_pdf", "出版社正式 PDF"],
          ["accepted_manuscript", "作者接收稿"],
          ["preprint", "预印本"],
        ],
        applied.pdf_version || ""
      )
    );
    addField("country", "国家代码", textInput("multi-filter-country", "如 US / CN / DE", applied.country || ""));
    addField("subject", "学科/主题", textInput("multi-filter-subject", "如 machine learning", applied.subject || ""));
    addField(
      "sort",
      "排序方式",
      selectInput(
        "multi-filter-sort",
        [
          ["relevance", "综合相关性"],
          ["year", "最新发表"],
          ["cited_by", "被引次数"],
          ["free_pdf_first", "免费全文优先"],
          ["version_of_record_first", "正式出版版优先"],
        ],
        applied.sort || "relevance"
      )
    );
    const applyButton = make("button", { className: "btn btn--primary btn--sm", attrs: { type: "submit" } }, ["应用筛选"]);
    const resetButton = make("button", { className: "btn btn--ghost btn--sm", attrs: { type: "button" } }, ["重置筛选"]);
    resetButton.addEventListener("click", () => {
      state.multiFilters = {};
      runMultiSearch(data.query, { mode: data.mode, page: 1, pushHistory: true, filters: {} });
    });
    panel.append(make("div", { className: "multi-filter-actions" }, [applyButton, resetButton]));
    panel.addEventListener("submit", (event) => {
      event.preventDefault();
      const next = {};
      panel.querySelectorAll("[data-filter-key]").forEach((node) => {
        const key = node.getAttribute("data-filter-key");
        const value = typeof node.value === "string" ? node.value.trim() : "";
        if (!value) return;
        if (key === "sort" && value === "relevance") return;
        next[key] = value;
      });
      state.multiFilters = next;
      runMultiSearch(data.query, { mode: data.mode, page: 1, pushHistory: true, filters: next });
    });
    return panel;
  }

  function renderMultiPagination(data) {
    const totalPages = Number(data.total_pages) || 1;
    const page = Number(data.page) || 1;
    if (totalPages <= 1) return null;
    const nav = make("nav", { className: "multi-pagination", attrs: { "aria-label": "搜索结果分页" } });
    const prev = make("button", { className: "btn btn--ghost btn--sm", attrs: { type: "button" } }, ["上一页"]);
    prev.disabled = page <= 1;
    prev.addEventListener("click", () => {
      if (page > 1) runMultiSearch(data.query, { mode: data.mode, page: page - 1, pushHistory: true, filters: state.multiFilters });
    });
    const info = make("span", { className: "multi-pagination__info", text: `第 ${page} / ${totalPages} 页 · 当前候选 ${data.total} 条` });
    const next = make("button", { className: "btn btn--primary btn--sm", attrs: { type: "button" } }, ["下一页"]);
    next.disabled = page >= totalPages;
    next.addEventListener("click", () => {
      if (page < totalPages) runMultiSearch(data.query, { mode: data.mode, page: page + 1, pushHistory: true, filters: state.multiFilters });
    });
    nav.append(prev, info, next);
    return nav;
  }

  function renderMultiResults(data) {
    clear(resultsContent);
    resultsSection.removeAttribute("aria-busy");
    state.activeData = null;
    const results = Array.isArray(data.results) ? data.results : [];
    resultsContent.append(renderMultiResultBar(data));
    const appliedFilters = { ...(state.multiFilters || {}), ...(data.filters || {}) };
    resultsContent.append(renderMultiFilterPanel(data, appliedFilters));

    if (!results.length) {
      resultsContent.append(renderMultiEmpty(data.query, data.mode, data));
    } else {
      const summaryText =
        data.coverage_note ||
        `当前候选共 ${data.total} 条，当前显示第 ${data.page} 页。点击“查看免费全文”后，会继续调用 DOI 元数据补全、Unpaywall 查询与 PDF 可靠性检查。`;
      resultsContent.append(
        make("p", {
          className: "multi-summary",
          text: `当前候选结果 ${data.total} 条，当前显示第 ${data.page} 页。${summaryText} 精确标题匹配优先展示，并区分高相似度与关键词相关结果。`,
        })
      );
      const totals = data.source_totals && typeof data.source_totals === "object" ? data.source_totals : {};
      const totalEntries = Object.entries(totals);
      if (totalEntries.length) {
        const chips = make("div", { className: "multi-source-totals", attrs: { "aria-label": "各来源上游总数" } });
        totalEntries.forEach(([source, total]) => {
          const label = total === null || total === undefined ? `${source}：未返回总数` : `${source}：上游约 ${Number(total).toLocaleString()} 条`;
          chips.append(make("span", { className: "multi-source-total-chip", text: label }));
        });
        resultsContent.append(chips);
      }
      const list = make("div", { className: "multi-list" });
      results.forEach((item) => list.append(renderMultiCard(item, data)));
      resultsContent.append(list);
      const pagination = renderMultiPagination(data);
      if (pagination) resultsContent.append(pagination);
    }

    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (warnings.length) resultsContent.append(renderNotes(warnings, false));
  }

  /* ------------------------------------------------------------------ *
   * Preview modal
   * ------------------------------------------------------------------ */

  function hideModalLoading() {
    if (pdfModalLoading) pdfModalLoading.hidden = true;
    if (state.modalLoadTimer) {
      window.clearTimeout(state.modalLoadTimer);
      state.modalLoadTimer = null;
    }
  }

  function openPreview(candidate, doi, trigger) {
    const preview = safeInternalPath(candidate.preview_path);
    const download = safeInternalPath(candidate.download_path);
    if (!pdfModal || !preview) return;

    closePreview({ restoreFocus: false });
    state.modalTrigger = trigger || document.activeElement;
    state.activeData = state.activeData || null;

    if (pdfModalTitle) {
      pdfModalTitle.textContent = state.activeData?.metadata?.title || "PDF 在线预览";
    }
    if (pdfModalSource) {
      const parts = [
        candidate.provider_label || "开放获取来源",
        candidate.host_name,
        candidate.version_label,
      ].filter(Boolean);
      pdfModalSource.textContent = parts.join(" · ");
    }
    if (pdfModalNewTab) pdfModalNewTab.href = preview;
    if (pdfModalDownload) {
      pdfModalDownload.href = download ? appendDoiParam(download, doi) : "#";
      pdfModalDownload.target = "_blank";
      pdfModalDownload.rel = "noopener";
    }
    if (pdfModalLoading) pdfModalLoading.hidden = false;

    pdfModal.hidden = false;
    pdfModal.setAttribute("aria-hidden", "false");
    document.body.classList.add("modal-open");

    const absolutePreview = new URL(preview, window.location.href).href;
    state.previewTarget = absolutePreview;
    if (pdfFrame) pdfFrame.src = absolutePreview;

    state.modalLoadTimer = window.setTimeout(() => {
      hideModalLoading();
    }, 3500);

    if (pdfModalClose) {
      window.setTimeout(() => pdfModalClose.focus(), 30);
    }
  }

  function closePreview(options = {}) {
    if (!pdfModal || pdfModal.hidden) return;
    hideModalLoading();
    state.previewTarget = "";
    pdfModal.hidden = true;
    pdfModal.setAttribute("aria-hidden", "true");
    document.body.classList.remove("modal-open");
    if (pdfFrame) pdfFrame.src = "about:blank";

    const trigger = state.modalTrigger;
    state.modalTrigger = null;
    if (options.restoreFocus !== false && trigger && typeof trigger.focus === "function") {
      trigger.focus();
    }
  }

  if (pdfFrame) {
    pdfFrame.addEventListener("load", () => {
      if (!pdfModal || pdfModal.hidden) return;
      if (state.previewTarget && pdfFrame.src === state.previewTarget) {
        hideModalLoading();
      }
    });
  }
  if (pdfModalClose) {
    pdfModalClose.addEventListener("click", () => closePreview());
  }
  if (pdfModal) {
    pdfModal.addEventListener("click", (event) => {
      const target = event.target;
      if (target instanceof Element && target.hasAttribute("data-modal-close")) {
        closePreview();
      }
    });
    pdfModal.addEventListener("keydown", (event) => {
      if (event.key !== "Tab" || pdfModal.hidden) return;
      const focusable = Array.from(
        pdfModal.querySelectorAll('a[href]:not([href="#"]), button:not([disabled]), iframe')
      ).filter((node) => node.offsetParent !== null || node.tagName === "IFRAME");
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
  }

  /* ------------------------------------------------------------------ *
   * Search flow
   * ------------------------------------------------------------------ */

  async function runSearch(rawDoi, options = {}) {
    const doi = typeof rawDoi === "string" ? rawDoi.trim() : "";
    clearInlineError();
    closePreview({ restoreFocus: false });

    if (!doi) {
      showInlineError("请输入 DOI，例如 10.1016/j.ins.2021.06.071。");
      input.focus();
      return;
    }

    if (state.controller) {
      state.controller.abort();
      state.controller = null;
    }
    stopStageTimer();

    const controller = new AbortController();
    state.controller = controller;
    state.lastDoi = doi;
    setLoadingState(true);
    renderLoading(doi);
    resultsSection.hidden = false;
    scrollToTop();

    try {
      const response = await fetch(`/api/search?doi=${encodeURIComponent(doi)}`, {
        method: "GET",
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });

      let payload = null;
      try {
        payload = await response.json();
      } catch (error) {
        payload = null;
      }

      if (!response.ok) {
        const message =
          payload && payload.error && payload.error.message
            ? payload.error.message
            : `检索失败（HTTP ${response.status}），请稍后重试。`;
        const code = payload && payload.error && payload.error.code ? payload.error.code : "http_error";
        throw new ApiError(response.status, code, message);
      }

      if (!payload || !payload.metadata) {
        throw new ApiError(502, "bad_response", "服务返回的数据不完整，请稍后重试。");
      }
      if (state.controller !== controller) return;

      state.lastDoi = payload.query_doi || doi;
      renderResults(payload);

      if (options.pushHistory) {
        const nextUrl = `${window.location.pathname}?doi=${encodeURIComponent(state.lastDoi)}`;
        if (`${window.location.pathname}${window.location.search}` !== nextUrl) {
          window.history.pushState({ doi: state.lastDoi }, "", nextUrl);
        }
      }
    } catch (error) {
      if (error && error.name === "AbortError") return;
      if (state.controller !== controller) return;
      if (error instanceof ApiError) {
        renderError(error, doi);
      } else {
        renderError(
          new ApiError(0, "network_error", "无法连接到 PaperFind 检索服务，请检查网络连接后重试。"),
          doi
        );
      }
    } finally {
      if (state.controller === controller) {
        state.controller = null;
        stopStageTimer();
        setLoadingState(false);
        resultsSection.removeAttribute("aria-busy");
      }
    }
  }

  async function runMultiSearch(rawQuery, options = {}) {
    const mode = MODE_CONFIG[options.mode] && options.mode !== "doi" ? options.mode : state.mode !== "doi" ? state.mode : "title";
    const query = typeof rawQuery === "string" ? rawQuery.trim() : "";
    const page = Math.max(1, Number(options.page) || 1);
    const filters =
      options.filters !== undefined
        ? { ...options.filters }
        : options.preserveFilters || page > 1
        ? { ...(state.multiFilters || {}) }
        : {};
    clearInlineError();
    closePreview({ restoreFocus: false });

    if (!query) {
      showInlineError(`请输入${(MODE_CONFIG[mode] || MODE_CONFIG.title).label}。`);
      input.focus();
      return;
    }
    if (mode === "pmid" && !/^\d{1,9}$/.test(query)) {
      showInlineError("PMID 应为 1 到 9 位数字，例如 17520017。");
      input.focus();
      return;
    }

    if (state.controller) {
      state.controller.abort();
      state.controller = null;
    }
    stopStageTimer();

    const controller = new AbortController();
    state.controller = controller;
    state.lastQuery = query;
    state.lastSearchMode = mode;
    state.lastPage = page;
    state.multiFilters = filters;
    setLoadingState(true);
    renderMultiLoading(query, mode);
    resultsSection.hidden = false;
    scrollToTop();

    try {
      const params = new URLSearchParams({
        mode,
        q: query,
        page: String(page),
        page_size: "10",
      });
      Object.entries(filters || {}).forEach(([key, value]) => {
        if (value === null || value === undefined) return;
        const text = String(value).trim();
        if (!text) return;
        params.set(key, text);
      });
      const response = await fetch(`/api/search/multi?${params.toString()}`, {
        method: "GET",
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });

      let payload = null;
      try {
        payload = await response.json();
      } catch (error) {
        payload = null;
      }

      if (!response.ok) {
        const message =
          payload && payload.error && payload.error.message
            ? payload.error.message
            : `检索失败（HTTP ${response.status}），请稍后重试。`;
        const code = payload && payload.error && payload.error.code ? payload.error.code : "http_error";
        throw new ApiError(response.status, code, message);
      }
      if (!payload || !Array.isArray(payload.results)) {
        throw new ApiError(502, "bad_response", "服务返回的数据不完整，请稍后重试。");
      }
      if (state.controller !== controller) return;

      renderMultiResults(payload);

      if (options.pushHistory) {
        const historyParams = new URLSearchParams({ mode: payload.mode, q: payload.query });
        if (payload.page > 1) historyParams.set("page", String(payload.page));
        const nextUrl = `${window.location.pathname}?${historyParams.toString()}`;
        if (`${window.location.pathname}${window.location.search}` !== nextUrl) {
          window.history.pushState({ mode: payload.mode, q: payload.query, page: payload.page }, "", nextUrl);
        }
      }
    } catch (error) {
      if (error && error.name === "AbortError") return;
      if (state.controller !== controller) return;
      if (error instanceof ApiError) {
        renderMultiError(error, query, mode);
      } else {
        renderMultiError(new ApiError(0, "network_error", "无法连接到 PaperFind 检索服务，请检查网络连接后重试。"), query, mode);
      }
    } finally {
      if (state.controller === controller) {
        state.controller = null;
        stopStageTimer();
        setLoadingState(false);
        resultsSection.removeAttribute("aria-busy");
      }
    }
  }

  function resetToHome() {
    if (state.controller) {
      state.controller.abort();
      state.controller = null;
    }
    stopStageTimer();
    setMode("doi", { focus: false });
    setLoadingState(false);
    closePreview({ restoreFocus: false });
    clear(resultsContent);
    resultsSection.hidden = true;
    resultsSection.removeAttribute("aria-busy");
    state.activeData = null;
    state.lastDoi = "";
    state.lastQuery = "";
    state.lastPage = 1;
  }

  function syncFromLocation() {
    const params = new URLSearchParams(window.location.search);
    const doi = params.get("doi");
    if (doi && doi.trim()) {
      setMode("doi", { focus: false });
      input.value = doi.trim();
      runSearch(doi, { pushHistory: false });
      return;
    }
    const mode = params.get("mode");
    const q = params.get("q");
    if (mode && MODE_CONFIG[mode] && mode !== "doi" && q && q.trim()) {
      setMode(mode, { focus: false });
      input.value = q.trim();
      const rawPage = Number(params.get("page") || "1");
      runMultiSearch(q, { mode, page: Number.isFinite(rawPage) && rawPage > 0 ? rawPage : 1, pushHistory: false });
      return;
    }
    resetToHome();
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    clearInlineError();
    const query = input.value.trim();
    if (!query) {
      const config = MODE_CONFIG[state.mode] || MODE_CONFIG.doi;
      showInlineError(`请输入${config.label}，例如 ${config.placeholder}。`);
      input.focus();
      return;
    }
    if (state.mode !== "doi" && looksLikeDoiQuery(query)) {
      setMode("doi", { focus: false });
      runSearch(query, { pushHistory: true });
      return;
    }
    if (state.mode === "doi" && looksLikeArxivQuery(query)) {
      setMode("arxiv", { focus: false });
      runMultiSearch(query, { mode: "arxiv", page: 1, pushHistory: true });
      return;
    }
    if (state.mode === "doi" && !looksLikeDoiQuery(query) && looksLikeTitleQuery(query)) {
      // Many users paste a paper title into the default search box. Route it
      // to title search automatically instead of showing a confusing DOI error.
      setMode("title", { focus: false });
      runMultiSearch(query, { mode: "title", page: 1, pushHistory: true });
      return;
    }
    if (state.mode === "doi") {
      runSearch(query, { pushHistory: true });
    } else {
      runMultiSearch(query, { mode: state.mode, page: 1, pushHistory: true });
    }
  });

  input.addEventListener("input", () => {
    clearInlineError();
  });

  modeButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const mode = button.getAttribute("data-mode") || "doi";
      clearInlineError();
      setMode(mode, { focus: true });
    });
  });

  document.querySelectorAll(".sample-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const doi = chip.getAttribute("data-doi");
      if (!doi) return;
      setMode("doi", { focus: false });
      input.value = doi;
      runSearch(doi, { pushHistory: true });
    });
  });

  window.addEventListener("popstate", syncFromLocation);

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && pdfModal && !pdfModal.hidden) {
      closePreview();
      return;
    }
    if (event.key === "/" && (!pdfModal || pdfModal.hidden)) {
      const active = document.activeElement;
      const tagName = active && active.tagName ? active.tagName.toLowerCase() : "";
      if (tagName === "input" || tagName === "textarea" || (active && active.isContentEditable)) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      event.preventDefault();
      input.focus();
      input.select();
    }
  });

  setMode("doi", { focus: false });
  syncFromLocation();
})();