// «الإحاطة التنفيذية» (exec_view). Everything on the page comes from /api/executive-briefing, which the server gates
// with exec_view. Text is set with textContent only; links are the server's own relative addresses.
(function () {
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function kpiCard(kpi) {
    const card = el("article", "exec-kpi");
    card.append(el("h2", "exec-kpi-label", kpi.label));
    const number = el("a", "exec-kpi-number", kpi.number);
    number.href = kpi.href;
    card.append(number, el("span", "exec-kpi-line"), el("p", "exec-kpi-sentence", kpi.sentence));
    return card;
  }

  function pointItem(point) {
    const item = el("li", "exec-point");
    const link = el("a", "exec-point-link", point.text);
    link.href = point.href;
    item.append(link, el("span", "exec-point-caption", point.caption));
    return item;
  }

  function render(data) {
    const root = document.getElementById("execBody");
    if (!root) return;
    root.replaceChildren();
    root.append(el("p", "exec-eyebrow", data.header));
    root.append(el("h1", "exec-title", data.title));
    if (!data.seeded) {
      root.append(el("p", "exec-note", data.message));
      return;
    }
    const kpis = el("section", "exec-kpis");
    kpis.setAttribute("aria-label", "الأرقام الرئيسية");
    data.kpis.forEach(kpi => kpis.append(kpiCard(kpi)));
    root.append(kpis);

    const points = el("section", "exec-points-box");
    points.append(el("h2", "exec-section-title", "ثلاث نقاط للقرار"));
    if (data.points.length) {
      const list = el("ul", "exec-points");
      data.points.forEach(point => list.append(pointItem(point)));
      points.append(list);
    } else {
      points.append(el("p", "exec-empty", data.empty_text));
    }
    root.append(points);

    const strategy = el("a", "exec-link-card");
    strategy.href = data.strategy_href;
    strategy.append(el("span", "exec-link-title", "الاستراتيجية"), el("span", "exec-link-text", data.strategy_text));
    root.append(strategy);
    root.append(el("p", "exec-note", data.detail_note));
  }

  async function loadExecutiveBriefing() {
    const root = document.getElementById("execBody");
    if (!root) return;
    try {
      const response = await fetch("/api/executive-briefing", { credentials: "same-origin" });
      if (!response.ok) throw new Error("forbidden");
      render(await response.json());
    } catch (error) {
      root.replaceChildren(el("p", "exec-note", "لا يمكن عرض الإحاطة الآن. أعد تحميل الصفحة أو تواصل مع المسؤول."));
    }
  }

  window.loadExecutiveBriefing = loadExecutiveBriefing;
})();
