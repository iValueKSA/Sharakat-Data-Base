// Published copy: managed settings are read only here. Shows one plain line, hides every save, restore, add and delete
// control of a managed setting, and disables its fields. The server still refuses every write (403).
(function () {
  "use strict";
  // Areas whose controls edit managed settings (strategy houses, visitor «لماذا الأحساء؟», permissions, role themes).
  var WHOLE_AREAS = ["#strategyEditor", ".vo-why-staff"];
  var CONTROL_AREAS = ["#permMatrix", "#permAddRole", "#permSave", "#roleThemeCards", "#roleThemesSave"];
  var KEEP = ["#permAuditExport"];   // read-only export of the audit log stays available

  function lock() {
    WHOLE_AREAS.forEach(function (selector) {
      document.querySelectorAll(selector).forEach(function (node) { node.classList.add("managed-hidden"); });
    });
    CONTROL_AREAS.forEach(function (selector) {
      document.querySelectorAll(selector).forEach(function (area) {
        var targets = area.matches("button") ? [area] : Array.prototype.slice.call(area.querySelectorAll("button"));
        targets.forEach(function (button) {
          if (KEEP.some(function (keep) { return button.matches(keep); })) return;
          button.classList.add("managed-hidden");
        });
        area.querySelectorAll("input, select, textarea").forEach(function (field) { field.disabled = true; });
      });
    });
    document.querySelectorAll("#strategyContentForm input, #strategyContentForm textarea, #strategyContentForm select")
      .forEach(function (field) { field.disabled = true; });
  }

  function start(data) {
    document.body.classList.add("managed-published");
    var note = document.createElement("p");
    note.className = "managed-note";
    note.setAttribute("role", "note");
    note.textContent = data.message || "يتم التعديل من نسخة التطوير";
    var main = document.querySelector("main.main-area");
    if (main) main.prepend(note);
    lock();
    // The pages re-render their controls after each load; keep the locks on what they draw.
    new MutationObserver(function () { lock(); }).observe(document.body, { childList: true, subtree: true });
  }

  fetch("/api/runtime-mode", { credentials: "same-origin" })
    .then(function (response) { return response.ok ? response.json() : null; })
    .then(function (data) { if (data && data.published) start(data); })
    .catch(function () { /* no lock when the mode cannot be read: the server still refuses writes */ });
})();
