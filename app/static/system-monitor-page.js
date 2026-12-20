// «مراقبة النظام» (system_monitor_view). Everything comes from /api/system-monitor, which the server gates.
// Text is written with textContent only. Nothing here shows a secret, a path or an address.
(function () {
  const REFRESH_MS = 60000;
  const STATE_TONE = { "يعمل": "success", "متوقف": "danger", "محجوب": "warning", "بانتظار المراجعة": "warning" };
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

  function strip(data) {
    const box = el("section", "sys-strip sys-strip-" + data.strip.tone);
    box.setAttribute("role", "status");
    box.append(el("h2", "sys-strip-text", data.strip.text));
    box.append(el("p", "sys-strip-sub", "آخر فحص: " + data.checked_at));
    return box;
  }

  function card(title, rows) {
    const box = el("article", "sys-card");
    box.append(el("h3", "sys-card-title", title));
    rows.forEach(([label, value, isLtr]) => {
      const line = el("div", "sys-card-row");
      line.append(el("span", "sys-card-label", label));
      line.append(isLtr ? ltr("b", "sys-card-value sys-mono", value) : el("b", "sys-card-value", value));
      box.append(line);
    });
    return box;
  }

  function cards(data) {
    const grid = el("section", "sys-cards");
    grid.setAttribute("aria-label", "الحالة الفنية");
    const version = data.cards.version;
    grid.append(card("النسخة المنشورة", [
      ["الإصدار", version.commit, true],
      ["نسخة قاعدة البيانات", version.revision, true],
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
      const row = el("li", "sys-task-row");
      row.append(el("span", "sys-task-label", item.label), el("span", "sys-task-next", "الموعد القادم: " + item.next_run));
      list.append(row);
    });
    if (list.children.length) taskCard.append(list);
    grid.append(taskCard);
    return grid;
  }

  function sources(data) {
    const box = el("section", "sys-box");
    box.append(el("h2", "sys-box-title", "حالة المصادر · آخر 30 يوماً"));
    const list = el("ul", "sys-list");
    data.sources.forEach(row => {
      const item = el("li", "sys-source-row");
      const dot = el("span", "sys-dot sys-dot-" + (STATE_TONE[row.state] || "success"));
      dot.setAttribute("aria-hidden", "true");
      item.append(dot, el("span", "sys-source-name", row.name));
      const state = el("span", "sys-source-state", row.state + (row.note ? " · " + row.note : ""));
      item.append(state, el("span", "sys-source-count", row.success_text), el("span", "sys-source-last", "آخر تشغيل: " + row.last_run));
      list.append(item);
    });
    if (!data.sources.length) list.append(el("li", "sys-empty", "لا توجد مصادر مفعّلة"));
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
      data.security.forEach(row => {
        const item = el("li", "sys-security-row");
        item.append(el("span", "sys-security-time", row.at), el("span", "sys-security-text", row.text));
        list.append(item);
      });
      box.append(list);
    }
    if (canExport) {
      box.append(el("p", "sys-note", "تصدير سجل التغييرات (Excel) متاح من إعدادات المنصة."));
    } else {
      box.append(el("p", "sys-note", "تصدير سجل التغييرات (Excel) متاح للمشرف فقط."));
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
