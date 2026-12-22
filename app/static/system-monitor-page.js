// «مراقبة النظام» (system_monitor_view). Everything comes from /api/system-monitor, which the server gates.
// Text is written with textContent only. Nothing here shows a secret, a path or an address.
// Every label and value is its own element inside a row (see pair()). No text node joins a label to its value.
(function () {
  const REFRESH_MS = 60000;
  const STATE_TONE = { "يعمل": "success", "يفشل": "danger", "متأخر": "warning", "يحتاج مراجعة": "warning", "بانتظار المراجعة": "warning", "قيد التشغيل": "info", "غير مفعّل": "info" };
  let timer = null;

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function ltr(tag, cls, text) {
    const node = el(tag, cls, text);
    node.setAttribute("dir", "ltr");
    return node;
  }

  // One label/value row. The label sits on the right (label colour), the value on the left (value colour),
  // with a gap between them. Technical values use the monospace face and dir="ltr".
  function pair(label, value, options) {
    const opts = options || {};
    const row = el(opts.tag || "div", "sys-pair" + (opts.cls ? " " + opts.cls : ""));
    row.append(el("span", "sys-pair-label", label));
    row.append(opts.ltr ? ltr("b", "sys-pair-value sys-mono", value) : el("b", "sys-pair-value", value));
    return row;
  }

  function strip(data) {
    const box = el("section", "sys-strip sys-strip-" + data.strip.tone);
    box.setAttribute("role", "status");
    box.append(el("h2", "sys-strip-text", data.strip.text));
    box.append(pair("آخر فحص", data.checked_at, { cls: "sys-pair-strip" }));
    return box;
  }

  function card(title, rows) {
    const box = el("article", "sys-card");
    box.append(el("h3", "sys-card-title", title));
    rows.forEach(([label, value, isLtr]) => box.append(pair(label, value, { ltr: isLtr })));
    return box;
  }

  function cards(data) {
    const grid = el("section", "sys-cards");
    grid.setAttribute("aria-label", "الحالة الفنية");
    const version = data.cards.version;
    const managed = data.managed || {};
    grid.append(card("النسخة المنشورة", [
      ["الوضع", managed.mode || "غير معروف", false],
      ["الإصدار", version.commit, true],
      ["نسخة قاعدة البيانات", version.revision, true],
      ["بصمة الإعدادات", managed.fingerprint || "غير معروف", true],
      ["الإعدادات", managed.matches === true ? "مطابقة لملفات الإعدادات" : managed.matches === false ? "غير مطابقة" : "غير معروف", false],
      ["سُجّلت في", version.recorded_at, false],
    ]));
    const backup = data.cards.backup;
    grid.append(card("آخر نسخة احتياطية", [
      ["الوقت", backup.when, false],
      ["الحجم", backup.size, false],
    ]));
    const tasks = data.cards.tasks;
    const taskCard = card("المهام المجدولة", [
      ["الحالة", tasks.running === true ? "تعمل" : tasks.running === false ? "متوقفة" : "غير معروف", false],
      ["عدد المهام", tasks.count === null || tasks.count === undefined ? "غير معروف" : String(tasks.count), false],
    ]);
    const list = el("ul", "sys-task-list");
    (tasks.items || []).forEach(item => {
      // «<task name> — الموعد القادم: <time>». The dash is decoration only and is hidden from screen readers.
      const row = el("li", "sys-task-row");
      const dash = el("span", "sys-task-sep", "—");
      dash.setAttribute("aria-hidden", "true");
      const next = el("span", "sys-task-next");
      next.append(el("span", "sys-task-next-label", "الموعد القادم:"), el("span", "sys-task-next-value", item.next_run));
      row.append(el("span", "sys-task-name", item.label), dash, next);
      list.append(row);
    });
    if (list.children.length) taskCard.append(list);
    grid.append(taskCard);
    return grid;
  }

  // One source: its state first, then the plain reason or note, the last successful run, the last attempt,
  // the success rate, and what the latest run read. Technical details appear only when the server sends them.
  function sourceRow(row) {
    const item = el("li", "sys-source-row sys-source-" + (STATE_TONE[row.state] || "info"));
    const head = el("div", "sys-source-head");
    const dot = el("span", "sys-dot sys-dot-" + (STATE_TONE[row.state] || "info"));
    dot.setAttribute("aria-hidden", "true");
    head.append(dot, el("span", "sys-source-name", row.name), el("span", "sys-source-state", row.state));
    item.append(head);
    item.append(el("p", "sys-source-description", row.description));
    if (row.reason) item.append(pair("السبب", row.reason));
    if (row.note) item.append(pair("ملاحظة", row.note));
    if (row.backing_off) item.append(pair("إعادة المحاولة", row.retry_gap));
    item.append(pair("آخر نجاح", row.last_success));
    item.append(pair("آخر محاولة", row.last_run + (row.run_duration ? " · المدة: " + row.run_duration : "")));
    if (row.read_text) item.append(pair("آخر قراءة", row.read_text));
    item.append(pair(row.success_label, row.success_value));
    if (row.technical) {
      const details = el("details", "sys-technical");
      details.append(el("summary", "", "تفاصيل للفريق التقني"));
      const t = row.technical;
      details.append(pair("رمز الاستجابة", t.http_status ? String(t.http_status) : "لا يوجد", { ltr: true }));
      details.append(pair("نوع الخطأ", t.error_type || "غير مسجل", { ltr: true }));
      details.append(pair("الخطوة المتعثرة", t.failing_step || "غير مسجلة", { ltr: true }));
      item.append(details);
    }
    return item;
  }

  function sources(data) {
    const box = el("section", "sys-box");
    box.append(el("h2", "sys-box-title", "حالة المصادر · آخر 30 يوماً"));
    const list = el("ul", "sys-list");
    data.sources.forEach(row => list.append(sourceRow(row)));
    if (!data.sources.length) list.append(el("li", "sys-empty", "لا توجد مصادر"));
    box.append(list);
    return box;
  }

  function storage(data) {
    const box = el("section", "sys-box");
    box.append(el("h2", "sys-box-title", "التخزين"));
    const stats = el("div", "sys-stats");
    [["حجم قاعدة البيانات", data.storage.database], ["حجم المرفقات", data.storage.attachments],
     ["المساحة الحرة على القرص", data.storage.free_percent === null || data.storage.free_percent === undefined ? "غير متاح" : `${String(data.storage.free_percent).replace(".", ",")}%`]]
      .forEach(([label, value]) => {
        const stat = el("div", "sys-stat");
        stat.append(el("b", "", value), el("span", "", label));
        stats.append(stat);
      });
    box.append(stats);
    return box;
  }

  function security(data, canExport) {
    const box = el("section", "sys-box");
    box.append(el("h2", "sys-box-title", "سجل الأمان"));
    if (!data.security.length) box.append(el("p", "sys-empty", "لا توجد أحداث أمان مسجلة"));
    else {
      const list = el("ul", "sys-list");
      data.security.forEach(row => list.append(pair(row.at, row.text, { tag: "li", cls: "sys-pair-event" })));
      box.append(list);
    }
    if (canExport) {
      box.append(el("p", "sys-note", "تصدير سجل التغييرات (Excel) متاح من إعدادات المنصة."));
    } else {
      box.append(el("p", "sys-note", "تصدير سجل التغييرات (Excel) متاح للمشرف فقط."));
    }
    return box;
  }

  function releaseBox(data) {
    const release = data.release || {};
    const box = el("section", "sys-release sys-release-" + (release.tone || "info"));
    box.setAttribute("aria-label", "فحص النشر");
    box.append(el("h2", "sys-release-text", release.text || "فحص النشر: لم يُجرَ بعد"));
    if (release.at) box.append(pair("وقت الفحص", release.at, { cls: "sys-pair-strip" }));
    (release.failures || []).forEach(item => box.append(el("p", "sys-note", item)));
    if (data.can_recheck) {
      const button = el("button", "sys-recheck", "إعادة الفحص");
      button.type = "button";
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const response = await fetch("/api/system-monitor/release-check", { method: "POST", credentials: "same-origin", headers: { "X-Sharakat-Client": "editor" } });
          const result = await response.json().catch(() => ({}));
          box.append(el("p", "sys-note", result.text || "تعذّر بدء الفحص."));
        } catch (error) {
          box.append(el("p", "sys-note", "تعذّر بدء الفحص. حاول مرة أخرى."));
        }
        button.disabled = false;
      });
      box.append(button);
    }
    return box;
  }

  function render(data) {
    const root = document.getElementById("systemBody");
    if (!root) return;
    root.replaceChildren();
    root.append(el("p", "sys-eyebrow", "الإدارة التقنية"));
    root.append(el("h1", "sys-title", "مراقبة النظام"));
    root.append(strip(data));
    root.append(releaseBox(data));
    root.append(cards(data));
    const grid = el("div", "sys-grid");
    grid.append(sources(data), storage(data), security(data, data.can_export));
    root.append(grid);
  }

  async function load() {
    const root = document.getElementById("systemBody");
    if (!root) return;
    try {
      const response = await fetch("/api/system-monitor", { credentials: "same-origin" });
      if (!response.ok) throw new Error("forbidden");
      render(await response.json());
    } catch (error) {
      root.replaceChildren(el("p", "sys-empty", "لا يمكن عرض مراقبة النظام الآن. أعد تحميل الصفحة أو تواصل مع المسؤول."));
    }
  }

  function start() {
    stop();
    if (document.visibilityState === "hidden") return;
    timer = window.setInterval(load, REFRESH_MS);
  }

  function stop() {
    if (timer !== null) window.clearInterval(timer);
    timer = null;
  }

  // The refresh pauses while the tab is hidden and resumes (with one fresh load) when it is shown again.
  document.addEventListener("visibilitychange", () => {
    if (!document.getElementById("view-system")?.classList.contains("visible")) return;
    if (document.visibilityState === "hidden") stop();
    else { load(); start(); }
  });

  function loadSystemMonitor() {
    load();
    start();
  }

  window.loadSystemMonitor = loadSystemMonitor;
  window.stopSystemMonitor = stop;
})();
