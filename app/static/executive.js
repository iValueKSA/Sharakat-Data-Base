/* Executive dashboard. Two modes, one layout:
 * - live: numbers come from GET /api/executive (the Python summary, app/executive_summary.py);
 * - embedded: the single-file export carries the rows; this file recomputes the same summary.
 * The embedded summary mirrors summarize()/insights() in app/executive_summary.py rule for rule.
 */
(function () {
  const PRIORITY = ["السياحة", "الخدمات اللوجستية", "الزراعة", "الثقافة"];
  const PRIORITY_CLASS = { "السياحة": "", "الخدمات اللوجستية": "is-oasis", "الزراعة": "is-lomy", "الثقافة": "is-bisht" };
  const KINDS = { tender: "منافسة", open: "فرصة مفتوحة", uncertain: "قيد التحقق" };
  const ALL = "الكل";
  const FILTER_KEYS = [["sector", "القطاع"], ["owner", "الجهة المالكة"], ["kind", "نوع الفرصة"]];

  const num = (value) => Number(value || 0).toLocaleString("en-US");
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

  function roundOne(x) {
    // Python round(x, 1) is half-to-even on the decimal value; mirror it for exact .x5 ties.
    const scaled = x * 10;
    const floor = Math.floor(scaled);
    if (Math.abs(scaled - floor - 0.5) < 1e-9) return (floor % 2 === 0 ? floor : floor + 1) / 10;
    return Math.round(scaled) / 10;
  }
  const share = (count, total) => (total ? roundOne((count / total) * 100) : 0);
  // One decimal place, as Python prints a rounded float (0.0, 6.1, 89.0).
  const pct = (x) => Number(x).toFixed(1);

  function shareWords(fraction) {
    if (fraction >= 0.9) return "الغالبية العظمى";
    if (fraction >= 0.8) return "أربعة أخماس";
    if (fraction >= 0.75) return "ثلاثة أرباع";
    if (fraction >= 0.6) return "نحو الثلثين";
    if (fraction >= 0.5) return "نحو النصف";
    return "";
  }

  function countBy(items, keyOf) {
    const map = new Map();
    items.forEach((item) => { const key = keyOf(item); map.set(key, (map.get(key) || 0) + 1); });
    return map;
  }
  function topN(map, n) {
    // Stable: ties keep first-seen order, as Counter.most_common does.
    return [...map.entries()].sort((a, b) => b[1] - a[1]).slice(0, n);
  }

  function matches(row, f) {
    return (f.sector === ALL || row.authority === f.sector) && (f.owner === ALL || row.owner === f.owner) && (f.kind === ALL || row.kind === f.kind);
  }

  function summarize(rows, filters) {
    const f = { sector: filters.sector || ALL, owner: filters.owner || ALL, kind: filters.kind || ALL };
    const selected = rows.filter((row) => matches(row, f));
    const total = selected.length;
    const kinds = countBy(selected, (r) => r.kind);
    const priorityCounts = countBy(selected, (r) => r.authority);
    const priority = PRIORITY.map((s) => ({ sector: s, count: priorityCounts.get(s) || 0, share: share(priorityCounts.get(s) || 0, total) }));
    const priorityTotal = priority.reduce((sum, p) => sum + p.count, 0);
    const assetMap = new Map();
    selected.forEach((r) => (r.assets ? r.assets.split("؛ ") : []).forEach((a) => assetMap.set(a, (assetMap.get(a) || 0) + 1)));
    const topAssets = topN(assetMap, 4);
    const assetSum = [...assetMap.values()].reduce((a, b) => a + b, 0);
    const otherAssets = assetSum - topAssets.reduce((sum, [, c]) => sum + c, 0);
    const buckets = { d7: 0, d14: 0, d30: 0, later: 0, undated: 0 };
    let closing30 = 0;
    const dated = [];
    selected.forEach((r) => {
      if (r.days === null || r.days === undefined) { buckets.undated += 1; return; }
      if (r.days < 0) return;
      if (r.days <= 7) buckets.d7 += 1; else if (r.days <= 14) buckets.d14 += 1; else if (r.days <= 30) buckets.d30 += 1; else buckets.later += 1;
      if (r.days <= 30) closing30 += 1;
      dated.push([r.days, r]);
    });
    dated.sort((a, b) => a[0] - b[0] || a[1].id - b[1].id);
    const nearest = dated.slice(0, 3).map(([days, r]) => ({ id: r.id, title: r.title, owner: r.owner, deadline: r.deadline, days }));
    const booklets = selected.filter((r) => r.booklet).length;
    const ownerMap = countBy(selected, (r) => r.owner);
    const ownerTop = topN(ownerMap, 1)[0] || [null, 0];
    const top = { name: ownerTop[0], count: ownerTop[1], share: share(ownerTop[1], total) };
    const result = {
      filters: f, total,
      kinds: { tender: kinds.get(KINDS.tender) || 0, open: kinds.get(KINDS.open) || 0, uncertain: kinds.get(KINDS.uncertain) || 0 },
      closing_30: closing30, closing_nearest: nearest.length ? nearest[0].deadline : null,
      booklets, booklet_share: share(booklets, total),
      priority, priority_total: priorityTotal, priority_share: share(priorityTotal, total),
      assets: { top: topAssets.map(([name, count]) => ({ name, count, share: share(count, total) })), other: { count: otherAssets, share: share(otherAssets, total) } },
      deadline_buckets: buckets, nearest, top_owner: top,
    };
    result.insights = insights(result);
    return result;
  }

  function insights(s) {
    const out = [];
    const total = s.total;
    if (total === 0) return [{ rule: "EMPTY", text: "لا توجد فرص متاحة ضمن المرشّحات الحالية." }];
    s.priority.forEach((p) => { if (p.count === 0) out.push({ rule: "R1", text: `فجوة: لا توجد فرص متاحة في قطاع ${p.sector} ضمن المرشّحات الحالية.`, gap: true }); });
    if (s.assets.top.length) {
      const top = s.assets.top[0];
      const words = shareWords(top.count / total);
      if (words) out.push({ rule: "R2", text: `${words} الفرص المتاحة (${top.count} من ${total}) من نوع «${top.name}».` });
    }
    if (s.top_owner.name) {
      const words = shareWords(s.top_owner.count / total);
      out.push({ rule: "R3", text: words ? `${s.top_owner.name} تطرح ${words} الفرص المتاحة (${s.top_owner.count} من ${total}).` : `الجهة الأكثر طرحًا: ${s.top_owner.name} (${pct(s.top_owner.share)}%).` });
    }
    if (s.closing_30 > 0) out.push({ rule: "R4", text: `${s.closing_30} فرصة تنتهي خلال 30 يومًا، أقربها بتاريخ ${s.closing_nearest}.` });
    if (total && s.booklet_share < 10) out.push({ rule: "R5", text: `نسبة الفرص ذات الكراسة المنشورة منخفضة (${pct(s.booklet_share)}%).` });
    return out;
  }

  function options(rows) {
    const uniq = (values) => [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b, "ar"));
    return { sector: [ALL, ...uniq(rows.map((r) => r.authority))], owner: [ALL, ...uniq(rows.map((r) => r.owner))], kind: [ALL, ...uniq(rows.map((r) => r.kind))] };
  }

  function readFilters() {
    const params = new URLSearchParams(location.search);
    return { sector: params.get("sector") || ALL, owner: params.get("owner") || ALL, kind: params.get("kind") || ALL };
  }
  function writeFilters(filters, embedded) {
    if (embedded) return;
    const params = new URLSearchParams(location.search);
    params.set("view", "executive");
    ["sector", "owner", "kind"].forEach((k) => { if (filters[k] && filters[k] !== ALL) params.set(k, filters[k]); else params.delete(k); });
    history.replaceState(null, "", `${location.pathname}?${params.toString()}`);
  }

  function renderPills(filters, opts) {
    return FILTER_KEYS.map(([key, label]) => {
      const active = filters[key] && filters[key] !== ALL;
      const items = (opts[key] || [ALL]).map((v) => `<option value="${esc(v)}"${v === (filters[key] || ALL) ? " selected" : ""}>${esc(v === ALL ? "الكل" : v)}</option>`).join("");
      return `<label class="ex-pill${active ? " is-active" : ""}"><span>${esc(label)}</span><select data-filter="${key}" aria-label="${esc(label)}">${items}</select></label>`;
    }).join("");
  }

  function renderPriorityTiles(s) {
    return s.priority.map((p) => {
      const cls = PRIORITY_CLASS[p.sector] || "";
      if (p.count === 0) return `<div class="ex-tile is-gap"><p class="ex-tile-name">${esc(p.sector)}</p><p class="ex-tile-note">فجوة: لا توجد فرص متاحة</p></div>`;
      return `<div class="ex-tile ${cls}"><p class="ex-tile-name">${esc(p.sector)}</p><p class="ex-tile-count">${num(p.count)}</p><p class="ex-tile-note">${num(p.share)}% من الفرص المتاحة</p></div>`;
    }).join("");
  }

  function renderAssets(s) {
    const max = Math.max(1, ...s.assets.top.map((a) => a.count), s.assets.other.count);
    const colors = ["var(--ex-sea)", "var(--ex-oasis)", "var(--ex-lomy)", "var(--ex-qara)"];
    const rows = s.assets.top.map((a, i) => `<div class="ex-bar-row"><p class="ex-bar-name">${esc(a.name)}</p><div class="ex-bar-track"><div class="ex-bar-fill" style="width:${(a.count / max) * 100}%;background:${colors[i]}"></div></div><span class="ex-bar-value">${num(a.count)}</span></div>`).join("");
    const other = s.assets.other.count ? `<div class="ex-bar-row"><p class="ex-bar-name">أنواع أخرى</p><div class="ex-bar-track"><div class="ex-bar-fill" style="width:${(s.assets.other.count / max) * 100}%;background:var(--ex-jass)"></div></div><span class="ex-bar-value">${num(s.assets.other.count)}</span></div>` : "";
    return s.assets.top.length || other ? `<div class="ex-bars">${rows}${other}</div>` : '<p class="ex-empty">لا توجد أنواع أصول ضمن المرشّحات الحالية.</p>';
  }

  function renderDeadlines(s) {
    const b = s.deadline_buckets;
    const max = Math.max(1, b.d7, b.d14, b.d30);
    const bar = (label, count, color) => `<div class="ex-bar-row"><p class="ex-bar-name">${esc(label)}</p><div class="ex-bar-track"><div class="ex-bar-fill" style="width:${(count / max) * 100}%;background:${color}"></div></div><span class="ex-bar-value">${num(count)}</span></div>`;
    const near = s.nearest.length ? s.nearest.map((r) => `<div class="ex-near-row"><p class="ex-near-title" title="${esc(r.title)}">${esc(r.title)}</p><span class="ex-near-days">${num(r.days)} يوم</span><p class="ex-near-meta">${esc(r.owner)} · ${esc(r.deadline)}</p></div>`).join("") : '<p class="ex-empty">لا توجد مواعيد قادمة ضمن المرشّحات الحالية.</p>';
    return `<div class="ex-bars">${bar("خلال 7 أيام", b.d7, "var(--ex-red-rice)")}${bar("8–14 يومًا", b.d14, "var(--ex-bisht)")}${bar("15–30 يومًا", b.d30, "var(--ex-sea)")}</div><div class="ex-near">${near}</div>`;
  }

  function renderStage(s, meta, opts, filters, embedded) {
    const total = s.total;
    const splitTotal = s.kinds.tender + s.kinds.open || 1;
    const tenderPct = (s.kinds.tender / splitTotal) * 100;
    const openPct = (s.kinds.open / splitTotal) * 100;
    const insightItems = s.insights.slice(0, 4).map((i) => `<p class="ex-insight${i.gap ? " is-gap" : ""}">${esc(i.text)}</p>`).join("");
    const top = s.top_owner;
    const priorityKpi = s.priority_total;
    return `
<div class="ex-viewport" id="exViewport">
 <div class="ex-stage" id="exStage">
  <header class="ex-band ex-header">
    ${meta.logoHtml}
    <div class="ex-title-block"><h1 class="ex-title">لوحة الفرص الاستثمارية</h1><p class="ex-subtitle">محافظة الأحساء · من المصادر الرسمية</p></div>
    <div class="ex-pills">${renderPills(filters, opts)}</div>
    <div class="ex-updated">آخر تحديث: ${esc(meta.lastUpdate)}</div>
    ${embedded ? "" : '<a class="ex-fullscreen" href="/api/export/executive.html" download>تنزيل اللوحة (HTML تفاعلي)</a><button type="button" class="ex-fullscreen" id="exFullscreen">عرض بملء الشاشة</button>'}
  </header>
  <section class="ex-hero">
    <div class="ex-hero-card">
      <p class="ex-hero-number">${num(total)}</p>
      <p class="ex-hero-label">فرصة استثمارية متاحة</p>
      <div class="ex-split" role="img" aria-label="منافسة ${num(s.kinds.tender)} وفرصة مفتوحة ${num(s.kinds.open)}"><span style="width:${tenderPct}%;background:var(--ex-sea)"></span><span style="width:${openPct}%;background:var(--ex-bisht)"></span></div>
      <div class="ex-split-legend"><span>منافسة: <b>${num(s.kinds.tender)}</b></span><span>فرصة مفتوحة: <b>${num(s.kinds.open)}</b></span></div>
    </div>
    <div class="ex-insights"><h3>أبرز الملاحظات</h3>${insightItems || '<p class="ex-empty">لا توجد ملاحظات ضمن المرشّحات الحالية.</p>'}</div>
  </section>
  <section class="ex-kpis">
    <article class="ex-kpi" style="border-top-color:var(--ex-red-rice)"><p class="ex-kpi-label">تنتهي خلال 30 يومًا</p><p class="ex-kpi-value" style="color:var(--ex-red-rice)">${num(s.closing_30)}</p><p class="ex-kpi-sub">${s.closing_nearest ? `أقربها ${esc(s.closing_nearest)}` : "لا توجد مواعيد قادمة"}</p></article>
    <article class="ex-kpi" style="border-top-color:var(--ex-oasis)"><p class="ex-kpi-label">لها كراسة منشورة</p><p class="ex-kpi-value" style="color:var(--ex-oasis)">${num(s.booklets)}</p><p class="ex-kpi-sub">${num(s.booklet_share)}% من الفرص المتاحة</p></article>
    <article class="ex-kpi" style="border-top-color:var(--ex-bisht)"><p class="ex-kpi-label">في القطاعات ذات الأولوية</p><p class="ex-kpi-value" style="color:var(--ex-qara)">${num(priorityKpi)}</p><p class="ex-kpi-sub">${num(s.priority_share)}% من الفرص المتاحة</p></article>
    <article class="ex-kpi" style="border-top-color:var(--ex-depth)"><p class="ex-kpi-label">الجهة الأكثر طرحًا</p><p class="ex-kpi-value" style="font-size:26px">${esc(top.name || "لا توجد")}</p><p class="ex-kpi-sub">${num(top.count)} فرصة · ${num(top.share)}%</p></article>
  </section>
  <section class="ex-panels">
    <div class="ex-panel"><h2>القطاعات ذات الأولوية</h2><div class="ex-tiles">${renderPriorityTiles(s)}</div></div>
    <div class="ex-panel"><h2>حسب نوع الأصل</h2>${renderAssets(s)}</div>
    <div class="ex-panel"><h2>مواعيد الإغلاق القريبة</h2>${renderDeadlines(s)}${embedded ? "" : '<p class="ex-link"><a class="ex-link" href="?view=opportunities">عرض كل الفرص</a></p>'}</div>
  </section>
  <footer class="ex-band ex-footer"><span>هيئة تطوير الأحساء</span><span>بيانات بتاريخ ${esc(meta.asOf)}</span></footer>
 </div>
</div>`;
  }

  function fit(stage, viewport) {
    const scale = Math.min(viewport.clientWidth / 1920, viewport.clientHeight / 1080);
    const dx = (viewport.clientWidth - 1920 * scale) / 2;
    const dy = (viewport.clientHeight - 1080 * scale) / 2;
    stage.style.transformOrigin = "top left";
    stage.style.transform = `translate(${dx}px, ${dy}px) scale(${scale})`;
  }

  function bind(root, state) {
    root.querySelectorAll("select[data-filter]").forEach((select) => {
      select.addEventListener("change", () => {
        state.filters[select.dataset.filter] = select.value;
        state.refresh();
      });
    });
    const full = root.querySelector("#exFullscreen");
    if (full) full.addEventListener("click", () => {
      const el = root.querySelector("#exViewport");
      (el.requestFullscreen ? el.requestFullscreen() : Promise.reject()).catch(() => {});
    });
    const stage = root.querySelector("#exStage"), viewport = root.querySelector("#exViewport");
    const onResize = () => fit(stage, viewport);
    window.addEventListener("resize", onResize);
    document.addEventListener("fullscreenchange", onResize);
    onResize();
  }

  async function mount(root, options) {
    const embedded = options.mode === "embedded";
    const state = { filters: readFilters(), refresh: null };
    const logoHtml = options.logoHtml || '<img src="/static/brand/ahda-logo-inverse.svg" alt="هيئة تطوير الأحساء" class="ex-logo" />';
    if (embedded) {
      const data = options.data;
      const opts = options_(data.rows);
      state.refresh = () => {
        const s = summarize(data.rows, state.filters);
        root.innerHTML = renderStage(s, { logoHtml, lastUpdate: data.last_update, asOf: data.as_of }, opts, state.filters, true);
        bind(root, state);
      };
      state.refresh();
      return;
    }
    state.refresh = async () => {
      writeFilters(state.filters, false);
      const params = new URLSearchParams();
      ["sector", "owner", "kind"].forEach((k) => { if (state.filters[k] !== ALL) params.set(k, state.filters[k]); });
      const response = await fetch(`/api/executive?${params.toString()}`, { credentials: "same-origin" });
      if (response.status === 401) { window.location.search = "?view=overview"; return; }
      if (!response.ok) { root.innerHTML = '<p class="ex-empty">تعذر تحميل البيانات. أعد المحاولة.</p>'; return; }
      const data = await response.json();
      root.innerHTML = renderStage(data, { logoHtml, lastUpdate: data.last_update_display || "", asOf: data.as_of }, data.options, state.filters, false);
      bind(root, state);
    };
    await state.refresh();
  }

  function options_(rows) { return options(rows); }

  window.AHDAExecutive = { mount, summarize, insights, shareWords, options: options_ };
})();
