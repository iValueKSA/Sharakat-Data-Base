/* «مظهر الأدوار»: one card per role, a theme dropdown, a live preview and one save button.
 * Admin-only on the server (permissions_manage); the server validates every choice and writes the audit record.
 * Uses app.js helpers: api(), toast(). */
(function (global) {
  "use strict";
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let themes = [];

  function paintSwatch(card) {
    const select = card.querySelector("select");
    const theme = themes.find(item => item.key === select.value);
    const swatch = card.querySelector(".role-theme-swatch");
    if (!theme || !swatch) return;
    swatch.style.setProperty("--sw-bg", theme.bg);
    swatch.style.setProperty("--sw-card", theme.card);
    swatch.style.setProperty("--sw-text", theme.text);
  }

  async function loadRoleThemes() {
    if (!$("roleThemeCards") || !global.hasPerm || !global.hasPerm("permissions_manage")) return;
    try {
      const data = await global.api("/api/admin/role-themes");
      themes = data.themes;
      $("roleThemeCards").innerHTML = data.roles.map(role => `
        <article class="role-theme-card" data-role-card="${esc(role.key)}">
          <h3>${esc(role.label)}</h3>
          <label class="role-theme-field"><span>المظهر</span>
            <select data-role="${esc(role.key)}">${themes.map(theme => `<option value="${esc(theme.key)}"${theme.key === role.theme ? " selected" : ""}>${esc(theme.label)}</option>`).join("")}</select>
          </label>
          <div class="role-theme-swatch" aria-hidden="true"><span>مثال</span></div>
        </article>`).join("");
      document.querySelectorAll("#roleThemeCards [data-role-card]").forEach(paintSwatch);
      $("roleThemesStatus").textContent = "";
    } catch (error) { global.toast(error.message || "تعذر تحميل مظاهر الأدوار"); }
  }

  async function saveRoleThemes() {
    const roles = {};
    document.querySelectorAll("#roleThemeCards select[data-role]").forEach(select => { roles[select.dataset.role] = select.value; });
    try {
      await global.api("/api/admin/role-themes", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ roles }) });
      $("roleThemesStatus").textContent = "تم الحفظ";
      global.toast("تم حفظ مظاهر الأدوار");
    } catch (error) { global.toast(error.message || "تعذر حفظ مظاهر الأدوار"); }
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("roleThemesSave")?.addEventListener("click", saveRoleThemes);
    $("roleThemeCards")?.addEventListener("change", event => {
      const card = event.target.closest("[data-role-card]");
      if (card) paintSwatch(card);
    });
  });
  global.loadRoleThemes = loadRoleThemes;
})(window);
