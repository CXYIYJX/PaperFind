(() => {
  "use strict";

  const app = document.getElementById("admin-app");
  if (!app) return;

  const main = document.getElementById("admin-main");
  const section = app.dataset.section || "overview";
  const state = { me: null, permissions: new Set() };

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
  function fmtDate(value) {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN", { hour12: false });
  }
  function badge(text, variant = "") { return el("span", { className: `p6-badge${variant ? ` p6-badge--${variant}` : ""}`, text }); }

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
      const message = data?.error?.message || `请求失败（HTTP ${response.status}）`;
      const err = new Error(message);
      err.status = response.status;
      throw err;
    }
    return data;
  }

  function panel(title, description, body) {
    return el("section", { className: "p6-card" }, [
      el("h2", { style: "margin:0 0 4px;font-size:20px;color:#17231f", text: title }),
      description ? el("p", { className: "p4-panel__desc", text: description }) : null,
      body,
    ]);
  }

  function notice(message, ok = true) {
    const box = el("div", { className: ok ? "p6-success" : "p6-error", text: message });
    box.setAttribute("role", ok ? "status" : "alert");
    return box;
  }

  async function loadMe() {
    const data = await api("/api/auth/me");
    if (!data.authenticated || !data.user) {
      window.location.href = `/login?next=${encodeURIComponent(window.location.pathname)}`;
      throw new Error("未登录");
    }
    state.me = data.user;
    state.permissions = new Set(data.user.permissions || []);
    return data.user;
  }

  async function renderOverview() {
    clear(main);
    const data = await api("/api/admin/overview");
    const users = data.users || {};
    const stats = [
      ["用户总数", users.total ?? 0],
      ["启用用户", users.active ?? 0],
      ["管理员", users.roles?.admin ?? 0],
      ["超级管理员", users.roles?.super_admin ?? 0],
      ["有效邀请码", data.invitations?.active ?? 0],
      ["论文元数据", data.papers?.total ?? 0],
      ["私人 PDF", data.storage?.private_pdf_count ?? 0],
      ["私人存储", `${Math.round((data.storage?.private_pdf_bytes || 0) / 1024)} KB`],
      ["共享文献（通过）", `${data.shared_library?.approved ?? 0} / ${data.shared_library?.total ?? 0}`],
      ["待审核申请", data.shared_library?.pending_requests ?? 0],
      ["待处理举报", data.shared_library?.open_reports ?? 0],
      ["共享收藏", data.shared_library?.favorites ?? 0],
    ];
    const grid = el("div", { className: "p6-grid p6-grid--3" }, stats.map(([label, value]) =>
      el("div", { className: "p6-card" }, [
        el("div", { style: "font-size:26px;font-weight:700;color:#123c34", text: String(value) }),
        el("div", { className: "p6-muted", text: label }),
      ])
    ));
    const children = [
      panel("系统概览", "统计来自真实数据库记录；不展示其他用户的私人笔记或私人 PDF 内容。", grid),
    ];
    if (data.system) {
      const sys = data.system;
      children.push(panel("运行状态（超级管理员可见）", "不包含任何密码、Cookie 或访问令牌。", el("div", { className: "p6-grid p6-grid--2" }, [
        el("div", {}, [
          el("p", { className: "p6-muted", text: "数据库" }),
          el("p", { text: `${sys.database?.dialect || "—"} · connected=${sys.database?.connected} · 迁移 ${sys.database?.migration_revision || "—"}` }),
        ]),
        el("div", {}, [
          el("p", { className: "p6-muted", text: "Redis 缓存" }),
          el("p", { text: `${sys.redis?.backend || "—"} · connected=${sys.redis?.connected} · errors=${sys.redis?.errors ?? 0}` }),
        ]),
        el("div", {}, [
          el("p", { className: "p6-muted", text: "全文提取 Worker" }),
          el("p", { text: `running=${sys.fulltext_worker?.running} · processed=${sys.fulltext_worker?.processed_in_process ?? 0}` }),
        ]),
        el("div", {}, [
          el("p", { className: "p6-muted", text: "AI 模式" }),
          el("p", { text: `${sys.ai?.mode || "—"} · configured=${sys.ai?.configured}` }),
        ]),
      ])));
    }
    if (state.permissions.has("admin:system:settings")) {
      const settings = (await api("/api/admin/settings")).settings || {};
      const noticeInput = el("textarea", { className: "p6-textarea", maxlength: 500, placeholder: "站点公告（可选，最多 500 字）", value: settings.site_notice || "", id: "setting-site-notice" });
      const checks = [
        ["shared_library_enabled", "启用共享文献库"],
        ["shared_upload_enabled", "允许提交共享申请"],
        ["shared_download_enabled", "允许下载已批准的共享文献"],
      ].map(([key, label]) => {
        const input = el("input", { type: "checkbox", id: `setting-${key}`, checked: Boolean(settings[key]) });
        return el("label", { className: "p6-inline" }, [input, el("span", { text: label })]);
      });
      const msg = el("div");
      const form = el("form", { className: "p6-form" }, [
        el("label", { className: "p4-field", text: "站点公告" }), noticeInput,
        el("div", { className: "p6-actions" }, checks),
        el("div", { className: "p6-actions" }, [el("button", { type: "submit", className: "p6-btn", text: "保存系统设置" })]),
        msg,
      ]);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        clear(msg);
        const body = {
          site_notice: noticeInput.value.trim(),
          shared_library_enabled: document.getElementById("setting-shared_library_enabled").checked,
          shared_upload_enabled: document.getElementById("setting-shared_upload_enabled").checked,
          shared_download_enabled: document.getElementById("setting-shared_download_enabled").checked,
        };
        try {
          await api("/api/admin/settings", { method: "PATCH", body });
          msg.append(notice("系统设置已保存"));
        } catch (error) {
          msg.append(notice(error.message || "保存失败", false));
        }
      });
      children.push(panel("系统级设置", "仅超级管理员可以修改；所有变更写入管理员操作日志。", form));
    }
    main.append(...children);
  }

  async function renderUsers() {
    clear(main);
    const params = new URLSearchParams();
    const qInput = el("input", { className: "p6-input", placeholder: "搜索用户名 / 邮箱 / 昵称", maxlength: 120 });
    const roleSelect = el("select", { className: "p6-select" }, [
      el("option", { value: "", text: "全部角色" }),
      el("option", { value: "user", text: "普通用户" }),
      el("option", { value: "admin", text: "管理员" }),
      el("option", { value: "super_admin", text: "超级管理员" }),
    ]);
    const statusSelect = el("select", { className: "p6-select" }, [
      el("option", { value: "", text: "全部状态" }),
      el("option", { value: "active", text: "已启用" }),
      el("option", { value: "disabled", text: "已禁用" }),
    ]);
    const listBox = el("div");
    const messageBox = el("div");
    const filters = el("form", { className: "p6-search-row" }, [qInput, roleSelect, statusSelect, el("button", { type: "submit", className: "p6-btn", text: "查询" })]);
    filters.addEventListener("submit", (event) => { event.preventDefault(); load(); });

    function targetActions(user) {
      const isSuperViewer = state.me.role === "super_admin";
      const actions = el("div", { className: "p6-actions" });
      if (user.role === "super_admin") {
        actions.append(badge("受保护，不可修改", "warn"));
        return actions;
      }
      const canToggle = user.role === "user" || isSuperViewer;
      if (canToggle) {
        const toggle = el("button", { type: "button", className: `p6-btn p6-btn--sm ${user.is_active ? "p6-btn--danger" : ""}`, text: user.is_active ? "禁用" : "启用" });
        toggle.addEventListener("click", async () => {
          clear(messageBox);
          try {
            await api(`/api/admin/users/${user.id}/status`, { method: "PATCH", body: { is_active: !user.is_active } });
            messageBox.append(notice(`已${user.is_active ? "禁用" : "启用"}用户 ${user.username || user.email}`));
            await load();
          } catch (error) { messageBox.append(notice(error.message, false)); }
        });
        actions.append(toggle);
      }
      if (isSuperViewer) {
        const select = el("select", { className: "p6-select", style: "width:auto;min-height:30px;padding:4px 8px" }, [
          el("option", { value: "user", text: "普通用户" }),
          el("option", { value: "admin", text: "管理员" }),
        ]);
        select.value = user.role === "admin" ? "admin" : "user";
        const save = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: "保存角色" });
        save.addEventListener("click", async () => {
          clear(messageBox);
          try {
            await api(`/api/admin/users/${user.id}/role`, { method: "PATCH", body: { role: select.value } });
            messageBox.append(notice("角色已更新，操作已写入审计日志"));
            await load();
          } catch (error) { messageBox.append(notice(error.message, false)); }
        });
        actions.append(select, save);
        if (user.role === "user") {
          const del = el("button", { type: "button", className: "p6-btn p6-btn--danger p6-btn--sm", text: "删除用户" });
          del.addEventListener("click", async () => {
            if (!window.confirm(`确认删除普通用户 ${user.username || user.email}？该操作会删除其个人收藏与私人 PDF 记录。`)) return;
            clear(messageBox);
            try {
              await api(`/api/admin/users/${user.id}`, { method: "DELETE" });
              messageBox.append(notice("用户已删除"));
              await load();
            } catch (error) { messageBox.append(notice(error.message, false)); }
          });
          actions.append(del);
        }
      }
      return actions;
    }

    async function load() {
      clear(listBox);
      params.set("page_size", "100");
      if (qInput.value.trim()) params.set("q", qInput.value.trim()); else params.delete("q");
      if (roleSelect.value) params.set("role", roleSelect.value); else params.delete("role");
      if (statusSelect.value) params.set("status", statusSelect.value); else params.delete("status");
      try {
        const data = await api(`/api/admin/users?${params.toString()}`);
        const table = el("table", { className: "p6-table" }, [
          el("thead", {}, el("tr", {}, ["ID", "用户名", "邮箱", "角色", "状态", "收藏/PDF", "注册时间", "操作"].map((h) => el("th", { text: h })))),
          el("tbody", {}, (data.items || []).map((user) => el("tr", {}, [
            el("td", { text: String(user.id) }),
            el("td", { text: user.username || "—" }),
            el("td", { text: user.email }),
            el("td", { text: user.role_label || user.role }),
            el("td", {}, badge(user.is_active ? "已启用" : "已禁用", user.is_active ? "ok" : "bad")),
            el("td", { text: `${user.favorites_count ?? 0} / ${user.pdfs_count ?? 0}` }),
            el("td", { text: fmtDate(user.created_at) }),
            el("td", {}, targetActions(user)),
          ]))),
        ]);
        listBox.append(el("div", { className: "p6-muted", style: "margin-bottom:8px", text: `共 ${data.total} 位用户；管理员不可读取用户私人笔记或私人 PDF 内容。` }), el("div", { className: "p6-table-wrap" }, table));
      } catch (error) {
        listBox.append(notice(error.message || "加载失败", false));
      }
    }

    main.append(panel("用户管理", "管理员可禁用普通用户；只有超级管理员可以设置/撤销管理员和删除普通用户，且不能修改超级管理员账号。", el("div", {}, [filters, messageBox, listBox])));
    await load();
  }

  async function renderInvitations() {
    clear(main);
    const messageBox = el("div");
    const resultBox = el("div");
    const listBox = el("div");
    const usageBox = el("div");
    const form = el("form", { className: "p6-form" }, [
      el("div", { className: "p6-form-row" }, [
        el("label", { className: "p4-field" }, ["生成数量", el("input", { className: "p6-input", id: "inv-count", type: "number", min: 1, max: 50, value: 1 })]),
        el("label", { className: "p4-field" }, ["每码可用次数", el("input", { className: "p6-input", id: "inv-max-uses", type: "number", min: 1, max: 1000, value: 1 })]),
        el("label", { className: "p4-field" }, ["有效天数（留空不过期）", el("input", { className: "p6-input", id: "inv-days", type: "number", min: 1, max: 3650, placeholder: "例如 7" })]),
        el("label", { className: "p4-field" }, ["备注", el("input", { className: "p6-input", id: "inv-note", maxlength: 500, placeholder: "例如 2026 级课题组" })]),
      ]),
      el("div", { className: "p6-actions" }, el("button", { type: "submit", className: "p6-btn", text: "生成邀请码" })),
      messageBox,
      resultBox,
    ]);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      clear(messageBox); clear(resultBox);
      const days = document.getElementById("inv-days").value;
      const body = {
        count: Number(document.getElementById("inv-count").value || 1),
        max_uses: Number(document.getElementById("inv-max-uses").value || 1),
        note: document.getElementById("inv-note").value.trim() || null,
      };
      if (days) body.expires_in_days = Number(days);
      try {
        const data = await api("/api/invitations", { method: "POST", body });
        resultBox.append(notice(`已生成 ${data.total} 个邀请码。明文只显示这一次，请立即复制保存。`));
        const rows = (data.items || []).map((item) => el("div", { className: "p6-card", style: "margin-top:8px" }, [
          el("div", { className: "p6-actions" }, [
            el("code", { className: "p6-code", text: item.code }),
            el("button", { type: "button", className: "p6-btn p6-btn--sm p6-btn--ghost", text: "复制", onclick: () => navigator.clipboard?.writeText(item.code) }),
            el("span", { className: "p6-muted", text: `最多 ${item.max_uses} 次 · ${item.expires_at ? `失效 ${fmtDate(item.expires_at)}` : "长期有效"}` }),
          ]),
        ]));
        resultBox.append(...rows);
        await loadList();
      } catch (error) { messageBox.append(notice(error.message, false)); }
    });

    async function loadList() {
      clear(listBox);
      try {
        const data = await api("/api/invitations");
        const statusVariant = { active: "ok", disabled: "warn", expired: "bad", exhausted: "warn", revoked: "bad" };
        const table = el("table", { className: "p6-table" }, [
          el("thead", {}, el("tr", {}, ["ID", "邀请码", "状态", "使用", "失效时间", "创建人", "备注", "操作"].map((h) => el("th", { text: h })))),
          el("tbody", {}, (data.items || []).map((inv) => {
            const actions = el("div", { className: "p6-actions" });
            if (inv.raw_status !== "revoked") {
              const toggle = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: inv.raw_status === "active" ? "禁用" : "启用" });
              toggle.addEventListener("click", async () => {
                clear(messageBox);
                try {
                  await api(`/api/invitations/${inv.id}`, { method: "PATCH", body: { status: inv.raw_status === "active" ? "disabled" : "active" } });
                  await loadList();
                } catch (error) { messageBox.append(notice(error.message, false)); }
              });
              actions.append(toggle);
              const revoke = el("button", { type: "button", className: "p6-btn p6-btn--danger p6-btn--sm", text: "撤销" });
              revoke.addEventListener("click", async () => {
                if (!window.confirm(`确认撤销邀请码 #${inv.id}？撤销后不能再用于注册。`)) return;
                clear(messageBox);
                try {
                  await api(`/api/invitations/${inv.id}`, { method: "DELETE" });
                  await loadList();
                } catch (error) { messageBox.append(notice(error.message, false)); }
              });
              actions.append(revoke);
            }
            const usages = el("button", { type: "button", className: "p6-btn p6-btn--ghost p6-btn--sm", text: "使用记录" });
            usages.addEventListener("click", async () => {
              clear(usageBox);
              try {
                const detail = await api(`/api/invitations/${inv.id}/usages`);
                const rows = (detail.usages || []).map((u) => el("tr", {}, [
                  el("td", { text: u.email || "—" }), el("td", { text: u.username || "—" }), el("td", { text: u.ip_address || "—" }), el("td", { text: fmtDate(u.used_at) }),
                ]));
                usageBox.replaceChildren(panel(`邀请码 #${inv.id} 使用记录`, "只记录邀请码使用情况，不记录密码或 Cookie。", rows.length ? el("div", { className: "p6-table-wrap" }, el("table", { className: "p6-table" }, [
                  el("thead", {}, el("tr", {}, ["邮箱", "用户名", "IP", "使用时间"].map((h) => el("th", { text: h })))), el("tbody", {}, rows),
                ])) : el("div", { className: "p6-empty", text: "该邀请码尚未被使用。" })));
              } catch (error) { usageBox.append(notice(error.message, false)); }
            });
            actions.append(usages);
            return el("tr", {}, [
              el("td", { text: String(inv.id) }),
              el("td", {}, el("code", { className: "p6-code", text: inv.code_masked })),
              el("td", {}, badge(inv.status, statusVariant[inv.status] || "")),
              el("td", { text: `${inv.used_count} / ${inv.max_uses}` }),
              el("td", { text: inv.expires_at ? fmtDate(inv.expires_at) : "不过期" }),
              el("td", { text: inv.created_by_username || inv.created_by_email || "系统" }),
              el("td", { text: inv.note || "—" }),
              el("td", {}, actions),
            ]);
          })),
        ]);
        listBox.append(el("div", { className: "p6-table-wrap", style: "margin-top:12px" }, table), usageBox);
      } catch (error) {
        listBox.append(notice(error.message || "加载邀请码失败", false));
      }
    }

    main.append(panel("邀请码管理", "邀请码明文只保存哈希；列表仅显示脱敏前缀。支持有效期、单次/多次使用、批量生成、禁用和撤销。", el("div", {}, [form, listBox])));
    await loadList();
  }

  async function renderAuditLogs() {
    clear(main);
    const actionInput = el("input", { className: "p6-input", placeholder: "按操作类型筛选，例如 user.role_change" });
    const listBox = el("div");
    const form = el("form", { className: "p6-search-row" }, [actionInput, el("button", { type: "submit", className: "p6-btn", text: "筛选" })]);
    async function load() {
      clear(listBox);
      const params = new URLSearchParams({ page_size: "100" });
      if (actionInput.value.trim()) params.set("action", actionInput.value.trim());
      try {
        const data = await api(`/api/admin/audit-logs?${params.toString()}`);
        const rows = (data.items || []).map((log) => el("tr", {}, [
          el("td", { text: fmtDate(log.created_at) }),
          el("td", { text: log.actor_username || log.actor_email || "系统" }),
          el("td", { text: log.actor_role }),
          el("td", {}, el("code", { className: "p6-code", text: log.action })),
          el("td", { text: `${log.target_type || "—"} #${log.target_id || "—"}` }),
          el("td", {}, badge(log.result === "success" ? "成功" : "拒绝", log.result === "success" ? "ok" : "bad")),
          el("td", { text: log.ip_address || "—" }),
          el("td", { text: log.detail ? JSON.stringify(log.detail) : "—" }),
        ]));
        listBox.append(el("div", { className: "p6-muted", style: "margin-bottom:8px", text: `共 ${data.total} 条记录；不记录密码、Cookie 或访问令牌。` }),
          rows.length ? el("div", { className: "p6-table-wrap" }, el("table", { className: "p6-table" }, [
            el("thead", {}, el("tr", {}, ["时间", "操作人", "角色", "操作", "对象", "结果", "IP", "详情"].map((h) => el("th", { text: h })))), el("tbody", {}, rows),
          ])) : el("div", { className: "p6-empty", text: "暂无审计日志。" }));
      } catch (error) { listBox.append(notice(error.message || "加载失败", false)); }
    }
    form.addEventListener("submit", (event) => { event.preventDefault(); load(); });
    main.append(panel("操作日志", "记录管理员敏感操作的执行人、角色、对象、时间、结果和请求来源；过滤敏感凭证。", el("div", {}, [form, listBox])));
    await load();
  }

  async function renderSharing() {
    clear(main);
    main.append(panel("共享文献审核", "共享申请、审核、举报和共享文献管理。", el("div", { className: "p6-card" }, "正在加载共享审核数据…")));
    try {
      const data = await api("/api/admin/sharing/requests?status=pending");
      clear(main);
      const rows = (data.items || []).map((item) => el("tr", {}, [
        el("td", { text: String(item.id) }), el("td", { text: item.title }), el("td", { text: item.owner_username || item.owner_email || "—" }),
        el("td", { text: item.license_info }), el("td", { text: fmtDate(item.created_at) }),
        el("td", {}, el("a", { href: item.preview_path || "#", target: "_blank", rel: "noopener", text: "查看文件" })),
        el("td", { text: "请在完整流程中使用审核接口" }),
      ]));
      main.append(panel("待审核共享申请", "审核前请核对来源和许可信息；来源不明、版权不明或禁止传播的文件不得批准。", rows.length ? el("div", { className: "p6-table-wrap" }, el("table", { className: "p6-table" }, [
        el("thead", {}, el("tr", {}, ["ID", "标题", "申请人", "许可信息", "申请时间", "文件", "操作"].map((h) => el("th", { text: h })))), el("tbody", {}, rows),
      ])) : el("div", { className: "p6-empty", text: "暂无待审核共享申请。" })));
    } catch (error) {
      clear(main);
      main.append(panel("共享文献审核", "共享审核页面将在第三/四阶段接入；当前无法加载审核数据。", notice(error.message, false)));
    }
  }

  (async () => {
    try {
      await loadMe();
      if (section === "users") await renderUsers();
      else if (section === "invitations") await renderInvitations();
      else if (section === "audit-logs") await renderAuditLogs();
      else if (section === "sharing") await renderSharing();
      else await renderOverview();
    } catch (error) {
      clear(main);
      main.append(el("div", { className: "p6-card" }, [el("div", { className: "p6-error", text: error.message || "加载失败" })]));
    }
  })();
})();