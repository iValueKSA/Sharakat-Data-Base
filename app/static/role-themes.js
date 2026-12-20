/* «مظهر الأدوار»: one card per role. Each card picks the role's experience (التجربة) and its first page after sign-in
 * (الصفحة الأولى). The page list only shows pages that role can open. One save button for the whole tab.
 * Admin-only on the server (permissions_manage); the server validates every choice and writes the audit record.
 * Uses app.js helpers: api(), toast(). */
(function (global) {
  "use strict";
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let experiences = [];

  function paintCard(card) {
    const experience = experiences.find(item => item.key === card.querySelector("[data-field='experience']").value);
    const swatch = card.querySelector(".role-theme-swatch");
    if (!experience || !swatch) return;
    swatch.style.setProperty("--sw-bg", experience.bg);
    swatch.style.setProperty("--sw-card", experience.card);
    swatch.style.setProperty("--sw-text", experience.text);
    swatch.style.setProperty("--sw-accent", experience.accent);
  }

  async function loadRoleThemes() {
    if (!$("roleThemeCards") || !global.hasPerm || !global.hasPerm("permissions_manage")) return;
    try {
      const data = await global.api("/api/admin/role-themes");
      experiences = data.themes;
      $("roleThemeCards").innerHTML = data.roles.map(role => `
        <article class="role-theme-card" data-role-card="${esc(role.key)}">
          <h3>${esc(role.label)}</h3>
          <label class="role-theme-field"><span>التجربة</span>
            <select data-role="${esc(role.key)}" data-field="experience">${experiences.map(item => `<option value="${esc(item.key)}"${item.key === role.theme ? " selected" : ""}>${esc(item.label)}</option>`).join("")}</select>
          </label>
          <label class="role-theme-field"><span>الصفحة الأولى بعد الدخول</span>
            <select data-role="${esc(role.key)}" data-field="landing">${role.pages.map(page => `<option value="${esc(page.key)}"${page.key === role.landing ? " selected" : ""}>${esc(page.label)}</option>`).join("")}</select>
          </label>
          <div class="role-theme-swatch" aria-hidden="true"><span>مثال</span></div>
        </article>`).join("");
      document.querySelectorAll("#roleThemeCards [data-role-card]").forEach(paintCard);
      $("roleThemesStatus").textContent = "";
    } catch (error) { global.toast(error.message || "تعذر تحميل مظاهر الأدوار"); }
  }

  async function saveRoleThemes() {
    const roles = {}, landing = {};
    document.querySelectorAll("#roleThemeCards select[data-field='experience']").forEach(select => { roles[select.dataset.role] = select.value; });
    document.querySelectorAll("#roleThemeCards select[data-field='landing']").forEach(select => { landing[select.dataset.role] = select.value; });
    try {
      await global.api("/api/admin/role-themes", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ roles, landing }) });
      $("roleThemesStatus").textContent = "تم الحفظ";
      global.toast("تم حفظ مظاهر الأدوار");
    } catch (error) { global.toast(error.message || "تعذر حفظ مظاهر الأدوار"); }
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("roleThemesSave")?.addEventListener("click", saveRoleThemes);
    $("roleThemeCards")?.addEventListener("change", event => {
      const card = event.target.closest("[data-role-card]");
      if (card) paintCard(card);
    });
  });
  global.loadRoleThemes = loadRoleThemes;
})(window);
