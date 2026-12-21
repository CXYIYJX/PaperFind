(() => {
  "use strict";

  const logoutBtn = document.getElementById("header-logout");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", async () => {
      if (!window.confirm("确认退出登录？")) return;
      logoutBtn.disabled = true;
      try {
        await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
      } catch (error) {
        // ignore network error; cookie may still be removed on next load
      }
      window.location.href = "/";
    });
  }

  // Safe internal-link helper shared by Phase 6 pages.
  window.PaperFindP6 = {
    escapeHtml(value) {
      return String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
    },
    safeInternalPath(value) {
      if (typeof value !== "string") return "";
      const text = value.trim();
      if (!text.startsWith("/") || text.startsWith("//")) return "";
      return text;
    },
    formatBytes(bytes) {
      const n = Number(bytes || 0);
      if (n < 1024) return `${n} B`;
      if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
      return `${(n / 1024 / 1024).toFixed(2)} MB`;
    },
    formatDate(value) {
      if (!value) return "—";
      const d = new Date(value);
      return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString("zh-CN", { hour12: false });
    },
  };
})();