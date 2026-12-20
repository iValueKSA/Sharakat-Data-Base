// Investor accounts and the investor workspace ("مساحتي الاستثمارية").
// Investor requests use the investor cookie only. The page shows the workspace instead of the staff app while an
// investor is signed in (body.investor-mode hides the staff pages), so staff navigation never appears to investors.
(function () {
  "use strict";

  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  const MAX_COMPARE = 3;
  const PRIORITY = ["السياحة", "الزراعة", "الخدمات اللوجستية", "الثقافة"];
  const STALE_TEXT = "هذا الخيار لم يعد متاحاً، يرجى الاختيار من جديد";
  const PRIORITY_ICON = { "السياحة": "pin", "الزراعة": "leaf", "الخدمات اللوجستية": "truck", "الثقافة": "book" };
  // Groups for the official sector list. Only labels the platform already uses; nothing is renamed or merged.
  const SECTOR_GROUPS = [
    ["العمران والخدمات", ["البلديات والإسكان", "العقارات والإنشاءات", "النقل والخدمات اللوجستية"]],
    ["الصحة والتعليم والرياضة", ["الرعاية الصحية", "التعليم", "الرياضة"]],
    ["الطاقة والبيئة والمياه", ["الطاقة", "البيئة", "البيئة والمياه والزراعة"]],
    ["المال والتقنية", ["الخدمات المالية", "التقنية والاتصالات"]],
    ["التجارة والصناعة", ["تجاري", "صناعي"]],
    ["الدين والمجتمع", ["الحج والعمرة", "الزكاة والضريبة والجمارك"]],
  ];
  // Town centres for the city picker. Same values and sources as the GAZETTEER in geo-map.js (a test keeps them equal).
  // A town appears on the picker only when a questionnaire location option carries its name; no coordinate is invented.
  const CITY_CENTRES = {
    "الهفوف": { lat: 25.3647, lon: 49.5876 },
    "المبرز": { lat: 25.4077, lon: 49.5903 },
    "المنيزلة": { lat: 25.3833, lon: 49.6667 },
    "الجفر": { lat: 25.3769, lon: 49.7236 },
    "العمران": { lat: 25.4218, lon: 49.7162 },
  };
  const BUDGET_EXAMPLE = {
    under_500k: "مثال: كشك، محل صغير، عربة طعام",
    "500k_5m": "مثال: مطعم، مركز صغير، مستودع",
    "5m_50m": "مثال: مجمع تجاري، مصنع خفيف",
    over_50m: "مثال: مشروع متعدد المراحل، مجمع صناعي",
  };
  const OPTION_ICON = { short_rent: "calendar", long_investment: "building", both: "compare", individual: "star", sme: "briefcase", large_company: "building", fund: "wallet", any: "pin" };
  const CHIP_LABEL = { type: "نوع الفرصة", sector: "القطاع", size: "الحجم والميزانية", location: "الموقع", deadline: "الموعد" };
  const PAGE_NAMES = { dashboard: "مساحتي", saved: "قائمتي", timeline: "مواعيدي", account: "الحساب والخصوصية" };

  const state = {
    enabled: false, me: null, data: null, view: "cards", tab: "dashboard",
    favIds: new Set(), selected: new Set(), wiz: null, previewTimer: null,
  };

  async function call(url, options = {}) {
    const headers = options.body !== undefined ? { "Content-Type": "application/json" } : {};
    const response = await fetch(url, { credentials: "same-origin", headers, ...options,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined });
    let payload = null;
    try { payload = await response.json(); } catch { payload = null; }
    if (!response.ok) {
      const detail = payload && (payload.detail || payload.message);
      const text = typeof detail === "string" ? detail
        : Array.isArray(detail) ? detail.map(item => item.msg || "").filter(Boolean).join(" · ")
        : "تعذر إكمال الطلب. حاول لاحقاً.";
      const error = new Error(text || "تعذر إكمال الطلب. حاول لاحقاً.");
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function openDialog(id) { const d = $(id); if (d && !d.open) d.showModal(); }
  function closeDialog(id) { const d = $(id); if (d && d.open) d.close(); }
  function icon(name) { return `<svg class="ui-icon" aria-hidden="true"><use href="#ui-icon-${name}"/></svg>`; }
  function notify(text, isError) {
    const box = $("investorNotice");
    if (!box) { appAlert(text); return; }
    box.textContent = text; box.hidden = false; box.classList.toggle("is-error", !!isError);
    clearTimeout(notify.timer); notify.timer = setTimeout(() => { box.hidden = true; }, 9000);
  }
  const pluralDays = days => countedNoun(days, "يوم");
  const deadlineLabel = deadline => {
    if (!deadline || !deadline.date) return "الموعد غير محدد";
    if (deadline.days_left < 0) return "انتهى الموعد";
    if (deadline.days_left === 0) return "آخر يوم اليوم";
    return `باقي ${pluralDays(deadline.days_left)}`;
  };

  function openRegister() {
    $("investorRegisterError").textContent = "";
    $("investorRegisterForm").reset();
    call("/api/investor/register-token").then(token => { $("investorFormToken").value = token.token; })
      .catch(error => { $("investorRegisterError").textContent = error.message; });
    openDialog("investorRegisterDialog");
  }

  async function submitRegister(event) {
    event.preventDefault();
    const form = event.target;
    const data = Object.fromEntries(new FormData(form).entries());
    const body = {
      name: data.name, email: data.email, mobile: data.mobile, organization: data.organization || null,
      password: data.password, privacy_accepted: form.privacy_accepted.checked,
      notifications_accepted: form.notifications_accepted.checked, website: data.website || "",
      form_token: $("investorFormToken").value,
    };
    $("investorRegisterError").textContent = "";
    try {
      const result = await call("/api/investor/register", { method: "POST", body });
      closeDialog("investorRegisterDialog");
      if (result.questionnaire) {
        // Admin approval (or mail, then approval): the questionnaire comes next, before the decision.
        notify("أجب على الاستبيان الآن. يمكنك حفظ ما أجبت به وإكماله لاحقاً.");
        openWizard(null, true);
      } else {
        notify(result.message || "أُرسل رابط التأكيد إلى بريدك الإلكتروني.");
      }
    } catch (error) {
      $("investorRegisterError").textContent = error.message;
    }
  }

  async function handleVerifyLink() {
    const token = new URLSearchParams(window.location.search).get("verify_investor");
    if (!token) return;
    try {
      await call("/api/investor/verify", { method: "POST", body: { token } });
      notify("تم تأكيد بريدك الإلكتروني. يمكنك الآن تسجيل الدخول.");
    } catch (error) {
      notify(error.message, true);
    }
    const url = new URL(window.location.href);
    url.searchParams.delete("verify_investor");
    window.history.replaceState({}, "", url.pathname + url.search + url.hash);
  }

  // ================= entering and leaving the workspace =================
  function enterInvestorMode(me) {
    state.me = me;
    document.body.classList.add("investor-mode");
    $("investorShell").hidden = false;
    $("invUserName").textContent = me.name || me.email || "المستثمر";
    $("invAvatar").textContent = String(me.name || "م").trim().charAt(0) || "م";
    $("investorNotifications").checked = !!me.notifications_consent;
    showTab("dashboard");
    loadWorkspace();
  }

  // Called by the shared login form when the account is an investor.
  window.investorSignedIn = async function () {
    try { enterInvestorMode(await call("/api/investor/me")); }
    catch (error) { notify(error.message, true); }
  };

  async function signedInAsStaff() {
    try { const response = await fetch("/api/auth/me", { credentials: "same-origin" }); return response.ok; }
    catch { return false; }
  }

  // ================= dashboard =================
  async function loadWorkspace() {
    const grid = $("invCards");
    grid.innerHTML = `<p class="investor-status">جارٍ تحميل فرصك…</p>`;
    try {
      const [data, favs] = await Promise.all([call("/api/investor/workspace"), call("/api/investor/favourites")]);
      state.data = data;
      state.favIds = new Set(favs.items.map(item => item.id));
      renderGreeting();
      if (!data.complete) { grid.innerHTML = ""; renderChips(); openWizard(); return; }
      renderKpis();
      renderBanner();
      renderChips();
      renderCards();
      if (state.view === "map") renderMap();
      $("invDisclaimer").textContent = data.disclaimer;
      // The visit is recorded after the page has read the previous one, so "جديد منذ آخر زيارة" stays meaningful.
      call("/api/investor/visit", { method: "POST" }).catch(() => {});
    } catch (error) {
      grid.innerHTML = "";
      notify(error.message, true);
    }
  }

  function renderGreeting() {
    const name = (state.me && state.me.name) || "";
    $("invGreeting").textContent = name ? `أهلاً ${name}` : "أهلاً بك";
  }

  function renderChips() {
    const host = $("invChips");
    const chips = state.data && state.data.chips ? state.data.chips : [];
    host.innerHTML = chips.length
      ? chips.map(chip => `<button type="button" class="inv-chip${chip.stale ? " is-stale" : ""}" data-chip="${esc(chip.key)}" aria-label="تعديل: ${esc(chip.question)}">
          <span class="inv-chip-q">${esc(chip.question)}</span><span class="inv-chip-v">${esc(chip.stale ? STALE_TEXT : chip.values.join("، "))}</span></button>`).join("")
      : `<span class="investor-status">لم تكمل ملفك بعد.</span>`;
  }

  function renderKpis() {
    const k = state.data.kpis;
    $("kpiMatched").textContent = k.matched;
    $("kpiClosing").textContent = k.closing_30;
    $("kpiNew").textContent = k.new_since_visit;
  }

  function renderBanner() {
    const banner = $("invNewBanner");
    const count = state.data.kpis.new_since_visit;
    if (!state.data.last_visit_at || count === 0) { banner.hidden = true; return; }
    banner.hidden = false;
    banner.textContent = `${countedNoun(count, "فرصة", ["جديدة", "جديدتان", "جديدة"], count)} منذ زيارتك السابقة. أُبرزت بشارة «جديد» على بطاقاتها.`;
  }

  function renderCards() {
    const data = state.data, grid = $("invCards"), empty = $("invEmpty");
    if (!data.items.length) {
      grid.innerHTML = "";
      empty.hidden = false;
      const block = data.empty;
      if (!block) {
        empty.innerHTML = `<p>لا توجد فرص مناسبة لك حالياً. يمكنك تعديل ملفك الاستثماري لعرض فرص أخرى.</p>
          <button type="button" class="button button-gold" data-chip-edit="1">تعديل الملف الاستثماري</button>`;
      } else {
        const nearest = (block.nearest || []).map(cardHTML).join("");
        empty.innerHTML = `<p class="inv-empty-msg">${esc(block.message)}</p>
          ${nearest ? `<h4 class="inv-section-title">${esc(block.nearest_title)}</h4><div class="inv-cards inv-nearest">${nearest}</div>` : ""}
          <button type="button" class="button button-quiet inv-notify" disabled aria-disabled="true">${esc(block.notify_soon.label)}</button>
          <p class="investor-status"><button type="button" class="button button-quiet" data-chip-edit="1">تعديل الملف الاستثماري</button></p>`;
      }
      $("invCountLine").textContent = "";
      return;
    }
    empty.hidden = true;
    $("invCountLine").textContent = `عرض ${data.items.length} من المجموع: ${countedNoun(data.total, "فرصة", ["مناسبة", "مناسبتان", "مناسبة"], data.total)}`;
    grid.innerHTML = data.items.map(cardHTML).join("");
    renderOther();
  }

  // Second section: the rest of the ranked list, shown below the matched cards and hidden in map view.
  function renderOther() {
    const data = state.data, wrap = $("invOtherWrap"), grid = $("invOther");
    const others = data.other_items || [];
    wrap.hidden = !others.length || state.view === "map";
    $("invOtherCount").textContent = `${countedNoun(data.other_total || 0, "فرصة")} من خارج اهتماماتك، مرتبة حسب التوافق مع بقية إجاباتك.`;
    grid.innerHTML = others.map(cardHTML).join("");
  }

  function cardHTML(item) {
    const score = Math.max(0, Math.min(100, item.score));
    const circumference = 2 * Math.PI * 18;
    const saved = state.favIds.has(item.id);
    const selected = state.selected.has(item.id);
    const priority = PRIORITY.includes(item.sector);
    const tierClass = item.size_tier ? `tier-${item.size_tier === "صغيرة" ? "s" : item.size_tier === "متوسطة" ? "m" : "l"}` : "";
    const links = item.links || {};
    const booklets = (links.booklets || []).map(b => `<a class="button button-quiet" href="${esc(b.url)}" target="_blank" rel="noopener noreferrer">${esc(b.label)}</a>`).join("");
    const contracts = (links.contracts || []).map(c => `<a class="button button-quiet" href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${esc(c.label)}</a>`).join("");
    const source = links.source_page ? `<a class="button button-quiet" href="${esc(links.source_page)}" target="_blank" rel="noopener noreferrer">صفحة الفرصة في المصدر الرسمي</a>` : "";
    const booklet = item.booklet ? item.booklet.display : "قيمة الكراسة: غير محدد";
    const note = item.booklet && item.booklet.note ? `<small class="inv-booklet-note">${esc(item.booklet.note)}</small>` : "";
    const steps = (item.steps || []).map(step => `<li>${esc(step.text)}${step.url ? ` <a href="${esc(step.url)}" target="_blank" rel="noopener noreferrer">${esc(step.link_label || "الرابط الرسمي")}</a>` : ""}</li>`).join("");
    const chips = (item.chips || []).map(key => `<li class="inv-reason">${esc(CHIP_LABEL[key] || key)}</li>`).join("");
    const typeNote = item.type_note ? `<p class="inv-type-note">${esc(item.type_note)}</p>` : "";
    const deadline = item.deadline || {};
    return `<article class="inv-card lvl-${esc(item.level)} ${item.is_new ? "is-new" : ""}" data-card="${item.id}" aria-labelledby="inv-t-${item.id}">
      <div class="inv-card-top">
        <div class="inv-ring" role="img" aria-label="نسبة التوافق ${score}%">
          <svg viewBox="0 0 44 44" aria-hidden="true"><circle class="inv-ring-track" cx="22" cy="22" r="18"/><circle class="inv-ring-arc" cx="22" cy="22" r="18" stroke-dasharray="${circumference.toFixed(2)}" stroke-dashoffset="${(circumference * (1 - score / 100)).toFixed(2)}"/></svg>
          <span>${score}%</span>
        </div>
        <div class="inv-card-head">
          <div class="inv-badges">
            ${item.is_new ? '<span class="inv-badge-new">جديد</span>' : ""}
            ${item.size_tier ? `<span class="inv-tier ${tierClass}">${esc(item.size_tier)}</span>` : ""}
            ${priority ? `<span class="inv-badge-priority">${icon(PRIORITY_ICON[item.sector] || "star")} أولوية المنصة</span>` : ""}
          </div>
          <h3 id="inv-t-${item.id}">${esc(item.title)}</h3>
          <p class="investor-meta">${esc(item.sector || "القطاع غير مذكور")} · ${esc(item.city || "")}${item.opportunity_type ? " · " + esc(item.opportunity_type) : ""}</p>
          ${typeNote}
        </div>
      </div>
      <ul class="inv-reasons" aria-label="لماذا تناسبك">${chips}</ul>
      <p class="inv-deadline ${deadline.closing_soon ? "is-soon" : ""}">${icon("calendar")} <b>${esc(deadlineLabel(deadline))}</b>${deadline.date ? ` · ${esc(deadline.date)}` : ""}</p>
      <p class="inv-booklet">${icon("wallet")} <span>${esc(booklet)}</span>${note}</p>
      <div class="inv-actions">
        <button type="button" class="inv-fav ${saved ? "is-on" : ""}" data-fav="${item.id}" aria-pressed="${saved}">${icon("star")} ${saved ? "في قائمتي" : "احفظ"}</button>
        <label class="inv-cmp"><input type="checkbox" data-cmp="${item.id}" ${selected ? "checked" : ""}> ${icon("compare")} قارن</label>
        <button type="button" class="button button-quiet" data-detail="${item.id}">تفاصيل</button>
        <button type="button" class="button button-quiet" data-steps="${item.id}" aria-expanded="false">كيف أتقدم؟</button>
      </div>
      <div class="inv-links">${source}${booklets}${contracts}${deadline.date ? `<a class="button button-quiet" href="/api/investor/opportunities/${item.id}/calendar.ics" download>${icon("calendar")} أضف إلى التقويم</a>` : ""}</div>
      <div class="inv-steps" id="inv-steps-${item.id}" hidden><h4>كيف أتقدم؟</h4><ol>${steps}</ol><p class="investor-status">الخطوات مبنية على بيانات المصدر الرسمي فقط. لا نعرض رسوماً أو مبالغ غير مذكورة فيه.</p></div>
      <details class="inv-why"><summary>ليش؟</summary><p>${esc((item.why || []).join(" . "))}</p>${(item.data_gaps || []).length ? `<p class="investor-status">${esc(item.data_gaps.join("، "))}</p>` : ""}</details>
    </article>`;
  }

  // ================= map: خريطة فرصي (investor-map.js on the geo-map engine) =================
  // The map is drawn by investor-map.js (canvas, no tiles). Pure logic comes from the server (app/investors/map_view.py).
  let investorMap = null;

  function findCard(id) {
    const data = state.data || {};
    const pool = [...(data.items || []), ...(data.other_items || []), ...((data.empty && data.empty.nearest) || [])];
    return pool.find(card => card.id === id) || null;
  }

  // The drawer shows the same card as the list view (save, compare, details, steps, sources).
  function drawerFor(id) {
    const card = findCard(id);
    return card ? cardHTML(card).replace(/inv-steps-/g, "imap-steps-") : "";
  }

  function renderMap() {
    const host = $("invMap");
    if (!window.InvestorMap) { host.textContent = "تعذر تحميل الخريطة."; return; }
    if (!investorMap) {
      investorMap = window.InvestorMap.mount(host, {
        drawerHTML: drawerFor,
        onCounter: text => { $("invCountLine").textContent = text; },
      });
    }
    investorMap.render(state.data.map || { points: [], towns: [], counter: "", overlay: null, radius_km: 0 });
    investorMap.setSaved([...state.favIds]);
  }

  // ================= cards: save, compare, details, steps =================
  async function toggleFavourite(id) {
    const on = state.favIds.has(id);
    try {
      if (on) await call(`/api/investor/favourites/${id}`, { method: "DELETE" });
      else await call("/api/investor/favourites", { method: "POST", body: { opportunity_id: id } });
      if (on) state.favIds.delete(id); else state.favIds.add(id);
      renderCards();
      if (investorMap) { investorMap.setSaved([...state.favIds]); investorMap.refreshDrawer(id); }
      notify(on ? "أُزيلت من قائمتي." : "أُضيفت إلى قائمتي.");
    } catch (error) { notify(error.message, true); }
  }

  function toggleCompare(id, checked) {
    if (checked && state.selected.size >= MAX_COMPARE && !state.selected.has(id)) {
      notify(`يمكن مقارنة ${countedNoun(MAX_COMPARE, "فرصة")} كحد أقصى. أزل فرصة لإضافة أخرى.`, true);
      renderCards();
      return;
    }
    if (checked) state.selected.add(id); else state.selected.delete(id);
    updateCompareTray();
  }

  function updateCompareTray() {
    const tray = $("invCompareTray");
    tray.hidden = state.selected.size === 0;
    $("invCompareCount").textContent = `المحدد للمقارنة: ${state.selected.size} من ${MAX_COMPARE}`;
    $("invCompareOpen").disabled = state.selected.size < 1;
  }

  function wireCards() {
    // Both card lists share one handler; each element is wired once (renderOther reuses the second list).
    ["invCards", "invOther"].forEach(id => {
      const host = $(id);
      if (host.dataset.wired) return;
      host.dataset.wired = "1";
      host.addEventListener("click", event => {
        const fav = event.target.closest("[data-fav]");
        if (fav) return toggleFavourite(Number(fav.dataset.fav));
        const detail = event.target.closest("[data-detail]");
        if (detail) return showDetail(Number(detail.dataset.detail));
        const steps = event.target.closest("[data-steps]");
        if (steps) {
          const panel = $(`inv-steps-${steps.dataset.steps}`);
          const open = panel.hidden;
          panel.hidden = !open;
          steps.setAttribute("aria-expanded", String(open));
        }
      });
      host.addEventListener("change", event => {
        const box = event.target.closest("[data-cmp]");
        if (box) toggleCompare(Number(box.dataset.cmp), box.checked);
      });
    });
    $("invEmpty").addEventListener("click", event => { if (event.target.closest("[data-chip-edit]")) openWizard(); });
    // The map drawer uses the same card actions. Its steps panels carry the imap- prefix (see drawerFor).
    const mapHost = $("invMap");
    mapHost.addEventListener("click", event => {
      const fav = event.target.closest("[data-fav]");
      if (fav) return toggleFavourite(Number(fav.dataset.fav));
      const detail = event.target.closest("[data-detail]");
      if (detail) return showDetail(Number(detail.dataset.detail));
      const steps = event.target.closest("[data-steps]");
      if (steps) {
        const panel = document.getElementById(`imap-steps-${steps.dataset.steps}`);
        if (!panel) return;
        const open = panel.hidden;
        panel.hidden = !open;
        steps.setAttribute("aria-expanded", String(open));
      }
    });
    mapHost.addEventListener("change", event => {
      const box = event.target.closest("[data-cmp]");
      if (box) toggleCompare(Number(box.dataset.cmp), box.checked);
    });
  }

  function showDetail(id) {
    if (typeof window.showDetail === "function") window.showDetail(id);
  }

  // ================= saved list and compare =================
  async function loadSaved() {
    const host = $("invSaved");
    host.innerHTML = `<p class="investor-status">جارٍ التحميل…</p>`;
    try {
      const data = await call("/api/investor/favourites");
      state.favIds = new Set(data.items.map(item => item.id));
      $("invSavedCount").textContent = data.items.length ? `${countedNoun(data.items.length, "فرصة", ["محفوظة", "محفوظتان", "محفوظة"], data.items.length)}` : "";
      if (!data.items.length) {
        host.innerHTML = `<p class="investor-status">لم تحفظ أي فرصة بعد. استخدم زر «احفظ» على بطاقة الفرصة.</p>`;
        return;
      }
      host.innerHTML = data.items.map(savedHTML).join("");
      updateCompareTray();
    } catch (error) { host.textContent = error.message; }
  }

  function savedHTML(item) {
    const links = item.links || {};
    const source = links.source_page ? `<a class="button button-quiet" href="${esc(links.source_page)}" target="_blank" rel="noopener noreferrer">صفحة الفرصة في المصدر الرسمي</a>` : "";
    const booklets = (links.booklets || []).map(b => `<a class="button button-quiet" href="${esc(b.url)}" target="_blank" rel="noopener noreferrer">${esc(b.label)}</a>`).join("");
    const cal = item.deadline && item.deadline.date ? `<a class="button button-quiet" href="/api/investor/opportunities/${item.id}/calendar.ics" download>${icon("calendar")} أضف إلى التقويم</a>` : "";
    return `<article class="inv-saved-item" data-saved="${item.id}">
      <div class="inv-saved-head">
        <div><h3>${esc(item.title)}</h3><p class="investor-meta">${esc(item.sector || "")} · ${esc(item.city || "")}${item.opportunity_type ? " · " + esc(item.opportunity_type) : ""}</p>
        <p class="inv-deadline">${icon("calendar")} <b>${esc(deadlineLabel(item.deadline))}</b>${item.deadline && item.deadline.date ? ` · ${esc(item.deadline.date)}` : ""}</p>
        <p class="inv-booklet">${icon("wallet")} <span>${esc(item.booklet ? item.booklet.display : "قيمة الكراسة: غير محدد")}</span></p></div>
        <div class="inv-saved-side">
          <label class="inv-cmp"><input type="checkbox" data-cmp="${item.id}" ${state.selected.has(item.id) ? "checked" : ""}> ${icon("compare")} قارن</label>
          <button type="button" class="button button-quiet" data-remove="${item.id}">إزالة من قائمتي</button>
        </div>
      </div>
      <div class="inv-links">${source}${booklets}${cal}<button type="button" class="button button-quiet" data-detail="${item.id}">تفاصيل</button></div>
      <label class="inv-note-label">ملاحظتي (تظهر لك وحدك)
        <textarea class="inv-note" data-note="${item.id}" maxlength="1000" rows="2">${esc(item.note)}</textarea>
      </label>
      <div class="investor-actions"><button type="button" class="button button-quiet" data-save-note="${item.id}">حفظ الملاحظة</button></div>
    </article>`;
  }

  function wireSaved() {
    $("invSaved").addEventListener("click", async event => {
      const remove = event.target.closest("[data-remove]");
      if (remove) {
        const id = Number(remove.dataset.remove);
        if (!await appConfirm("إزالة هذه الفرصة من قائمتك؟ ستبقى الفرصة في المنصة.")) return;
        try { await call(`/api/investor/favourites/${id}`, { method: "DELETE" }); state.selected.delete(id); notify("أُزيلت من قائمتي."); loadSaved(); }
        catch (error) { notify(error.message, true); }
        return;
      }
      const saveNote = event.target.closest("[data-save-note]");
      if (saveNote) {
        const id = Number(saveNote.dataset.saveNote);
        const text = document.querySelector(`[data-note="${id}"]`).value;
        try { await call(`/api/investor/favourites/${id}/note`, { method: "PUT", body: { note: text } }); notify("تم حفظ الملاحظة."); }
        catch (error) { notify(error.message, true); }
        return;
      }
      const detail = event.target.closest("[data-detail]");
      if (detail) showDetail(Number(detail.dataset.detail));
    });
    $("invSaved").addEventListener("change", event => {
      const box = event.target.closest("[data-cmp]");
      if (box) toggleCompare(Number(box.dataset.cmp), box.checked);
    });
    $("invCompareOpen").addEventListener("click", openCompare);
    $("invCompareClear").addEventListener("click", () => { state.selected.clear(); $("invCompare").hidden = true; loadSaved(); });
  }

  async function openCompare() {
    const host = $("invCompare");
    const ids = [...state.selected];
    if (!ids.length) return;
    host.hidden = false;
    host.innerHTML = `<p class="investor-status">جارٍ التحميل…</p>`;
    try {
      const data = await call(`/api/investor/compare?ids=${ids.join(",")}`);
      const rows = [
        ["نوع الفرصة", i => esc(i.opportunity_type || "غير محدد")],
        ["المساحة (م²)", i => i.land_area_sqm != null ? esc(Number(i.land_area_sqm).toLocaleString("en-US")) : "غير محدد"],
        ["فئة الحجم", i => esc(i.size_tier || "غير محدد")],
        ["مدة العقد (سنوات)", i => i.duration_years != null ? esc(i.duration_years) : "غير محدد"],
        ["الموعد", i => esc(deadlineLabel(i.deadline)) + (i.deadline.date ? `<br><small>${esc(i.deadline.date)}</small>` : "")],
        ["الكراسة", i => esc(i.booklet ? i.booklet.display : "قيمة الكراسة: غير محدد")],
        ["القطاع", i => esc(i.sector || "غير محدد")],
        ["الموقع", i => esc(i.location || "غير محدد")],
        ["المصدر الرسمي", i => i.source_page ? `<a href="${esc(i.source_page)}" target="_blank" rel="noopener noreferrer">فتح الرابط</a>` : "لا يتوفر رابط صالح"],
      ];
      host.innerHTML = `<div class="inv-compare-head"><h3>مقارنة: ${countedNoun(data.items.length, "فرصة")}</h3><button type="button" class="button button-quiet" id="invCompareClose">إغلاق المقارنة</button></div>
        <div class="inv-compare-wrap"><table class="investor-table inv-compare-table"><thead><tr><th scope="col">البند</th>${data.items.map(i => `<th scope="col">${esc(i.title)}</th>`).join("")}</tr></thead>
        <tbody>${rows.map(([label, cell]) => `<tr><th scope="row">${esc(label)}</th>${data.items.map(i => `<td>${cell(i)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
        <p class="investor-disclaimer">${esc(data.disclaimer)}</p>`;
      $("invCompareClose").addEventListener("click", () => { host.hidden = true; });
      host.scrollIntoView({ block: "start", behavior: "smooth" });
    } catch (error) { host.innerHTML = `<p class="investor-status">${esc(error.message)}</p>`; }
  }

  // ================= timeline =================
  async function loadTimeline() {
    const list = $("invTimeline"), empty = $("invTimelineEmpty");
    list.innerHTML = "";
    try {
      const data = await call("/api/investor/timeline");
      empty.hidden = data.items.length > 0;
      let month = "";
      list.innerHTML = data.items.map(entry => {
        const heading = entry.date.slice(0, 7);
        const head = heading !== month ? `<li class="inv-month" aria-hidden="true">${esc(heading)}</li>` : "";
        month = heading;
        return `${head}<li class="inv-tl-item ${entry.days_left <= 30 ? "is-soon" : ""}">
          <span class="inv-tl-day">${esc(entry.date.slice(8, 10))}</span>
          <div><h3>${esc(entry.title)}</h3>
          <p class="investor-meta">${esc(entry.source === "saved" ? "من قائمتي" : "مناسبة لك")} · باقي ${esc(pluralDays(entry.days_left))} · ${esc(entry.date)}</p>
          <div class="inv-links">${entry.source_page ? `<a class="button button-quiet" href="${esc(entry.source_page)}" target="_blank" rel="noopener noreferrer">صفحة المصدر الرسمي</a>` : ""}
          <a class="button button-quiet" href="/api/investor/opportunities/${entry.id}/calendar.ics" download>${icon("calendar")} أضف إلى التقويم</a></div></div></li>`;
      }).join("");
    } catch (error) { notify(error.message, true); }
  }

  // ================= account =================
  async function loadAccount() {
    try { const me = await call("/api/investor/me"); $("investorNotifications").checked = !!me.notifications_consent; }
    catch (error) { notify(error.message, true); }
  }

  async function saveNotifications(event) {
    const granted = event.target.checked;
    try { await call("/api/investor/notifications", { method: "POST", body: { granted } }); }
    catch (error) { event.target.checked = !granted; notify(error.message, true); }
  }

  async function requestDeletion() {
    if (!await appConfirm("هل تريد طلب حذف حسابك وبياناتك؟ سيتم تنفيذ الحذف بعد 30 يوماً، ولن تتمكن من الدخول خلال هذه المدة.")) return;
    try {
      await call("/api/investor/deletion-request", { method: "POST", body: { confirm: true } });
      notify("تم تسجيل طلب الحذف. سيُنفّذ بعد 30 يوماً.");
    } catch (error) { notify(error.message, true); }
  }

  async function logout() {
    try { await call("/api/investor/logout", { method: "POST" }); } catch { /* ignore */ }
    window.location.reload();
  }

  // ================= tabs and menu =================
  function showTab(tab) {
    state.tab = tab;
    document.querySelectorAll("[data-inv-tab]").forEach(b => {
      const on = b.dataset.invTab === tab;
      b.classList.toggle("is-active", on); b.setAttribute("aria-selected", String(on));
    });
    document.querySelectorAll("[data-inv-panel]").forEach(p => { p.hidden = p.dataset.invPanel !== tab; });
    if (tab === "saved") loadSaved();
    if (tab === "timeline") loadTimeline();
    if (tab === "account") loadAccount();
  }

  function setView(view) {
    state.view = view;
    document.querySelectorAll("[data-inv-view]").forEach(b => {
      const on = b.dataset.invView === view;
      b.classList.toggle("is-active", on); b.setAttribute("aria-pressed", String(on));
    });
    $("invCards").hidden = view === "map";
    $("invMatchedTitle").hidden = view === "map";
    $("invOtherWrap").hidden = view === "map" || !(state.data && (state.data.other_items || []).length);
    $("invMapWrap").hidden = view !== "map";
    if (state.data && state.data.complete) {
      if (view === "map") renderMap(); else { renderCards(); }
    }
  }

  function closeMenu() { $("invMenu").hidden = true; $("invAccountBtn").setAttribute("aria-expanded", "false"); }

  // ================= onboarding wizard =================

  function stepsFrom(questions) {
    const matching = questions.filter(q => q.kind === "MATCHING");
    const info = questions.filter(q => q.kind !== "MATCHING");
    return [...matching, ...info];
  }

  const DRAFT_SAVED = "حفظنا ما أجبت به. يمكنك إكمال الاستبيان بعد الموافقة على حسابك.";
  const DRAFT_SUBMITTED = "تم استلام طلبك، وسيتم تفعيل حسابك بعد مراجعته من إدارة المنصة.";
  const DRAFT_VERIFY_FIRST = "تم استلام طلبك. أكّد بريدك الإلكتروني أولاً عبر الرابط المرسل، ثم تراجع الإدارة طلبك.";

  async function openWizard(focusKey, draft = false) {
    const wizard = $("invWizard");
    wizard.hidden = false;
    $("invWizBody").innerHTML = `<p class="investor-status">جارٍ تحميل الأسئلة…</p>`;
    try {
      const data = await call(draft ? "/api/investor/registration/questionnaire" : "/api/investor/questionnaire");
      const answers = {};
      Object.entries(data.answers || {}).forEach(([key, value]) => { answers[key] = value; });
      const steps = stepsFrom(data.definition.questions);
      let index = 0;
      if (focusKey) { const found = steps.findIndex(s => s.key === focusKey); if (found >= 0) index = found; }
      state.wiz = { steps, answers, index, count: null, version: data.definition.version_no, stale: data.stale || [], draft };
      renderStep();
      countPreview();
      $("invWizNext").focus();
    } catch (error) {
      $("invWizBody").innerHTML = `<p class="investor-status">${esc(error.message)}</p>`;
    }
  }

  function closeWizard() {
    $("invWizard").hidden = true;
    state.wiz = null;
  }

  // Closing the wizard during registration keeps the partial answers on the pending account.
  async function leaveWizard() {
    const wiz = state.wiz;
    if (!wiz || !wiz.draft) { closeWizard(); return; }
    const answers = draftAnswers(wiz);
    try {
      await call("/api/investor/registration/answers", { method: "PUT", body: { answers, complete: false } });
      notify(DRAFT_SAVED);
    } catch (error) { notify(error.message, true); }
    closeWizard();
  }

  function draftAnswers(wiz) {
    const answers = {};
    wiz.steps.forEach(s => { if (isAnswered(s, wiz.answers)) answers[s.key] = wiz.answers[s.key]; });
    return answers;
  }

  function isAnswered(step, answers) {
    const value = answers[step.key];
    return Array.isArray(value) ? value.length > 0 : !!value;
  }

  function renderStep() {
    const wiz = state.wiz, step = wiz.steps[wiz.index];
    const total = wiz.steps.length;
    const pct = Math.round(((wiz.index + 1) / total) * 100);
    const bar = document.querySelector(".inv-progress");
    $("invProgressBar").style.width = `${pct}%`;
    bar.setAttribute("aria-valuenow", String(pct));
    $("invWizStep").textContent = `الخطوة ${wiz.index + 1} من ${total}`;
    $("invWizBack").disabled = wiz.index === 0;
    const last = wiz.index === total - 1;
    $("invWizNext").textContent = last ? (wiz.draft ? "احفظ وأرسل الطلب" : "احفظ وعرض فرصي") : "التالي";
    const info = step.kind !== "MATCHING";
    const body = $("invWizBody");
    const helper = info ? "سؤال اختياري يساعدنا على فهمك. لا يدخل في المطابقة." : "";
    let options = "";
    if (step.key === "location") options = cityPicker(step);
    else if (step.key === "sectors") options = sectorOptions(step);
    else options = `<div class="inv-optgrid" role="${step.multi ? "group" : "radiogroup"}" aria-label="${esc(step.label)}">${step.options.map(o => optionCard(step, o)).join("")}</div>`;
    if (!step.options.length) options = `<label class="inv-text-label">إجابتك<textarea id="invTextAnswer" rows="3" maxlength="1000">${esc(wiz.answers[step.key] || "")}</textarea></label>`;
    const retired = (wiz.stale || []).includes(step.key) ? `<p class="inv-stale" role="alert">${esc(STALE_TEXT)}</p>` : "";
    body.innerHTML = `<fieldset class="inv-step"><legend class="inv-q">${esc(step.label)}${step.required ? ' <span class="inv-req">مطلوب</span>' : ""}</legend>
      ${retired}
      ${helper ? `<p class="investor-status">${esc(helper)}</p>` : ""}
      ${step.multi ? '<p class="investor-status">يمكن اختيار أكثر من خيار.</p>' : ""}
      ${options}
      <p class="inv-err" id="invStepErr" role="alert"></p></fieldset>`;
    body.querySelectorAll("[data-opt]").forEach(el => el.addEventListener("click", () => pick(step, el.dataset.opt)));
    if (step.key === "location") initCityMap(step);
    const text = $("invTextAnswer");
    if (text) text.addEventListener("input", () => { wiz.answers[step.key] = text.value.trim(); schedulePreview(); });
    body.querySelector(".inv-step").scrollTop = 0;
  }

  function cityPicker(step) {
    const plotted = step.options.filter(o => CITY_CENTRES[o.label]);
    const note = plotted.length
      ? `<p class="investor-status">اختر مدينة واحدة أو أكثر على الخريطة، أو «لا فرق». تُحسب المسافة من موقع كل فرصة إلى المدن التي اخترتها.</p>`
      : `<p class="investor-status">لا تتوفر إحداثيات معتمدة لهذه المدن على الخريطة؛ اختر من البطاقات.</p>`;
    return `<div class="inv-citymap" id="invCityMap" role="group" aria-label="خريطة المدن في الأحساء"></div>${note}
      <div class="inv-optgrid" role="radiogroup" aria-label="${esc(step.label)}">${step.options.map(o => optionCard(step, o)).join("")}</div>`;
  }

  function initCityMap(step) {
    const host = $("invCityMap");
    if (!host || !window.L) return;
    const plotted = step.options.filter(o => CITY_CENTRES[o.label]);
    if (!plotted.length) { host.hidden = true; return; }
    const map = window.L.map(host, { zoomControl: false, attributionControl: false, scrollWheelZoom: false, dragging: true,
      minZoom: 9, maxZoom: 13 }).setView([25.39, 49.62], 10);
    const current = state.wiz.answers[step.key];
    plotted.forEach(option => {
      const c = CITY_CENTRES[option.label];
      const on = Array.isArray(current) ? current.includes(option.key) : current === option.key;
      const marker = window.L.circleMarker([c.lat, c.lon], { radius: on ? 11 : 8, color: "#0b0f14", weight: 2,
        fillColor: on ? "#d4b07a" : "#7fb3d5", fillOpacity: 0.92 });
      marker.bindTooltip(option.label, { permanent: true, direction: "top", className: "inv-city-label" });
      marker.on("click", () => pick(step, option.key));
      marker.addTo(map);
    });
    map.fitBounds(window.L.latLngBounds(plotted.map(o => [CITY_CENTRES[o.label].lat, CITY_CENTRES[o.label].lon])), { padding: [24, 24], maxZoom: 12 });
    setTimeout(() => map.invalidateSize(), 60);
  }

  function optionCard(step, option) {
    const value = state.wiz.answers[step.key];
    const selected = Array.isArray(value) ? value.includes(option.key) : value === option.key;
    const example = step.key === "budget" ? BUDGET_EXAMPLE[option.key] : "";
    const iconName = OPTION_ICON[option.key] || "list";
    return `<button type="button" class="inv-opt ${selected ? "is-selected" : ""}" data-opt="${esc(option.key)}" aria-pressed="${selected}">
      <span class="inv-opt-icon" aria-hidden="true">${icon(iconName)}</span>
      <span class="inv-opt-text"><b>${esc(option.label)}</b>${example ? `<small>${esc(example)}</small>` : ""}</span>
      <span class="inv-opt-tick" aria-hidden="true">${selected ? "✓" : ""}</span></button>`;
  }

  function sectorOptions(step) {
    const byLabel = new Map(step.options.map(o => [o.label, o]));
    const used = new Set();
    const section = (title, labels, priority) => {
      const items = labels.map(l => byLabel.get(l)).filter(Boolean);
      items.forEach(o => used.add(o.label));
      if (!items.length) return "";
      return `<section class="inv-sector-group ${priority ? "is-priority" : ""}"><h4>${priority ? icon("star") + " " : ""}${esc(title)}</h4>
        <div class="inv-optgrid">${items.map(o => sectorCard(step, o, priority)).join("")}</div></section>`;
    };
    let html = section("أولويات المنصة", PRIORITY, true);
    SECTOR_GROUPS.forEach(([title, labels]) => { html += section(title, labels, false); });
    const rest = step.options.filter(o => !used.has(o.label));
    if (rest.length) html += `<section class="inv-sector-group"><h4>أخرى</h4><div class="inv-optgrid">${rest.map(o => sectorCard(step, o, false)).join("")}</div></section>`;
    return html + `<p class="investor-status inv-overlap-note">بعض القطاعات الرسمية متداخلة، مثل «الزراعة» و«البيئة» و«البيئة والمياه والزراعة»، و«الخدمات اللوجستية» و«النقل والخدمات اللوجستية». المطابقة تربط القطاعات المتداخلة، فلا تفوتك فرصة بسبب اختلاف التسمية. اختر ما يصف اهتمامك.</p>`;
  }

  function sectorCard(step, option, priority) {
    const value = state.wiz.answers[step.key];
    const selected = Array.isArray(value) && value.includes(option.key);
    const iconName = PRIORITY_ICON[option.label] || "building";
    return `<button type="button" class="inv-opt inv-sector ${priority ? "is-priority" : ""} ${selected ? "is-selected" : ""}" data-opt="${esc(option.key)}" aria-pressed="${selected}">
      <span class="inv-opt-icon" aria-hidden="true">${icon(iconName)}</span>
      <span class="inv-opt-text"><b>${esc(option.label)}</b></span>
      <span class="inv-opt-tick" aria-hidden="true">${selected ? "✓" : ""}</span></button>`;
  }

  function pick(step, key) {
    const wiz = state.wiz;
    if (step.multi) {
      let list = Array.isArray(wiz.answers[step.key]) ? wiz.answers[step.key].slice() : [];
      const at = list.indexOf(key);
      if (at >= 0) list.splice(at, 1);
      else if (key === "any") list = ["any"];          // "لا فرق" stands alone
      else { list = list.filter(k => k !== "any"); list.push(key); }
      wiz.answers[step.key] = list;
    } else {
      wiz.answers[step.key] = wiz.answers[step.key] === key ? "" : key;
    }
    renderStep();
    schedulePreview();
  }

  function schedulePreview() {
    clearTimeout(state.previewTimer);
    state.previewTimer = setTimeout(countPreview, 250);
  }

  async function countPreview() {
    const wiz = state.wiz;
    if (!wiz) return;
    const live = $("invWizCount");
    if (wiz.draft) { live.textContent = "ستظهر لك الفرص المطابقة بعد اعتماد حسابك."; return; }
    const payload = {};
    wiz.steps.filter(s => s.kind === "MATCHING").forEach(s => {
      const v = wiz.answers[s.key];
      if (Array.isArray(v) ? v.length : v) payload[s.key] = v;
    });
    try {
      const result = await call("/api/investor/matches/preview", { method: "POST", body: { answers: payload } });
      if (!state.wiz) return;
      state.wiz.count = result.count;
      live.textContent = result.complete ? `وجدنا حتى الآن: ${countedNoun(result.count, "فرصة")}` : "أجب على الميزانية ونوع الفرصة لنبدأ البحث";
    } catch (error) { live.textContent = error.message; }
  }

  async function wizardNext() {
    const wiz = state.wiz;
    if (!wiz) return;
    const step = wiz.steps[wiz.index];
    const err = $("invStepErr");
    if (step.required && !isAnswered(step, wiz.answers)) { if (err) err.textContent = "هذا السؤال مطلوب."; return; }
    if (wiz.index < wiz.steps.length - 1) { wiz.index += 1; renderStep(); countPreview(); return; }
    const answers = draftAnswers(wiz);
    $("invWizNext").disabled = true;
    if (wiz.draft) {
      try {
        const result = await call("/api/investor/registration/answers", { method: "PUT", body: { answers, complete: true } });
        closeWizard();
        notify(result.status === "PENDING_VERIFICATION" ? DRAFT_VERIFY_FIRST : DRAFT_SUBMITTED);
      } catch (error) {
        if (err) err.textContent = error.message;
      } finally { $("invWizNext").disabled = false; }
      return;
    }
    try {
      await call("/api/investor/answers", { method: "PUT", body: { answers } });
      closeWizard();
      notify("تم حفظ ملفك الاستثماري.");
      await loadWorkspace();
    } catch (error) {
      if (err) err.textContent = error.message;
    } finally { $("invWizNext").disabled = false; }
  }

  // ================= wiring and start =================
  function wire() {
    $("investorRegisterForm").addEventListener("submit", submitRegister);
    $("investorNotifications").addEventListener("change", saveNotifications);
    $("investorDeleteBtn").addEventListener("click", requestDeletion);
    $("investorLogoutBtn").addEventListener("click", logout);
    $("invLogout").addEventListener("click", logout);
    $("invAccountBtn").addEventListener("click", () => {
      const menu = $("invMenu"), opening = menu.hidden;
      menu.hidden = !opening; $("invAccountBtn").setAttribute("aria-expanded", String(opening));
      if (opening) menu.querySelector("button").focus();
    });
    document.addEventListener("click", event => { if (!event.target.closest(".inv-account")) closeMenu(); });
    document.addEventListener("keydown", event => { if (event.key === "Escape") { closeMenu(); if (state.wiz) leaveWizard(); } });
    document.querySelectorAll("[data-inv-go]").forEach(b => b.addEventListener("click", () => { closeMenu(); showTab(b.dataset.invGo); }));
    document.querySelectorAll("[data-inv-tab]").forEach(b => b.addEventListener("click", () => showTab(b.dataset.invTab)));
    document.querySelectorAll("[data-inv-view]").forEach(b => b.addEventListener("click", () => setView(b.dataset.invView)));
    $("invChips").addEventListener("click", event => { const chip = event.target.closest("[data-chip]"); if (chip) openWizard(chip.dataset.chip); });
    $("invEditProfile").addEventListener("click", () => openWizard());
    $("invWizClose").addEventListener("click", leaveWizard);
    $("invWizBack").addEventListener("click", () => { if (state.wiz && state.wiz.index > 0) { state.wiz.index -= 1; renderStep(); countPreview(); } });
    $("invWizNext").addEventListener("click", wizardNext);
    wireCards();
    wireSaved();
  }

  async function init() {
    wire();
    try {
      const status = await call("/api/investor/status");
      state.enabled = !!status.enabled;
    } catch { state.enabled = false; }
    // The visitor call to action on the overview follows the same flag as the header button.
    window.investorRegistrationEnabled = !!state.enabled;
    window.syncVisitorCta?.();
    // Visitor menu: the registration item and the teaser call to action follow the same flag.
    const visitorRegisterItem = document.getElementById("visitorRegisterItem");
    if (visitorRegisterItem) visitorRegisterItem.addEventListener("click", () => { document.getElementById("accountMenu").hidden = true; openRegister(); });
    if (visitorRegisterItem) visitorRegisterItem.hidden = !state.enabled;
    document.getElementById("voTeaserCta")?.addEventListener("click", () => openRegister());
    await handleVerifyLink();
    try {
      const me = await call("/api/investor/me");
      if (!(await signedInAsStaff())) enterInvestorMode(me);
    } catch { /* not signed in as an investor */ }
  }

  window.investorUi = { openRegister };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
