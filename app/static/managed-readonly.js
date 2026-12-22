// Published copy: managed settings are read only. This script hides the editors of managed settings and their save,
// restore, add and delete controls, and disables their fields. The server still refuses every write (403).
// Owner decision (2026-12-22): no sentence, banner, notice or label says so anywhere in the interface. The mode is
// shown once only, in the version card of «مراقبة النظام».
(function () {
  "use strict";
  // Whole editor blocks: hidden completely, so no empty box is left behind.
  var WHOLE_AREAS = ["#strategyEditor", ".vo-why-staff"];
  // Controls inside readable panels: the panel stays readable, its save and edit controls go.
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

  function start() {
    document.body.classList.add("managed-published");
    lock();
    // The pages re-render their controls after each load; keep the locks on what they draw.
    new MutationObserver(function () { lock(); }).observe(document.body, { childList: true, subtree: true });
  }

  fetch("/api/runtime-mode", { credentials: "same-origin" })
    .then(function (response) { return response.ok ? response.json() : null; })
    .then(function (data) { if (data && data.published) start(); })
    .catch(function () { /* no lock when the mode cannot be read: the server still refuses writes */ });
})();
