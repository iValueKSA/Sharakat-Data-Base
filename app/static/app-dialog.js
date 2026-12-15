/* In-app dialogs that replace the browser's confirm(), prompt() and alert().
 * Built on <dialog> with showModal(): the page behind is inert, Esc cancels, Tab stays inside the dialog, and focus
 * returns to the control that opened it. Styled by .app-dialog in ui-theme.css (RTL, dark theme, gold primary action).
 *   appConfirm(message, options?)  -> Promise<boolean>
 *   appPrompt(message, defaultValue?, options?) -> Promise<string | null>   (null when cancelled)
 *   appAlert(message, options?)    -> Promise<void>
 * Dialogs are shown one at a time; a later call waits in a queue. Cancel starts focused, so a stray Enter never confirms. */
(function (global) {
  "use strict";

  const queue = [];
  let busy = false;
  let dialog = null;

  function build() {
    const el = document.createElement("dialog");
    el.className = "app-dialog";
    el.setAttribute("aria-labelledby", "appDialogTitle");
    el.setAttribute("aria-describedby", "appDialogMessage");
    el.innerHTML = `
      <form method="dialog" class="app-dialog-form" novalidate>
        <h2 id="appDialogTitle" class="app-dialog-title"></h2>
        <p id="appDialogMessage" class="app-dialog-message"></p>
        <label class="app-dialog-field" hidden><span class="app-dialog-field-label"></span><input class="app-dialog-input" type="text" autocomplete="off"></label>
        <div class="app-dialog-actions">
          <button type="button" class="button button-quiet app-dialog-cancel">إلغاء</button>
          <button type="button" class="button button-primary app-dialog-ok">متابعة</button>
        </div>
      </form>`;
    document.body.appendChild(el);
    return el;
  }

  function focusables(root) {
    return [...root.querySelectorAll("button, input, select, textarea, a[href], [tabindex]:not([tabindex='-1'])")]
      .filter(el => !el.disabled && !el.hidden && el.offsetParent !== null);
  }

  function show(request) {
    return new Promise(resolve => {
      queue.push({ request, resolve });
      pump();
    });
  }

  function pump() {
    if (busy || !queue.length) return;
    busy = true;
    const { request, resolve } = queue.shift();
    if (!dialog) dialog = build();
    const returnFocus = document.activeElement;
    const title = dialog.querySelector(".app-dialog-title");
    const message = dialog.querySelector(".app-dialog-message");
    const field = dialog.querySelector(".app-dialog-field");
    const input = dialog.querySelector(".app-dialog-input");
    const ok = dialog.querySelector(".app-dialog-ok");
    const cancel = dialog.querySelector(".app-dialog-cancel");
    const isPrompt = request.kind === "prompt";
    const isAlert = request.kind === "alert";
    const cancelValue = isPrompt ? null : isAlert ? undefined : false;

    title.textContent = request.title || (isPrompt ? "إدخال" : isAlert ? "تنبيه" : "تأكيد");
    message.textContent = request.message || "";
    field.hidden = !isPrompt;
    field.querySelector(".app-dialog-field-label").textContent = request.label || "";
    input.value = isPrompt ? String(request.defaultValue ?? "") : "";
    ok.textContent = request.confirmText || (isAlert ? "حسنًا" : "متابعة");
    cancel.textContent = request.cancelText || "إلغاء";
    cancel.hidden = isAlert;

    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      dialog.removeEventListener("cancel", onCancel);
      dialog.removeEventListener("keydown", onKey);
      ok.onclick = null;
      cancel.onclick = null;
      input.onkeydown = null;
      if (dialog.open) dialog.close();
      busy = false;
      if (returnFocus && typeof returnFocus.focus === "function" && document.contains(returnFocus)) returnFocus.focus();
      resolve(value);
      pump();
    };
    const onCancel = (event) => { event.preventDefault(); finish(cancelValue); };
    const onKey = (event) => {
      // Tab stays inside the dialog (a native modal already inerts the page; this keeps the cycle in the dialog too).
      if (event.key !== "Tab") return;
      const items = focusables(dialog);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    dialog.addEventListener("cancel", onCancel);
    dialog.addEventListener("keydown", onKey);
    ok.onclick = () => finish(isPrompt ? input.value : isAlert ? undefined : true);
    cancel.onclick = () => finish(cancelValue);
    input.onkeydown = (event) => { if (event.key === "Enter") { event.preventDefault(); finish(input.value); } };

    dialog.showModal();
    (isPrompt ? input : isAlert ? ok : cancel).focus();
  }

  global.appConfirm = (message, options = {}) =>
    show({ kind: "confirm", message, ...options }).then(value => value === true);
  global.appPrompt = (message, defaultValue = "", options = {}) =>
    show({ kind: "prompt", message, defaultValue, ...options }).then(value => (value === null || value === undefined ? null : String(value)));
  global.appAlert = (message, options = {}) =>
    show({ kind: "alert", message, ...options }).then(() => undefined);
})(window);
