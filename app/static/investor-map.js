// Investor map ("خريطة فرصي") on the platform's own map engine (geo-map.js): the same pitch, plane, projection and
// clustering rules as the overview map. Canvas only; no tiles, no libraries. The only request is the local
// governorate boundary. The pure logic (pillar height, colours, closing flag, top-5 arcs, filters, oasis bounds and
// label placement) is computed on the server in app/investors/map_view.py and tested there.
(function (global) {

  // Overlay colour comes from the --ui-bg-rgb token in ui-theme.css, so a theme change is token-only.
  function overlayRgb() {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--ui-bg-rgb").trim();
    return v || "15, 18, 36";
  }
  "use strict";

  const core = global.GeoMap && global.GeoMap.core;
  const COLOUR = { high: "#D4B07A", mid: "#2FF0E2", low: "#8A94A6", fallback: "#4FA3B5" };
  const CLUSTER_PX = 30;          // grouping radius on screen: pillars closer than this merge into one group
  const ZOOM_STEP = 1.6;
  const FLY_MS = 900;
  const TOUR_HOLD_MS = 2600;
  const LABEL_H = 22;
  const FILTERS = [["all", "الكل", "◎"], ["matched", "مطابقة لاهتماماتي", "★"], ["closing", "تغلق قريباً", "⏳"], ["saved", "قائمتي", "♥"]];

  const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  const clamp = (v, low, high) => Math.min(high, Math.max(low, v));
  const reducedMotion = () => !!(global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const easeInOut = t => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);

  function rgba(hex, alpha) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
  }
  function quadPoint(a, c, b, t) {
    const u = 1 - t;
    return { x: u * u * a.x + 2 * u * t * c.x + t * t * b.x, y: u * u * a.y + 2 * u * t * c.y + t * t * b.y };
  }
  function segmentDistance(p, a, b) {
    const dx = b.x - a.x, dy = b.y - a.y, len = dx * dx + dy * dy;
    const t = len ? clamp(((p.x - a.x) * dx + (p.y - a.y) * dy) / len, 0, 1) : 0;
    return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
  }

  function mount(host, options = {}) {
    const onOpen = options.onOpen || (() => {});
    const drawerHTML = options.drawerHTML || (() => "");
    const onCounter = options.onCounter || (() => {});
    const reduce = reducedMotion();

    host.innerHTML = `
      <div class="imap-main">
      <div class="imap-stage" dir="rtl">
        <canvas class="imap-canvas" aria-label="خريطة الفرص في الأحساء. القائمة بجانب الخريطة تعرض الفرص نفسها."></canvas>
        <div class="imap-top">
          <div class="imap-chips" role="group" aria-label="تصفية الفرص على الخريطة">
            ${FILTERS.map(([key, label, glyph]) => `<button type="button" class="imap-chip" data-filter="${key}" aria-pressed="${key === "all"}"><span aria-hidden="true">${glyph}</span> ${label}</button>`).join("")}
          </div>
          <div class="imap-tools">
            <button type="button" class="imap-tool" data-act="scope">عرض المحافظة كاملة</button>
            <button type="button" class="imap-tool" data-act="tour" ${reduce ? "disabled" : ""} title="${reduce ? "الجولة متاحة مع الحركة؛ القائمة تعرض الفرص نفسها" : ""}">جولة أفضل فرصي</button>
            <button type="button" class="imap-tool imap-tool-icon" data-act="in" aria-label="تكبير">+</button>
            <button type="button" class="imap-tool imap-tool-icon" data-act="out" aria-label="تصغير">−</button>
          </div>
        </div>
        <p class="imap-overlay" role="status" hidden></p>
        <p class="imap-counter" aria-live="polite"></p>
        <div class="imap-tour" hidden>
          <span class="imap-tour-text" aria-live="polite"></span>
          <button type="button" class="imap-tool" data-act="skip">تخطي</button>
          <button type="button" class="imap-tool" data-act="stop">إيقاف</button>
        </div>
        <div class="imap-tip" role="status" hidden></div>
        <aside class="imap-drawer" role="dialog" aria-label="تفاصيل الفرصة" hidden>
          <button type="button" class="imap-drawer-close" aria-label="إغلاق">×</button>
          <div class="imap-drawer-body"></div>
        </aside>
      </div>
      <details class="imap-legend">
        <summary>دليل الخريطة</summary>
        <ul>
          <li><i class="imap-key" style="background:${COLOUR.high}"></i>مطابقة عالية (ارتفاع العمود حسب نسبة التوافق)</li>
          <li><i class="imap-key" style="background:${COLOUR.mid}"></i>مطابقة متوسطة</li>
          <li><i class="imap-key" style="background:${COLOUR.low}"></i>مطابقة منخفضة</li>
          <li><i class="imap-key" style="background:${COLOUR.fallback}"></i>أقرب الفرص لاهتماماتك (عند عدم وجود مطابقة على الخريطة)</li>
          <li><i class="imap-key imap-key-pulse" aria-hidden="true"></i>تُغلق خلال 14 يوماً</li>
          <li><i class="imap-key imap-key-arc" aria-hidden="true"></i>أفضل خمس فرص متصلة بالمدن التي اخترتها، أو بمركز الواحة</li>
          <li><i class="imap-key imap-key-ring" aria-hidden="true"></i>دائرة مسافة المدينة المختارة</li>
        </ul>
        <p class="imap-note">حدود المحافظة من مصدر مرجعي محلي. لا تُحمَّل بلاطات خرائط من أي خدمة خارجية.</p>
      </details>
      </div>
      <ol class="imap-list" aria-label="الفرص على الخريطة"></ol>`;

    const $ = selector => host.querySelector(selector);
    const stage = $(".imap-stage"), canvas = $(".imap-canvas"), ctx = canvas.getContext("2d");
    const listEl = $(".imap-list"), drawer = $(".imap-drawer"), drawerBody = $(".imap-drawer-body");
    const tip = $(".imap-tip"), overlay = $(".imap-overlay"), counter = $(".imap-counter");
    // The legend opens on wide screens and starts collapsed on mobile (the stage is short there).
    $(".imap-legend").open = !!(global.matchMedia && global.matchMedia("(min-width: 721px)").matches);
    const tourBar = $(".imap-tour"), tourText = $(".imap-tour-text"), tourBtn = $('[data-act="tour"]'), scopeBtn = $('[data-act="scope"]');

    const S = {
      map: null, view: null, pillars: [], byId: new Map(), towns: new Map(), viewSets: {}, saved: new Set(),
      filter: "all", scope: "oasis", cam: { tx: 0, ty: 0, scale: 1, d: core.CAMERA_D }, anim: null,
      w: 320, h: 300, dpr: 1, boundary: null, boundaryBounds: null, boundaryRequested: false,
      hoverIds: new Set(), selected: null, cache: { key: "", list: [] }, tour: { on: false, idx: 0, timer: null },
      raf: 0, running: false, reduce,
    };

    // ----- data -----
    function inSet(p) {
      if (S.filter === "saved") return S.saved.has(p.id);
      return S.filter === "all" || (S.viewSets[S.filter] || new Set()).has(p.id);
    }

    function clusters(scale) {
      const key = `${S.filter}|${S.scope}|${Math.round(Math.log(scale) * 40)}|${[...S.saved].join(",")}`;
      if (S.cache.key === key) return S.cache.list;
      const items = S.pillars.filter(inSet).map(p => ({ x: p.x, y: p.y, count: 1, tender: 0, promo: 0, ids: [p.id],
        locations: new Map([[p.city || "", 1]]), pillar: p }));
      const list = core.clusterItems(items, scale, CLUSTER_PX).map(c => {
        const members = c.members.map(m => m.pillar);
        const top = members.reduce((a, b) => (b.score > a.score || (b.score === a.score && b.id < a.id) ? b : a));
        return { x: c.x, y: c.y, members, ids: members.map(m => m.id), top, colour: top.colour,
          px: Math.max(...members.map(m => m.px)), closing: members.some(m => m.closing) };
      });
      S.cache = { key, list };
      return list;
    }

    // ----- camera -----
    function baseCamera() {
      const bounds = S.scope === "governorate" && S.boundaryBounds ? S.boundaryBounds : S.view.oasis.bounds;
      return { tx: (bounds.minX + bounds.maxX) / 2, ty: (bounds.minY + bounds.maxY) / 2, scale: core.fitScale(bounds, S.w, S.h) };
    }
    function limits() {
      const bounds = S.scope === "governorate" && S.boundaryBounds ? S.boundaryBounds : S.view.oasis.bounds;
      const fit = core.fitScale(bounds, S.w, S.h);
      return { min: fit * 0.5, max: fit * 30 };
    }
    function flyTo(target, ms = FLY_MS) {
      const lim = limits();
      const to = { tx: target.tx, ty: target.ty, scale: clamp(target.scale, lim.min, lim.max) };
      if (S.reduce || ms === 0) { S.cam = { ...S.cam, ...to }; S.anim = null; draw(); return; }
      S.anim = { from: { tx: S.cam.tx, ty: S.cam.ty, scale: S.cam.scale }, to, t0: performance.now(), dur: ms };
    }
    function stepAnimation(now) {
      if (!S.anim) return;
      const a = S.anim;
      const e = easeInOut(clamp((now - a.t0) / a.dur, 0, 1));
      S.cam.tx = a.from.tx + (a.to.tx - a.from.tx) * e;
      S.cam.ty = a.from.ty + (a.to.ty - a.from.ty) * e;
      S.cam.scale = Math.exp(Math.log(a.from.scale) + (Math.log(a.to.scale) - Math.log(a.from.scale)) * e);
      if (e >= 1) S.anim = null;
    }

    // ----- drawing -----
    function drawBoundary(project) {
      if (!S.boundary) return;
      ctx.beginPath();
      S.boundary.rings.forEach(ring => {
        ring.forEach((p, i) => { const q = project(p.x, p.y, 0); if (i) ctx.lineTo(q.x, q.y); else ctx.moveTo(q.x, q.y); });
        ctx.closePath();
      });
      ctx.fillStyle = "rgba(47,240,226,0.05)"; ctx.fill();
      ctx.strokeStyle = "rgba(47,240,226,0.6)"; ctx.lineWidth = 1.4; ctx.stroke();
    }

    function drawRadar(project, now) {
      const r = S.view.radius_km;
      if (!r) return;
      S.view.towns.filter(t => t.chosen).forEach(t => {
        ctx.beginPath();
        for (let i = 0; i <= 72; i++) {
          const a = (i / 72) * Math.PI * 2, q = project(t.x + r * Math.cos(a), t.y + r * Math.sin(a), 0);
          if (i) ctx.lineTo(q.x, q.y); else ctx.moveTo(q.x, q.y);
        }
        ctx.strokeStyle = "rgba(212,176,122,0.4)"; ctx.lineWidth = 1; ctx.setLineDash([4, 5]); ctx.stroke(); ctx.setLineDash([]);
        if (!S.reduce) {
          const a0 = (now / 2600) % (Math.PI * 2), centre = project(t.x, t.y, 0);
          ctx.beginPath(); ctx.moveTo(centre.x, centre.y);
          for (let k = 0; k <= 12; k++) {
            const a = a0 - 0.7 + (k / 12) * 0.7, q = project(t.x + r * Math.cos(a), t.y + r * Math.sin(a), 0);
            ctx.lineTo(q.x, q.y);
          }
          ctx.closePath(); ctx.fillStyle = "rgba(212,176,122,0.09)"; ctx.fill();
        }
      });
    }

    function drawArcs(project, now) {
      const targets = S.view.arc_ids.map(id => S.byId.get(id)).filter(p => p && inSet(p));
      S.view.arc_sources.forEach((s, si) => {
        const base = project(s.x, s.y, 0);
        targets.forEach((p, ti) => {
          const top = project(p.x, p.y, 0);
          top.y -= p.px;
          const dist = Math.hypot(top.x - base.x, top.y - base.y);
          const control = { x: (base.x + top.x) / 2, y: Math.min(base.y, top.y) - 0.3 * dist - 20 };
          const col = COLOUR[p.colour] || COLOUR.low;
          ctx.beginPath(); ctx.moveTo(base.x, base.y); ctx.quadraticCurveTo(control.x, control.y, top.x, top.y);
          ctx.strokeStyle = rgba(col, 0.16); ctx.lineWidth = 5; ctx.stroke();
          ctx.strokeStyle = rgba(col, 0.8); ctx.lineWidth = 1.2; ctx.stroke();
          if (!S.reduce) {
            const q = quadPoint(base, control, top, ((now / 1600) + (si * 5 + ti) * 0.13) % 1);
            ctx.fillStyle = rgba(col, 0.95); ctx.beginPath(); ctx.arc(q.x, q.y, 2.2, 0, Math.PI * 2); ctx.fill();
          }
        });
      });
    }

    function drawBadge(top, count, col) {
      const cy = top.y - 17;
      ctx.beginPath(); ctx.arc(top.x, cy, 11, 0, Math.PI * 2);
      ctx.fillStyle = "#0b1420"; ctx.fill(); ctx.strokeStyle = col; ctx.lineWidth = 1.5; ctx.stroke();
      ctx.fillStyle = "#EAFDFC"; ctx.font = "700 12px Tajawal, system-ui, sans-serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(String(count), top.x, cy + 0.5);
    }

    function drawPillar(c, base, now) {
      const col = COLOUR[c.colour] || COLOUR.low;
      const top = { x: base.x, y: base.y - c.px };
      const width = c.members.length > 1 ? 8 : 6;
      const body = ctx.createLinearGradient(0, top.y, 0, base.y);
      body.addColorStop(0, rgba(col, 0.9)); body.addColorStop(1, rgba(col, 0.1));
      ctx.fillStyle = body; ctx.fillRect(base.x - width / 2, top.y, width, c.px);
      const pulse = c.closing ? (S.reduce ? 0.6 : 0.5 + 0.5 * Math.sin(now / 420)) : 0;
      const glowR = 10 + (c.closing ? 6 * pulse : 0) + (c.members.length > 1 ? 4 : 0);
      const glow = ctx.createRadialGradient(top.x, top.y, 0, top.x, top.y, glowR);
      glow.addColorStop(0, rgba(col, 0.6)); glow.addColorStop(1, rgba(col, 0));
      ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(top.x, top.y, glowR, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = col; ctx.beginPath(); ctx.arc(top.x, top.y, 4, 0, Math.PI * 2); ctx.fill();
      const selected = c.ids.includes(S.selected), hot = c.ids.some(id => S.hoverIds.has(id));
      if (selected || hot) {
        ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(top.x, top.y, 9, 0, Math.PI * 2); ctx.stroke();
      }
      if (c.members.length > 1) drawBadge(top, c.members.length, col);
    }

    function drawLabels(project) {
      const placed = [];
      const order = S.view.labels.slice().sort((a, b) => Number(b.chosen) - Number(a.chosen));
      ctx.font = "600 13px Tajawal, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      order.forEach(label => {
        const town = S.towns.get(label.name);
        if (!town) return;
        const p = project(town.x, town.y, 0);
        const w = 13 * label.name.length + 12;
        const bx = p.x + label.dx, by = p.y + label.dy;
        ctx.fillStyle = label.chosen ? "#D4B07A" : "#9fb3c2";
        ctx.beginPath(); ctx.arc(p.x, p.y, label.chosen ? 4.5 : 3.5, 0, Math.PI * 2); ctx.fill();
        const clash = placed.some(b => bx < b.x1 && b.x0 < bx + w && by < b.y1 && b.y0 < by + LABEL_H);
        // Chosen towns are always labelled, even when they clash with each other (they are placed first);
        // any other label that would overlap an already-drawn one is left out and its dot stays.
        if (clash && !label.chosen) return;
        placed.push({ x0: bx, y0: by, x1: bx + w, y1: by + LABEL_H });
        if (Math.hypot(label.dx + w / 2, label.dy + LABEL_H / 2) > 16) {
          ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(bx + w / 2, by + LABEL_H / 2);
          ctx.strokeStyle = rgba(COLOUR.mid, 0.4); ctx.lineWidth = 1; ctx.stroke();
        }
        ctx.fillStyle = `rgba(${overlayRgb()}, 0.8)`; ctx.fillRect(bx, by, w, LABEL_H);
        ctx.strokeStyle = label.chosen ? rgba(COLOUR.high, 0.9) : rgba(COLOUR.mid, 0.35); ctx.lineWidth = 1; ctx.strokeRect(bx + 0.5, by + 0.5, w - 1, LABEL_H - 1);
        ctx.fillStyle = label.chosen ? "#E3C98A" : "#d9e6ea";
        ctx.fillText(label.name, bx + w / 2, by + LABEL_H / 2 + 0.5);
      });
    }

    function draw(now = performance.now()) {
      if (!S.view) return;
      ctx.setTransform(S.dpr, 0, 0, S.dpr, 0, 0);
      ctx.clearRect(0, 0, S.w, S.h);
      const project = core.projector(S.cam, S.w, S.h);
      drawBoundary(project);
      drawRadar(project, now);
      drawArcs(project, now);
      clusters(S.cam.scale)
        .map(c => ({ c, p: project(c.x, c.y, 0) }))
        .sort((a, b) => a.p.y - b.p.y)
        .forEach(({ c, p }) => drawPillar(c, p, now));
      drawLabels(project);
    }

    function frame(now) {
      S.raf = 0;
      stepAnimation(now);
      draw(now);
      if (S.running) S.raf = requestAnimationFrame(frame);
    }
    function start() { S.running = true; if (!S.raf) S.raf = requestAnimationFrame(frame); }
    function stop() { S.running = false; cancelAnimationFrame(S.raf); S.raf = 0; }

    // ----- hit testing, hover and selection -----
    function hitAt(x, y) {
      const project = core.projector(S.cam, S.w, S.h);
      let best = null, bestDistance = 14;
      clusters(S.cam.scale).forEach(c => {
        const base = project(c.x, c.y, 0), top = { x: base.x, y: base.y - c.px };
        const d = Math.min(Math.hypot(top.x - x, top.y - y), segmentDistance({ x, y }, base, top));
        if (d <= bestDistance) { best = c; bestDistance = d; }
      });
      return best;
    }

    function setHover(c, x, y) {
      S.hoverIds = new Set(c ? c.ids : []);
      listEl.querySelectorAll(".imap-item").forEach(li => li.classList.toggle("is-hot", S.hoverIds.has(Number(li.dataset.id))));
      canvas.style.cursor = c ? "pointer" : "default";
      if (!c) { tip.hidden = true; return; }
      tip.hidden = false;
      tip.textContent = c.members.length > 1 ? `${countedNoun(c.members.length, "فرصة")} في هذا الموقع · اضغط للتكبير` : `${c.top.title} · ${c.top.score}%`;
      tip.style.left = `${clamp(x + 14, 8, S.w - 200)}px`;
      tip.style.top = `${clamp(y - 12, 8, S.h - 40)}px`;
    }

    function openDrawer(id) {
      const p = S.byId.get(id);
      if (!p) return;
      S.selected = id;
      drawerBody.innerHTML = drawerHTML(id) || `<h3>${esc(p.title)}</h3><p class="investor-status">${esc(p.deadline_label)}</p>`;
      drawer.hidden = false;
      listEl.querySelectorAll(".imap-item").forEach(li => li.classList.toggle("is-selected", Number(li.dataset.id) === id));
      const item = listEl.querySelector(`.imap-item[data-id="${id}"]`);
      if (item && item.scrollIntoView && !S.reduce) item.scrollIntoView({ block: "nearest" });
    }

    function openGroup(ids) {
      const members = ids.map(id => S.byId.get(id)).filter(Boolean);
      drawerBody.innerHTML = `<h3>${countedNoun(members.length, "فرصة")} في هذا الموقع</h3><ul class="imap-group">${members.map(m =>
        `<li><button type="button" class="imap-group-btn" data-open="${m.id}">${esc(m.title)} <small>${m.score}%</small></button></li>`).join("")}</ul>`;
      drawer.hidden = false;
      S.selected = null;
    }

    function closeDrawer() { drawer.hidden = true; S.selected = null; draw(); }

    function openPillar(id) {
      const p = S.byId.get(id);
      if (!p) return;
      flyTo({ tx: p.x, ty: p.y, scale: Math.max(S.cam.scale, core.fitScale(S.view.oasis.bounds, S.w, S.h) * 2) });
      openDrawer(id);
      onOpen(id);
    }

    // ----- tour -----
    function tourStep() {
      const ids = S.view.tour_ids;
      if (S.tour.idx >= ids.length) return endTour();
      const p = S.byId.get(ids[S.tour.idx]);
      tourText.textContent = `${S.tour.idx + 1} من ${ids.length}: ${p.title}`;
      openPillar(p.id);
      clearTimeout(S.tour.timer);
      S.tour.timer = setTimeout(() => { S.tour.idx += 1; tourStep(); }, TOUR_HOLD_MS);
    }
    function startTour() {
      if (S.reduce || !S.view.tour_ids.length) return;
      S.tour = { on: true, idx: 0, timer: null };
      tourBar.hidden = false;
      tourStep();
    }
    function endTour() {
      clearTimeout(S.tour.timer);
      S.tour.on = false;
      tourText.textContent = "انتهت الجولة";
      setTimeout(() => { if (!S.tour.on) tourBar.hidden = true; }, 1600);
    }
    function stopTour() { clearTimeout(S.tour.timer); S.tour.on = false; tourBar.hidden = true; closeDrawer(); }

    // ----- lists, filters and text -----
    function renderList() {
      listEl.innerHTML = S.pillars.map(p => `<li class="imap-item" data-id="${p.id}" tabindex="0" role="button" aria-label="${esc(p.title)}">
        <i class="imap-key" style="background:${COLOUR[p.colour] || COLOUR.low}" aria-hidden="true"></i>
        <span class="imap-item-title">${esc(p.title)}</span>
        <span class="imap-item-meta">${p.score}% · ${esc(p.deadline_label)}${p.closing ? " · تغلق قريباً" : ""}</span>
      </li>`).join("");
    }

    function applyFilter() {
      FILTERS.forEach(([key]) => {
        const btn = host.querySelector(`[data-filter="${key}"]`);
        if (btn) { btn.setAttribute("aria-pressed", String(S.filter === key)); btn.classList.toggle("is-active", S.filter === key); }
      });
      listEl.querySelectorAll(".imap-item").forEach(li => { li.hidden = !inSet(S.byId.get(Number(li.dataset.id))); });
      const shown = S.pillars.filter(inSet).length;
      let text = S.map.counter || "";
      if (S.filter !== "all") text = shown ? `${countedNoun(shown, "فرصة")} في هذا العرض · عدد الركائز على الخريطة: ${S.pillars.length}` : "لا توجد فرص في هذا العرض";
      counter.textContent = text;
      onCounter(text);
      overlay.textContent = S.map.overlay || "";
      overlay.hidden = !S.map.overlay;
    }

    function setFilter(key) {
      S.filter = key;
      S.cache = { key: "", list: [] };
      applyFilter();
      draw();
    }

    async function loadBoundary(url) {
      if (S.boundaryRequested || !url) return;
      S.boundaryRequested = true;
      try {
        const response = await fetch(url, { credentials: "same-origin" });
        if (!response.ok) throw new Error("boundary");
        const json = await response.json();
        const geometry = json.type === "FeatureCollection" ? json.features[0].geometry : (json.geometry || json);
        S.boundary = core.planeOfBoundary(geometry);
        S.boundaryBounds = S.boundary ? S.boundary.bounds : null;
        draw();
      } catch (error) {
        counter.textContent = "تعذر تحميل حدود المحافظة. الفرص والمدن المعروضة تبقى كما هي.";
      }
    }

    // ----- sizing and events -----
    function measure() {
      const rect = stage.getBoundingClientRect();
      S.w = Math.max(300, Math.round(rect.width));
      S.h = Math.max(300, Math.round(rect.height));
      S.dpr = Math.min(2, global.devicePixelRatio || 1);
      canvas.width = Math.round(S.w * S.dpr);
      canvas.height = Math.round(S.h * S.dpr);
      canvas.style.width = `${S.w}px`;
      canvas.style.height = `${S.h}px`;
      S.cache = { key: "", list: [] };
    }

    const resizeObserver = global.ResizeObserver ? new ResizeObserver(() => { if (S.view) { measure(); draw(); } }) : null;
    if (resizeObserver) resizeObserver.observe(stage);
    const visibility = global.IntersectionObserver ? new IntersectionObserver(entries => {
      entries.forEach(e => (e.isIntersecting ? start() : stop()));
    }) : null;
    if (visibility) visibility.observe(stage);

    canvas.addEventListener("pointermove", event => {
      const rect = canvas.getBoundingClientRect(), x = event.clientX - rect.left, y = event.clientY - rect.top;
      setHover(hitAt(x, y), x, y);
      draw();
    });
    canvas.addEventListener("pointerleave", () => { setHover(null); draw(); });
    canvas.addEventListener("click", event => {
      const rect = canvas.getBoundingClientRect(), x = event.clientX - rect.left, y = event.clientY - rect.top;
      const c = hitAt(x, y);
      if (!c) return;
      if (c.members.length === 1) return openPillar(c.ids[0]);
      if (S.cam.scale < limits().max * 0.9) return flyTo({ tx: c.x, ty: c.y, scale: S.cam.scale * 2.6 });
      openGroup(c.ids);
    });

    listEl.addEventListener("pointerover", event => {
      const li = event.target.closest(".imap-item");
      if (!li) return;
      S.hoverIds = new Set([Number(li.dataset.id)]);
      listEl.querySelectorAll(".imap-item").forEach(item => item.classList.toggle("is-hot", item === li));
      draw();
    });
    listEl.addEventListener("pointerleave", () => { S.hoverIds = new Set(); listEl.querySelectorAll(".is-hot").forEach(li => li.classList.remove("is-hot")); draw(); });
    listEl.addEventListener("click", event => {
      const li = event.target.closest(".imap-item");
      if (li) openPillar(Number(li.dataset.id));
    });
    listEl.addEventListener("keydown", event => {
      const li = event.target.closest(".imap-item");
      if (li && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); openPillar(Number(li.dataset.id)); }
    });

    drawer.addEventListener("click", event => {
      if (event.target.closest(".imap-drawer-close")) return closeDrawer();
      const open = event.target.closest("[data-open]");
      if (open) openPillar(Number(open.dataset.open));
    });
    const onKey = event => { if (event.key === "Escape" && !drawer.hidden) closeDrawer(); };
    document.addEventListener("keydown", onKey);

    host.querySelectorAll("[data-filter]").forEach(btn => btn.addEventListener("click", () => setFilter(btn.dataset.filter)));
    $(".imap-tools").addEventListener("click", event => {
      const act = event.target.closest("[data-act]");
      if (!act) return;
      const name = act.dataset.act;
      if (name === "scope") {
        S.scope = S.scope === "oasis" ? "governorate" : "oasis";
        scopeBtn.textContent = S.scope === "oasis" ? "عرض المحافظة كاملة" : "العودة إلى الواحة";
        S.cache = { key: "", list: [] };
        if (S.scope === "governorate" && !S.boundary) loadBoundary(S.map.boundary_url);
        flyTo(baseCamera());
      } else if (name === "tour") {
        startTour();
      } else if (name === "in" || name === "out") {
        flyTo({ tx: S.cam.tx, ty: S.cam.ty, scale: S.cam.scale * (name === "in" ? ZOOM_STEP : 1 / ZOOM_STEP) });
      }
    });
    tourBar.addEventListener("click", event => {
      const act = event.target.closest("[data-act]");
      if (!act) return;
      if (act.dataset.act === "stop") return stopTour();
      if (act.dataset.act === "skip" && S.tour.on) { S.tour.idx += 1; tourStep(); }
    });

    // ----- public -----
    function render(map) {
      S.map = map;
      S.view = map.view || { pillars: [], arc_ids: [], tour_ids: [], arc_sources: [], filters: { all: [], matched: [], closing: [], saved: [] },
        labels: [], towns: [], oasis: { bounds: { minX: -5, maxX: 5, minY: -5, maxY: 5 } }, radius_km: map.radius_km || 0 };
      S.pillars = S.view.pillars;
      S.byId = new Map(S.pillars.map(p => [p.id, p]));
      S.towns = new Map(S.view.towns.map(t => [t.name, t]));
      S.viewSets = { all: new Set(S.view.filters.all), matched: new Set(S.view.filters.matched), closing: new Set(S.view.filters.closing) };
      S.saved = new Set(S.view.filters.saved);
      renderList();
      measure();
      S.scope = "oasis";
      scopeBtn.textContent = "عرض المحافظة كاملة";
      S.cam = baseCamera();
      S.anim = null;
      if (!S.filter) S.filter = "all";
      tourBtn.disabled = reduce || !S.view.tour_ids.length;
      applyFilter();
      loadBoundary(map.boundary_url || "/static/geo/alahsa-governorate.geojson");
      start();
      draw();
    }

    function setSaved(ids) {
      S.saved = new Set(ids);
      S.cache = { key: "", list: [] };
      applyFilter();
      draw();
    }

    return {
      render,
      setSaved,
      refreshDrawer: id => { if (!drawer.hidden && S.selected === id) drawerBody.innerHTML = drawerHTML(id); },
      destroy() {
        stop();
        clearTimeout(S.tour.timer);
        if (resizeObserver) resizeObserver.disconnect();
        if (visibility) visibility.disconnect();
        document.removeEventListener("keydown", onKey);
        host.replaceChildren();
      },
    };
  }

  global.InvestorMap = { mount, filters: FILTERS.map(f => f[0]), clusterPx: CLUSTER_PX };
})(window);
