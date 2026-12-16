/* The "الصلاحيات" tab in إعدادات المنصة, and the role choices on the Users page.
 * The server is the source of truth: PUT /api/admin/permissions validates, versions and audits every save, and each
 * request reads the stored matrix again. This file only renders the matrix and sends the changes.
 * Uses app.js helpers: api(), hasPerm(), appConfirm(), appPrompt(), toast(). */
(function (global) {
  "use strict";

  let server = null;   // last state from the server: {version, catalog, roles}
  let draft = [];      // editable copy of the roles
  let dirty = false;

  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const setStatus = (text, isError) => { const node = $("permStatus"); if (!node) return; node.textContent = text || ""; node.classList.toggle("is-error", !!isError); };
  const markDirty = () => { dirty = true; const save = $("permSave"); if (save) save.disabled = false; };

  function fromServer(payload) {
    server = payload;
    draft = payload.roles.map(role => ({ key: role.key, label: role.label, description: role.description || "", builtin: role.builtin,
      locked: role.locked, user_count: role.user_count, permissions: new Set(role.permissions), isNew: false }));
    dirty = false;
    const save = $("permSave"); if (save) save.disabled = true;
    global.roleLabels = Object.fromEntries(payload.roles.map(role => [role.key, role.label]));
  }

  function render() {
    const head = $("permMatrix")?.querySelector("thead"), body = $("permMatrix")?.querySelector("tbody");
    if (!head || !body || !server) return;
    head.innerHTML = `<tr><th scope="col">الصلاحية</th>${draft.map((role, index) => `
      <th scope="col" data-role-index="${index}">
        <div class="perm-role-name">${esc(role.label)}</div>
        ${role.locked ? '<span class="perm-locked-note"><span aria-hidden="true">🔒</span> مقفل — كل الصلاحيات</span>' : ""}
        <small>${role.locked ? "" : (role.builtin ? "دور مدمج" : role.isNew ? "دور جديد" : "دور مخصص") + " · "}${role.user_count} حساب</small>
        ${role.locked ? "" : `<div class="perm-role-actions">
          <button type="button" class="button" data-act="rename" data-index="${index}">إعادة تسمية</button>
          <button type="button" class="button" data-act="delete" data-index="${index}" ${role.builtin || role.user_count > 0 ? "disabled title=\"لا يمكن الحذف: دور مدمج أو به حسابات\"" : ""}>حذف</button>
        </div>`}
      </th>`).join("")}</tr>`;
    let rows = "", group = "", row = 0;
    for (const item of server.catalog) {
      if (item.group !== group) { group = item.group; rows += `<tr class="perm-group"><th scope="rowgroup" colspan="${draft.length + 1}">${esc(group)}</th></tr>`; }
      row += 1;
      rows += `<tr class="perm-row${row % 2 === 0 ? " is-alt" : ""}"><th scope="row"><span class="perm-label">${esc(item.label)}</span>${item.help ? `<span class="perm-help">${esc(item.help)}</span>` : ""}</th>${draft.map((role, index) => {
        const checked = role.locked || role.permissions.has(item.key);
        return `<td><input type="checkbox" data-perm="${esc(item.key)}" data-index="${index}" ${checked ? "checked" : ""} ${role.locked ? "disabled" : ""} aria-checked="${checked ? "true" : "false"}" aria-label="${esc(role.label)}: ${esc(item.label)}"></td>`;
      }).join("")}</tr>`;
    }
    body.innerHTML = rows;
  }

  async function loadPermissionsTab() {
    if (!global.hasPerm || !global.hasPerm("permissions_manage")) return;
    setStatus("جارٍ التحميل…");
    try {
      fromServer(await global.api("/api/admin/permissions"));
      render();
      setStatus(`الإصدار ${server.version}. التغييرات تُحفظ عند الضغط على «حفظ التغييرات».`);
    } catch (error) { setStatus(error.message || "تعذر تحميل الصلاحيات", true); }
  }

  async function loadRoleOptions() {
    const select = $("userCreateRole");
    if (!select) return;
    try {
      const roles = await global.api("/api/admin/roles");
      global.roleLabels = Object.fromEntries(roles.map(role => [role.key, role.label]));
      const current = select.value;
      select.innerHTML = roles.map(role => `<option value="${esc(role.key)}">${esc(role.label)}</option>`).join("")
        + (global.hasPerm && global.hasPerm("investors_personal") ? '<option value="investor">مستثمر</option>' : "");
      if (current && [...select.options].some(option => option.value === current)) select.value = current;
    } catch (error) { select.innerHTML = '<option value="">تعذر تحميل الأدوار</option>'; }
  }

  function randomKey() {
    const chars = "abcdefghijklmnopqrstuvwxyz0123456789";
    let key = "r-";
    for (let i = 0; i < 8; i += 1) key += chars[Math.floor(Math.random() * chars.length)];
    return key;
  }

  async function addRole() {
    const label = (await global.appPrompt("اسم الدور الجديد (حتى 80 حرفاً)", "")) || "";
    if (!label.trim()) return;
    draft.push({ key: randomKey(), label: label.trim(), description: "", builtin: false, locked: false, user_count: 0, permissions: new Set(), isNew: true });
    markDirty(); render(); setStatus("أُضيف دور جديد بلا صلاحيات. حدّد صلاحياته ثم احفظ.");
  }

  async function renameRole(index) {
    const role = draft[index];
    const label = await global.appPrompt("اسم الدور", role.label);
    if (label === null || !label.trim()) return;
    role.label = label.trim(); markDirty(); render();
  }

  async function deleteRole(index) {
    const role = draft[index];
    if (role.builtin || role.user_count > 0) return;
    const yes = await global.appConfirm(`حذف الدور «${role.label}»؟ تُحذف صلاحياته من المسودة، ولا يُحفظ الحذف إلا عند الضغط على «حفظ التغييرات».`);
    if (!yes) return;
    draft.splice(index, 1); markDirty(); render();
  }

  async function save() {
    if (!dirty || !server) return;
    const changes = draft.filter(role => !role.locked).length;
    const yes = await global.appConfirm(`حفظ تغييرات الصلاحيات (${changes} دور)؟ يُسجَّل التغيير في سجل التدقيق، وتسري الصلاحيات الجديدة من الطلب التالي لكل مستخدم.`);
    if (!yes) return;
    const payload = { base_version: server.version, roles: draft.map(role => ({ key: role.key, label: role.label, description: role.description, permissions: [...role.permissions] })) };
    try {
      await global.api("/api/admin/permissions", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      global.toast("تم حفظ الصلاحيات");
      await loadPermissionsTab();
      await loadRoleOptions();
    } catch (error) {
      setStatus(error.message || "تعذر حفظ الصلاحيات", true);
      if (/تغيّرت|أعد التحميل/.test(error.message || "")) await loadPermissionsTab();
    }
  }

  function bind() {
    const panel = $("permissionsPanel");
    if (!panel || panel.dataset.bound) return;
    panel.dataset.bound = "1";
    $("permAddRole")?.addEventListener("click", addRole);
    $("permSave")?.addEventListener("click", save);
    $("permMatrix")?.addEventListener("click", event => {
      const button = event.target.closest("button[data-act]");
      if (!button) return;
      const index = Number(button.dataset.index);
      if (button.dataset.act === "rename") renameRole(index);
      if (button.dataset.act === "delete") deleteRole(index);
    });
    $("permMatrix")?.addEventListener("change", event => {
      const box = event.target.closest("input[data-perm]");
      if (!box) return;
      const role = draft[Number(box.dataset.index)];
      if (!role || role.locked) return;
      if (box.checked) role.permissions.add(box.dataset.perm); else role.permissions.delete(box.dataset.perm);
      box.setAttribute("aria-checked", box.checked ? "true" : "false");
      markDirty();
    });
  }

  document.addEventListener("DOMContentLoaded", bind);
  global.loadPermissionsTab = async () => { bind(); await loadPermissionsTab(); };
  global.loadRoleOptions = loadRoleOptions;
})(window);
