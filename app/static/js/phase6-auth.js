(() => {
  "use strict";

  function safeNext(value, fallback = "/library") {
    if (typeof value !== "string") return fallback;
    const text = value.trim();
    if (!text.startsWith("/") || text.startsWith("//")) return fallback;
    return text;
  }

  function showError(node, message) {
    if (!node) return;
    node.textContent = message || "";
    node.hidden = !message;
  }

  async function submitJson(url, body) {
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body),
    });
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (!response.ok) {
      throw new Error(data?.error?.message || `请求失败（HTTP ${response.status}）`);
    }
    return data;
  }

  const loginForm = document.getElementById("standalone-login-form");
  if (loginForm) {
    loginForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const errorBox = document.getElementById("login-error");
      const button = document.getElementById("login-submit");
      showError(errorBox, "");
      button.disabled = true;
      button.textContent = "登录中…";
      try {
        await submitJson("/api/auth/login", {
          email: document.getElementById("login-email")?.value.trim() || "",
          password: document.getElementById("login-password")?.value || "",
        });
        window.location.href = safeNext(loginForm.dataset.next || "");
      } catch (error) {
        showError(errorBox, error.message || "登录失败，请稍后重试。");
      } finally {
        button.disabled = false;
        button.textContent = "登录";
      }
    });
  }

  const registerForm = document.getElementById("standalone-register-form");
  if (registerForm) {
    registerForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const errorBox = document.getElementById("register-error");
      const button = document.getElementById("register-submit");
      showError(errorBox, "");
      const payload = {
        username: document.getElementById("register-username")?.value.trim() || "",
        email: document.getElementById("register-email")?.value.trim() || "",
        display_name: document.getElementById("register-display-name")?.value.trim() || null,
        password: document.getElementById("register-password")?.value || "",
        invitation_code: document.getElementById("register-invitation")?.value.trim() || "",
      };
      if (!payload.invitation_code) {
        showError(errorBox, "请输入邀请码。");
        return;
      }
      button.disabled = true;
      button.textContent = "注册中…";
      try {
        await submitJson("/api/auth/register", payload);
        window.location.href = safeNext(registerForm.dataset.next || "");
      } catch (error) {
        showError(errorBox, error.message || "注册失败，请检查邀请码与输入信息。");
      } finally {
        button.disabled = false;
        button.textContent = "注册并登录";
      }
    });
  }
})();