(function () {
  "use strict";
  const table = document.querySelector("#p7-diag-table tbody");
  const registryTable = document.querySelector("#p7-registry-table tbody");
  const loading = document.getElementById("sources-loading");
  const errorBox = document.getElementById("sources-error");
  if (!table || !registryTable) return;

  function td(text) {
    const cell = document.createElement("td");
    cell.textContent = text == null || text === "" ? "—" : String(text);
    return cell;
  }
  function statusCell(status, label) {
    const cell = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `p7-diag-badge p7-diag-badge--${status || "configured_untested"}`;
    badge.textContent = label || status || "未知";
    cell.appendChild(badge);
    return cell;
  }
  function formatTime(value) {
    if (!value) return "—";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString("zh-CN");
  }
  function linkCell(url) {
    const cell = document.createElement("td");
    if (typeof url === "string" && /^https?:\/\//i.test(url)) {
      const a = document.createElement("a");
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "官方入口";
      cell.appendChild(a);
    } else {
      cell.textContent = "—";
    }
    return cell;
  }

  async function load() {
    try {
      const response = await fetch("/api/sources/status", { headers: { Accept: "application/json" } });
      const data = await response.json();
      if (!response.ok) throw new Error((data && data.error && data.error.message) || `HTTP ${response.status}`);
      const diags = Array.isArray(data.fulltext_diagnostics) ? data.fulltext_diagnostics : [];
      table.replaceChildren();
      diags.forEach((item) => {
        const tr = document.createElement("tr");
        tr.appendChild(td(item.source_name || item.provider_label));
        tr.appendChild(statusCell(item.request_status, item.status_label));
        const keyText = item.requires_key ? (item.api_key_configured ? "已配置" : "未配置（必需）") : (item.api_key_configured ? "无需 Key / 可选已配置" : "无需 Key");
        tr.appendChild(td(keyText));
        tr.appendChild(td(item.response_time_ms != null ? `${Math.round(item.response_time_ms)} ms` : "—"));
        tr.appendChild(td(item.verified_pdf_count != null ? item.verified_pdf_count : "—"));
        tr.appendChild(td(item.attempts ? `${item.attempts} / 错 ${item.errors || 0}` : "未测试/未调用"));
        tr.appendChild(td(formatTime(item.last_success_at)));
        tr.appendChild(td(formatTime(item.last_failure_at)));
        const diagNote = item.attempts
          ? `${item.failure_reason || item.coverage_note || "—"}（超时 ${item.timeout_count || 0} / 429 ${item.rate_limit_count || 0} / 403 ${item.forbidden_count || 0}）`
          : item.failure_reason || item.coverage_note || "—";
        tr.appendChild(td(diagNote));
        table.appendChild(tr);
      });
      const registry = Array.isArray(data.repository_sources) ? data.repository_sources : [];
      registryTable.replaceChildren();
      registry.forEach((item) => {
        const tr = document.createElement("tr");
        tr.appendChild(td(item.name));
        tr.appendChild(td({ api: "官方 API", oai: "OAI-PMH 公开协议", manual: "仅官方入口（不抓取）" }[item.source_type] || item.source_type));
        tr.appendChild(td(item.enabled ? "是" : "否"));
        tr.appendChild(td(item.requires_key ? "是" : "否"));
        tr.appendChild(td(item.api_key_configured ? "是" : "否"));
        tr.appendChild(linkCell(item.official_url));
        tr.appendChild(td(item.coverage_note || "—"));
        registryTable.appendChild(tr);
      });
      if (loading) loading.hidden = true;
    } catch (error) {
      if (loading) loading.hidden = true;
      if (errorBox) {
        errorBox.textContent = `无法读取数据源诊断：${error.message || "请稍后重试"}`;
        errorBox.hidden = false;
      }
    }
  }
  load();
})();