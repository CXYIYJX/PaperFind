(() => {
  "use strict";

  const app = document.getElementById("author-detail-app");
  const loadingBox = document.getElementById("author-detail-loading");
  const errorBox = document.getElementById("author-detail-error");
  const root = document.getElementById("author-detail-root");
  if (!app || !root) return;
  const authorId = (app.dataset.authorId || "").trim();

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

  function profileLinkFor(coauthor) {
    if (coauthor.openalex_id) return `/authors/${encodeURIComponent(coauthor.openalex_id)}`;
    if (coauthor.orcid) return `/authors/${encodeURIComponent(coauthor.orcid)}`;
    return "";
  }

  function renderExternalLinks(data) {
    const row = el("div", { className: "author-card__ids" });
    if (data.openalex_id) {
      row.append(el("span", { text: `OpenAlex ID：${data.openalex_id}` }));
      const oaUrl = safeHttpUrl(data.profile_url || `https://openalex.org/${encodeURIComponent(data.openalex_id)}`);
      if (oaUrl) row.append(el("a", { href: oaUrl, target: "_blank", rel: "noopener noreferrer", text: "OpenAlex 主页 ↗" }));
    }
    if (data.orcid) {
      const orcidUrl = safeHttpUrl(data.orcid_url || `https://orcid.org/${encodeURIComponent(data.orcid)}`);
      row.append(el("span", { text: `ORCID：${data.orcid}` }));
      if (orcidUrl) row.append(el("a", { href: orcidUrl, target: "_blank", rel: "noopener noreferrer", text: "ORCID 公开主页 ↗" }));
    }
    const homepage = safeHttpUrl(data.homepage_url);
    if (homepage) row.append(el("a", { href: homepage, target: "_blank", rel: "noopener noreferrer", text: "作者公开主页 ↗" }));
    return row;
  }

  function renderStat(value, label) {
    const hasValue = value !== null && value !== undefined;
    return el("div", { className: "stat-card" }, [
      el("div", { className: "stat-card__num", text: hasValue ? String(value) : "暂无数据" }),
      el("div", { className: "stat-card__label", text: label }),
    ]);
  }

  function renderWorks(data) {
    const works = Array.isArray(data.works) ? data.works : [];
    const section = el("div", { className: "p3-section" });
    const total = Number(data.works_total || works.length || 0);
    section.append(
      el("div", { className: "p3-section__head" }, [
        el("h2", { className: "p3-section__title", text: `发表论文（展示 ${works.length} 篇 / 共 ${total} 篇）` }),
        el("span", { className: "p3-section__hint", text: "按被引次数排序；被引数据来源为 OpenAlex" }),
      ])
    );
    if (!works.length) {
      section.append(el("div", { className: "p3-empty" }, [
        el("h3", { text: "暂无公开论文数据" }),
        el("p", { text: "当前来源没有返回该作者的论文列表；缺失数据不会用虚假记录填充。" }),
      ]));
      return section;
    }
    const list = el("div", { className: "work-list" });
    works.forEach((work) => {
      const item = el("article", { className: "work-item" });
      const title = work.doi
        ? el("a", { href: `/?doi=${encodeURIComponent(work.doi)}`, text: work.title || "标题暂缺", style: "color:inherit;text-decoration:none;" })
        : (work.title || "标题暂缺");
      item.append(el("h3", { className: "work-item__title" }, [title]));
      const authors = Array.isArray(work.authors) ? work.authors.filter(Boolean) : [];
      const metaParts = [];
      if (work.journal) metaParts.push(work.journal);
      if (work.year) metaParts.push(String(work.year));
      if (work.document_type_label) metaParts.push(work.document_type_label);
      if (authors.length) metaParts.push(authors.length > 6 ? `${authors.slice(0, 6).join(" · ")} 等` : authors.join(" · "));
      item.append(el("p", { className: "work-item__meta", text: metaParts.join(" · ") || "期刊/年份信息暂缺" }));
      const badgeRow = el("div", { className: "p3-tag-row" });
      if (work.is_oa === true) badgeRow.append(tag("开放获取", "ok"));
      else if (work.is_oa === false) badgeRow.append(tag("非开放获取", "muted"));
      if (work.cited_by_count !== null && work.cited_by_count !== undefined) {
        badgeRow.append(tag(`被引 ${work.cited_by_count} 次（${work.cited_by_source || "OpenAlex"}）`));
      }
      if (work.doi) badgeRow.append(tag(`DOI: ${work.doi}`, "muted"));
      if (badgeRow.childNodes.length) item.append(badgeRow);
      const actions = el("div", { className: "work-item__actions" });
      if (work.doi) {
        actions.append(el("a", { href: `/?doi=${encodeURIComponent(work.doi)}`, text: "查看论文与免费全文 →" }));
        actions.append(el("a", { href: `/citations?doi=${encodeURIComponent(work.doi)}`, text: "引文网络 →" }));
        actions.append(el("button", {
          type: "button",
          className: "btn btn--ghost btn--sm js-favorite-btn",
          "data-favorite-doi": work.doi,
          text: "收藏",
        }));
        actions.append(el("button", {
          type: "button",
          className: "btn btn--ghost btn--sm js-check-fulltext",
          "data-check-fulltext": work.doi,
          text: "检查全文",
        }));
      }
      const ext = safeHttpUrl(work.url);
      if (ext) actions.append(el("a", { href: ext, target: "_blank", rel: "noopener noreferrer", text: "OpenAlex 记录 ↗" }));
      if (actions.childNodes.length) item.append(actions);
      list.append(item);
    });
    section.append(list);
    return section;
  }

  function renderCoauthors(data) {
    const coauthors = Array.isArray(data.coauthors) ? data.coauthors : [];
    const section = el("div", { className: "p3-section" });
    section.append(
      el("div", { className: "p3-section__head" }, [
        el("h2", { className: "p3-section__title", text: `共同作者（${coauthors.length} 位）` }),
      ]),
      el("p", { className: "p3-note", text: data.coauthors_coverage_note || "共同作者基于公开论文作者列表聚合。" })
    );
    if (!coauthors.length) {
      section.append(el("p", { className: "p3-note", text: "暂无共同作者数据。" }));
      return section;
    }
    const grid = el("div", { className: "coauthor-grid" });
    coauthors.forEach((co) => {
      const href = profileLinkFor(co);
      const name = href
        ? el("a", { href, text: co.name || "姓名暂缺" })
        : (co.name || "姓名暂缺");
      const metaParts = [];
      if (co.works_together) metaParts.push(`合作 ${co.works_together} 篇（当前样本）`);
      const institutions = Array.isArray(co.institutions) ? co.institutions.filter(Boolean) : [];
      if (institutions.length) metaParts.push(institutions.slice(0, 2).join("；"));
      if (co.orcid) metaParts.push(`ORCID：${co.orcid}`);
      grid.append(
        el("div", { className: "coauthor-card" }, [
          el("h3", { className: "coauthor-card__name" }, [name]),
          el("p", { className: "coauthor-card__meta", text: metaParts.join(" · ") || "暂无机构与统计信息" }),
        ])
      );
    });
    section.append(grid);
    return section;
  }

  function renderSourceDetails(data) {
    const details = el("details", { className: "p3-source-details" });
    details.append(el("summary", { text: "数据来源、更新时间与接口状态" }));
    const statusList = el("div", { className: "p3-status-list" });
    (data.source_statuses || []).forEach((item) => {
      const variant = statusVariant(item.status);
      const extras = [];
      if (item.fetched !== null && item.fetched !== undefined) extras.push(`抓取 ${item.fetched} 条`);
      if (item.duration_ms !== null && item.duration_ms !== undefined) extras.push(`${item.duration_ms} ms`);
      statusList.append(
        el("span", { className: "p3-status-item", title: item.message || "" }, [
          el("span", { className: `p3-status-dot p3-status-dot--${variant === "err" ? "error" : variant}` }),
          el("span", { text: `${item.source} · ${statusLabel(item.status)}${extras.length ? `（${extras.join(" / ")}）` : ""}` }),
        ])
      );
    });
    const notes = [];
    notes.push(`数据来源：${(data.data_sources || []).length ? data.data_sources.join("、") : "暂无数据"}`);
    notes.push(`检索时间：${formatDateTime(data.retrieved_at)}`);
    notes.push(`数据更新时间：${formatDateTime(data.updated_at)}`);
    (data.warnings || []).forEach((w) => notes.push(`提示：${w}`));
    details.append(statusList, el("p", { className: "cite-source-note", text: notes.join(" · ") }));
    return details;
  }

  function render(data) {
    clear(root);
    const profile = el("div", { className: "p3-panel author-profile" });

    const badges = el("div", { className: "p3-tag-row" });
    (data.data_sources || []).forEach((source) => badges.append(tag(`数据来源 · ${source}`, "ok")));
    if (data.openalex_id) badges.append(tag(`OpenAlex 作者 ${data.openalex_id}`, "ok"));
    if (data.orcid) badges.append(tag(`ORCID ${data.orcid}`, "ok"));
    if (!data.openalex_id) badges.append(tag("仅 ORCID 公共记录", "warn"));

    profile.append(
      el("div", { className: "author-profile__head" }, [
        el("div", {}, [
          el("h2", { className: "author-profile__name", text: data.name || "姓名暂缺" }),
          renderExternalLinks(data),
        ]),
        badges,
      ])
    );

    if (data.same_name_warning) {
      profile.append(el("div", { className: "p3-banner p3-banner--same" }, [el("p", { text: data.same_name_warning })]));
    }
    if (data.biography) {
      profile.append(el("p", { className: "author-profile__bio", text: data.biography }));
    } else {
      profile.append(el("p", { className: "p3-note", text: "个人简介：暂无公开简介。" }));
    }

    const stats = el("div", { className: "author-stats" }, [
      renderStat(data.works_count, "论文总数（OpenAlex 作者记录）"),
      renderStat(
        data.cited_by_count,
        data.cited_by_source ? `被引次数（${data.cited_by_source} 口径）` : "被引次数（来源未标注）"
      ),
      renderStat(data.h_index, "h-index（OpenAlex）"),
      renderStat(data.i10_index, "i10-index（OpenAlex）"),
    ]);
    profile.append(stats);

    const institutions = Array.isArray(data.institutions) ? data.institutions.filter(Boolean) : [];
    const affiliations = Array.isArray(data.affiliations) ? data.affiliations : [];
    const topics = Array.isArray(data.topics) ? data.topics.filter(Boolean) : [];
    const keywords = Array.isArray(data.keywords) ? data.keywords.filter(Boolean) : [];

    const infoPanel = el("div", { className: "p3-panel" });
    infoPanel.append(el("h2", { className: "p3-panel__title", text: "机构与研究领域" }));
    const instTags = el("div", { className: "p3-chip-list" });
    if (institutions.length) institutions.forEach((inst) => instTags.append(tag(inst)));
    else if (affiliations.length) affiliations.forEach((aff) => instTags.append(tag(aff.name || "机构暂缺")));
    else instTags.append(tag("暂无机构数据", "muted"));
    infoPanel.append(el("div", { className: "p3-section" }, [el("h3", { className: "p3-section__title", text: "所属机构" }), instTags]));

    const topicTags = el("div", { className: "p3-chip-list" });
    if (topics.length) topics.forEach((topic) => topicTags.append(tag(topic)));
    else topicTags.append(tag("暂无研究领域数据", "muted"));
    infoPanel.append(el("div", { className: "p3-section" }, [el("h3", { className: "p3-section__title", text: "研究领域（OpenAlex Topics）" }), topicTags]));

    if (keywords.length) {
      const kwTags = el("div", { className: "p3-chip-list" });
      keywords.forEach((kw) => kwTags.append(tag(kw, "muted")));
      infoPanel.append(el("div", { className: "p3-section" }, [el("h3", { className: "p3-section__title", text: "作者关键词" }), kwTags]));
    }

    const worksSection = renderWorks(data);
    const coauthorSection = renderCoauthors(data);
    root.append(profile, infoPanel, el("div", { className: "p3-panel" }, [worksSection, coauthorSection]), el("div", { className: "p3-panel" }, [renderSourceDetails(data)]));
    root.hidden = false;
  }

  async function load() {
    if (!authorId) {
      showError("缺少作者标识符，请从作者检索页重新进入。");
      if (loadingBox) loadingBox.hidden = true;
      return;
    }
    showError("");
    if (loadingBox) loadingBox.hidden = false;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 45000);
    try {
      const response = await fetch(`/api/authors/${encodeURIComponent(authorId)}`, {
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
        const message = data?.error?.message || `作者详情暂时不可用（HTTP ${response.status}）。`;
        throw new Error(message);
      }
      render(data);
    } catch (error) {
      if (error && error.name === "AbortError") {
        showError("作者详情请求超时，请稍后重试。");
      } else {
        showError(error?.message || "作者详情请求失败，请检查网络后重试。");
      }
    } finally {
      window.clearTimeout(timeout);
      if (loadingBox) loadingBox.hidden = true;
    }
  }

  load();
})();