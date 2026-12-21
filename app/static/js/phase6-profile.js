(() => {
  "use strict";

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
    if (!response.ok) throw new Error(data?.error?.message || `请求失败（HTTP ${response.status}）`);
    return data;
  }

  function showMessage(node, message, ok) {
    if (!node) return;
    node.innerHTML = "";
    if (!message) return;
    const div = document.createElement("div");
    div.className = ok ? "p6-success" : "p6-error";
    div.setAttribute("role", ok ? "status" : "alert");
    div.textContent = message;
    node.append(div);
  }

  const profileForm = document.getElementById("profile-form");
  profileForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = document.getElementById("profile-message");
    const button = document.getElementById("profile-save");
    showMessage(message);
    button.disabled = true;
    button.textContent = "保存中…";
    try {
      await api("/api/auth/profile", {
        method: "PATCH",
        body: {
          username: document.getElementById("profile-username").value.trim(),
          display_name: document.getElementById("profile-display-name").value.trim(),
        },
      });
      showMessage(message, "资料已保存", true);
      window.setTimeout(() => window.location.reload(), 600);
    } catch (error) {
      showMessage(message, error.message || "保存失败", false);
    } finally {
      button.disabled = false;
      button.textContent = "保存资料";
    }
  });

  const passwordForm = document.getElementById("password-form");
  passwordForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = document.getElementById("password-message");
    const button = document.getElementById("password-save");
    showMessage(message);
    const current = document.getElementById("password-current").value;
    const next = document.getElementById("password-new").value;
    const confirm = document.getElementById("password-confirm").value;
    if (next !== confirm) {
      showMessage(message, "两次输入的新密码不一致。", false);
      return;
    }
    button.disabled = true;
    button.textContent = "修改中…";
    try {
      await api("/api/auth/password", { method: "POST", body: { current_password: current, new_password: next } });
      showMessage(message, "密码已修改。请退出后使用新密码重新登录。", true);
      passwordForm.reset();
    } catch (error) {
      showMessage(message, error.message || "修改密码失败", false);
    } finally {
      button.disabled = false;
      button.textContent = "修改密码";
    }
  });
})();