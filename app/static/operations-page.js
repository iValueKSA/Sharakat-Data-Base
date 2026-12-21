// «المتابعة التشغيلية» (ops_view). Everything comes from /api/operations-briefing, which the server gates with ops_view.
// Text is set with textContent only. No staff names and no per-person numbers are shown.
(function () {
  const TONE_CLASS = { success: "ops-tone-success", warning: "ops-tone-warning", danger: "ops-tone-danger" };

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function banner(data) {
    const strip = el("section", "ops-banner ops-banner-" + data.banner.tone);
    const copy = el("div", "ops-banner-copy");
    copy.append(el("h2", "ops-banner-title", data.banner.text));
    if (data.banner.sub) copy.append(el("p", "ops-banner-sub", data.banner.sub));
    strip.append(copy);
    if (data.banner.button) {
      const action = el("a", "ops-outline-button", data.banner.button);
      action.href = data.banner.href;
      strip.append(action);
    }
    return strip;
  }

  function qualityDetails(data) {
    const details = el("details", "ops-details");
    details.append(el("summary", "", "عرض الفرص حسب المشكلة"));
    Object.keys(data.details.quality).forEach(key => {
      const rows = data.details.quality[key];
      const group = el("div", "ops-group");
      group.append(el("h4", "", `${data.details.quality_labels[key]} (${data.details.quality_total[key]})`));
      if (!rows.length) group.append(el("p", "ops-empty", "لا توجد حالات"));
      else {
        const list = el("ul", "ops-list");
        rows.forEach(row => list.append(el("li", "", row.title)));
        group.append(list);
      }
      details.append(group);
    });
    return details;
  }

  function card(item, data) {
    const box = el("article", "ops-card " + (TONE_CLASS[item.tone] || ""));
    box.append(el("h3", "ops-card-title", item.title));
    const number = el("a", "ops-card-number", item.number);
    number.href = item.href;
    box.append(number, el("p", "ops-card-sub", item.sub));
    if (item.key === "quality") box.append(qualityDetails(data));
    return box;
  }

  function oldest(data) {
    const box = el("section", "ops-box");
    box.append(el("h2", "ops-box-title", "أقدم العناصر بانتظار قرارك"));
    if (!data.oldest.length) {
      box.append(el("p", "ops-empty", "لا توجد عناصر بانتظار قرارك"));
      return box;
    }
    const list = el("ul", "ops-list");
    data.oldest.forEach(row => {
      const item = el("li", "ops-oldest-row");
      const dot = el("span", "ops-dot ops-dot-" + row.tone);
      dot.setAttribute("aria-hidden", "true");
      const link = el("a", "ops-oldest-link", row.title);
      link.href = row.href;
      const sep = el("span", "ops-oldest-sep", "·");
      sep.setAttribute("aria-hidden", "true");
      item.append(dot, el("span", "ops-oldest-type", row.type), link, sep, el("span", "ops-oldest-age", row.age_text));
      list.append(item);
    });
    box.append(list);
    return box;
  }

  function funnel(data) {
    const box = el("section", "ops-box");
    box.append(el("h2", "ops-box-title", "مسار الفرص"));
    const list = el("ol", "ops-funnel");
    data.funnel.forEach(stage => {
      const row = el("li", "ops-stage");
      row.append(el("span", "ops-stage-label", stage.label));
      if (stage.count === null) row.append(el("span", "ops-stage-missing", stage.text));
      else {
        row.append(el("b", "ops-stage-count", String(stage.count)));
        const track = el("div", "ops-stage-track rtl-bar");
        const fill = el("span", "ops-stage-fill rtl-bar-fill");
        fill.style.width = `${stage.share}%`;
        track.append(fill);
        row.append(track);
        if (stage.conversion_text) row.append(el("span", "ops-stage-conversion", `${stage.conversion_text} من المرحلة السابقة`));
      }
      list.append(row);
    });
    box.append(list);
    return box;
  }

  function weekly(data) {
    const box = el("section", "ops-box ops-weekly");
    box.append(el("h2", "ops-box-title", "تقرير الأسبوع"));
    box.append(el("p", "ops-empty", data.weekly.label));
    const stats = el("div", "ops-stats");
    [["جديدة هذا الأسبوع", data.weekly.new_total], ["قرارات تم اتخاذها", data.weekly.decisions],
     [`أقدم من ${data.stale_days} يوماً`, data.weekly.older]].forEach(([label, value]) => {
      const stat = el("div", "ops-stat");
      stat.append(el("b", "", String(value)), el("span", "", label));
      stats.append(stat);
    });
    box.append(stats);
    const pdf = el("a", "ops-outline-button", "تصدير الملخص الأسبوعي (PDF)");
    pdf.href = data.weekly.href;
    box.append(pdf);
    return box;
  }

  function render(data) {
    const root = document.getElementById("opsBody");
    if (!root) return;
    root.replaceChildren();
    root.append(el("p", "ops-eyebrow", data.header));
    root.append(el("h1", "ops-title", data.title));
    root.append(banner(data));
    const cards = el("section", "ops-cards");
    cards.setAttribute("aria-label", "الأرقام الرئيسية");
    data.cards.forEach(item => cards.append(card(item, data)));
    root.append(cards);
    const grid = el("div", "ops-grid");
    grid.append(oldest(data), funnel(data), weekly(data));
    root.append(grid);
  }

  async function loadOperationsPage() {
    const root = document.getElementById("opsBody");
    if (!root) return;
    try {
      const response = await fetch("/api/operations-briefing", { credentials: "same-origin" });
      if (!response.ok) throw new Error("forbidden");
      render(await response.json());
    } catch (error) {
      root.replaceChildren(el("p", "ops-empty", "لا يمكن عرض المتابعة الآن. أعد تحميل الصفحة أو تواصل مع المسؤول."));
    }
  }

  window.loadOperationsPage = loadOperationsPage;
})();
