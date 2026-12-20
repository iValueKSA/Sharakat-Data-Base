const state = { sources: [], items: [], view: "overview", user: null, filtersLoaded: false, opportunityPage: 0, searchTimer: null, dataDashboardLoaded: false, dataFilters: {}, filterOptionIds: {}, dashboardDate: null, lastDashboardData: null, sidebarReturnFocus: null, tableGeo: null, dashGeo: null, sortBy: "", sortOrder: "desc" };
const $ = id => document.getElementById(id);
const toLatinDigits = value => String(value ?? "").replace(/[٠-٩۰-۹]/g, digit => String(digit.charCodeAt(0) >= 0x6f0 ? digit.charCodeAt(0) - 0x6f0 : digit.charCodeAt(0) - 0x660));
const numberLatin = new Intl.NumberFormat("en-US-u-nu-latn", { maximumFractionDigits: 1 });
const integerLatin = new Intl.NumberFormat("en-US-u-nu-latn", { maximumFractionDigits: 0 });
const formatNumberLatin = value => numberLatin.format(Number(value || 0));
const formatIntegerLatin = value => integerLatin.format(Number(value || 0));
const formatPercentLatin = value => `${formatNumberLatin(value)}%`;
const formatDateLatin = value => {
  if (!value) return "—";
  const raw = toLatinDigits(value);
  const dateOnly = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (dateOnly) return `${dateOnly[1]}/${dateOnly[2]}/${dateOnly[3]}`;
  if (/^\d{4}-\d{2}-\d{2}T/.test(raw) && !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)) return raw;
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.valueOf())) return raw;
  const parts = new Intl.DateTimeFormat("en-US-u-ca-gregory-nu-latn", { timeZone: "Asia/Riyadh", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(parsed);
  const part = type => parts.find(item => item.type === type)?.value || "00";
  return `${part("year")}/${part("month")}/${part("day")}`;
};
const saudiDateKey = (value = new Date()) => {
  const parts = new Intl.DateTimeFormat("en-CA-u-ca-gregory-nu-latn", { timeZone: "Asia/Riyadh", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(value);
  const part = type => parts.find(item => item.type === type)?.value || "00";
  return `${part("year")}-${part("month")}-${part("day")}`;
};
const businessDateKey = value => {
  if (!value) return null;
  const raw = toLatinDigits(value);
  const dateOnly = raw.match(/^(\d{4}-\d{2}-\d{2})$/);
  if (dateOnly) return dateOnly[1];
  if (/^\d{4}-\d{2}-\d{2}T/.test(raw) && !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)) return null;
  const parsed = new Date(raw);
  return Number.isNaN(parsed.valueOf()) ? null : saudiDateKey(parsed);
};
const addBusinessDays = (key, days) => {
  const [year, month, day] = key.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10);
};
const formatDateTimeLatin = value => {
  if (!value) return "—";
  const raw = toLatinDigits(value), parsed = new Date(raw);
  if (Number.isNaN(parsed.valueOf())) return raw;
  const time = new Intl.DateTimeFormat("ar-SA-u-ca-gregory-nu-latn", { timeZone: "Asia/Amman", hour: "numeric", minute: "2-digit", hour12: true }).format(parsed);
  return `${formatDateLatin(parsed)} · ${toLatinDigits(time)}`;
};
window.AHDAFormatters = Object.freeze({ number: formatNumberLatin, integer: formatIntegerLatin, percent: formatPercentLatin, date: formatDateLatin, dateTime: formatDateTimeLatin, businessDateKey, latinDigits: toLatinDigits });
const safe = value => toLatinDigits(value).replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const geographyStatusMarkup = item => item?.geography?.confirmed ? "" : `<small class="geo-status">${safe(item?.geography?.status_ar || "الموقع غير محدد")}</small>`;
const aggregatedOtherSectorValue = "__aggregated_other_sectors__";
// The server sends each staff role's label (from the matrix); the built-in fallbacks cover only the locked admin and investor.
const roleLabel = (role, label) => label || window.roleLabels?.[role] || ({ admin: "مسؤول", investor: "مستثمر" }[role] || role || "زائر");
const coverageLabel = value => ahdaLabel("coverage", value);
const ownerLabel = value => ahdaLabel("owner", value);
const locationLabel = value => ahdaLabel("location", value);
// Plain-text area for escaped contexts: LRI/PDI isolate the number so it reads 120 م² in RTL text.
function areaText(item) {
  if (item.area === null || item.area === undefined || item.area === "") return "—";
  return `${Number(item.area).toLocaleString("en-US")} م²`;
}
// Area as read in Arabic: the number isolated left-to-right, then the Arabic unit (120 م²).
function areaMarkup(item) {
  if (item.area === null || item.area === undefined || item.area === "") return "—";
  const number = `<bdi dir="ltr">${safe(Number(item.area).toLocaleString("en-US"))}</bdi>`;
  const unit = /^(m²|m2|م²|م2)$/i.test(item.area_unit || "m²") || !item.area_unit ? `<span dir="rtl">م</span><sup>2</sup>` : `<span dir="rtl">${safe(item.area_unit)}</span>`;
  return `${number} ${unit}`;
}
const sectorNames = { INVESTMENT_OPPORTUNITY: "فرصة استثمارية", COMMERCIAL_FACILITY_OPPORTUNITY: "فرصة منشأة تجارية", LEASE_OPPORTUNITY: "فرصة تأجير", PPP_PROJECT: "مشروع شراكة", Environment: "البيئة", ENVIRONMENT: "البيئة", Tourism: "السياحة", TOURISM: "السياحة", Agriculture: "الزراعة", AGRICULTURE: "الزراعة", Healthcare: "الرعاية الصحية", HEALTHCARE: "الرعاية الصحية", Education: "التعليم", EDUCATION: "التعليم", Logistics: "الخدمات اللوجستية", LOGISTICS: "الخدمات اللوجستية", Industrial: "صناعي", INDUSTRIAL: "صناعي", Commercial: "تجاري", COMMERCIAL: "تجاري", Unclassified: "غير مصنف", UNCLASSIFIED: "غير مصنف" };
const sectorLabel = value => sectorNames[value] || (/[A-Za-z]/.test(String(value || "")) ? "غير مصنف" : value) || "غير مصنف";
const sectorIconNames = Object.freeze({
  "البلديات والإسكان":"building", "العقارات والإنشاءات":"building", "INVESTMENT_OPPORTUNITY":"building",
  "البيئة":"leaf", "البيئة والمياه والزراعة":"sprout", "الزراعة":"sprout", "Agriculture":"sprout", "AGRICULTURE":"sprout",
  "التعليم":"graduation", "Education":"graduation", "EDUCATION":"graduation", "الثقافة":"book",
  "الحج والعمرة":"landmark", "السياحة":"hotel", "Tourism":"hotel", "TOURISM":"hotel",
  "الخدمات اللوجستية":"truck", "النقل والخدمات اللوجستية":"truck", "Logistics":"truck", "LOGISTICS":"truck",
  "الخدمات المالية":"finance", "الرعاية الصحية":"health", "Healthcare":"health", "HEALTHCARE":"health",
  "الرياضة":"trophy", "الزكاة والضريبة والجمارك":"receipt", "تجاري":"store", "Commercial":"store", "COMMERCIAL":"store", "COMMERCIAL_FACILITY_OPPORTUNITY":"store",
  "صناعي":"factory", "Industrial":"factory", "INDUSTRIAL":"factory"
});
function sectorIconMarkup(value) {
  const icon = sectorIconNames[value] || sectorIconNames[sectorLabel(value)] || "briefcase";
  return `<svg class="ui-icon sector-icon" aria-hidden="true" focusable="false"><use href="#sector-icon-${icon}"></use></svg>`;
}
const opportunityTypeNames = { "غير محدد": "غير محدد", "أخرى": "أخرى" };
// The API already sends display labels (e.g. "تأجير مؤقت"). Keep them; only an empty value or an
// untranslated Latin code falls back to "غير محدد". Mapping every unknown label to "غير محدد" made
// "تأجير مؤقت" collide with the real "غير محدد" option (health check 2026-12-08).
const opportunityTypeLabel = value => { const text = String(value ?? "").trim(); if (!text) return "غير محدد"; return opportunityTypeNames[text] || (/^[A-Za-z]/.test(text) ? "غير محدد" : text); };
function toast(message) { const el = $("toast"); el.textContent = message; el.classList.add("show"); clearTimeout(window.toastTimer); window.toastTimer = setTimeout(() => el.classList.remove("show"), 3600); }

// All logos represent the publishing platform identified by the source adapter key.
const SOURCE_LOGOS = {
  furas: { path: "/static/source-logos/furas.svg", alt: "شعار منصة فرص", fallback: "فرص", status: "OFFICIAL_LOGO" },
  "alahsa-opportunities": { path: null, alt: "منصة الفرص الاستثمارية بالأحساء", fallback: "أحساء", status: "OFFICIAL_SOURCE_LOGO_MISSING" },
  ahda: { path: "/static/source-logos/ahda.svg", alt: "شعار هيئة تطوير الأحساء", fallback: "هيئة", status: "OFFICIAL_LOGO" },
  "invest-saudi": { path: "/static/source-logos/invest-saudi.png", alt: "شعار استثمر في السعودية", fallback: "IS", status: "OFFICIAL_LOGO" },
  kfu: { path: "/static/source-logos/kfu.webp", alt: "شعار جامعة الملك فيصل", fallback: "KFU", status: "OFFICIAL_LOGO" },
  modon: { path: "/static/source-logos/modon.png", alt: "شعار الهيئة السعودية للمدن الصناعية ومناطق التقنية مدن", fallback: "مدن", status: "OFFICIAL_LOGO" },
  ncp: { path: "/static/source-logos/ncp.svg", alt: "شعار المركز الوطني للتخصيص", fallback: "NCP", status: "OFFICIAL_LOGO" },
  nhc: { path: null, alt: "NHC الاستثمار", fallback: "NHC", status: "OFFICIAL_SOURCE_LOGO_MISSING" },
  pif: { path: null, alt: "بوابة القطاع الخاص لصندوق الاستثمارات العامة", fallback: "PIF", status: "OFFICIAL_SOURCE_LOGO_MISSING" },
  mwan: { path: "/static/source-logos/mwan.png", alt: "شعار المركز الوطني لإدارة النفايات موان", fallback: "موان", status: "OFFICIAL_LOGO" },
  "waha-development": { path: null, alt: "شركة واحة للتنمية والتطوير", fallback: "واحة", status: "OFFICIAL_SOURCE_LOGO_MISSING" },
  "rcjy-investment-opportunities": { path: null, alt: "فرص الهيئة الملكية للجبيل وينبع", fallback: "RCJY", status: "OFFICIAL_SOURCE_LOGO_MISSING" },
};
function sourceLogoMarkup(key, compact = false) {
  const logo = SOURCE_LOGOS[key] || { path: null, alt: "مصدر رسمي", fallback: "مصدر", status: "OFFICIAL_SOURCE_LOGO_MISSING" };
  const label = safe(logo.alt), fallback = safe(logo.fallback);
  return `<span class="source-logo ${compact ? "source-logo-compact" : ""}" role="img" aria-label="${label}" title="${label}">${logo.path ? `<img src="${logo.path}" alt="${label}" loading="lazy" decoding="async" onerror="this.hidden=true;this.nextElementSibling.hidden=false">` : ""}<span class="source-logo-fallback" ${logo.path ? "hidden" : ""} aria-hidden="true">${fallback}</span></span>`;
}
const sourceOpportunityCache = new Map();
// Detail view. Public, viewer and analyst see the investor-facing version; the Local Administrator also gets
// the technical section ("تفاصيل تقنية"): source publication, technical identifiers and the change log.
const DETAIL_PUBLIC_LABELS = ["القطاع حسب تصنيف الهيئة", "النشاط", "النشاط الفرعي", "نوع الفرصة", "نموذج الاستثمار", "نوع الأصل أو الموقع", "الدولة", "المنطقة", "المحافظة", "المدينة / الموقع", "الحي", "المساحة", "القيمة الاستثمارية", "مدة العقد", "آخر موعد للتقديم", "الرقم المرجعي"];
function renderOpportunityDetail(item, documentsMarkup) {
  const admin = hasPerm("view_opportunities");   // the internal detail the server returns to view_opportunities holders
  const previous = (item.relisted_from || [])[0];
  const relistCallout = previous ? `<aside class="relist-callout" aria-label="إعادة طرح"><span class="tag relist-badge">سبق طرحها</span><p>الموعد السابق: ${safe(previous.deadline ? formatDateLatin(previous.deadline) : "غير محدد")}</p></aside>` : "";
  const fields = GRID_FIELDS(item);
  const shown = admin ? fields : fields.filter(([label]) => DETAIL_PUBLIC_LABELS.includes(label));
  const grid = `<div class="detail-grid">${shown.map(([label, value]) => `<div class="detail-field"><small>${label}</small><b>${safe(value === null || value === undefined || value === "" ? "غير منشور" : value)}</b></div>`).join("")}</div>`;
  const location = item.location || item.geography?.locality || item.geography?.governorate || "";
  const linked = (item.sources || []).filter(source => source.url);   // the server lists the best source first
  const [best, ...others] = linked;
  const publicBlock = `<div class="detail-sources detail-public"><h3>الموقع والإعلان</h3><p>الموقع: ${safe(location || "غير منشور")}</p>${best ? sourceLinkMarkup(best, true) : ""}${others.length ? `<h4>مصادر أخرى</h4><ul class="detail-other-sources">${others.map(source => `<li>${sourceLinkMarkup(source, false)}</li>`).join("")}</ul>` : ""}</div>`;
  const technical = `<details class="detail-technical"><summary>تفاصيل تقنية</summary>${SOURCES_TECHNICAL(item)}${CHANGES_TECHNICAL(item)}</details>`;
  return `<div class="detail-head"><div class="eyebrow">${safe(item.canonical_id)}</div><h2 id="modalTitle">${safe(item.title)}</h2><p>الجهة المالكة: ${safe(item.owner || "غير محددة")} · الحالة الموحدة: ${safe(statusLabel(item.status))}</p>${relistCallout}</div>${grid}${documentsMarkup}${admin ? technical : publicBlock}`;
}
// One public source link (owner rule, 2026-12-17): the publisher's public name, then «رابط الفرصة» or «صفحة المصدر».
// Opens in a new tab with rel="noopener"; internal fields are never shown here.
function sourceLinkMarkup(source, primary) {
  const name = source.publication_platform || source.name || "مصدر";
  return `<a class="button ${primary ? "button-dark detail-official-link" : "button-quiet"}" href="${safe(source.url)}" target="_blank" rel="noopener noreferrer">${safe(name)} · ${safe(source.link_label || "رابط الفرصة")} ↗</a>`;
}
function GRID_FIELDS(item) {
  return [["القطاع حسب تصنيف الهيئة", item.sector], ["القطاع في المصدر", item.source_sector], ["النشاط", item.activity], ["النشاط الفرعي", item.sub_activity], ["نوع الفرصة", item.type], ["نموذج الاستثمار", item.investment_model], ["نوع الأصل أو الموقع", item.asset_facility_type || "غير محدد"], ["الدولة", item.geography?.country], ["المنطقة", item.geography?.region], ["المحافظة", item.geography?.governorate], ["المدينة / الموقع", item.geography?.locality || (item.geography?.confirmed ? item.geography?.governorate : item.geography?.status_ar)], ["الحي", item.geography?.district], ["حالة الموقع الجغرافي", item.geography?.status_ar], ["سبب المراجعة", item.geography?.reason], ["وصف الموقع", item.location], ["المساحة", item.area !== null && item.area !== undefined ? areaText(item) : null], ["القيمة الاستثمارية", item.investment_value !== null && item.investment_value !== undefined ? Number(item.investment_value).toLocaleString("en-US") + (item.currency ? " " + item.currency : "") : null], ["مدة العقد", item.duration_text || null], ["آخر موعد للتقديم", item.deadline || "غير محدد"], ["الرقم المرجعي", item.reference || item.canonical_id], ["مستوى ثقة الموقع", Math.round((item.confidence || 0) * 100) + "٪"], ["عدد المصادر", item.source_count]];
}
function SOURCES_TECHNICAL(item) {
  return `<div class="detail-sources"><h3>النشر حسب المصدر</h3>${(item.sources || []).map(source => `<article>${sourceAnnouncementMarkup(source)}<small class="source-location-evidence">جهة النشر: ${safe(source.publishing_entity || "غير محددة في سجل المصدر")} · مشغل المنصة: ${safe(source.source_operator || "غير محدد")}</small>${source.source_external_id ? `<small class="source-location-evidence">معرّف المصدر التقني: ${safe(source.source_external_id)}</small>` : ""}<small class="source-location-evidence">الحالة: ${safe(statusLabel(source.canonical_status))} · كما وردت في المصدر: ${safe(source.raw_status ? statusLabel(source.raw_status) : "غير محددة")}</small>${source.status_review_flags?.length ? `<small class="source-location-evidence">تنبيه مراجعة: ${safe(source.status_review_flags.map(flag => ahdaLabel("status_review_flag", flag)).join("، "))}</small>` : ""}${source.raw_location ? `<small class="source-location-evidence">الموقع كما ورد: ${safe(source.raw_location)}</small>` : ""}</article>`).join("") || "—"}</div>`;
}
function CHANGES_TECHNICAL(item) {
  return `<div class="detail-changes"><h3>سجل التغييرات</h3>${item.changes?.length ? item.changes.map(change => `<p>${safe(change.field)}: ${safe(change.before || "—")} ← ${safe(change.after || "—")} · ${date(change.date)}</p>`).join("") : "<p>لا توجد تغييرات مسجلة.</p>"}</div>`;
}
function sourceAnnouncementMarkup(source) {
  const base = sourceAnnouncementBase(source);
  if (!source.booklet_note) return base;
  const note = source.url
    ? `<a href="${safe(source.url)}" target="_blank" rel="noreferrer">${safe(source.booklet_note)} ↗</a>`
    : `<small>${safe(source.booklet_note)}</small>`;
  return `${base}<small class="source-booklet-note">${note}</small>`;
}

function sourceAnnouncementBase(source) {
  if (source.url) {
    const note = source.link_health === "REDIRECTED_VALID" ? " (تم التحقق بعد إعادة التوجيه)"
      : source.link_health === "VALID" ? " (رابط متحقق)"
      : source.link_health === "UNVERIFIED" ? " (لم يُتحقق من الرابط بعد)" : "";
    return `<a href="${safe(source.url)}" target="_blank" rel="noopener noreferrer">${safe(source.publication_platform || source.name)} · ${safe(source.link_label || "رابط الفرصة")} ↗</a>${note ? `<small class="source-location-evidence">${safe(note)}</small>` : ""}`;
  }
  const message = source.link_health === "UNAVAILABLE_CONFIRMED"
    ? "الإعلان غير متاح حاليًا على المصدر"
    : source.link_health === "GENERIC_SOURCE_PAGE"
      ? "لا تتوفر صفحة تفاصيل للفرصة؛ لم تُعرض صفحة المصدر العامة كرابط للإعلان"
    : source.link_health === "TEMPORARILY_UNVERIFIABLE"
      ? "تعذر التحقق من رابط الإعلان حاليًا"
      : source.link_health === "INVALID"
        ? "رابط الإعلان الأصلي غير صالح"
      : "رابط الإعلان الأصلي غير متوفر";
  return `<span class="source-link-unavailable" role="status">${safe(source.publication_platform || source.name)} · ${message}</span>`;
}
function renderSourceOpportunity(sourceKey, item) {
  const source = (item.sources || []).find(entry => entry.key === sourceKey);
  const sourceUrl = source?.url;
  return `<article class="source-opportunity-row">${sourceLogoMarkup(sourceKey, true)}<div class="source-opportunity-copy"><button class="source-opportunity-title" type="button" data-detail="${item.id}">${safe(item.title)}</button><small>${safe(item.reference || "غير محدد" || "")} · ${safe(item.owner || "جهة غير محددة")}</small></div>${sourceUrl ? `<a class="source-opportunity-link" href="${safe(sourceUrl)}" target="_blank" rel="noreferrer" aria-label="فتح الإعلان الأصلي: ${safe(item.title)}" title="فتح الإعلان الأصلي">↗</a>` : ""}</article>`;
}
async function loadSourceOpportunities(sourceKey, panel, reset = true) {
  const list = panel.querySelector(".source-opportunity-list"), more = panel.querySelector(".source-opportunity-more"), summary = panel.querySelector("summary");
  const cache = sourceOpportunityCache.get(sourceKey) || { items: [], total: null, offset: 0, loading: false };
  if (cache.loading) return;
  cache.loading = true; sourceOpportunityCache.set(sourceKey, cache);
  if (reset) { cache.items = []; cache.offset = 0; cache.total = null; list.innerHTML = '<div class="loading">جارٍ تحميل الفرص…</div>'; }
  more.hidden = true;
  try {
    const query = new URLSearchParams({ source: sourceKey, limit: "50", offset: String(cache.offset) });
    const result = await api(`/api/opportunities?${query}`);
    cache.total = Number(result.total || 0); cache.items.push(...(result.items || [])); cache.offset += (result.items || []).length;
    list.innerHTML = cache.items.length ? cache.items.map(item => renderSourceOpportunity(sourceKey, item)).join("") : '<div class="loading">لا توجد فرص أحساء موحدة مرتبطة بهذا المصدر حاليًا.</div>';
    bindDetailButtons();
    summary.querySelector(".source-opportunity-count").textContent = countedNoun(cache.total, "فرصة", null, cache.total.toLocaleString("en-US-u-nu-latn"));
    more.hidden = cache.offset >= cache.total;
  } catch (error) {
    sourceOpportunityCache.delete(sourceKey);
    list.innerHTML = `<div class="loading" role="alert">تعذّر تحميل الفرص: ${safe(error.message)}</div>`;
  } finally { cache.loading = false; }
}

async function promptLogin() {
  const dialog = $("loginDialog");
  if (!dialog.open) dialog.showModal();
  return new Promise(resolve => {
    const finish = value => { dialog.removeEventListener("close", onClose); resolve(value); };
    const onClose = () => finish(false);
    dialog.addEventListener("close", onClose, { once: true });
    $("loginForm").onsubmit = async event => {
      event.preventDefault(); $("loginError").textContent = "";
      try {
        const response = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin", body: JSON.stringify({ email: $("loginEmail").value, password: $("loginPassword").value }) });
        if (response.status === 429) throw Error("محاولات كثيرة، حاول بعد دقائق.");
        if (!response.ok) {
          // 403 carries the investor's own decision message (pending review, or rejected with its reason).
          let detail = "";
          if (response.status === 403) { try { detail = (await response.json()).detail || ""; } catch (error) { detail = ""; } }
          throw Error(typeof detail === "string" && detail ? detail : "تعذر تسجيل الدخول. تحقق من البريد وكلمة المرور.");
        }
        const signedIn = (await response.json()).user;
        $("loginPassword").value = ""; dialog.close();
        if (signedIn && signedIn.kind === "investor") { state.user = null; state.permissions = new Set(); setUserLabel(); if (window.investorSignedIn) window.investorSignedIn(signedIn); finish(true); return; }
        state.user = signedIn; await loadPermissions(); setUserLabel(); applyRoleVisibility(); if (window.initAlertSound) window.initAlertSound(); finish(true);
      } catch (error) { $("loginError").textContent = error.message; }
    };
  });
}
// Background reads never open the sign-in dialog: a panel that needs a session shows a quiet note.
// Only a write the visitor asked for (POST/PATCH/PUT/DELETE) may ask them to sign in.
const AUTH_NOTE = "متاح بعد تسجيل الدخول";
async function api(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  // Tags every request from this page as the editor's (audit origin "editor"); other callers are tagged "script".
  if (!headers["X-Sharakat-Client"]) headers["X-Sharakat-Client"] = "editor";
  const method = String(options.method || "GET").toUpperCase();
  let response = await fetch(url, { ...options, headers, credentials: "same-origin" });
  if (response.status === 401 && !url.startsWith("/api/auth/")) {
    if (method === "GET") throw Error(AUTH_NOTE);
    if (await promptLogin()) response = await fetch(url, { ...options, headers, credentials: "same-origin" });
  }
  if (!response.ok) { let message = "تعذر إكمال الطلب"; try { const detail = (await response.json()).detail; if (typeof detail === "string" && detail) message = ahdaLabel("api_message", detail); } catch {} const failure = Error(message); failure.status = response.status; throw failure; }
  return response.status === 204 ? null : response.json();
}
function tabPanelOpen(panel) {
  return panel.dataset.tabGroup === state.view && panel.dataset.tabName === state.tab;
}

function applyRoleVisibility() {
  const role = state.user?.role;
  document.body.dataset.userRole = role || "";
  // data-staff: shown to any signed-in staff user (not an investor, not a visitor).
  const isStaff = Boolean(role) && role !== "investor";
  if (!role) {
    document.querySelectorAll("[data-perm],[data-staff]").forEach(element => { element.hidden = true; });
    document.querySelectorAll("[data-view='review'],[data-view='documents'],[data-view='alerts'],[data-view='admin'],[data-view='activity'],[data-view='investors']").forEach(element => { element.hidden = true; });
    if (["review", "documents", "alerts", "admin", "activity", "investors"].includes(state.view)) view("overview");
    if (state.view === "opportunities" && state.tab === "analysis") view("opportunities", "list");
    syncVisitorCta();
    return;
  }
  document.querySelectorAll("[data-staff]").forEach(element => { element.hidden = !isStaff; });
  // data-perm: shown when the user holds any listed permission (the server checks each request too).
  // Tab panels (data-tab-group) are shown only when their tab is open, so a permission may hide them, never reveal them.
  document.querySelectorAll("[data-perm]").forEach(element => {
    const allowed = anyPerm(element.dataset.perm.split(","));
    element.hidden = element.dataset.tabGroup ? (!allowed || !tabPanelOpen(element)) : !allowed;
  });
  if ((state.view === "admin" && !anyPerm(ADMIN_VIEW_PERMS)) || (state.view === "alerts" && !anyPerm(PAGE_PERMS.alerts)) || (state.view === "review" && !anyPerm(PAGE_PERMS.review)) || (state.view === "investors" && !anyPerm(INVESTOR_PERMS))) view("overview");
  // The sidebar lists only the pages the server says this user may open (the same rules guard each request).
  if (Array.isArray(state.pages)) document.querySelectorAll(".nav-item[data-view]").forEach(element => { element.hidden = !state.pages.includes(element.dataset.view); });
  if (state.view === "strategy" && !hasPerm("strategy_view")) view("overview");
  if (state.view === "exec" && !hasPerm("exec_view")) view("overview");
  if (state.view === "ops" && !hasPerm("ops_view")) view("overview");
  if (state.view === "system" && !hasPerm("system_monitor_view")) view("overview");
  if (state.view === "opportunities" && state.tab === "analysis" && !hasPerm("view_opportunities")) view("opportunities", "list");
  syncVisitorCta();
}
// The visitor call to action: only for a visitor (no signed-in user) while investor registration is open.
function syncVisitorCta() {
  const cta = $("visitorCta");
  if (cta) cta.hidden = !(document.body.dataset.userRole === "" && window.investorRegistrationEnabled === true);
}
function setUserLabel() {
  $("userLabel").textContent = state.user ? `${state.user.display_name || state.user.email} · ${roleLabel(state.user.role, state.user.role_label)}` : "زائر";
  const fullName = state.user ? `${state.user.display_name || state.user.email} · ${roleLabel(state.user.role, state.user.role_label)}` : "زائر";
  $("userLabel").title = fullName;   // the full name is a tooltip when the top bar truncates it
  $("userButton").title = state.user ? "الحساب الشخصي" : "تسجيل الدخول";
  $("userButton").setAttribute("aria-label", state.user ? `الحساب الشخصي: ${state.user.display_name || state.user.email}` : "تسجيل الدخول");
  if (!state.user) closeAccountMenu();
}

// ---- Visitor overview (signed-out visitors). Public aggregates from /api/visitor/overview; nothing internal.
const VO_ICONS = {
  "sector:tourism": '<path d="M3 20l6-10 4 6 3-4 5 8z"/>',
  "sector:agriculture": '<path d="M12 21V11"/><path d="M12 11c-4 0-6-3-6-6 4 0 6 3 6 6z"/><path d="M12 14c3 0 5-2 5-5-3 0-5 2-5 5z"/>',
  "sector:logistics": '<path d="M3 7h11v9H3z"/><path d="M14 10h4l3 3v3h-7"/><circle cx="7" cy="17.5" r="1.5"/><circle cx="17" cy="17.5" r="1.5"/>',
  "sector:culture": '<path d="M4 5h6a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H4z"/><path d="M20 5h-6a2 2 0 0 0-2 2v12a2 2 0 0 1 2-2h6z"/>'
};
const voInt = value => Number(value || 0).toLocaleString("en-US-u-nu-latn");
const voIcon = id => `<svg class="vo-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${VO_ICONS[id] || ""}</svg>`;
const voSectorHref = id => `?view=opportunities&tab=list&sector_values=${encodeURIComponent(JSON.stringify([id]))}`;
// Counters count up once; with prefers-reduced-motion the final value is written straight away.
function voCountUp(element, target, format) {
  // The final value is written first, so the number is readable at once; the count-up only runs on top of it.
  element.textContent = format(target);
  if (!target || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  const start = performance.now();
  const step = now => { const t = Math.min(1, (now - start) / 900); element.textContent = format(target * (1 - Math.pow(1 - t, 3))); if (t < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
function isStaffUser() { return hasPerm("sources_view"); }
// ---- Charts: inline SVG only (no library). Every number comes from the same counts as the KPI tiles.
const VO_SLICE_COLORS = ["#d8ad4a", "#378aa4", "#6c8ff0", "#b58ae0", "#5fb58b", "#94a3b8"];   // at most six slices
const voPct = value => `${Number(value || 0).toLocaleString("en-US-u-nu-latn", { maximumFractionDigits: 1 })}%`;
const voSaudiDay = offsetDays => new Date(Date.now() + 3 * 3600e3 + offsetDays * 864e5).toISOString().slice(0, 10);
// The three type groups open the list filtered to that type; the missing group uses the reserved value __none__.
const TYPE_KEYS = ["investment", "temporary_rental", "missing"];
const TYPE_COLOR = { investment: "var(--type-investment)", temporary_rental: "var(--type-temporary-rental)", missing: "var(--type-missing)" };
const typeFilterValue = key => key === "missing" ? "__none__" : encodeURIComponent(key === "investment" ? "استثمار" : "تأجير مؤقت");
const voTypeHref = slice => TYPE_KEYS.includes(slice.key) ? `?view=opportunities&tab=list&opportunity_type=${typeFilterValue(slice.key)}` : "";
// Horizontal bars: name, a proportional fill (4px minimum in CSS so small values stay visible), and the value.
// One horizontal-bar rule for every chart: the bar grows from the right edge (the RTL start), the name sits at the
// right, the value at the left end. Lengths are proportional to the largest row; the CSS keeps a 4px minimum.
function voBarWidth(count, max) {
  return RasdBar.percent(count, max);
}
function voBars(rows, hrefFor) {
  const max = Math.max(0, ...rows.map(row => row.count));
  return `<ul class="vo-bars">${rows.map(row => {
    const body = `<span class="vo-bar-name">${safe(row.name)}</span><span class="vo-bar-track rtl-bar" aria-hidden="true"><span class="vo-bar-fill rtl-bar-fill" style="width:${voBarWidth(row.count, max)}%"></span></span><b class="vo-bar-value">${voInt(row.count)}</b>`;
    const href = hrefFor ? hrefFor(row) : "";
    return `<li>${href ? `<a href="${safe(href)}">${body}</a>` : `<span class="vo-bar-row">${body}</span>`}</li>`;
  }).join("")}</ul>`;
}
// Donut: slices from the server (already grouped: at most six, small ones merged into "أخرى"). Each slice links to its
// filtered list where a filter exists. The accessible name lists the numbers; a hidden table repeats them for screen readers.
function voDonut(chart, { title, hrefFor, colorFor } = {}) {
  const total = Number(chart?.total || 0);
  const slices = chart?.slices || [];
  if (!total || !slices.length) return '<p class="vo-empty">لا توجد بيانات بعد.</p>';
  const radius = 54, circumference = 2 * Math.PI * radius;
  let offset = 0;
  const arcs = slices.map((slice, index) => {
    const length = slice.count / total * circumference;
    const color = colorFor ? colorFor(slice, index) : VO_SLICE_COLORS[index % VO_SLICE_COLORS.length];
    const href = hrefFor ? hrefFor(slice) : "";
    const circle = `<circle class="vo-arc" cx="70" cy="70" r="${radius}" fill="none" style="stroke:${color}" stroke-width="22" stroke-dasharray="${length} ${circumference - length}" stroke-dashoffset="${-offset}" transform="rotate(-90 70 70)"><title>${safe(slice.label)}: ${voInt(slice.count)} (${voPct(slice.pct)})</title></circle>`;
    offset += length;
    return href ? `<a href="${safe(href)}">${circle}</a>` : circle;
  }).join("");
  const legend = slices.map((slice, index) => {
    const color = colorFor ? colorFor(slice, index) : VO_SLICE_COLORS[index % VO_SLICE_COLORS.length];
    const href = hrefFor ? hrefFor(slice) : "";
    const row = `<i class="vo-dot" style="background:${color}" aria-hidden="true"></i><span class="vo-leg-name">${safe(slice.label)}</span><b>${voInt(slice.count)}</b><small>${voPct(slice.pct)}</small>`;
    const members = slice.members ? `<details class="vo-members"><summary>ما تشمله «${safe(slice.label)}»</summary><ul>${slice.members.map(member => `<li>${safe(member.label)}: ${voInt(member.count)}</li>`).join("")}</ul></details>` : "";
    return `<li>${href ? `<a class="vo-leg" href="${safe(href)}">${row}</a>` : `<span class="vo-leg">${row}</span>`}${members}</li>`;
  }).join("");
  const summary = slices.map(slice => `${slice.label} ${voInt(slice.count)} (${voPct(slice.pct)})`).join("، ");
  const table = `<div class="sr-only"><table><caption>${safe(title)}</caption><thead><tr><th scope="col">الفئة</th><th scope="col">العدد</th><th scope="col">النسبة</th></tr></thead><tbody>${slices.map(slice => `<tr><td>${safe(slice.label)}</td><td>${voInt(slice.count)}</td><td>${voPct(slice.pct)}</td></tr>`).join("")}</tbody></table></div>`;
  return `<div class="vo-donut"><svg class="vo-donut-svg" viewBox="0 0 140 140" role="img" aria-label="${safe(`${title}: الإجمالي ${voInt(total)}. ${summary}`)}"><circle cx="70" cy="70" r="${radius}" fill="none" stroke="rgba(148,163,184,.14)" stroke-width="22"/>${arcs}<text x="70" y="70" text-anchor="middle" class="vo-donut-total">${voInt(total)}</text><text x="70" y="90" text-anchor="middle" class="vo-donut-label">إجمالي</text></svg><ul class="vo-donut-legend">${legend}</ul>${table}</div>`;
}
function renderVoPriority(rows) {
  // All sectors with at least one opportunity, largest first; each bar opens the filtered list.
  // "غير مصنف" is always the last row, whatever its count.
  const unclassified = row => row.name === "غير مصنف" || row.canonical_id?.endsWith(":missing");
  const sorted = rows.filter(row => row.count > 0).sort((a, b) => (unclassified(a) - unclassified(b)) || b.count - a.count || String(a.name).localeCompare(String(b.name), "ar"));
  $("voPriority").innerHTML = sorted.length ? voBars(sorted.map(row => ({ name: row.name || sectorLabel(row.canonical_id), count: row.count, key: row.canonical_id })), row => voSectorHref(row.key)) : '<p class="vo-empty">لا توجد فرص متاحة حاليًا.</p>';
}
// «الفرص حسب المدينة» (owner, 2026-12-17): the same town assignment as the map (heroMap.localities), the towns with
// opportunities largest first, then «مواقع أخرى», then «غير محدد» last. Each bar opens the list filtered by the map ids.
function renderVoTowns(stats, total) {
  const box = $("voTownBars");
  if (!box) return;
  if (!stats || !total) { box.innerHTML = '<p class="vo-empty">لا توجد فرص متاحة حاليًا.</p>'; return; }
  const OTHER = "مواقع أخرى";
  const named = (stats.byName || []).filter(([, count]) => count > 0).map(([name, count]) => ({ name, count, ids: (stats.idsByName || {})[name] || [] }));
  const towns = named.filter(row => row.name !== OTHER).sort((a, b) => b.count - a.count || (a.name < b.name ? -1 : 1));
  const other = named.filter(row => row.name === OTHER);
  const assigned = named.reduce((sum, row) => sum + row.count, 0);
  const unassigned = Math.max(0, total - assigned);
  const rows = [...towns, ...other, ...(unassigned > 0 ? [{ name: "غير محدد", count: unassigned, ids: [] }] : [])];
  const max = Math.max(1, ...rows.map(row => row.count));
  box.innerHTML = `<ul class="vo-bars vo-town-bars">${rows.map(row => {
    const pct = (row.count / total * 100).toLocaleString("ar-SA-u-nu-latn", { maximumFractionDigits: 1 });
    const body = `<span class="vo-bar-name">${safe(row.name)}</span><span class="vo-bar-track rtl-bar" aria-hidden="true"><span class="vo-bar-fill rtl-bar-fill" style="width:${voBarWidth(row.count, max)}%"></span></span><b class="vo-bar-value">${voInt(row.count)} <small>(${pct}%)</small></b>`;
    const href = row.ids.length && row.name !== "غير محدد" ? `?view=opportunities&tab=list&map_ids=${encodeURIComponent(row.ids.join(","))}` : "";
    return `<li>${href ? `<a href="${safe(href)}" aria-label="${safe(row.name)}: ${countedNoun(row.count, "فرصة", null, voInt(row.count))}">${body}</a>` : `<span class="vo-bar-row">${body}</span>`}</li>`;
  }).join("")}</ul><p class="vo-town-total">المجموع ${voInt(assigned + unassigned)} · إجمالي الفرص المتاحة ${voInt(total)}</p>`;
}
function renderVoClosing(items) {
  $("voClosingList").innerHTML = items.length ? items.map(item => `<button type="button" class="vo-card" data-detail="${safe(item.id)}"><span class="vo-card-sector">${safe(sectorLabel(item.sector))}</span><b class="vo-card-title">${safe(item.title)}</b><span class="vo-countdown">${item.days_left === null ? "" : `يتبقى ${countedNoun(item.days_left, "يوم", null, voInt(item.days_left))}`}</span><small>${safe(item.deadline || "")}</small></button>`).join("") : '<p class="vo-empty">لا توجد مواعيد خلال 30 يومًا.</p>';
  bindDetailButtons();
}
function renderVoNew(items) {
  $("voNewList").innerHTML = items.length ? items.map(item => `<button type="button" class="vo-chip" data-detail="${safe(item.id)}"><span>${safe(sectorLabel(item.sector))}</span>${safe(item.title)}</button>`).join("") : '<p class="vo-empty">لا توجد فرص جديدة خلال الأسبوع.</p>';
  bindDetailButtons();
}
function renderVoTeaser(items) {
  const lock = '<svg class="vo-lock-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>';
  $("voTeaser").innerHTML = items.map(item => `<article class="vo-tcard"><span class="vo-tsector">${safe(item.sector)}</span><b class="vo-tblur">${safe(item.title)}</b><span class="vo-tlock" role="img" aria-label="سجّل لتفاصيل الفرصة" title="سجّل لتفاصيل الفرصة">${lock}</span></article>`).join("");
}
// The «لماذا الأحساء؟» hero (owner redesign, 2026-12-17). First on the page, hidden while the body is empty. The
// KPIs are the overview's own numbers; the text is plain (textContent only). The title is not repeated in the body.
const WHY_DEFAULT_TITLE = "الأحساء... واحة الفرص";
const WHY_TILE_ICONS = [
  '<svg viewBox="0 0 24 24" fill="none" stroke="#D4B07A" stroke-width="1.8" stroke-linejoin="round"><path d="M12 3l2.6 5.3 5.9.9-4.2 4.1 1 5.8L12 16.4l-5.3 2.7 1-5.8-4.2-4.1 5.9-.9z"/></svg>',
  '<svg viewBox="0 0 24 24" fill="none" stroke="#D4B07A" stroke-width="1.8" stroke-linecap="round"><path d="M12 21V11"/><path d="M12 11c-4-1-6-4-6-7 3 0 5 2 6 4 1-2 3-4 6-4 0 3-2 6-6 7z"/></svg>',
  '<svg viewBox="0 0 24 24" fill="none" stroke="#D4B07A" stroke-width="1.8"><path d="M12 21s-6-5.5-6-11a6 6 0 0 1 12 0c0 5.5-6 11-6 11z"/><circle cx="12" cy="10" r="2.2"/></svg>',
  '<svg viewBox="0 0 24 24" fill="none" stroke="#D4B07A" stroke-width="1.8"><rect x="4" y="4" width="6" height="6" rx="1.2"/><rect x="14" y="4" width="6" height="6" rx="1.2"/><rect x="4" y="14" width="6" height="6" rx="1.2"/><rect x="14" y="14" width="6" height="6" rx="1.2"/></svg>',
];
// Title: the last words «واحة الفرص» are drawn in gold; the rest stays in the primary text colour.
function renderWhyTitle(element, title) {
  const text = String(title || WHY_DEFAULT_TITLE).trim();
  const accent = "واحة الفرص";
  element.textContent = "";
  if (text.endsWith(accent) && text.length > accent.length) {
    element.append(text.slice(0, -accent.length));
    const span = document.createElement("span");
    span.className = "why-hero-accent";
    span.textContent = accent;
    element.append(span);
  } else element.textContent = text;
}
// Paragraphs: blank lines or line breaks split the saved text; a first line equal to the title is not repeated.
function whyParagraphs(body, title) {
  const lines = String(body || "").split(/\n\s*\n|\n/).map(line => line.trim()).filter(Boolean);
  if (lines.length && lines[0] === String(title || "").trim()) lines.shift();
  return lines;
}
function whyTileNode(label, index) {
  const item = document.createElement("li");
  item.className = "why-hero-tile";
  const icon = document.createElement("span");
  icon.className = "why-hero-tile-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.innerHTML = WHY_TILE_ICONS[index] || "";
  const text = document.createElement("span");
  text.textContent = label;
  item.append(icon, text);
  return item;
}
function renderVoWhy(data) {
  const body = String(data.why_text || "").trim();
  $("whyHero").hidden = !body;
  if (body) {
    const title = data.why_title || WHY_DEFAULT_TITLE;
    renderWhyTitle($("whyHeroTitle"), title);
    $("whyHeroBody").replaceChildren(...whyParagraphs(body, title).map(text => { const p = document.createElement("p"); p.textContent = text; return p; }));
    const tiles = (data.why_tiles || []).map((label, index) => [label, index]).filter(([label]) => String(label || "").trim());
    $("whyHeroTiles").replaceChildren(...tiles.map(([label, index]) => whyTileNode(label, index)));
    $("whyHeroTiles").hidden = !tiles.length;
  }
  $("whyKpiAvailable").textContent = voInt(data.available || 0);
  $("whyKpiSources").textContent = voInt((data.sources || {}).official_total || 0);
}
async function loadVisitorOverview() {
  const data = await api("/api/visitor/overview");
  const pctText = Number(data.area.share_pct || 0).toLocaleString("en-US-u-nu-latn", { maximumFractionDigits: 1 });
  voCountUp($("voAvailable"), data.available, voInt);
  voCountUp($("voArea"), data.area.total_sqm / 1e6, value => value.toLocaleString("en-US-u-nu-latn", { maximumFractionDigits: 2 }));
  $("voAreaNote").textContent = `مليون م² · ${countedNoun(data.area.known_count, "فرصة", null, voInt(data.area.known_count))} بمساحة معلومة (${pctText}%)`;
  voCountUp($("voSources"), data.sources.official_total, voInt);
  voCountUp($("voClosing"), data.closing_30, voInt);
  renderVoPriority([...data.priority_sectors, ...data.other_sectors]);
  $("voSplit").innerHTML = voDonut(data.type_slices, { title: "نوع الفرصة", hrefFor: voTypeHref, colorFor: slice => TYPE_COLOR[slice.key] || "var(--type-missing)" });
  renderVoClosing(data.closing_soon);
  // The strip is hidden when more than half of the available opportunities would count as new (a fresh server).
  $("voNewTitle").closest("section").hidden = !data.new_week_visible;
  renderVoNew(data.new_this_week);
  $("voBooklets").textContent = `${voInt(data.booklets.available)} كراسة متاحة، منها ${voInt(data.booklets.free)} مجانية`;
  renderVoTeaser(data.teaser);
  renderMapTypeCounts(data);
  $("voTeaserCta").hidden = !data.registration_enabled;
  renderVoWhy(data);
}
// Staff only: the editor for the «لماذا الأحساء؟» text and its four tile labels (optional, hidden when empty).
async function loadWhyEditor() {
  const data = await api("/api/visitor/overview");
  $("voWhyInput").value = data.why_text || "";
  $("voWhyTitleInput").value = data.why_title || "";
  const tiles = data.why_tiles || [];
  [1, 2, 3, 4].forEach(n => { $(`voWhyTile${n}`).value = tiles[n - 1] || ""; });
  renderWhyPreview();
  $("voWhyStaffNote").textContent = data.why_text ? "يظهر هذا القسم للزوار أعلى الصفحة، قبل الخريطة." : "لم يُحفظ نص بعد، ولن يظهر للزوار حتى يُحفظ.";
}
// Live preview of the hero as a visitor sees it. Text is set with textContent only; nothing is rendered as markup.
function renderWhyPreview() {
  const box = $("voWhyPreview");
  if (!box) return;
  const body = $("voWhyInput").value.trim();
  if (!body) { box.innerHTML = '<p class="vo-empty">لن يظهر القسم للزوار حتى يُكتب النص.</p>'; return; }
  const title = $("voWhyTitleInput").value.trim() || WHY_DEFAULT_TITLE;
  const heading = document.createElement("b");
  heading.className = "why-preview-title";
  renderWhyTitle(heading, title);
  const paragraphs = whyParagraphs(body, title).map(text => { const p = document.createElement("p"); p.className = "why-preview-text"; p.textContent = text; return p; });
  const labels = [1, 2, 3, 4].map(n => $(`voWhyTile${n}`).value.trim()).filter(Boolean);
  const list = document.createElement("ul");
  list.className = "why-preview-tiles";
  labels.forEach(label => { const item = document.createElement("li"); item.textContent = label; list.append(item); });
  box.replaceChildren(heading, ...paragraphs, ...(labels.length ? [list] : []));
}
["voWhyInput", "voWhyTitleInput", "voWhyTile1", "voWhyTile2", "voWhyTile3", "voWhyTile4"].forEach(id => $(id).addEventListener("input", renderWhyPreview));
$("voWhySave").onclick = async () => {
  const status = $("voWhyStatus");
  const tiles = [1, 2, 3, 4].map(n => $(`voWhyTile${n}`).value);
  try {
    await api("/api/admin/visitor-why", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: $("voWhyInput").value, title: $("voWhyTitleInput").value, tiles }) });
    status.textContent = "تم الحفظ."; await loadWhyEditor();
  } catch (error) { status.textContent = error.message; }
};
// Visitors: the official sources page. Only name, official link and available count come from /api/visitor/sources;
// the sector count and the platform split come from the public overview.
const vsInitials = name => String(name).split(/\s+/).filter(word => /\p{L}/u.test(word) && !["–", "-", "و"].includes(word))
  .map(word => word.replace(/^ال(?=.)/u, "")).slice(0, 2).map(word => [...word][0]).join("");
async function renderVisitorSources() {
  const [data, overview] = await Promise.all([api("/api/visitor/sources"), api("/api/visitor/overview")]);
  const withOpportunities = data.sources.filter(source => source.available_count > 0);
  const zero = data.sources.filter(source => !source.available_count);
  voCountUp($("vsKpiSources"), data.official_total, voInt);
  voCountUp($("vsKpiAvailable"), data.available_total, voInt);
  voCountUp($("vsKpiSectors"), overview.sectors_covered, voInt);
  $("vsPie").innerHTML = voDonut(overview.platform_slices, { title: "حصة الفرص حسب المنصة الناشرة" });
  $("vsGrid").innerHTML = withOpportunities.map(source => {
    const share = data.available_total ? source.available_count / data.available_total * 100 : 0;
    return `<article class="vs-feature"><div class="vs-feature-head"><span class="vs-monogram" aria-hidden="true">${safe(vsInitials(source.name))}</span><h3>${safe(source.name)}</h3></div><div class="vs-feature-stats"><b class="vo-num">${voInt(source.available_count)}</b><span>فرصة متاحة · ${voPct(share)}</span></div><span class="vs-bar" aria-hidden="true"><span class="vs-bar-fill" style="width:${voBarWidth(share, 100)}%"></span></span><a class="vs-link" href="${safe(safeExternalHref(source.url) || "#")}" target="_blank" rel="noopener noreferrer">زيارة المصدر ↗</a></article>`;
  }).join("");
  $("vsZeroChips").innerHTML = zero.map(source => `<li class="vs-chip"><span>${safe(source.name)}</span><a href="${safe(safeExternalHref(source.url) || "#")}" target="_blank" rel="noopener noreferrer">زيارة المصدر ↗</a></li>`).join("");
  $("vsZeroChips").closest("section").hidden = !zero.length;
}

const pageNames = { overview: "نظرة عامة", opportunities: "الفرص الاستثمارية", investors: "المستثمرون", sources: "المصادر", review: "المراجعة", alerts: "التنبيهات", admin: "إعدادات المنصة", exec: "الإحاطة التنفيذية", ops: "المتابعة التشغيلية", system: "مراقبة النظام" };
// Old views now live inside the four pages (or in the admin pages). Old links keep working through these redirects.
const ROUTE_ALIASES = { "data-dashboard": ["opportunities", "analysis"], activity: ["sources", "log"], documents: ["review", "documents"], executive: ["overview"] };
const PAGE_TABS = { strategy: ["alahsa", "ahda"], opportunities: ["list", "analysis"], investors: ["database", "pending", "demand", "questions", "settings"], sources: ["sources", "log"], review: ["data", "documents"], admin: ["general", "permissions", "role-themes"] };
// Permissions come from the server (/api/auth/me). The server enforces them on every request; these only decide what the page shows.
const ADMIN_VIEW_PERMS = ["view_overview", "users_manage", "settings_manage", "permissions_manage", "system_health", "sources_manage", "sync_log_view", "alerts_business"];
const INVESTOR_PERMS = ["investors_aggregate", "investors_personal", "investors_approve"];
const PAGE_PERMS = { review: ["review_decide"], alerts: ["alerts_business", "alerts_technical"], admin: ADMIN_VIEW_PERMS, investors: INVESTOR_PERMS, strategy: ["strategy_view"], exec: ["exec_view"], ops: ["ops_view"], system: ["system_monitor_view"] };
// Sidebar badges: the open review items and the pending investor registrations. A count the user may not see is null,
// and a badge at 0 is hidden (muted amber pill otherwise).
function setNavBadge(id, count) {
  const node = $(id);
  if (!node) return;
  const shown = count !== null && count !== undefined && Number(count) > 0;
  node.hidden = !shown;
  node.textContent = shown ? formatIntegerLatin(Number(count)) : "";
}
async function refreshNavBadges() {
  if (!state.user) return;
  try {
    const response = await fetch("/api/nav-badges", { credentials: "same-origin" });
    if (!response.ok) return;
    const counts = await response.json();
    setNavBadge("reviewCount", counts.review);
    setNavBadge("investorsCount", counts.investors);
  } catch { setNavBadge("reviewCount", null); setNavBadge("investorsCount", null); }
}

async function loadPermissions() {
  try { const response = await fetch("/api/auth/me", { credentials: "same-origin" }); const body = response.ok ? await response.json() : {}; applyExperience(body); state.permissions = new Set(body.permissions || []); if (state.user) state.user.role_label = body.role_label; refreshNavBadges(); }
  catch { state.permissions = new Set(); }
}
// The role's experience (page palette and layout) goes on <html data-theme> and <body data-experience>; the start page and
// the sidebar pages come from the server, which applies the same permission rules as every request.
function applyExperience(body) {
  const experience = body.theme || "rasd";
  document.documentElement.dataset.theme = experience;
  document.body.dataset.experience = experience;
  state.experience = experience;
  state.landing = body.landing || "";
  state.pages = Array.isArray(body.pages) ? body.pages.map(page => page.key) : null;
}
async function loadCurrentUser() {
  try { const response = await fetch("/api/auth/me", { credentials: "same-origin" }); if (response.ok) { const body = await response.json(); state.user = { ...body.user, role_label: body.role_label }; state.permissions = new Set(body.permissions || []); applyExperience(body); } } catch {}
}
function hasPerm(permission) { return state.user?.role === "admin" || Boolean(state.permissions && state.permissions.has(permission)); }
function anyPerm(list) { return list.some(hasPerm); }
const TAB_PERMS = { "opportunities/analysis": ["view_opportunities"], "sources/log": ["sync_log_view"], "investors/database": ["investors_personal"], "investors/pending": ["investors_approve"], "investors/demand": ["investors_aggregate"], "investors/questions": ["investors_config"], "investors/settings": ["investors_config"], "admin/permissions": ["permissions_manage"] };
function resolveRoute(name) { return Boolean(ROUTE_ALIASES[name] || $("view-" + name)); }
function view(name, tab) {
  const alias = ROUTE_ALIASES[name];
  if (alias) return view(alias[0], tab || alias[1]);
  const target = $("view-" + name); if (!target) return;
  const role = state.user?.role;
  const restricted = PAGE_PERMS[name];
  if (restricted && !anyPerm(restricted)) { toast(role ? "لا تملك صلاحية الوصول إلى هذه الصفحة" : "سجّل الدخول للوصول إلى هذه الصفحة"); return; }
  const tabs = PAGE_TABS[name] || [];
  // A tab is open when TAB_PERMS does not restrict it, or the user holds one of its permissions. Fall back to the first open tab.
  const tabAllowed = t => { const allowed = TAB_PERMS[`${name}/${t}`]; return !allowed || anyPerm(allowed); };
  const active = tabs.includes(tab) && tabAllowed(tab) ? tab : (tabs.find(tabAllowed) || tabs[0] || "");
  state.view = name; state.tab = active;
  const current = new URLSearchParams(window.location.search); current.set("view", name);
  if (active) current.set("tab", active); else current.delete("tab");
  history.replaceState(null, "", `${window.location.pathname}?${current.toString()}`);
  document.querySelectorAll(".page-view").forEach(element => element.classList.remove("visible")); target.classList.add("visible"); window.scrollTo({ top: 0, behavior: "instant" });
  target.querySelectorAll("[data-tab-group]").forEach(panel => { panel.hidden = panel.dataset.tabName !== active; });
  document.querySelectorAll("[data-tab-link]").forEach(button => { const on = button.dataset.tabLink === name && button.dataset.tabName === active; button.classList.toggle("active", on); button.setAttribute("aria-selected", String(on)); });
  document.querySelectorAll(".nav-item").forEach(element => { const activeNav = element.dataset.view === name; element.classList.toggle("active", activeNav); if (activeNav) element.setAttribute("aria-current", "page"); else element.removeAttribute("aria-current"); });
  $("pageCrumb").textContent = pageNames[name];
  closeMobileSidebar();
  if (name === "opportunities") { if (active === "analysis") loadDataDashboard(); else loadOpportunities(); }
  if (name === "sources") { if (active === "log") loadJobs(); else loadSources(); }
  if (name === "review") { window.loadNewSourceReview?.(); if (active === "documents") window.loadDocumentReview?.(); else loadReview(); }
  if (name === "alerts") loadAlerts();
  if (name === "investors") window.loadInvestorsPage?.(active);
  if (name === "strategy") window.loadStrategyPage?.();
  if (name === "exec") window.loadExecutiveBriefing?.();
  if (name === "ops") window.loadOperationsPage?.();
  if (name === "system") window.loadSystemMonitor?.(); else window.stopSystemMonitor?.();
  refreshNavBadges();
  if (name === "overview") loadDashboard();   // opening ?view=overview directly (or via an old link) must load the panels too
  if (name === "admin") {
    if (anyPerm(["users_manage", "system_health", "sources_manage"])) loadAdmin();
    window.loadRoleOptions?.();
    if (active === "permissions") window.loadPermissionsTab?.();
    if (active === "role-themes") window.loadRoleThemes?.();
    window.renderAlertSoundSettings?.();
  }
}
// One-click PDF export from the overview. If the server has no Chrome (503), open the print view instead.
document.querySelectorAll("[data-pdf-export]").forEach(link => link.addEventListener("click", async event => {
  event.preventDefault();
  try {
    const response = await fetch(link.getAttribute("href"), { credentials: "same-origin" });
    if (response.status === 429) { toast("جاري تجهيز ملف، حاول بعد لحظات"); return; }
    if (response.status === 503) { window.open("/api/export/executive-print.html", "_blank", "noopener"); return; }
    if (!response.ok) { toast("تعذر إنشاء ملف PDF. حاول مرة أخرى."); return; }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchorEl = document.createElement("a");
    anchorEl.href = url; anchorEl.download = "ahda-investment-dashboard.pdf";
    document.body.appendChild(anchorEl); anchorEl.click(); anchorEl.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  } catch (error) { toast("تعذر إنشاء ملف PDF. حاول مرة أخرى."); }
}));
document.querySelectorAll("[data-tab-link]").forEach(button => button.addEventListener("click", () => view(button.dataset.tabLink, button.dataset.tabName)));
document.querySelectorAll(".nav-item").forEach(button => button.addEventListener("click", () => view(button.dataset.view)));
document.querySelectorAll("[data-goto]").forEach(button => button.addEventListener("click", () => view(button.dataset.goto)));
$("sidebarToggle").addEventListener("click", () => openMobileSidebar());
$("sidebarBackdrop").addEventListener("click", () => closeMobileSidebar());
function openMobileSidebar() {
  if (window.matchMedia("(min-width: 921px)").matches) return;
  state.sidebarReturnFocus = document.activeElement;
  $("sidebar").classList.add("is-open"); $("sidebarBackdrop").hidden = false;
  $("sidebarToggle").setAttribute("aria-expanded", "true"); $("sidebarToggle").setAttribute("aria-label", "إغلاق قائمة التنقل");
  document.body.classList.add("sidebar-open");
  const firstNavItem = $("sidebar").querySelector(".nav-item:not([hidden])");
  window.setTimeout(() => { if (document.body.classList.contains("sidebar-open")) firstNavItem?.focus({ preventScroll: true }); }, 35);
}
function closeMobileSidebar() {
  const wasOpen = $("sidebar").classList.contains("is-open");
  $("sidebar").classList.remove("is-open"); $("sidebarBackdrop").hidden = true;
  $("sidebarToggle").setAttribute("aria-expanded", "false"); $("sidebarToggle").setAttribute("aria-label", "فتح قائمة التنقل");
  document.body.classList.remove("sidebar-open");
  if (wasOpen && state.sidebarReturnFocus?.isConnected) state.sidebarReturnFocus.focus();
}
document.addEventListener("keydown", event => { if (event.key === "Escape" && $("sidebar").classList.contains("is-open")) closeMobileSidebar(); });
$("brand")?.addEventListener("click", event => { event.preventDefault(); view("overview"); });
if ($("openSources")) $("openSources").onclick = () => view("sources");
$("userButton").onclick = async () => {
  // A visitor gets the small menu (sign in, and register when registration is open); staff and investors keep their menu.
  if (!state.user) { const visitorMenu = $("accountMenu"), openingVisitor = visitorMenu.hidden; visitorMenu.hidden = !openingVisitor; $("userButton").setAttribute("aria-expanded", String(openingVisitor)); if (openingVisitor) $("visitorLoginItem").focus(); return; }
  const menu = $("accountMenu"), opening = menu.hidden;
  menu.hidden = !opening; $("userButton").setAttribute("aria-expanded", String(opening));
  if (opening) $("openChangePassword").focus();
};
function closeAccountMenu() { $("accountMenu").hidden = true; $("userButton").setAttribute("aria-expanded", "false"); }
$("visitorLoginItem").onclick = () => { closeAccountMenu(); promptLogin(); };
$("openChangePassword").onclick = () => {
  closeAccountMenu(); $("changePasswordError").textContent = ""; $("changePasswordSuccess").textContent = "";
  $("changePasswordForm").reset(); $("changePasswordDialog").showModal(); $("currentPassword").focus();
};
$("logoutButton").onclick = async () => {
  closeAccountMenu();
  try { await api("/api/auth/logout", { method: "POST" }); state.user = null; state.permissions = new Set(); setUserLabel(); applyRoleVisibility(); if (window.initAlertSound) window.initAlertSound(); toast("تم تسجيل الخروج"); }
  catch (error) { toast(error.message); }
};
document.addEventListener("click", event => {
  if (!event.target.closest(".account-menu-container")) closeAccountMenu();
});
document.addEventListener("keydown", event => { if (event.key === "Escape") closeAccountMenu(); });
$("cancelPasswordChange").onclick = () => $("changePasswordDialog").close();
$("changePasswordDialog").addEventListener("close", () => {
  $("changePasswordForm").reset(); $("changePasswordError").textContent = ""; $("changePasswordSuccess").textContent = "";
});
document.querySelectorAll(".password-visibility").forEach(button => button.addEventListener("click", () => {
  const input = $(button.dataset.passwordTarget), visible = input.type === "password";
  input.type = visible ? "text" : "password";
  button.textContent = visible ? "إخفاء" : "إظهار";
  button.setAttribute("aria-label", visible ? "إخفاء كلمة المرور" : "إظهار كلمة المرور");
}));
$("changePasswordForm").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget, submit = $("saveNewPassword"), error = $("changePasswordError"), success = $("changePasswordSuccess");
  error.textContent = ""; success.textContent = "";
  const current = $("currentPassword").value, next = $("newPassword").value, confirm = $("confirmNewPassword").value;
  if (next !== confirm) { error.textContent = "كلمتا المرور غير متطابقتين"; $("confirmNewPassword").focus(); return; }
  if (next.length < 12 || next.length > 256) { error.textContent = "كلمة المرور الجديدة لا تستوفي متطلبات الأمان"; $("newPassword").focus(); return; }
  if (next === current) { error.textContent = "اختر كلمة مرور جديدة تختلف عن الحالية"; $("newPassword").focus(); return; }
  submit.disabled = true; submit.setAttribute("aria-busy", "true"); submit.textContent = "جارٍ الحفظ…";
  try {
    const response = await fetch("/api/auth/change-password", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin", body: JSON.stringify({ current_password: current, new_password: next, confirm_new_password: confirm }) });
    let data = {}; try { data = await response.json(); } catch {}
    if (!response.ok) throw Error(data.detail || "تعذر تغيير كلمة المرور");
    form.reset(); success.textContent = "تم تغيير كلمة المرور بنجاح";
    submit.disabled = true;
    window.setTimeout(() => { if ($("changePasswordDialog").open) $("changePasswordDialog").close(); }, 1100);
  } catch (err) { error.textContent = err.message; }
  finally { if (submit.isConnected) { submit.disabled = false; submit.removeAttribute("aria-busy"); submit.textContent = "حفظ كلمة المرور الجديدة"; } }
};

function kindBadgeMarkup(item) {
  const kind = ["tender", "open", "uncertain"].includes(item.kind) ? item.kind : "uncertain";
  return `<span class="kind-badge kind-${kind}">${safe(item.kind_label || "قيد التحقق")}</span>`;
}
function bindDetailButtons() { document.querySelectorAll("[data-detail]").forEach(element => { element.onclick = () => showDetail(element.dataset.detail); element.onkeydown = event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); showDetail(element.dataset.detail); } }; }); }
// Overview tiles: each count is the total of the same list query its link opens, so the number always matches the page.
const OVERVIEW_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"];
function addDaysKey(key, days) { const date = new Date(`${key}T00:00:00Z`); date.setUTCDate(date.getUTCDate() + days); return date.toISOString().slice(0, 10); }
async function listTotal(query) { const result = await api(`/api/opportunities?limit=1&${query}`); return Number(result.total || 0); }
async function loadKpiTiles(dashboard) {
  const today = saudiDateKey(), weekAgo = addDaysKey(today, -7), thirtyDays = addDaysKey(today, 30);
  const newWeek = `created_after=${weekAgo}`, closing = `deadline_after=${today}&deadline_before=${thirtyDays}`, booklet = "booklet=any";
  const linkBase = "?view=opportunities&tab=list";
  $("tileNewWeekLink").href = `${linkBase}&${newWeek}`; $("tileClosingLink").href = `${linkBase}&${closing}`; $("tileBookletLink").href = `${linkBase}&${booklet}`;
  // Visitors do not request the source list: it carries health and sync detail that only staff see on the overview.
  const [available, recent, closingCount, withBooklet, sources] = await Promise.all([
    listTotal(""), listTotal(newWeek), listTotal(closing), listTotal(booklet), isStaffUser() ? api("/api/staff/sources") : null]);
  const show = (id, value) => { $(id).textContent = Number(value || 0).toLocaleString("en-US-u-nu-latn"); };
  // The split by kind (tenders, promotional) is shown once, in the overview's availability panel; the tile names the kinds only.
  $("tileAvailableKinds").textContent = "منافسات وفرص ترويجية";
  show("tileAvailable", available); show("tileNewWeek", recent); show("tileClosing", closingCount); show("tileBooklet", withBooklet);
  if (sources) {
    const enabled = sources.filter(source => source.enabled), healthy = enabled.filter(source => source.technical_health === "HEALTHY");
    const stale = enabled.filter(source => source.freshness_status === "STALE").length;
    renderStaleSourceNote(sources);
    $("tileSources").textContent = `${dashNum(healthy.length)} من ${dashNum(enabled.length)}`;
    $("tileSourcesNote").textContent = `${dashNum(enabled.length - healthy.length)} تحتاج متابعة · ${dashNum(stale)} متأخرة عن حدّ التحديث`;
  }
  if ($("tileReview") && "pending_review_total" in dashboard) show("tileReview", dashboard.pending_review_total);
}
// ---- Overview panels (same numbers as the PDF: every count comes from /api/executive, the summary engine).
const OV_BASE = "?view=opportunities&tab=list";
const OV_PRIORITY = [["sector:tourism", "السياحة"], ["sector:logistics", "الخدمات اللوجستية"], ["sector:agriculture", "الزراعة"], ["sector:culture", "الثقافة"]];
const ovNum = value => Number(value || 0).toLocaleString("en-US-u-nu-latn");
const ovPct = (count, total) => `${(total ? count / total * 100 : 0).toLocaleString("en-US-u-nu-latn", { maximumFractionDigits: 1 })}%`;
// Clickable: gold border, a left arrow and the hint. Static items never get these (see ovStatic).
function ovClickable(href, body, cls = "") {
  return `<a class="ov-click ${cls}" href="${safe(href)}">${body}<span class="ov-arrow" aria-hidden="true">←</span><span class="ov-hint">اضغط للتفاصيل</span></a>`;
}
function ovStatic(body, cls = "") { return `<div class="ov-static ${cls}">${body}</div>`; }
function renderOverviewHero(exec) {
  // The split by opportunity type, the same three groups the visitor overview shows; counts come from /api/executive.
  const types = exec.types || { investment: 0, temporary_rental: 0, missing: 0 };
  const total = types.investment + types.temporary_rental + types.missing;
  const pct = count => `${(total ? count / total * 100 : 0).toLocaleString("en-US-u-nu-latn", { maximumFractionDigits: 1 })}%`;
  const segment = (cls, count, href, label) => `<a class="ov-seg ${cls}" href="${safe(href)}" title="${safe(label)} ${ovNum(count)}" aria-label="${safe(label)}: ${ovNum(count)}" style="width:${total ? count / total * 100 : 0}%"></a>`;
  const legend = (cls, label, count, href) => {
    const body = `<i class="ov-dot ${cls}" aria-hidden="true"></i><span>${label}</span> <b>${ovNum(count)}</b> <span class="ov-legend-share">· ${pct(count)}</span>`;
    return href ? `<a class="ov-legend-item" href="${safe(href)}">${body}</a>` : `<span class="ov-legend-item">${body}</span>`;
  };
  const base = `${OV_BASE}&opportunity_type=`;
  $("ovHero").innerHTML = `<div class="ov-hero-main"><span class="ov-kicker">حسب النوع</span><span class="ov-hero-sub">من الفرص المتاحة</span></div>
    <div class="ov-split-wrap"><nav class="ov-split" aria-label="تصفية الفرص حسب النوع">${segment("ov-seg-tender", types.investment, base + typeFilterValue("investment"), "استثمار")}${segment("ov-seg-open", types.temporary_rental, base + typeFilterValue("temporary_rental"), "تأجير مؤقت")}${segment("ov-seg-missing", types.missing, base + typeFilterValue("missing"), "غير محدد")}</nav>
      <nav class="ov-legend" aria-label="تصفية الفرص حسب النوع">${legend("ov-dot-tender", "استثمار", types.investment, base + encodeURIComponent("استثمار"))}${legend("ov-dot-open", "تأجير مؤقت", types.temporary_rental, base + encodeURIComponent("تأجير مؤقت"))}${legend("ov-dot-missing", "غير محدد", types.missing, base + typeFilterValue("missing"))}</nav></div>`;
}
// Visitors (not signed in): the availability split by kind, counted from the public list. The staff panels are hidden for visitors.
async function renderOverviewSignedOut() {
  const data = await api("/api/visitor/overview");
  renderOverviewHero({ types: data.types });
  renderMapTypeCounts(data);
}
// The map side panel shows the same type counts as the overview (investment, temporary rental, not specified).
function renderMapTypeCounts(data) {
  document.querySelectorAll("[data-mh-type]").forEach(element => {
    const slice = (data.type_slices?.slices || []).find(item => item.key === element.dataset.mhType);
    element.textContent = voInt(slice ? slice.count : 0);
  });
}
function renderOverviewAssets(exec) {
  const max = Math.max(1, ...exec.assets.top.map(row => row.count), exec.assets.other.count);
  // Proportional width; the 4px floor is a pixel minimum, so a count of 1 is not drawn as a large bar.
  const bar = count => `<span class="ov-bar rtl-bar"><i class="rtl-bar-fill" style="width:${count && max ? count / max * 100 : 0}%;min-width:${count ? 4 : 0}px"></i></span>`;
  const rows = exec.assets.top.map(row => {
    const inner = `<span class="ov-row-name">${safe(row.name)}</span>${bar(row.count)}<b class="ov-row-value">${ovNum(row.count)}</b>`;
    // The "غير محدد" bucket is not a filter target: a click would open the list with that value selected.
    const unspecified = row.name === "غير محدد" || (row.values || []).some(value => value === "غير محدد" || String(value).endsWith(":missing"));
    return row.count && row.values?.length && !unspecified ? ovClickable(`${OV_BASE}&asset_facility_type=${encodeURIComponent(row.values[0])}`, inner, "ov-row") : ovStatic(inner, "ov-row");
  });
  if (exec.assets.other.count) rows.push(ovStatic(`<span class="ov-row-name">أنواع أخرى</span>${bar(exec.assets.other.count)}<b class="ov-row-value">${ovNum(exec.assets.other.count)}</b>`, "ov-row ov-row-group"));
  $("ovAssets").innerHTML = (rows.join("") || '<p class="ov-empty">لا توجد أنواع أصول ضمن المرشّحات الحالية.</p>') + `<p class="ov-note">لا يشمل ${countedNoun(exec.no_asset, "فرصة", null, ovNum(exec.no_asset))} بدون نوع أصل محدد</p>`;
}
function renderOverviewNearest(exec) {
  const today = saudiDateKey(), thirty = addDaysKey(today, 30);
  const rows = exec.nearest.map(item => `<button type="button" class="ov-click ov-row ov-row-button" data-detail="${safe(item.id)}"><span class="ov-row-name">${safe(item.title)}</span><b class="ov-row-value">${countedNoun(item.days, "يوم", null, ovNum(item.days))}</b><span class="ov-meta">${safe(item.owner)} · ${safe(item.deadline)}</span><span class="ov-arrow" aria-hidden="true">←</span><span class="ov-hint">اضغط للتفاصيل</span></button>`);
  const all = ovClickable(`${OV_BASE}&deadline_after=${today}&deadline_before=${thirty}`, "عرض كل الفرص التي تنتهي خلال 30 يومًا", "ov-more");
  $("ovNearest").innerHTML = (rows.join("") || '<p class="ov-empty">لا توجد مواعيد خلال 30 يومًا.</p>') + all;
  bindDetailButtons();
}
// Sector chart: the shared rule in sector-rows.js (every sector of at least 2% of the total, the four priority sectors
// always, the rest folded into "قطاعات أخرى"). Used by the overview and, through the same file, the analysis page.
function renderSectorChart(sectors, available) {
  const counted = sectors.reduce((sum, row) => sum + Number(row.count || 0), 0);
  const total = Number(available || counted);
  const rows = window.AHDA_sectorChartRows ? window.AHDA_sectorChartRows(sectors) : [];
  const unclassified = Math.max(0, total - counted);
  const lines = [...rows.map(row => ({ label: row.aggregate ? row.name : sectorLabel(row.name), count: Number(row.count || 0), gap: !!row.gap, priority: OV_PRIORITY.some(([id]) => id === row.canonical_id) })),
    ...(unclassified ? [{ label: "بدون تصنيف قطاعي", count: unclassified, gap: false }] : [])];
  // "غير مصنف" and "متعدد القطاعات" always come last, whatever their counts.
  const notSector = line => line.label === "غير مصنف" || line.label === "متعدد القطاعات" || line.label === "بدون تصنيف قطاعي";
  lines.sort((a, b) => (notSector(a) - notSector(b)));
  $("sectorChart").innerHTML = lines.length ? lines.map(({ label, count, gap, priority }) => {
    const share = total ? count / total * 100 : 0;
    const width = count ? share : 0;
    const badge = (priority ? ' <small class="ov-priority">أولوية</small>' : "") + (gap ? ' <small class="ov-gap">فجوة</small>' : "");
    return `<div class="sector-item${priority ? " is-priority" : ""}"><span>${safe(label)}${badge}</span><b>${ovNum(count)} · ${ovPct(count, total)}</b><div class="sector-line rtl-bar"><span class="rtl-bar-fill" style="width:${width}%;min-width:${count ? 4 : 0}px"></span></div></div>`;
  }).join("") : '<div class="loading">ستظهر بيانات القطاعات عند توفر فرص مصنفة.</div>';
}
// Six calendar months from the current Riyadh month (zero months included), then the undated count.
function overviewMonthKeys(todayKey) {
  const [year, month] = todayKey.split("-").map(Number);
  return Array.from({ length: 6 }, (_, index) => {
    const date = new Date(Date.UTC(year, month - 1 + index, 1));
    return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`;
  });
}
function renderDeadlineMonths(months, undated) {
  const todayKey = saudiDateKey();
  const keys = overviewMonthKeys(todayKey);
  const counts = new Map(months.map(row => [row.month, Number(row.count || 0)]));
  const max = Math.max(1, ...keys.map(key => counts.get(key) || 0));
  const rows = keys.map(key => {
    const [year, month] = key.split("-");
    const count = counts.get(key) || 0;
    // Years are plain digits: no thousands separator (2026, never 2,026).
    return `<div class="sector-item"><span>${OVERVIEW_MONTHS[Number(month) - 1]} ${year}</span><b>${ovNum(count)}</b><div class="sector-line rtl-bar"><span class="rtl-bar-fill" style="width:${count && max ? count / max * 100 : 0}%;min-width:${count ? 4 : 0}px"></span></div></div>`;
  }).join("");
  const later = months.filter(row => !keys.includes(row.month)).reduce((sum, row) => sum + Number(row.count || 0), 0);
  $("deadlineMonths").innerHTML = rows + (later ? `<p class="ov-note">${countedNoun(later, "فرصة", null, ovNum(later))} · الموعد بعد هذه الفترة</p>` : "") + `<p class="ov-note">${countedNoun(undated, "فرصة", ["متاحة", "متاحتان", "متاحة"], ovNum(undated))} · الموعد غير محدد</p>`;
}
// Stale sources: enabled, in scope, and no successful sync for more than 7 days (or never).
function renderStaleSourceNote(sources) {
  const now = Date.now();
  const ages = sources.filter(source => source.enabled).map(source => source.last_success ? (now - Date.parse(source.last_success)) / 86400000 : Infinity);
  const stale = ages.filter(age => age > 7);
  const note = $("staleSourceNote");
  if (!note) return;
  if (!stale.length) { note.hidden = true; note.textContent = ""; return; }
  const oldest = Math.max(...stale.filter(age => Number.isFinite(age)), 0);
  note.hidden = false;
  note.innerHTML = `<a href="?view=sources">بعض المصادر غير محدّثة · أقدمها: ${countedNoun(Math.floor(oldest), "يوم", null, ovNum(Math.floor(oldest)))}</a>`;
}
let heroMap = null;
async function renderOverviewMap() {
  const mount = $("mapHeroRuntime");
  if (!mount || !window.GeoMap) return;
  try {
    const payload = await api("/api/data-dashboard/geography");
    // Deep link ?view=overview&map=alahsa opens the Al-Ahsa drill-down directly; the default is the national view.
    const initialMode = new URLSearchParams(location.search).get("map") === "alahsa" ? "alahsa" : "national";
    if (!heroMap) heroMap = window.GeoMap.mount(mount, { variant: "hero", initialMode, arcAnchor: document.querySelector(".mh-head h1"), onReview: renderMapReview });
    await heroMap.ready;
    heroMap.setData(payload);
    renderVoTowns(heroMap.localities(), Number((payload.counts || {}).total) || 0);
    const counts = payload.counts || {};
    $("mhUnmapped").textContent = `${countedNoun(counts.unmapped || 0, "فرصة", null, ovNum(counts.unmapped || 0))} بدون موقع على الخريطة`;
    $("mhAttr").textContent = window.GeoMap.entity.alahsa.attribution;
  } catch (error) {
    mount.innerHTML = `<p class="ov-empty">تعذّر تحميل الخريطة الآن.</p>`;
  }
}
// Investor accounts (owner, 2026-12-17): disable/re-enable is immediate; a deletion request starts the existing 30-day
// grace period, shows the scheduled date and can be cancelled before it. The routes need investors_approve (IT: 403).
function investorControlsMarkup(user) {
  if (user.status === "DELETION_REQUESTED") {
    const when = user.scheduled_for ? formatDateLatin(user.scheduled_for) : "";
    return `<span class="tag">مجدول للحذف${when ? " في " + safe(when) : ""}</span><button class="button button-quiet" data-investor-cancel-deletion="${user.id}">إلغاء طلب الحذف</button>`;
  }
  return `<button class="button button-quiet" data-investor-active="${user.id}" data-next-active="${!user.is_active}">${user.is_active ? "تعطيل الحساب" : "تفعيل الحساب"}</button><button class="button button-quiet" data-investor-delete="${user.id}">طلب حذف البيانات</button>`;
}
// Shows exactly what an erasure removes and what stays, then asks for confirmation.
async function investorDeletionRequest(id) {
  let preview;
  try { preview = await api(`/api/admin/investors/${id}/deletion-preview`); } catch (error) { toast(error.message); return; }
  const removed = preview.will_delete;
  const message = `سيبدأ طلب حذف البيانات بفترة 30 يومًا، ثم يُحذف الحساب تلقائيًا.\n\nيُحذف: ${removed.personal_fields.join("، ")}، و${removed.questionnaire_answers} إجابة على الاستبيان، و${removed.sessions} جلسة، و${removed.email_tokens} رمز بريد.\n\nيبقى: ${preview.stays.join("، ")}.\n\nيمكن إلغاء الطلب قبل موعد الحذف.`;
  if (!await appConfirm(message, { title: "طلب حذف بيانات المستثمر", confirmText: "بدء الطلب" })) return;
  try { await api(`/api/admin/investors/${id}/deletion-request`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirm: true }) }); toast("بدأ طلب الحذف وسيُنفَّذ في موعده"); loadAdmin(); } catch (error) { toast(error.message); }
}
async function investorDeletionCancel(id) {
  if (!await appConfirm("سيُلغى طلب الحذف، ويعود الحساب إلى حالته المعتادة. هل تريد المتابعة؟")) return;
  try { await api(`/api/admin/investors/${id}/deletion-cancel`, { method: "POST" }); toast("أُلغي طلب الحذف"); loadAdmin(); } catch (error) { toast(error.message); }
}
// Admin-only: stored points outside the governorate boundary. Their data is never changed here.
function renderMapReview(items) {
  const box = $("mhReview");
  if (!box) return;
  if (!Array.isArray(items)) { box.hidden = true; box.innerHTML = ""; return; }
  box.hidden = false;
  const rows = items.map(item => `<li><a href="?view=opportunities&id=${Number(item.id)}">${safe(item.reference || item.id)}</a> · ${safe((item.source || []).join("، ") || "المصدر غير محدد")} · <span dir="ltr">${Number(item.latitude).toFixed(5)}, ${Number(item.longitude).toFixed(5)}</span></li>`).join("");
  box.innerHTML = `<h3>مواقع تحتاج مراجعة</h3><p>${ovNum(items.length)} سجل بإحداثيات خارج حدود المحافظة. لم تُعدَّل بياناتها ولا إحداثياتها.</p>${items.length ? `<ul>${rows}</ul>` : ""}`;
}
async function loadDashboard() {
  try {
    const dashboard = await api("/api/dashboard");
    $("navCount").textContent = Number(dashboard.total || 0).toLocaleString("en-US-u-nu-latn");
    // Visitors get the visitor overview only: public aggregates, no staff panels, no staff requests.
    if (!state.user) { await loadVisitorOverview(); renderOverviewMap(); return; }
    loadWhyEditor().catch(() => {});
    // The detailed summary is a protected endpoint: visitors who are not signed in never request it.
    const exec = state.user ? await api("/api/executive").catch(() => null) : null;
    if (exec) {
      renderOverviewHero(exec); renderOverviewAssets(exec); renderOverviewNearest(exec);
      renderDeadlineMonths(exec.months || [], exec.deadline_buckets?.undated || 0);
    } else {
      await renderOverviewSignedOut();
    }
    renderSectorChart(dashboard.sectors || [], dashboard.total);
    await loadKpiTiles(dashboard);
    renderOverviewMap();
  } catch (error) { toast(error.message); }
}

const dashNum = value => Number(value || 0).toLocaleString("en-US-u-nu-latn");
let dashboardLoadSequence = 0;
const optionId = (dimension, label) => state.filterOptionIds?.[dimension]?.[label] || label;
function restoreFilterValue(select, value, dimension) {
  if (!value) return;
  // The reserved __none__ value selects the "غير محدد" type option (its option value is the canonical id).
  if (dimension === "types" && value === "__none__") value = "opportunity_type:missing";
  const values = [...select.options].map(option => option.value);
  if (values.includes(value)) { select.value = value; return; }
  const mapped = Object.entries(state.filterOptionIds?.[dimension] || {}).find(([label, id]) => label === value || id === value)?.[1];
  if (mapped && values.includes(mapped)) { select.value = mapped; return; }
  // Spelling variants of the same Arabic word (أ / ا) match too: the stored label "الاراضي" is shown as "الأراضي".
  const spelled = text => String(text).replace(/[أإآ]/g, "ا");
  const match = [...select.options].find(option => spelled(option.value) === spelled(value) || spelled(option.textContent) === spelled(value));
  if (match) select.value = match.value;
}
const OPTION_LAST_LABELS = ["غير محدد", "أخرى", "غير مصنف"];
// A chip names the value only: the count shown in the option ("غير محدد (251)") is not part of the chip.
function chipText(select) { return (select?.selectedOptions[0]?.textContent || "").replace(/\s*\([\d,.\s]+\)\s*$/, ""); }

// Chips: one per active filter. A chip with a value clears only that filter when its × is pressed.
const CHIP_CLEARABLE = ["sectorFilter","activityFilter","subActivityFilter","subsectorFilter","statusFilter","lifecycleFilter","archiveFilter","kindFilter","bookletFilter","priceFilter","ownerFilter","sourceFilter","typeFilter","investmentModelFilter","assetFacilityTypeFilter"];
const SECONDARY_FILTER_IDS = ["activityFilter","subActivityFilter","subsectorFilter","kindFilter","sourceFilter","bookletFilter","investmentModelFilter","assetFacilityTypeFilter","archiveFilter"];
function renderActiveFilterChips(urlParams, groupedSectorActive) {
  const chips = [];
  const add = (label, clear = null) => chips.push({ label, clear });
  if ($("relistedFilter").checked) add("سبق طرحها", "relistedFilter");
  if ($("searchInput").value) add(`بحث: ${$("searchInput").value}`, "searchInput");
  if (state.tableGeo?.enabled && state.tableGeo.selectedLabel?.()) add(`المنطقة: ${state.tableGeo.selectedLabel()}`);
  if (state.tableGeo?.enabled && state.tableGeo.selectedGovernorateLabel?.()) add(`المحافظة: ${state.tableGeo.selectedGovernorateLabel()}`);
  if (groupedSectorActive) add("القطاع: أخرى (تشمل بقية القطاعات)", "sectorFilter");
  else if ($("sectorFilter").value) add(chipText($("sectorFilter")), "sectorFilter");
  for (const id of CHIP_CLEARABLE) if (id !== "sectorFilter" && $(id).value) add(chipText($(id)), id);
  if (urlParams.get("period")) add(`الفترة: ${urlParams.get("period")}`);
  if (urlParams.get("deadline_after")) add(`موعد من ${urlParams.get("deadline_after")}`);
  if (urlParams.get("deadline_before")) add(`موعد حتى ${urlParams.get("deadline_before")}`);
  if (urlParams.get("deadline_status") === "without_reliable_deadline") add("الموعد: بدون موعد محدد");
  $("activeFilters").innerHTML = chips.map(chip => chip.clear
    ? `<button type="button" class="filter-chip" data-clear-filter="${safe(chip.clear)}"><span>${safe(chip.label)}</span><span class="filter-chip-x" aria-hidden="true">×</span><span class="sr-only">إزالة: ${safe(chip.label)}</span></button>`
    : `<span class="filter-chip filter-chip-static">${safe(chip.label)}</span>`).join("");
  const secondaryActive = SECONDARY_FILTER_IDS.filter(id => $(id).value).length;
  const more = $("filterMore"); if (more) { more.open = more.open || secondaryActive > 0; }
  if ($("filterMoreCount")) $("filterMoreCount").textContent = secondaryActive ? `(${secondaryActive})` : "";
}
$("activeFilters").addEventListener("click", event => {
  const button = event.target.closest("[data-clear-filter]"); if (!button) return;
  const id = button.dataset.clearFilter;
  if (id === "relistedFilter") $(id).checked = false; else $(id).value = "";
  state.opportunityPage = 0; updateOpportunityUrl(); loadOpportunities();
});
// One option per label, with its count; options with no displayed Master are not offered (see /api/filters).
function optionRows(values, labelFn, valueFn, counts = null, countKeyFn = labelFn) {
  const seen = new Set(), rows = [];
  for (const item of values || []) {
    const label = String(labelFn(item) ?? "").trim(), value = String(valueFn(item) ?? "");
    if (!label || label === "قيمة مفقودة" || seen.has(label)) continue;
    const count = counts ? counts[String(countKeyFn(item))] : undefined;
    if (count !== undefined && count <= 0) continue;
    seen.add(label); rows.push({ label, value, count });
  }
  return rows.sort((a, b) => (OPTION_LAST_LABELS.includes(a.label) - OPTION_LAST_LABELS.includes(b.label))
    || ((b.count ?? 0) - (a.count ?? 0)) || a.label.localeCompare(b.label, "ar"));
}
function fillSelect(id, values, defaultLabel, labelFn = value => value, valueFn = value => value, counts = null, countKeyFn = labelFn) {
  const select = $(id), current = select.value, rows = optionRows(values, labelFn, valueFn, counts, countKeyFn);
  select.innerHTML = `<option value="">${safe(defaultLabel)}</option>` + rows.map(row => `<option value="${safe(row.value)}">${safe(row.count === undefined ? row.label : `${row.label} (${formatIntegerLatin(row.count)})`)}</option>`).join("");
  // An empty filter is hidden (the subsector filter, for example, while no displayed Master has a subsector).
  select.closest(".filter-field")?.classList.toggle("filter-empty", rows.length === 0); select.hidden = rows.length === 0;
  if ([...select.options].some(option => option.value === current)) select.value = current;
}
function statusRowsFor(payload) {
  const admin = hasPerm("view_opportunities");
  return (admin ? payload.status_options?.admin : payload.status_options?.public) || [];
}
function fillStatusFilter() {
  const payload = state.filtersPayload; if (!payload) return;
  const rows = statusRowsFor(payload), counts = Object.fromEntries(rows.map(row => [row.label, row.count]));
  fillSelect("statusFilter", rows.map(row => row.label), "كل الحالات", value => value, value => value, counts);
}
// Static options (kind, booklet, archive) show their count and disappear when they match nothing.
function applyStaticCounts(payload) {
  const admin = hasPerm("view_opportunities"), counts = payload.option_counts || {};
  const apply = (id, countFor, { keepZero = false } = {}) => {
    for (const option of $(id).options) {
      if (!option.value) continue;
      option.dataset.base ??= option.textContent.replace(/ \(.*\)$/, "");
      const count = countFor(option.value);
      option.textContent = count === undefined ? option.dataset.base : `${option.dataset.base} (${formatIntegerLatin(count)})`;
      option.hidden = !keepZero && count !== undefined && count <= 0;
    }
  };
  apply("kindFilter", value => counts.kinds?.[value]);
  apply("bookletFilter", value => counts.booklets?.[value]);
  apply("priceFilter", value => counts.prices?.[value], { keepZero: true });
  apply("archiveFilter", value => value === "" ? undefined : payload.archive_counts?.[value]);
  $("lifecycleFilter").closest(".filter-field")?.classList.toggle("filter-empty", !admin);
  $("relistedCount").textContent = payload.relisted_count ? `(${formatIntegerLatin(payload.relisted_count)})` : "";
  $("relistedFilter").closest(".relist-toggle").hidden = !payload.relisted_count;
}
// The analysis follows the list tab: the same controls, the same API parameters, the same archive view.
const ANALYSIS_FILTERS = [["q", "searchInput"], ["sector", "sectorFilter"], ["activity", "activityFilter"], ["sub_activity", "subActivityFilter"],
  ["subsector", "subsectorFilter"], ["status", "statusFilter"], ["owner", "ownerFilter"], ["source", "sourceFilter"], ["opportunity_type", "typeFilter"],
  ["investment_model", "investmentModelFilter"], ["asset_facility_type", "assetFacilityTypeFilter"], ["lifecycle", "lifecycleFilter"], ["archive", "archiveFilter"], ["kind", "kindFilter"], ["booklet", "bookletFilter"], ["price_class", "priceFilter"]];
function readDashFilters() {
  const filters = {};
  for (const [key, id] of ANALYSIS_FILTERS) { const value = $(id)?.value; if (value && value !== aggregatedOtherSectorValue) filters[key] = value; }
  return filters;
}
function updateDashUrl() {
  const params = new URLSearchParams(); params.set("view", "opportunities"); params.set("tab", "analysis");
  for (const [key, value] of Object.entries(readDashFilters())) params.set(key, value);
  history.replaceState(null, "", `${window.location.pathname}?${params.toString()}`);
}
function renderDataDashboard(data) {
  state.dashboardDate = data.as_of_date;
  state.lastDashboardData = data;
  updateDashboardExportLinks();
  $("dataDashboardError").hidden = true;
  document.dispatchEvent(new CustomEvent("ahda:data-dashboard", { detail: { data, filters: readDashFilters() } }));
  bindDetailButtons();
}
function updateDashboardExportLinks() {
  const query = new URLSearchParams(readDashFilters());
  $("dashExportXlsx").href = `/api/export.xlsx${query.size ? `?${query}` : ""}`;
}
async function loadDataDashboard() {
  const requestSequence = ++dashboardLoadSequence;
  $("dataDashboardError").hidden = true;
  $("view-data-dashboard").setAttribute("aria-busy", "true");
  if (!state.lastDashboardData) document.dispatchEvent(new CustomEvent("ahda:data-dashboard:loading"));
  try {
    state.dataFilters = readDashFilters(); updateDashUrl();
    const data = await api(`/api/data-dashboard?${new URLSearchParams(state.dataFilters)}`);
    if (requestSequence === dashboardLoadSequence) renderDataDashboard(data);
  } catch (error) {
    if (requestSequence !== dashboardLoadSequence) return;
    $("dataDashboardError").hidden = false; $("dataDashboardError").innerHTML = '<div><b>تعذر تحميل بيانات التحليل.</b><span>تحقق من الاتصال ثم أعد المحاولة.</span></div><button class="button button-quiet" id="dashRetry" type="button">إعادة المحاولة</button>'; $("dashRetry").onclick = loadDataDashboard;
  }
  finally { if (requestSequence === dashboardLoadSequence) $("view-data-dashboard").setAttribute("aria-busy", "false"); }
}
function goToOpportunities(extra = {}) {
  const params = new URLSearchParams(); params.set("view", "opportunities");
  for (const [key, value] of Object.entries({ ...readDashFilters(), ...extra })) if (value) params.set(key, value);
  history.replaceState(null, "", `${location.pathname}?${params.toString()}`);
  state.opportunityFiltersInitialized = false; view("opportunities");
}
window.goToOpportunities = goToOpportunities;
$("view-data-dashboard").addEventListener("click", event => {
  const kpi = event.target.closest("[data-kpi-action]");
  if (kpi) {
    const action = kpi.dataset.kpiAction;
    if (action === "sources") view("sources");
    else if (action === "active" || action === "historical") goToOpportunities({ lifecycle: action });
    else if (action === "deadlines" && state.dashboardDate) goToOpportunities({ lifecycle: "active", deadline_after: state.dashboardDate, deadline_before: (() => { const [year, month, day] = state.dashboardDate.split("-").map(Number); return new Date(Date.UTC(year, month - 1, day + 30)).toISOString().slice(0, 10); })() });
    else goToOpportunities();
  }
  const internalNav = event.target.closest("[data-goto]"); if (internalNav) view(internalNav.dataset.goto);
  const filterButton = event.target.closest("[data-dash-filter]");
  if (filterButton) {
    const key = filterButton.dataset.dashFilter, value = filterButton.dataset.dashValue;
    if (key === "sector_values") {
      try { const values = JSON.parse(filterButton.dataset.dashValues || "[]"); if (Array.isArray(values) && values.length) goToOpportunities({ sector: "", sector_values: JSON.stringify(values) }); }
      catch { toast("تعذر فتح مجموعة القطاعات."); }
    } else if (key && value) goToOpportunities({ [key]: value });
  }
  const periodPoint = event.target.closest("[data-analytics-period]");
  if (periodPoint) {
    const start = periodPoint.dataset.periodStart, end = periodPoint.dataset.periodEnd;
    if (start && end && periodPoint.dataset.periodKind === "deadline") goToOpportunities({ lifecycle: "active", deadline_after: start, deadline_before: end });
    else if (start && end && periodPoint.dataset.periodKind === "created") goToOpportunities({ created_after: start, created_before: end });
  }
  if (event.target.closest("[data-dash-goto]")) goToOpportunities();
  const chip = event.target.closest("[data-remove-dash-filter]"); if (chip) { $(chip.dataset.removeDashFilter).value = chip.dataset.removeDashFilter === "dashPeriod" ? "all" : ""; loadDataDashboard(); }
  const bucket = event.target.closest("[data-deadline-bucket]"); if (bucket) { if (bucket.dataset.deadlineBucket === "no_deadline") goToOpportunities({ lifecycle: "active", deadline_status: "without_reliable_deadline" }); else { const limits = { "7d": [0,7], "8_14d": [8,14], "15_30d": [15,30], over_30d: [31,null] }[bucket.dataset.deadlineBucket]; if (limits && state.dashboardDate) { const [from,to] = limits, addDays = days => { const [year,month,day] = state.dashboardDate.split("-").map(Number), value = new Date(Date.UTC(year,month-1,day+days)); return value.toISOString().slice(0,10); }; const extra = { lifecycle: "active", deadline_after: addDays(from) }; if (to !== null) extra.deadline_before = addDays(to); goToOpportunities(extra); } } }
});

async function loadOpportunities() {
  try {
    if (!state.filtersLoaded) {
      const filters = await api("/api/filters");
      state.filterOptionIds = filters.option_ids || state.filterOptionIds;
      state.filtersPayload = filters; const counts = filters.option_counts || {};
      fillSelect("sectorFilter", filters.sectors, "كل القطاعات", sectorLabel, label => optionId("sectors", label), counts.sectors);
      fillSelect("activityFilter", filters.activities || [], "كل الأنشطة", value => value, label => optionId("activities", label), counts.activities);
      fillSelect("subActivityFilter", filters.sub_activities || [], "كل الأنشطة الفرعية", value => value, label => optionId("sub_activities", label), counts.sub_activities);
      fillSelect("subsectorFilter", filters.subsectors || [], "كل القطاعات الفرعية", value => value, label => optionId("subsectors", label), counts.subsectors);
      fillSelect("ownerFilter", filters.owners, "كل الجهات", ownerLabel, label => optionId("owners", label), counts.owners);
      fillSelect("sourceFilter", filters.sources, "كل المصادر", item => item.name, item => item.key, counts.sources, item => item.key);
      fillSelect("typeFilter", filters.types, "كل الأنواع", opportunityTypeLabel, value => optionId("types", value), counts.types, value => value);
      fillSelect("investmentModelFilter", filters.investment_models || [], "كل نماذج الاستثمار", value => value, label => optionId("investment_models", label), counts.investment_models);
      fillSelect("assetFacilityTypeFilter", filters.asset_facility_types || [], "كل أنواع الأصول والمواقع", value => value, label => optionId("asset_facility_types", label), counts.asset_facility_types);
      state.filtersLoaded = true;
    }
    if (state.filtersPayload) { fillStatusFilter(); applyStaticCounts(state.filtersPayload); }
    if (!state.tableGeo && window.NationalGeographyUI) state.tableGeo = await window.NationalGeographyUI.init("table", () => { state.opportunityPage = 0; updateOpportunityUrl(); loadOpportunities(); });
    if (!state.opportunityFiltersInitialized) {
      const params = new URLSearchParams(location.search);
      for (const [key,id,dimension] of [["sector","sectorFilter","sectors"],["activity","activityFilter","activities"],["sub_activity","subActivityFilter","sub_activities"],["subsector","subsectorFilter","subsectors"],["status","statusFilter","statuses"],["owner","ownerFilter","owners"],["source","sourceFilter","sources"],["opportunity_type","typeFilter","types"],["investment_model","investmentModelFilter","investment_models"],["asset_facility_type","assetFacilityTypeFilter","asset_facility_types"]]) if (params.has(key)) restoreFilterValue($(id), params.get(key), dimension);
      if (params.has("sector_values")) {
        const groupedSector = new Option("أخرى (تشمل بقية القطاعات)", aggregatedOtherSectorValue);
        $("sectorFilter").add(groupedSector); $("sectorFilter").value = aggregatedOtherSectorValue;
      }
      if (params.get("relisted") === "1") $("relistedFilter").checked = true;
      if (params.has("lifecycle")) $("lifecycleFilter").value = params.get("lifecycle");
      if (["recent", "archive"].includes(params.get("archive"))) $("archiveFilter").value = params.get("archive");
      if (params.has("kind") && [...$("kindFilter").options].some(option => option.value === params.get("kind"))) $("kindFilter").value = params.get("kind");
      if (params.has("booklet") && [...$("bookletFilter").options].some(option => option.value === params.get("booklet"))) $("bookletFilter").value = params.get("booklet");
      if (params.has("price_class") && [...$("priceFilter").options].some(option => option.value === params.get("price_class"))) $("priceFilter").value = params.get("price_class");
      if (params.has("q")) $("searchInput").value = params.get("q");
      state.opportunityFiltersInitialized = true;
    }
    const pageSize = 50;
    const sectorValue = $("sectorFilter").value === aggregatedOtherSectorValue ? "" : $("sectorFilter").value;
    const params = new URLSearchParams(location.search); state.sortBy = params.get("sort_by") || ""; state.sortOrder = params.get("sort_order") === "asc" ? "asc" : "desc";
    document.querySelectorAll("#view-opportunities [data-sort-key]").forEach(button=>{const active=button.dataset.sortKey===state.sortBy;button.textContent=button.dataset.sortLabel+(active?` ${state.sortOrder==="asc"?"↑":"↓"}`:"");button.toggleAttribute("aria-sort",active);if(active)button.setAttribute("aria-sort",state.sortOrder==="asc"?"ascending":"descending");});
    const query = new URLSearchParams({ q: $("searchInput").value, sector: sectorValue, activity: $("activityFilter").value, sub_activity: $("subActivityFilter").value, subsector: $("subsectorFilter").value, status: $("statusFilter").value, owner: $("ownerFilter").value, source: $("sourceFilter").value, opportunity_type: $("typeFilter").value, investment_model: $("investmentModelFilter").value, asset_facility_type: $("assetFacilityTypeFilter").value, lifecycle: $("lifecycleFilter").value, archive: $("archiveFilter").value, kind: $("kindFilter").value, booklet: $("bookletFilter").value, price_class: $("priceFilter").value, limit: String(pageSize), offset: String(state.opportunityPage * pageSize) });
    if ($("relistedFilter").checked) query.set("relisted", "1");
    if (state.sortBy) { query.set("sort_by", state.sortBy); query.set("sort_order", state.sortOrder); }
    if (state.tableGeo?.enabled) for (const [key, value] of Object.entries(state.tableGeo.read())) if (value) query.set(key, value);
    const urlParams = new URLSearchParams(location.search); for (const key of ["deadline_after","deadline_before","deadline_status","created_after","created_before","period","map_ids","sector_values"]) if (urlParams.has(key)) query.set(key,urlParams.get(key));
    const result = await api("/api/opportunities?" + query); state.items = result.items || [];
    const total = Number(result.total || 0), pageCount = Math.max(1, Math.ceil(total / pageSize));
    const basis = result.count_basis || "الفرص المتاحة";
    $("tableCount").textContent = total ? `${basis}: عرض ${(state.opportunityPage * pageSize + 1).toLocaleString("en-US-u-nu-latn")}–${Math.min((state.opportunityPage + 1) * pageSize, total).toLocaleString("en-US-u-nu-latn")} · المجموع ${countedNoun(total, "فرصة", null, total.toLocaleString("en-US-u-nu-latn"))}` : `${basis}: لا توجد فرص مطابقة`;
    $("previousPage").disabled = state.opportunityPage === 0;
    $("nextPage").disabled = state.opportunityPage >= pageCount - 1;
    $("pageSummary").textContent = `صفحة ${(state.opportunityPage + 1).toLocaleString("en-US-u-nu-latn")} من ${pageCount.toLocaleString("en-US-u-nu-latn")}`;
    $("emptyTable").classList.toggle("show", !state.items.length);
    const groupedSectorActive = urlParams.has("sector_values");
    $("opportunityRows").innerHTML = state.items.map(item => {
      const sector = sectorLabel(item.sector), title = safe(item.title), status = statusLabel(item.status);
      const field = (key, label, value) => `<div class="opportunity-field" data-column="${key}"><span>${label}</span><b>${value}</b></div>`;
      const area = areaMarkup(item);
      const statusTone = /منته|ملغ|تمت الترسية|أزيلت من المصدر|expired|cancel/i.test(item.status || "") ? " is-inactive" : " is-active";
      return `<article class="opportunity-card" role="listitem" data-opportunity-card="${safe(item.id)}">
        <div class="opportunity-sector-icon" aria-hidden="true">${sectorIconMarkup(item.sector)}</div>
        <div class="opportunity-card-main">
          <header class="opportunity-card-heading"><div class="opportunity-card-title" data-column="opportunity"><h3>${title}</h3><small>${safe(item.reference || item.canonical_id || "—")}</small>${geographyStatusMarkup(item)}${kindBadgeMarkup(item)}${item.previously_listed ? '<span class="tag relist-badge">سبق طرحها</span>' : ""}${bookletBadgeMarkup(item.booklet)}${opportunityPriceMarkup(item.booklet_price)}${rentMarkup(item.rent_per_m2)}</div><span class="tag opportunity-sector-tag" data-column="sector">${safe(sector)}</span></header>
          <div class="opportunity-card-fields">
            ${field("owner","الجهة المالكة",safe(item.owner ? ownerLabel(item.owner) : "—"))}
            ${field("activity","النشاط",safe(item.activity || "غير محدد"))}
            ${field("sub_activity","النشاط الفرعي",safe(item.sub_activity || "—"))}
            ${field("asset_facility_type","نوع الأصل أو الموقع",safe(item.asset_facility_type || "غير محدد"))}
            ${field("area","المساحة",area)}
            ${field("deadline", item.kind === "open" && !item.deadline ? "الموعد" : "آخر موعد", safe(item.deadline || item.deadline_label || "الموعد غير محدد"))}
            <div class="opportunity-field" data-column="status"><span>الحالة</span><b><span class="tag opportunity-status${statusTone}">${safe(status)}</span></b></div>
            <div class="opportunity-field" data-column="sources"><span>المصادر</span><b><span class="source-pill">${countedNoun(Number(item.source_count || 0), "مصدر", null, Number(item.source_count || 0).toLocaleString("en-US-u-nu-latn"))}</span></b></div>
            ${(() => { const first = (item.sources || []).find(source => source.url); return first ? `<div class="opportunity-field" data-column="source_link"><span>الجهة الناشرة</span><b><a href="${safe(first.url)}" target="_blank" rel="noopener noreferrer">${safe(first.publication_platform || first.name || "مصدر")} · ${safe(first.link_label || "رابط الفرصة")} ↗</a></b></div>` : ""; })()}
          </div>
        </div>
        <div class="opportunity-card-action" data-column="action"><button type="button" class="row-action" data-detail="${safe(item.id)}" aria-label="عرض تفاصيل: ${title}">عرض التفاصيل <span aria-hidden="true">↗</span></button></div>
      </article>`;
    }).join(""); bindDetailButtons();
    renderActiveFilterChips(urlParams, groupedSectorActive);
  } catch (error) { toast(error.message); }
}

document.querySelectorAll('a[href="/api/export.xlsx"]').forEach(link => {
  if (link.id === "dashExportXlsx") return;
  link.addEventListener("click", () => {
    const query = new URLSearchParams();
    for (const [key, id] of [["sector", "sectorFilter"], ["activity", "activityFilter"], ["sub_activity", "subActivityFilter"], ["subsector", "subsectorFilter"], ["status", "statusFilter"], ["lifecycle", "lifecycleFilter"], ["archive", "archiveFilter"], ["kind", "kindFilter"], ["owner", "ownerFilter"], ["source", "sourceFilter"], ["opportunity_type", "typeFilter"], ["investment_model", "investmentModelFilter"], ["asset_facility_type", "assetFacilityTypeFilter"]]) {
      const value = $(id)?.value;
      if (value) query.set(key, value);
    }
    const params = new URLSearchParams(location.search);
    for (const key of ["q", "period", "created_after", "created_before", "deadline_after", "deadline_before", "deadline_status", "map_ids", "sector_values", "region_id", "governorate_id", "city_id", "geographic_scope"]) if (key === "q" ? $("searchInput").value : params.get(key)) query.set(key, key === "q" ? $("searchInput").value : params.get(key));
    link.href = `${link.pathname}${query.size ? `?${query}` : ""}`;
  });
});

function healthClass(value) { const status = String(value || ""); return status === "HEALTHY" ? "healthy" : status.includes("WARNING") || ["PARSER_BROKEN", "RATE_LIMITED", "INCOMPLETE_COLLECTION_WARNING"].includes(status) ? "warning" : ["FAILED", "BLOCKED"].includes(status) ? "failed" : ""; }
function statusLabel(value) { return value === null || value === undefined || value === "" ? "متاحة" : ahdaStatusLabel(value); }
window.AHDADisplayLabels = Object.freeze({ sector: sectorLabel, opportunity_type: opportunityTypeLabel, owner: ownerLabel, location: locationLabel, status: value => { const mapped = statusLabel(value); return /^[A-Za-z][A-Za-z0-9 _-]*$/.test(mapped) ? "قيمة عرض غير معتمدة" : mapped; }, coverage: value => { const mapped = coverageLabel(value); return /^[A-Za-z][A-Za-z0-9 _-]*$/.test(mapped) ? "تغطية غير محددة" : mapped; } });
function sourceTypeLabel(value) { return ahdaLabel("source_type", value); }
function sourceCoverageNote(source) { const notes = { modon: "لا يعرض الكتالوج العام جردًا حيًا كاملًا للإتاحة الاستثمارية في الأحساء. النتائج العامة المحدودة لا تعني عدم توفر أصول.", ncp: "يرصد النطاق العام أرشيف الأخبار الإنجليزي ومقالاته المرتبطة. لا يشمل خط المستثمرين الأوسع، وتعذّر استكمال آخر صفحة من الأرشيف العربي.", nhc: "تعرض الصفحات العامة فئات الاستثمار ومسارات التأهيل والتقديم، ولا تعرض جردًا حاليًا مفصلًا للأحساء. الخدمات التي تتطلب تسجيل دخول خارج النطاق.", pif: "يعرض المسار العام صفحات المنظومات، لكن سجل الشركات والفرص لا يمكن استعراضه حاليًا بطريقة عامة حتمية. لم يُستدعَ أي واجه API خاصة.", mwan: "يشمل الرصد المشروعات الاستثمارية المنشورة صراحة. لم تُثبت الفرص العامة المنشورة ارتباطًا بمحافظة الأحساء.", "waha-development": source.coverage_notes || "تعرض الصفحات العامة مجالات استثمار فقط، ولا تعرض فرصًا تفصيلية متاحة للجمهور." , furas: "يعرض المصدر الفرص المنشورة في القنوات الرسمية العامة ضمن صفحات الكتالوج المتاحة.", "alahsa-opportunities": "يعرض المصدر إعلانات الفرص المحلية المنشورة للأحساء.", ahda: "يشمل الرصد المحتوى العام المنشور ضمن نطاق المصدر المعتمد.", "invest-saudi": "يعتمد الرصد واجهة بيانات الفرص الرسمية المنشورة، وتُراجع المطابقة المكانية قبل القبول.", kfu: "يشمل الرصد إعلانات الاستثمار والتشغيل المنشورة من الجامعة." }; return notes[source.key] || source.coverage_notes || source.notes || "لا توجد ملاحظات منشورة."; }
async function loadSources(healthOnly = false) {
  if (!isStaffUser()) { await renderVisitorSources(); return; }
  try {
    const [sources, coverage] = await Promise.all([api("/api/staff/sources"), api("/api/source-coverage")]);
    const coverageByKey = new Map((coverage.sources || []).map(item => [item.source_key, item]));
    state.sources = sources.map(source => {
      const summary = coverageByKey.get(source.key);
      if (!summary) return source;
      const successfulScan = summary.last_successful_scan || {};
      return { ...source, record_count: summary.current_source_record_count,
        historical_source_record_count: summary.historical_source_record_count,
        qualified_current_source_record_count: summary.qualified_current_source_record_count,
        pending_review_count: summary.pending_review_count,
        pending_absence_confirmation_count: summary.pending_absence_confirmation_count,
        ahsa_records: successfulScan.accepted_al_ahsa_count ?? source.ahsa_records };
    });
    if ($("sourceHealth")) $("sourceHealth").innerHTML = state.sources.map(source => `<div class="health-item"><span class="health-indicator ${healthClass(source.technical_health || source.status)}"></span><div class="health-main"><b>${safe(source.name)}</b><small>${safe(ahdaLabel("source_status", source.technical_health || source.status))} · ${safe(coverageLabel(source.coverage_status))}${source.last_success ? " · آخر تحديث " + date(source.last_success) : " · لم تتم المزامنة بعد"}</small></div><span class="health-count" title="الفرص المتاحة من هذا المصدر">${Number(source.available_count || 0).toLocaleString("en-US-u-nu-latn")}</span></div>`).join("");
    if (healthOnly) return;
    const appearances = state.sources.reduce((sum, source) => sum + Number(source.available_count || 0), 0);
    listTotal("").then(total => { $("sourcesNote").textContent = `بعض الفرص منشورة في أكثر من مصدر، لذلك مجموع أعداد المصادر (${dashNum(appearances)}) أكبر من عدد الفرص الفعلي (${dashNum(total)}).`; }).catch(() => {});
    $("sourceCards").innerHTML = state.sources.map(source => `<article class="source-card"><div class="source-card-head">${sourceLogoMarkup(source.key)}<div class="source-title"><b>${safe(source.name)}</b>${Number(source.pending_promotion_count) > 0 ? `<span class="source-pending-chip" data-perm="review_decide" title="صفوف فرص من الأحساء لم تُرحَّل بعد إلى المنصة (أمر promote-furas)">${Number(source.pending_promotion_count).toLocaleString("en-US-u-nu-latn")} بانتظار الترحيل</span>` : ""}</div><span class="source-state ${healthClass(source.technical_health || source.status)}" title="حالة آخر اتصال بالمصدر">${safe(ahdaLabel("source_status", source.technical_health || source.status))}</span></div><details class="source-opportunities" data-source-opportunities="${safe(source.key)}"><summary><span>فرص الأحساء من هذا المصدر</span><b class="source-opportunity-count">اضغط للعرض</b></summary><div class="source-opportunity-list"></div><button type="button" class="source-opportunity-more" hidden>عرض 50 فرصة أخرى</button></details><div class="source-meta source-public"><span>آخر تحديث ناجح<b dir="ltr">${source.last_success ? date(source.last_success) : "لم تتم مزامنة ناجحة بعد"}</b></span><span>الفرص المتاحة<b>${Number(source.available_count || 0).toLocaleString("en-US-u-nu-latn")}</b></span></div><details class="source-admin-only" data-perm="sources_view"><summary>أرقام المصدر والتشغيل</summary><div class="source-meta"><span>التفعيل<b>${source.enabled ? "مفعّل" : "متوقف"}</b></span><span>إعلانات حالية في المصدر<b>${Number(source.record_count || 0).toLocaleString("en-US-u-nu-latn")}</b></span><span>التحديث القادم<b dir="ltr">${source.next_expected_check ? date(source.next_expected_check) : "—"}</b></span></div><div class="source-coverage"><b>ما يغطيه هذا المصدر</b><p>${safe(sourceCoverageNote(source))}</p></div><details class="source-freshness" data-perm="sources_view"><summary>حداثة البيانات ومواعيد التحديث</summary><div class="source-meta"><span title="هل نجح آخر اتصال بموقع المصدر">حالة الاتصال<b>${safe(ahdaLabel("source_status", source.technical_health || source.status))}</b></span><span>ما يتيحه المصدر<b>${safe(coverageLabel(source.coverage_status))}</b></span><span title="مدى قرب آخر تحقق ناجح من موعده">حداثة البيانات<b>${safe(ahdaLabel("freshness", source.freshness_status || "UNKNOWN"))}${source.freshness_age_minutes != null ? ` · منذ ${Number(source.freshness_age_minutes).toLocaleString("en-US-u-nu-latn")} دقيقة` : ""}</b></span><span>آخر محاولة<b dir="ltr">${source.last_attempt ? date(source.last_attempt) : "—"}</b></span><span>آخر تحديث ناجح<b dir="ltr">${source.last_success ? date(source.last_success) : "لم تتم المزامنة بعد"}</b></span><span title="آخر مرة قُرئت فيها كل صفحات المصدر">آخر قراءة كاملة<b dir="ltr">${source.last_complete_scan ? date(source.last_complete_scan) : source.last_scope_verification ? "تحقق من الصفحات العامة · " + date(source.last_scope_verification) : "—"}</b></span><span>التحقق القادم<b dir="ltr">${source.next_expected_check ? date(source.next_expected_check) : "—"}</b></span><span title="كيف ينشر المصدر فرصه">طريقة نشر المصدر<b>${safe(ahdaLabel("operational_type", source.operational_type))}</b></span><span title="بعد هذه المدة دون تحديث ناجح يظهر تنبيه ثم تُعد البيانات قديمة">مهلة التنبيه / القِدم<b>${source.warning_threshold_minutes ?? "—"} / ${source.fail_threshold_minutes ?? "—"} دقيقة</b></span><span>محاولات فاشلة متتالية<b>${Number(source.consecutive_failures || 0).toLocaleString("en-US-u-nu-latn")}</b></span></div><p>${safe(ahdaLabel("freshness_explain", source.freshness_status || "UNKNOWN"))}</p></details><details class="source-tech" data-perm="system_health"><summary>تفاصيل آخر قراءة</summary><div class="source-meta"><span title="عدد الفرص الذي يعلنه المصدر مقابل ما قرأته المنصة">المعلن في المصدر / ما قُرئ<b>${source.source_total_reported ?? "—"} / ${source.unique_records ?? "—"} · ${source.collection_completeness_percent ?? "—"}%</b></span><span>الصفحات المقروءة<b>${source.pages_successful ?? 0} / ${source.pages_requested ?? 0} · ${source.pagination_complete === true ? "كاملة" : source.pagination_complete === false ? "ناقصة" : "غير محدد"}</b></span><span>ملاحظات مسجلة<b>${Number(source.errors || 0).toLocaleString("en-US-u-nu-latn")}</b></span><span title="إعلانات وصلت من المصدر / أمكن قراءتها">وصلت / قُرئت<b>${source.records_received ?? 0} / ${source.records_parsed ?? 0}</b></span><span title="ضمن نطاق الأحساء / خارج النطاق">ضمن النطاق / خارجه<b>${source.ahsa_records ?? 0} / ${source.rejected_records ?? 0}</b></span><span>مواقع تحتاج مراجعة<b>${source.location_review_count ?? 0}</b></span><span>جديدة / معدّلة / دون تغيير<b>${source.new_records ?? 0} / ${source.updated_records ?? 0} / ${source.unchanged_records ?? 0}</b></span></div></details></details>${source.sync_supported ? `<div class="source-card-actions" data-perm="sources_manage"><button class="button button-quiet" data-sync="${safe(source.key)}">مزامنة الآن</button><button class="button button-quiet" data-interval="${safe(source.key)}" data-current-interval="${source.interval}">تعديل الجدول</button><button class="toggle ${source.enabled ? "on" : ""}" title="${source.enabled ? "المصدر مفعّل" : "المصدر متوقف"}" aria-label="تفعيل أو إيقاف المصدر" data-toggle="${safe(source.key)}" data-enabled="${source.enabled}"></button></div>` : `<p class="source-coverage">${safe(source.enabled ? "لا يمكن تحديث هذا المصدر آليًا حاليًا." : "مصدر مرجعي فقط؛ لا ينشر فرصًا مفصلة يمكن جمعها.")}</p>`}</article>`).join("");
    document.querySelectorAll("[data-source-opportunities]").forEach(panel => { panel.addEventListener("toggle", () => { if (panel.open && !sourceOpportunityCache.has(panel.dataset.sourceOpportunities)) loadSourceOpportunities(panel.dataset.sourceOpportunities, panel); }); panel.querySelector(".source-opportunity-more").onclick = () => loadSourceOpportunities(panel.dataset.sourceOpportunities, panel, false); });
    document.querySelectorAll("[data-sync]").forEach(button => button.onclick = () => syncOne(button.dataset.sync, button));
    document.querySelectorAll("[data-toggle]").forEach(button => button.onclick = () => toggleSource(button));
    document.querySelectorAll("[data-interval]").forEach(button => button.onclick = () => changeSourceInterval(button)); applyRoleVisibility();
    window.decorateSourceCards?.();
  } catch (error) { toast(error.message); }
}

async function loadJobs() {
  try { const jobs = await api("/api/admin/jobs"); $("emptyJobs").classList.toggle("show", !jobs.length);     $("jobRows").innerHTML = jobs.map(job => { const elapsed = job.finished_at && job.started_at ? Math.max(0, Math.round((Date.parse(job.finished_at) - Date.parse(job.started_at)) / 1000)) : null; const elapsedText = job.job_state === "ABANDONED" ? "المدة غير متاحة" : elapsed === null ? "جارية" : elapsed < 60 ? `${elapsed} ث` : `${Math.floor(elapsed / 60)} د ${elapsed % 60} ث`; const outcome = job.job_state === "ABANDONED" ? "ABANDONED" : job.status; const stateLabel = ahdaLabel("job_status", outcome); const note = outcome === "SUCCESS" && !job.error ? "—" : ahdaLabel("job_message", outcome); return `<tr><td>${safe(job.source_label || "مصدر غير معروف")}</td><td>${date(job.started_at)}</td><td>${job.finished_at ? `${date(job.finished_at)}<small>${safe(elapsedText)}</small>` : "—"}</td><td><span class="tag ${job.status !== "SUCCESS" ? "pending" : ""}" title="${safe(ahdaLabel("trigger_type", job.trigger_type))}">${safe(stateLabel)}</span></td><td>${Number(job.attempt_number || 1).toLocaleString("en-US-u-nu-latn")}</td><td>${Number(job.pages_scanned || 0).toLocaleString("en-US-u-nu-latn")}</td><td>${Number(job.raw_count || 0).toLocaleString("en-US-u-nu-latn")}</td><td>${Number(job.ahsa_count || 0).toLocaleString("en-US-u-nu-latn")}</td><td>${Number(job.new_count || 0).toLocaleString("en-US-u-nu-latn")}</td><td>${Number(job.update_count || 0).toLocaleString("en-US-u-nu-latn")}</td><td>${safe(note)}</td></tr>`; }).join("");
  } catch (error) { toast(error.message); }
}

const reviewWorkbench = { queue: [], selected: null, detail: null, selectedAction: null, preview: null, dirty: false, filters: {}, batchSelection: new Set(), batchPreview: null, pilot: null, pilotMode: false, pilotMetrics: null, pendingPilotOutcome: null, pilotObserver: null };
const REVIEW_TYPE_ORDER = ["duplicate", "location", "qualification", "field_conflict", "taxonomy_conflict"];
const REVIEW_TYPE_LABEL = { duplicate: "فرصتان قد تكونان واحدة", location: "موقع غير مؤكد", qualification: "أهلية الفرصة", field_conflict: "قيمتان مختلفتان", taxonomy_conflict: "تصنيف مختلف بين المصادر" };
const REVIEW_TYPE_HELP = {
  duplicate: "فرصتان من مصدرين قد تكونان الفرصة نفسها بصيغتين مختلفتين. قرارك يحدد هل تُدمجان أم تبقيان منفصلتين.",
  location: "المنصة لم تتأكد أن موقع هذه الفرصة في محافظة الأحساء. قرارك يحدد هل تظهر ضمن فرص الأحساء وخريطتها.",
  qualification: "لم يتضح إن كانت هذه الفرصة استثمارية ومؤهلة للعرض. قرارك يحدد إدراجها أو استبعادها.",
  field_conflict: "مصدران يذكران قيمتين مختلفتين لحقل واحد. اختر القيمة الصحيحة، أو أبقِ القيمة الحالية.",
  taxonomy_conflict: "مصدران يصنفان الفرصة تصنيفين مختلفين (القطاع أو النشاط). اختر التصنيف الأدق."
};
const REVIEW_ACTION_EFFECT = {
  duplicate: { reject: "تبقى كل فرصة منفصلة في القائمة.", merge: "تُعرض أولًا معاينة الأثر، ثم تُدمج الفرصتان في فرصة واحدة." },
  location: { accept: "تُعامل الفرصة كفرصة في الأحساء وتظهر على الخريطة.", reject: "لا تُعتمد الفرصة في الأحساء، ولا تظهر على الخريطة." },
  qualification: { accept: "تُدرج الفرصة كفرصة استثمارية مؤهلة.", reject: "تُستبعد الفرصة من القائمة المؤهلة." },
  field_conflict: { keep: "تبقى القيمة الحالية في المنصة كما هي.", use_source: "تُستبدل القيمة الحالية بقيمة المصدر." },
  taxonomy_conflict: { keep: "يبقى التصنيف الحالي كما هو.", use_source: "يُستبدل التصنيف الحالي بتصنيف المصدر." }
};
function reviewDomainLabel(domain) { return REVIEW_TYPE_LABEL[domain] || "مراجعة"; }
function reviewStateLabel(value) { return value === "SOURCE_RECHECK_REQUIRED" ? "تحتاج التحقق من المصدر أولًا" : value === "HUMAN_REVIEW_REQUIRED" ? "تحتاج قرارك" : value || "غير محدد"; }
function reviewItemKey(item) { return `${item.domain}:${item.id}`; }
const pilotMetricsStorageKey = "ahsa-human-review-pilot-metrics-v1";
const pilotPendingStorageKey = "ahsa-human-review-pilot-pending-v1";
function pilotStoredMetrics() { try { return JSON.parse(localStorage.getItem(pilotMetricsStorageKey) || "{}"); } catch { return {}; } }
function savePilotStoredMetrics(value) { localStorage.setItem(pilotMetricsStorageKey, JSON.stringify(value)); }
function pilotCaseMetrics(key) { const all = pilotStoredMetrics(); return all[key] || { review_opened_at: new Date().toISOString(), source_cards_viewed_count: 0, _viewed_cards: [] }; }
function savePilotCaseMetrics(key, metrics) { const all = pilotStoredMetrics(); all[key] = metrics; savePilotStoredMetrics(all); reviewWorkbench.pilotMetrics = metrics; }
function pilotOutcomeCount(phase) { return (reviewWorkbench.pilot?.outcomes || []).filter(event => event.event_kind === "CASE_OUTCOME" && event.phase === phase).length; }
function renderPilotControls() {
  const state = reviewWorkbench.pilot, mode = reviewWorkbench.pilotMode;
  $("pilotStartButton").hidden = mode;
  $("pilotStartButton").textContent = state?.started ? `متابعة التجربة — المرحلة ${state.active_phase === "A" ? "الأولى" : "الثانية"}` : "بدء التجربة — المرحلة الأولى";
  $("pilotExitButton").hidden = !mode;
  const item = reviewWorkbench.queue.find(row => reviewItemKey(row) === reviewWorkbench.selected);
  const phase = state?.current_phase || state?.active_phase || "A", sequence = item?.pilot_phase_sequence;
  const phaseCount = Number(state?.current_phase_count || state?.phase_counts?.[phase] || 20);
  $("pilotPosition").hidden = !mode; $("pilotPosition").textContent = mode && sequence ? `الحالة ${formatIntegerLatin(sequence)} من ${formatIntegerLatin(phaseCount)} · المرحلة ${phase === "A" ? "الأولى" : "الثانية"}` : "";
  for (const id of ["pilotPreviousButton","pilotNextButton","pilotKeepOpenButton","pilotSourceRecheckButton"]) $(id).hidden = !mode;
  $("pilotPreviousButton").disabled = !item || reviewWorkbench.queue.findIndex(row => reviewItemKey(row) === reviewWorkbench.selected) <= 0;
  $("pilotNextButton").disabled = !item || reviewWorkbench.queue.findIndex(row => reviewItemKey(row) === reviewWorkbench.selected) >= reviewWorkbench.queue.length - 1;
  const completed = new Set(state?.completed_case_keys || []), alreadyRecorded = item && completed.has(reviewItemKey(item));
  const actionable=item?.status==="OPEN"&&item?.disposition!=="SOURCE_RECHECK_REQUIRED";
  $("pilotKeepOpenButton").disabled = !actionable || alreadyRecorded || Boolean(reviewWorkbench.dirty);
  $("pilotSourceRecheckButton").disabled = !actionable || alreadyRecorded || Boolean(reviewWorkbench.dirty);
  const phaseAComplete = pilotOutcomeCount("A") === Number(state?.phase_counts?.A || 20);
  $("pilotPhaseReview").hidden = !(mode && phase === "A" && phaseAComplete);
  $("pilotMarkPhaseAButton").disabled = $("pilotPhaseSummary").value.trim().length < 8;
  const pilotCaseTotal = Number(state?.phase_counts?.A || 20) + Number(state?.phase_counts?.B || 20); $("pilotStatus").textContent = !state?.started ? "لم تبدأ" : (state.completed_case_keys || []).length >= pilotCaseTotal ? "مكتملة" : "جارية";
  $("pilotProgress").textContent = state?.started ? `اكتملت ${formatIntegerLatin(pilotOutcomeCount("A"))}/20 من المرحلة الأولى و${formatIntegerLatin(pilotOutcomeCount("B"))}/20 من المرحلة الثانية. الغرض: معايرة سير العمل فقط.` : "العينة ثابتة ولم تبدأ. لا توجد قرارات أو نتائج مسجلة في التجربة.";
}
async function fetchPilotState() { reviewWorkbench.pilot = await api("/api/admin/review-workbench/pilot"); renderPilotControls(); }
function stampPilotMetric(name, value = new Date().toISOString()) { if (!reviewWorkbench.pilotMode || !reviewWorkbench.selected) return; const key = reviewWorkbench.selected, metrics = reviewWorkbench.pilotMetrics || pilotCaseMetrics(key); metrics[name] = value; savePilotCaseMetrics(key, metrics); }
function beginPilotFeedback(outcome, reason = null) {
  if (!reviewWorkbench.pilotMode || !reviewWorkbench.selected) return;
  reviewWorkbench.pendingPilotOutcome = { outcome, reason };
  localStorage.setItem(pilotPendingStorageKey,JSON.stringify({review_id_key:reviewWorkbench.selected,outcome,reason}));
  if (outcome === "SOURCE_RECHECK_REQUIRED") { $("pilotSourceReasonLabel").hidden = false; $("pilotSourceReason").hidden = false; $("pilotSourceReason").required = true; }
  else { $("pilotSourceReasonLabel").hidden = true; $("pilotSourceReason").hidden = true; $("pilotSourceReason").required = false; }
  $("pilotSourceReason").value=reason||"";
  $("pilotFeedbackPanel").hidden = false; $("pilotFeedbackPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}
async function savePilotFeedback() {
  const pending = reviewWorkbench.pendingPilotOutcome, item = reviewWorkbench.queue.find(row => reviewItemKey(row) === reviewWorkbench.selected);
  if (!pending || !item || !reviewWorkbench.pilot) throw new Error("لا توجد نتيجة تجربة معلقة لهذه الحالة.");
  const feedback = { evidence_sufficiency: $("pilotEvidenceFeedback").value, decision_clarity: $("pilotClarityFeedback").value,
    recommendation_helpfulness: $("pilotRecommendationFeedback").value, actions_appropriate: $("pilotActionsFeedback").value,
    missing_evidence_note: $("pilotMissingEvidenceNote").value.trim() };
  if (Object.entries(feedback).some(([key,value]) => key !== "missing_evidence_note" && !value)) throw new Error("أكمل إجابات ملاحظات التجربة الأربعة.");
  const reason = pending.outcome === "SOURCE_RECHECK_REQUIRED" ? $("pilotSourceReason").value.trim() : pending.reason;
  if (pending.outcome === "SOURCE_RECHECK_REQUIRED" && reason.length < 8) throw new Error("اكتب سببًا واضحًا للإحالة إلى تحقق المصدر.");
  const metrics = { ...(reviewWorkbench.pilotMetrics || pilotCaseMetrics(reviewWorkbench.selected)) };
  delete metrics._viewed_cards;
  const opened = Date.parse(metrics.review_opened_at), now = Date.now(); metrics.handling_time_seconds = Number.isFinite(opened) ? Math.max(0,(now-opened)/1000) : null;
  if (metrics.first_evidence_interaction_at) metrics.time_to_first_evidence_seconds = Math.max(0,(Date.parse(metrics.first_evidence_interaction_at)-opened)/1000);
  if (metrics.decision_preview_opened_at && metrics.decision_submitted_at) metrics.time_from_preview_to_submit_seconds = Math.max(0,(Date.parse(metrics.decision_submitted_at)-Date.parse(metrics.decision_preview_opened_at))/1000);
  metrics.recommendation_available = Boolean(reviewWorkbench.detail?.recommendation?.action);
  metrics.recommendation_confidence = reviewWorkbench.detail?.recommendation?.confidence || "NONE";
  const response = await api("/api/admin/review-workbench/pilot/events", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pilot_id: reviewWorkbench.pilot.pilot_id, event_kind: pending.outcome === "REOPENED_AFTER_DECISION" ? "CASE_REOPENED" : "CASE_OUTCOME", review_id_key: reviewWorkbench.selected,
      phase: item.pilot_phase, outcome: pending.outcome, reason, feedback, metrics }) });
  reviewWorkbench.pendingPilotOutcome = null; $("pilotFeedbackPanel").hidden = true; $("pilotSourceReason").value = "";
  localStorage.removeItem(pilotPendingStorageKey);
  for (const id of ["pilotEvidenceFeedback","pilotClarityFeedback","pilotRecommendationFeedback","pilotActionsFeedback","pilotMissingEvidenceNote"]) $(id).value = "";
  const all = pilotStoredMetrics(); delete all[reviewWorkbench.selected]; savePilotStoredMetrics(all); reviewWorkbench.pilotMetrics = null;
  await fetchPilotState();
  const completed=new Set(reviewWorkbench.pilot.completed_case_keys||[]), idx=reviewWorkbench.queue.findIndex(row=>reviewItemKey(row)===reviewWorkbench.selected);
  const next=reviewWorkbench.queue.slice(idx+1).find(row=>!completed.has(reviewItemKey(row)));
  if (next) { await loadReviewDetail(reviewItemKey(next)); } else { reviewWorkbench.selected=null; reviewWorkbench.detail=null; $("reviewDecisionPanel").innerHTML='<div class="review-empty-state">اكتملت حالات هذه المرحلة. راجع النتائج قبل الانتقال إلى المرحلة التالية.</div>'; $("reviewEvidencePanel").innerHTML='<div class="review-empty-state">لا توجد حالة نشطة للعرض.</div>'; renderReviewQueue(); renderPilotControls(); }
}
function initializePilotControls() {
  $("pilotStartButton").onclick=async()=>{try{await api("/api/admin/review-workbench/pilot/events",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({pilot_id:"AHSA-HUMAN-REVIEW-PILOT-2026-10",event_kind:"PILOT_STARTED"})});await fetchPilotState();reviewWorkbench.pilotMode=true;await loadReview(null);}catch(error){toast(error.message);}};
  $("pilotExitButton").onclick=async()=>{if(reviewWorkbench.pendingPilotOutcome){toast("أكمل ملاحظات الحالة الحالية قبل الخروج.");return;}if(reviewWorkbench.dirty&&!await appConfirm("لديك تغيير غير محفوظ. هل تريد الخروج من وضع التجربة؟"))return;reviewWorkbench.pilotMode=false;reviewWorkbench.dirty=false;$("pilotFeedbackPanel").hidden=true;await loadReview(null);renderPilotControls();};
  $("pilotKeepOpenButton").onclick=()=>beginPilotFeedback("KEPT_OPEN");
  $("pilotSourceRecheckButton").onclick=()=>beginPilotFeedback("SOURCE_RECHECK_REQUIRED");
  $("pilotFeedbackSubmitButton").onclick=async()=>{try{await savePilotFeedback();}catch(error){toast(error.message);}};
  $("pilotPreviousButton").onclick=()=>moveReview(reviewWorkbench.queue.findIndex(item=>reviewItemKey(item)===reviewWorkbench.selected)-1);
  $("pilotNextButton").onclick=()=>moveReview(reviewWorkbench.queue.findIndex(item=>reviewItemKey(item)===reviewWorkbench.selected)+1);
  $("pilotPhaseSummary").oninput=()=>{$("pilotMarkPhaseAButton").disabled=$("pilotPhaseSummary").value.trim().length<8;};
  $("pilotMarkPhaseAButton").onclick=async()=>{try{await api("/api/admin/review-workbench/pilot/events",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({pilot_id:reviewWorkbench.pilot.pilot_id,event_kind:"PHASE_A_REVIEWED",reason:$("pilotPhaseSummary").value.trim()})});$("pilotPhaseSummary").value="";await fetchPilotState();await loadReview(null);}catch(error){toast(error.message);}};
  document.addEventListener("click",event=>{
    if(!reviewWorkbench.pilotMode||!reviewWorkbench.selected)return;
    const target=event.target, evidence=$("reviewEvidencePanel");
    if(evidence?.contains(target)){stampPilotMetric("first_evidence_interaction_at",reviewWorkbench.pilotMetrics?.first_evidence_interaction_at||new Date().toISOString());if(target.closest("a[href]"))stampPilotMetric("source_link_opened",true);const summary=target.closest("summary"),details=summary?.parentElement;if(details&&!details.open){stampPilotMetric("evidence_panel_expanded",true);if(details.classList.contains("review-history"))stampPilotMetric("observation_history_opened",true);if(details.closest(".review-source-card")&&/الخام|raw data/i.test(summary.textContent||""))stampPilotMetric("raw_data_opened",true);}}
    if(target.closest("#reviewPreviewButton")){stampPilotMetric("decision_preview_used",true);stampPilotMetric("decision_preview_opened_at");}
    if(target.closest("#reviewReopenPreviewButton"))stampPilotMetric("reopen_used",true);
  },true);
}
function renderReviewQueue() {
  const list = $("reviewQueueList"), queue = reviewWorkbench.queue;
  const ordered = [...queue].sort((a, b) => REVIEW_TYPE_ORDER.indexOf(a.domain) - REVIEW_TYPE_ORDER.indexOf(b.domain));
  const typeCount = type => queue.filter(row => row.domain === type).length;
  $("reviewQueueShown").textContent = formatIntegerLatin(queue.length);
  list.innerHTML = queue.length ? ordered.map((item, index) => `${index === 0 || ordered[index - 1].domain !== item.domain ? `<header class="review-group-head"><h3>${safe(reviewDomainLabel(item.domain))} <span>${formatIntegerLatin(typeCount(item.domain))}</span></h3><p>${safe(REVIEW_TYPE_HELP[item.domain] || "")}</p></header>` : ""}<article class="review-queue-row">${!reviewWorkbench.pilotMode && item.domain === "field_conflict" && item.status === "OPEN" && item.disposition !== "SOURCE_RECHECK_REQUIRED" ? `<label class="review-batch-select"><input type="checkbox" data-batch-review="${safe(reviewItemKey(item))}" ${reviewWorkbench.batchSelection.has(reviewItemKey(item)) ? "checked" : ""}>تحديد لدفعة</label>` : ""}<button type="button" class="review-queue-item ${reviewWorkbench.selected === reviewItemKey(item) ? "is-selected" : ""}" data-review-key="${safe(reviewItemKey(item))}"><span class="review-queue-top"><b>${safe(item.priority || "P4")}</b><small>${safe(reviewDomainLabel(item.domain))} · ${countedNoun(item.age_days || 0, "يوم", null, formatIntegerLatin(item.age_days || 0))}</small></span><strong>${safe(item.title || "مراجعة بدون عنوان")}</strong><span class="review-queue-meta">${safe(item.source || "عدة مصادر")} · ${safe(reviewStateLabel(item.disposition))}${item.pilot_completed ? " · اكتملت في التجربة" : ""}</span><span class="review-queue-master">${(item.master_ids || []).map(id => `Master ${formatIntegerLatin(id)}`).join(" · ") || "لا يوجد Master مرتبط"}</span></button></article>`).join("") : '<div class="review-empty-state">لا توجد حالات تحتاج قرارًا بهذه المرشحات.</div>';
  list.querySelectorAll("[data-review-key]").forEach(button => button.onclick = async () => { if (reviewWorkbench.dirty && !await appConfirm("لديك قرار غير محفوظ. هل تريد تركه؟")) return; reviewWorkbench.dirty = false; loadReviewDetail(button.dataset.reviewKey); });
  list.querySelectorAll("[data-batch-review]").forEach(box => box.onchange = () => { if (box.checked) reviewWorkbench.batchSelection.add(box.dataset.batchReview); else reviewWorkbench.batchSelection.delete(box.dataset.batchReview); renderReviewQueue(); });
  const batchPanel = $("reviewBatchPanel"); batchPanel.hidden = reviewWorkbench.batchSelection.size < 2;
  $("reviewBatchPreviewButton").onclick = previewReviewBatch; $("reviewBatchCommitButton").onclick = commitReviewBatch;
  renderPilotControls();
}
async function previewReviewBatch() {
  try {
    const reason = $("reviewBatchReason").value; if (!reason) throw new Error("اختر سبب الدفعة أولًا");
    const items = await Promise.all([...reviewWorkbench.batchSelection].map(async key => { const [domain,id] = key.split(":"); const detail = await api(`/api/admin/review-workbench/${encodeURIComponent(domain)}/${id}`); return { domain, review_id: Number(id), version_token: detail.version_token, recommendation_version: detail.recommendation_version }; }));
    const result = await api("/api/admin/review-workbench/batch/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ items, action: "keep", reason, override_reason: $("reviewBatchOverrideReason").value || null, batch_operation_id: crypto.randomUUID(), confirm: false }) });
    reviewWorkbench.batchPreview = result; const preview = $("reviewBatchPreview");
    preview.innerHTML = `<b>${result.eligible ? "الدفعة متجانسة وجاهزة للمعاينة" : "الدفعة غير مؤهلة"}</b><p>التوقيعات المتطابقة: ${formatIntegerLatin(result.signature_count || 0)} · الحالات المقبولة: ${formatIntegerLatin((result.items || []).length)}</p><p>${safe(result.eligibility_reason || result.impact || "")}</p>${(result.recommendation_snapshots || []).map(item => `<p>التوصية للمراجعة ${formatIntegerLatin(item.review_id)}: ${safe(item.label || item.action || "لا توجد توصية آلية موثوقة")} · ${safe(item.confidence || "NONE")} · ${safe(item.reason || "")}</p>`).join("")}${(result.items || []).length ? `<p>المراجعات: ${result.items.map(item => formatIntegerLatin(item.review_id)).join("، ")}</p>` : ""}${(result.excluded || []).length ? `<ul>${result.excluded.map(item => `<li>${formatIntegerLatin(item.review_id)}: ${safe(item.reason)}</li>`).join("")}</ul>` : ""}`;
    preview.hidden = false; $("reviewBatchCommitButton").hidden = !result.eligible;
  } catch (error) { toast(error.message); }
}
async function commitReviewBatch() {
  try {
    const preview = reviewWorkbench.batchPreview; if (!preview?.eligible) throw new Error("عاين دفعة متجانسة قبل التأكيد");
    if (!await appConfirm(`تنفيذ قرار الإبقاء على القيمة لـ ${preview.items.length} مراجعة؟ ستُسجل مراجعة وتدقيق مستقل لكل حالة.`)) return;
    const response = await api("/api/admin/review-workbench/batch/commit", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ items: preview.items, action: "keep", reason: preview.reason, batch_operation_id: preview.batch_operation_id, batch_signature: preview.signature, override_reason: $("reviewBatchOverrideReason").value || null, confirm: true }) });
    toast(`تم حفظ الدفعة وتدقيق ${response.individual_audit_count} حالات.`); reviewWorkbench.batchSelection.clear(); reviewWorkbench.batchPreview = null; await loadReview(null);
  } catch (error) { toast(error.message); }
}
function valueText(value) { return value === null || value === undefined || value === "" ? "غير محدد" : safe(value); }
function duplicateValueText(value) {
  if (value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length)) return "غير محدد";
  if (Array.isArray(value)) return safe(value.map(item => typeof item === "object" && item !== null ? JSON.stringify(item) : String(item)).join("، "));
  if (typeof value === "object") return safe(JSON.stringify(value));
  return safe(value);
}
function renderWorkbenchDetail(detail) {
  const decision = $("reviewDecisionPanel"), evidencePane = $("reviewEvidencePanel"), domainLabel = reviewDomainLabel(detail.domain);
  const title = detail.title || detail.masters?.[0]?.title || "مراجعة";
  const masters = (detail.masters || []).map(master => `<div class="review-master-context"><div><small>الفرصة الموحدة · ${formatIntegerLatin(master.id)}</small><b>${safe(master.title)}</b></div><span>${safe(statusLabel(master.status))}</span><dl><div><dt>الجهة المالكة</dt><dd>${valueText(master.owner)}</dd></div><div><dt>منصة النشر</dt><dd>${valueText(master.publication_platform)}</dd></div><div><dt>الناشرون</dt><dd>${valueText((detail.sources || []).filter(source => source.master_id === master.id).map(source => source.publisher).filter(Boolean).join("، "))}</dd></div><div><dt>القطاع</dt><dd>${valueText(master.sector)}</dd></div><div><dt>النشاط</dt><dd>${valueText(master.activity)}</dd></div><div><dt>المساحة</dt><dd>${master.area == null ? "غير محدد" : `${formatNumberLatin(master.area)} ${safe(master.area_unit || "وحدة غير محددة")}`}</dd></div><div><dt>القيمة الاستثمارية</dt><dd>${master.investment_value == null ? "غير محدد" : `${formatNumberLatin(master.investment_value)} ${safe(master.currency || "عملة غير محددة")}`}</dd></div><div><dt>المدة</dt><dd>${master.duration_text ? safe(master.duration_text) : "غير محدد"}</dd></div><div><dt>الموقع</dt><dd>${valueText([master.city, master.district, master.location].filter(Boolean).join(" · "))}</dd></div><div><dt>الإحداثيات</dt><dd>${master.latitude == null || master.longitude == null ? "غير محددة" : `${formatNumberLatin(master.latitude)}, ${formatNumberLatin(master.longitude)}`}</dd></div></dl></div>`).join("");
  const comparison = detail.comparison || {}, values = [
    { label: "القيمة الحالية", value: comparison.current_value, origin: "القيمة المعيارية" },
    ...(comparison.competing_values || []).map(entry => ({ label: "القيمة الواردة", value: entry.value, origin: entry.source || "المصدر", source_record_id: entry.source_record_id, observed_at: entry.observed_at }))
  ];
  const compareHtml = values.length > 1 && detail.domain.includes("conflict") ? `<section class="review-comparison"><h3>مقارنة القيم <span class="review-evidence-state">${safe(({ AGREEMENT: "اتفاق", CONFLICT: "تعارض", MISSING_VALUE: "قيمة مفقودة", SINGLE_SOURCE: "مصدر واحد" })[comparison.assessment] || "مقارنة")}</span></h3><div class="review-value-grid">${values.map(value => `<article><small>${safe(value.label)}</small><b>${valueText(value.value)}</b><span>${safe(value.origin)}${value.source_record_id ? ` · سجل المصدر ${formatIntegerLatin(value.source_record_id)}` : ""}</span>${value.observed_at ? `<time>${safe(formatDateTimeLatin(value.observed_at))}</time>` : ""}</article>`).join("")}</div><p class="review-provenance">مصدر القيمة المعيارية: ${(comparison.canonical_provenance || []).map(p => `${safe(p.source || "مصدر غير محدد")} · ${safe(formatDateTimeLatin(p.captured_at))}`).join("، ") || "لا تتوفر إحالة توثيقية سابقة لهذا الحقل."}</p></section>` : "";
  const duplicateComparison = detail.domain === "duplicate" ? (detail.duplicate_comparison || {}) : null;
  const duplicateDifferent = duplicateComparison ? [...(duplicateComparison.different_fields || []), ...(duplicateComparison.missing_on_left || []), ...(duplicateComparison.missing_on_right || [])] : [];
  const duplicateCompareHtml = duplicateComparison ? `<section class="duplicate-difference-panel"><h3>الاختلافات بين الفرصتين</h3>${duplicateDifferent.length ? `<div class="duplicate-difference-list">${duplicateDifferent.map(row => `<article class="duplicate-difference-row"><b>${safe(row.label)}</b><span><small>الفرصة الأولى</small>${duplicateValueText(row.left)}</span><span><small>الفرصة الثانية</small>${duplicateValueText(row.right)}</span></article>`).join("")}</div>` : `<p class="duplicate-governance-blocker">لا تظهر فروق في الحقول المتاحة حاليًا. افحص الحقول المتطابقة وأدلة المصدر أدناه.</p>`}<aside class="duplicate-human-reason"><h4>لماذا تتطلب هذه الحالة مراجعة بشرية؟</h4><p>${safe(duplicateComparison.human_review_reason || duplicateComparison.blocking_reason || "دليل الهوية الحالي غير كافٍ للدمج الآلي.")}</p></aside><details class="duplicate-matches"><summary>عرض الحقول المتطابقة (${formatIntegerLatin((duplicateComparison.matched_fields || []).length)})</summary><ul>${(duplicateComparison.matched_fields || []).map(row => `<li><b>${safe(row.label)}:</b> ${duplicateValueText(row.left)}</li>`).join("") || "<li>لا توجد حقول متطابقة مسجلة.</li>"}</ul></details></section>` : "";
    const actionHtml = (detail.allowed_actions || []).map(action => `<button type="button" class="review-action-button ${reviewWorkbench.selectedAction === action.key ? "is-selected" : ""}" data-review-action="${safe(action.key)}"><b>${safe(action.label)}</b><small>${safe((REVIEW_ACTION_EFFECT[detail.domain] || {})[action.key] || "")}</small></button>`).join("");
  const unresolvedHtml = detail.domain === "duplicate" ? `<button type="button" class="review-action-button review-keep-open" data-review-keep-open><b>لا أعرف بعد — أبقِها مفتوحة</b><small>لا يتغير شيء؛ تبقى الحالة مفتوحة.</small></button>` : "";
  const recommendation = detail.recommendation || {};
  if(reviewWorkbench.pilotMode){const metrics=reviewWorkbench.pilotMetrics||pilotCaseMetrics(reviewWorkbench.selected);metrics.recommendation_available=Boolean(recommendation.action);metrics.recommendation_confidence=recommendation.confidence||"NONE";savePilotCaseMetrics(reviewWorkbench.selected,metrics);}
  const reopenHtml = detail.reopen_allowed ? `<section class="review-reopen-panel"><h3>إعادة فتح المراجعة</h3><p class="review-muted">ستظهر بيانات القرار السابق وأدلته هنا بعد معاينة إعادة الفتح.</p><label for="reviewReopenReason">سبب إعادة الفتح</label><select id="reviewReopenReason"><option value="">اختر سببًا</option><option>ظهور دليل جديد</option><option>تغير بيانات المصدر</option><option>إعادة تقييم القرار السابق</option><option>تعارض جديد</option><option>سبب آخر</option></select><textarea id="reviewReopenNote" rows="2" maxlength="1800" placeholder="ملاحظة اختيارية"></textarea><button type="button" class="button button-quiet" id="reviewReopenPreviewButton">معاينة إعادة الفتح</button><div id="reviewReopenPreview" class="review-preview" hidden></div><button type="button" class="button button-dark" id="reviewReopenSubmit" hidden>تأكيد إعادة الفتح</button></section>` : "";
  decision.innerHTML = `<header class="review-detail-header"><div><span class="section-kicker">${safe(domainLabel)} · ${safe(reviewStateLabel(detail.disposition))}</span><h2>${safe(title)}</h2><p>عمر المراجعة: ${countedNoun(detail.age_days || 0, "يوم", null, formatIntegerLatin(detail.age_days || 0))} · الأولوية ${safe(detail.priority)}</p></div><span class="review-status-pill">${safe(reviewStateLabel(detail.disposition))}</span></header><section class="review-question"><small>ما المطلوب منك؟</small><b>${safe(detail.reason_label || "راجع الأدلة واختر الإجراء المناسب.")}</b></section><div class="review-header-meta"><span>نوع المراجعة <b>${safe(domainLabel)}</b></span><span>الحقل <b>${safe(detail.field || "—")}</b></span><span>المصادر المرتبطة <b>${formatIntegerLatin(detail.linked_source_count || 0)}</b></span></div>${masters}${duplicateCompareHtml}${compareHtml}<section class="review-recommendation"><div><span class="section-kicker">توصية النظام</span><b>${recommendation.action ? safe(recommendation.label || recommendation.action) : "لا توصية آلية لهذه الحالة؛ القرار لك"}</b></div><p>${safe(recommendation.reason || "لا توجد قاعدة واضحة تحسم هذه الحالة.")}</p>${recommendation.confidence ? `<small>الثقة: ${safe(recommendation.confidence)}</small>` : ""}${recommendation.rule ? `<small>القاعدة: ${safe(recommendation.rule)}</small>` : ""}${recommendation.supporting_evidence?.length ? `<small>أدلة مؤيدة: ${recommendation.supporting_evidence.map(row => `سجل ${formatIntegerLatin(row.source_record_id)}`).join("، ")}</small>` : ""}</section><section class="review-decision-form"><h3>ما قرارك؟</h3><div class="review-action-list">${actionHtml}${unresolvedHtml}${!actionHtml && detail.domain !== "duplicate" ? '<p class="review-muted">لا يمكنك حسم هذه الحالة بدورك الحالي.</p>' : ""}</div><label for="reviewDecisionReason">لماذا تختار هذا القرار؟ <span>مطلوب</span></label><select id="reviewDecisionReason"><option value="">اختر سببًا</option><option>مصدر رسمي أكثر موثوقية</option><option>القيمة الحالية مدعومة من عدة مصادر</option><option>القيمة الأخرى تمثل منصة النشر وليست المالك</option><option>تعارض غير محسوم</option><option>تم التحقق يدويًا</option></select><label for="recommendationOverrideReason">لماذا تخالف توصية النظام؟ <span>مطلوب عند المخالفة</span></label><select id="recommendationOverrideReason"><option value="">اختر إذا خالفت التوصية</option><option>مصدر أحدث وأكثر موثوقية</option><option>السياق لا تدعمه التوصية</option><option>تحقق يدوي إضافي</option><option>تعارض في الأدلة</option><option>سبب آخر</option></select><label for="reviewDecisionNote">ملاحظة <small>(اختيارية)</small></label><textarea id="reviewDecisionNote" rows="2" maxlength="1800" placeholder="أضف توضيحًا عند الحاجة"></textarea><div id="reviewDecisionPreview" class="review-preview" hidden></div><div class="review-decision-controls"><button type="button" class="button button-quiet" id="reviewPreviewButton">اطلع على أثر القرار قبل الحفظ</button><button type="button" class="button button-dark" id="reviewSubmitButton" disabled>حفظ القرار</button></div></section>${reopenHtml}<footer class="review-next-controls"><button type="button" id="reviewPrevious">السابق</button><button type="button" id="reviewNext">التالي</button><button type="button" id="reviewBackToQueue">العودة للطابور</button></footer>`;
  const sourceCards = (detail.sources || []).map(source => `<article class="review-source-card" data-source-record-id="${formatIntegerLatin(source.source_record_id)}"><header><div><b>${safe(source.source)}</b><small>${formatDateTimeLatin(source.observed_at)}</small></div><span>${safe(statusLabel(source.source_state))}</span></header><p><b>العنوان الخام:</b> ${safe(source.raw_title || "غير محدد")}</p><p><b>القيمة الخام:</b> ${valueText(source.raw_field_value)} · <b>القيمة المعيارية:</b> ${valueText(source.normalized_value)}</p>${source.source_url ? `<p><a href="${safe(source.source_url)}" target="_blank" rel="noopener noreferrer">فتح المصدر الأصلي ↗</a></p>` : `<p class="review-muted">لا يتوفر رابط تفاصيل آمن لهذا السجل.</p>`}${(source.evidence_note || []).length ? `<small>ملاحظات الدليل: ${safe(source.evidence_note.join("، "))}</small>` : ""}<details class="review-tech"><summary>تفاصيل تقنية</summary><small>معرّف سجل المصدر ${safe(source.source_opportunity_id)} · المعرّف الداخلي ${formatIntegerLatin(source.source_record_id)} · النوع ${safe(source.mapping_rule || "دليل مباشر")}</small><pre>${safe(JSON.stringify(source.raw_payload || source.raw_excerpt || {}, null, 2))}</pre></details></article>`).join("");
  const historyHtml = (detail.history || []).length ? `<ol class="review-timeline">${detail.history.map(row => `<li><time>${safe(formatDateTimeLatin(row.observed_at))}</time><b>${valueText(row.value)}</b><small>${row.historical ? "قيمة من سجل تاريخي" : row.current ? "القيمة الحالية" : "تغيير مسجل"}</small></li>`).join("")}</ol>` : '<p class="review-muted">لا يوجد سجل ملاحظات سابق لهذا الحقل.</p>';
  const timelineRows = detail.timeline || [], knownTimeline = timelineRows.filter(row => !row.historical_unknown_time), unknownTimeline = timelineRows.filter(row => row.historical_unknown_time);
  const timelineItemHtml = row => `<li><time>${safe(formatDateTimeLatin(row.timestamp) || "وقت غير متوفر")}</time><b>${safe(row.label || row.event_type)}</b><small>${safe(row.actor || "غير متوفر")}${row.description ? ` · ${safe(row.description)}` : ""}</small>${row.previous_value || row.new_value ? `<small>${valueText(row.previous_value)} ← ${valueText(row.new_value)}</small>` : ""}</li>`;
  const auditHtml = timelineRows.length ? `<ol class="review-timeline">${knownTimeline.map(timelineItemHtml).join("")}</ol>${unknownTimeline.length ? `<section class="review-history-unknown"><b>سجل تاريخي بوقت غير متوفر</b><ol class="review-timeline">${unknownTimeline.map(timelineItemHtml).join("")}</ol></section>` : ""}` : '<p class="review-muted">لا توجد أحداث تاريخية مسجلة لهذه المراجعة.</p>';
  evidencePane.innerHTML = `<section><span class="section-kicker">الأدلة والمصدر</span><h2>الأدلة</h2>${sourceCards || '<p class="review-muted">لا توجد سجلات مصدر مرتبطة مباشرة.</p>'}</section><details class="review-history" open><summary>سجل ملاحظات الحقل</summary>${historyHtml}</details><details class="review-history"><summary>سجل المراجعة والتدقيق</summary>${auditHtml}</details>`;
  if(reviewWorkbench.pilotObserver){reviewWorkbench.pilotObserver.disconnect();reviewWorkbench.pilotObserver=null;}
  if(reviewWorkbench.pilotMode&&"IntersectionObserver" in window){reviewWorkbench.pilotObserver=new IntersectionObserver(entries=>{for(const entry of entries){if(!entry.isIntersecting)continue;const card=entry.target,metrics=reviewWorkbench.pilotMetrics||pilotCaseMetrics(reviewWorkbench.selected),seen=new Set(metrics._viewed_cards||[]),id=card.dataset.sourceRecordId||card.innerText.slice(0,80);if(!seen.has(id)){seen.add(id);metrics._viewed_cards=[...seen];metrics.source_cards_viewed_count=seen.size;savePilotCaseMetrics(reviewWorkbench.selected,metrics);}}},{threshold:0.2});evidencePane.querySelectorAll(".review-source-card").forEach(card=>reviewWorkbench.pilotObserver.observe(card));}
  if (detail.version_token) api(`/api/admin/review-workbench/${encodeURIComponent(detail.domain)}/${detail.id}/recommendation-shown?version_token=${encodeURIComponent(detail.version_token)}`, { method: "POST" }).catch(() => {});
  if (detail.reopen_allowed) { const resetReopenPreview = () => { $("reviewReopenPreview").hidden = true; $("reviewReopenSubmit").hidden = true; }; $("reviewReopenReason").onchange = resetReopenPreview; $("reviewReopenNote").oninput = resetReopenPreview; $("reviewReopenPreviewButton").onclick = async () => { try { if (!$("reviewReopenReason").value) throw new Error("اختر سبب إعادة الفتح قبل المعاينة"); const result = await api(`/api/admin/review-workbench/${encodeURIComponent(detail.domain)}/${detail.id}/reopen/preview?version_token=${encodeURIComponent(detail.version_token)}`, { method: "POST" }); detail.reopen_preview = result; $("reviewReopenPreview").innerHTML = `${result.historical_decision_incomplete ? `<strong>${safe(result.historical_notice || "قرار تاريخي — بعض بيانات التدقيق غير متوفرة")}</strong><br>` : ""}<b>الحالة الحالية:</b> ${safe(result.current_status)}<br><b>القرار الأصلي:</b> ${safe(result.original_decision || "غير متوفر في السجل التاريخي")}<br><b>المنفذ الأصلي:</b> ${safe(result.original_actor || "غير متوفر في السجل التاريخي")}<br><b>وقت القرار:</b> ${safe(formatDateTimeLatin(result.original_timestamp) || "غير متوفر في السجل التاريخي")}<br><b>سبب القرار:</b> ${safe(result.original_reason || "غير متوفر في السجل التاريخي")}<br><b>تغيرات الدليل:</b> ${result.current_evidence_changes?.length ? result.current_evidence_changes.map(change => `تغيرت بصمة سجل المصدر ${formatIntegerLatin(change.source_record_id)}`).join("، ") : result.evidence_change_comparison_available ? "لا توجد تغييرات موثقة منذ القرار السابق." : "لا تتوفر لقطة سابقة تسمح بمقارنة الدليل الحالي."}`; $("reviewReopenPreview").hidden = false; $("reviewReopenSubmit").hidden = false; } catch (error) { toast(error.message); } }; $("reviewReopenSubmit").onclick = async () => { try { const reason = $("reviewReopenReason").value; if (!reason) throw new Error("اختر سبب إعادة الفتح"); if (!await appConfirm("إعادة فتح المراجعة مع الاحتفاظ بقرارها السابق في سجل التدقيق؟")) return; await api(`/api/admin/review-workbench/${encodeURIComponent(detail.domain)}/${detail.id}/reopen`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason, note: $("reviewReopenNote").value.trim(), version_token: detail.version_token }) }); $("reviewQueueStatus").value = "OPEN"; if(reviewWorkbench.pilotMode){stampPilotMetric("reopen_used",true);beginPilotFeedback("REOPENED_AFTER_DECISION");toast("أُعيد فتح المراجعة وسُجل السبب والتدقيق. أكمل الملاحظات لتوثيقها في التجربة.");}else{toast("أُعيد فتح المراجعة وسُجل السبب والتدقيق.");await loadReview(`${detail.domain}:${detail.id}`);} } catch (error) { toast(error.message); } }; }  const setDirty = () => { reviewWorkbench.dirty = true; reviewWorkbench.preview = null; $("reviewDecisionPreview").hidden = true; $("reviewSubmitButton").disabled = true; };
  $("reviewDecisionReason").onchange = setDirty; $("recommendationOverrideReason").onchange = setDirty; $("reviewDecisionNote").oninput = setDirty;
  document.querySelectorAll("[data-review-action]").forEach(button => button.onclick = () => { reviewWorkbench.selectedAction = button.dataset.reviewAction; document.querySelectorAll("[data-review-action]").forEach(actionButton => actionButton.classList.toggle("is-selected", actionButton === button)); setDirty(); });
  document.querySelectorAll("[data-review-keep-open]").forEach(button => button.onclick = () => { reviewWorkbench.selectedAction = null; reviewWorkbench.preview = null; reviewWorkbench.dirty = false; document.querySelectorAll("[data-review-action]").forEach(actionButton => actionButton.classList.remove("is-selected")); $("reviewDecisionPreview").hidden = true; $("reviewSubmitButton").disabled = true; toast("ستبقى الحالة مفتوحة للمراجعة؛ لم يُرسل أي تغيير."); });
  $("reviewPreviewButton").onclick = async () => {
    try { if (!reviewWorkbench.selectedAction) throw new Error("اختر إجراءً أولًا"); const response = await api(`/api/admin/review-workbench/${encodeURIComponent(detail.domain)}/${detail.id}/preview?action=${encodeURIComponent(reviewWorkbench.selectedAction)}&version_token=${encodeURIComponent(detail.version_token)}`, { method: "POST" }); reviewWorkbench.preview = response; const el = $("reviewDecisionPreview"); el.innerHTML = `<b>أثر القرار</b><ul>${(response.impacts || []).map(impact => `<li>${safe(impact.entity === "canonical_value" ? `القيمة المعيارية: ${valueText(impact.before)} ← ${valueText(impact.after)}` : impact.note || "ستتغير حالة المراجعة إلى محسومة.")}</li>`).join("")}</ul><small>سيُنشأ سجل تدقيق مرتبط بالحالة والقرار والدليل.</small>`; el.hidden = false; $("reviewSubmitButton").disabled = false; } catch (error) { toast(error.message); }
  };
  $("reviewSubmitButton").onclick = async () => {
    try { const reason = $("reviewDecisionReason").value, note = $("reviewDecisionNote").value.trim(), overrideReason = $("recommendationOverrideReason").value; if (!reason) throw new Error("اختر سبب القرار"); if (reviewWorkbench.detail?.recommendation?.action && reviewWorkbench.selectedAction !== reviewWorkbench.detail.recommendation.action && !overrideReason) throw new Error("سبب تجاوز التوصية مطلوب"); if (!reviewWorkbench.preview) throw new Error("عاين أثر القرار قبل التأكيد"); const chosen = (reviewWorkbench.detail?.allowed_actions || []).find(entry => entry.key === reviewWorkbench.selectedAction), effect = (REVIEW_ACTION_EFFECT[detail.domain] || {})[reviewWorkbench.selectedAction] || ""; if (!await appConfirm(`ستحفظ القرار: «${chosen?.label || reviewWorkbench.selectedAction}». ${effect} يُسجَّل في سجل التدقيق باسمك مع السبب الذي كتبته.`)) return; const fullNote = note ? `${reason} — ${note}` : reason; const url = detail.domain === "location" ? `/api/admin/location-reviews/${detail.id}/${reviewWorkbench.selectedAction}` : detail.domain === "qualification" ? `/api/admin/qualification-reviews/${detail.id}/${reviewWorkbench.selectedAction}` : detail.domain === "duplicate" ? `/api/admin/duplicates/${detail.id}/${reviewWorkbench.selectedAction}` : `/api/admin/conflicts/${detail.id}/${reviewWorkbench.selectedAction}`; await api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: fullNote, version_token: detail.version_token, recommendation_version: detail.recommendation_version, recommendation_override_reason: overrideReason || null, analyst_note: note || null }) }); reviewWorkbench.dirty = false; if (reviewWorkbench.pilotMode) { const metrics=reviewWorkbench.pilotMetrics||pilotCaseMetrics(reviewWorkbench.selected), recommendation=detail.recommendation||{}; metrics.decision_submitted_at=new Date().toISOString(); metrics.recommendation_followed=recommendation.action ? reviewWorkbench.selectedAction===recommendation.action : null; metrics.recommendation_overridden=recommendation.action ? reviewWorkbench.selectedAction!==recommendation.action : false; metrics.override_reason=metrics.recommendation_overridden ? (overrideReason||null) : null; savePilotCaseMetrics(reviewWorkbench.selected,metrics); beginPilotFeedback("RESOLVED"); toast("سُجل القرار البشري. أكمل ملاحظات هذه الحالة لمتابعة التجربة."); } else { toast("تم حفظ القرار وتوثيقه. جارٍ فتح الحالة التالية."); const currentIndex = reviewWorkbench.queue.findIndex(item => reviewItemKey(item) === reviewWorkbench.selected); const preferred = reviewWorkbench.queue[currentIndex + 1] || reviewWorkbench.queue[currentIndex - 1]; await loadReview(preferred ? reviewItemKey(preferred) : null); } } catch (error) { toast(error.message); if (error.message.includes("تحديث هذه الحالة") || error.message.includes("تغيرت التوصية")) loadReviewDetail(reviewWorkbench.selected); }
  };
  const index = reviewWorkbench.queue.findIndex(item => reviewItemKey(item) === reviewWorkbench.selected);
  $("reviewPrevious").onclick = () => moveReview(index - 1); $("reviewNext").onclick = () => moveReview(index + 1); $("reviewBackToQueue").onclick = async () => { if (!reviewWorkbench.dirty || await appConfirm("لديك قرار غير محفوظ. هل تريد تركه؟")) { reviewWorkbench.dirty = false; $("reviewQueueList").scrollIntoView({ behavior: "smooth", block: "start" }); } };
}
async function loadReviewDetail(key) {
  const item = reviewWorkbench.queue.find(row => reviewItemKey(row) === key); if (!item) return;
  reviewWorkbench.selected = key; reviewWorkbench.selectedAction = null; reviewWorkbench.preview = null; reviewWorkbench.dirty = false; renderReviewQueue();
  if(reviewWorkbench.pilotMode){reviewWorkbench.pilotMetrics=pilotCaseMetrics(key);savePilotCaseMetrics(key,reviewWorkbench.pilotMetrics);$("pilotFeedbackPanel").hidden=true;}
  $("reviewDecisionPanel").innerHTML = '<div class="loading">جارٍ تحميل تفاصيل المراجعة والأدلة…</div>';
  if(item.pilot_unavailable){$("reviewDecisionPanel").innerHTML='<div class="review-empty-state">هذه الحالة من العينة الثابتة لكنها غير متاحة حاليًا. لم يتم استبدالها.</div>';return;}
  try { reviewWorkbench.detail = await api(`/api/admin/review-workbench/${encodeURIComponent(item.domain)}/${item.id}`); renderWorkbenchDetail(reviewWorkbench.detail); const pending=JSON.parse(localStorage.getItem(pilotPendingStorageKey)||"null"); if(reviewWorkbench.pilotMode&&pending?.review_id_key===key)beginPilotFeedback(pending.outcome,pending.reason); } catch (error) { $("reviewDecisionPanel").innerHTML = `<div class="review-empty-state">تعذر تحميل تفاصيل المراجعة: ${safe(error.message)}</div>`; }
}
async function moveReview(index) { if (reviewWorkbench.dirty && !await appConfirm("لديك قرار غير محفوظ. هل تريد الانتقال؟")) return; const item = reviewWorkbench.queue[index]; if (item) loadReviewDetail(reviewItemKey(item)); }
window.addEventListener("beforeunload", event => { if (reviewWorkbench.dirty) { event.preventDefault(); event.returnValue = ""; } });
window.addEventListener("keydown", event => { if (!$("view-review")?.classList.contains("active") || event.altKey || event.ctrlKey || event.metaKey) return; if (event.target.matches("input,textarea,select,button")) return; const index = reviewWorkbench.queue.findIndex(item => reviewItemKey(item) === reviewWorkbench.selected); if (event.key === "ArrowDown") { event.preventDefault(); moveReview(index + 1); } else if (event.key === "ArrowUp") { event.preventDefault(); moveReview(index - 1); } });
async function loadReview(selectedKey = reviewWorkbench.selected) {
  try {
    if (reviewWorkbench.dirty && !await appConfirm("لديك قرار غير محفوظ. هل تريد تركه؟")) return;
    reviewWorkbench.dirty = false;
    if (reviewWorkbench.pilotMode) { reviewWorkbench.pilot=await api("/api/admin/review-workbench/pilot"); }
    const queueStatus = reviewWorkbench.pilotMode ? "ALL" : ($("reviewQueueStatus")?.value || "OPEN");
    if (queueStatus !== "OPEN") { reviewWorkbench.batchSelection.clear(); reviewWorkbench.batchPreview = null; }
    const params = new URLSearchParams({ status: queueStatus, domain: reviewWorkbench.pilotMode ? "all" : ($("reviewDomain")?.value || "all"), limit: "1000" });
    const priority = $("reviewPriority")?.value, source = $("reviewSource")?.value, disposition = $("reviewDisposition")?.value || "ACTIONABLE", minAge = $("reviewAgeMin")?.value, maxAge = $("reviewAgeMax")?.value, masterStatus = $("reviewMasterStatus")?.value, evidenceStatus = $("reviewEvidenceStatus")?.value;
    if (priority) params.set("priority", priority); if (source) params.set("source_filter", source); if (minAge) params.set("min_age", minAge); if (maxAge) params.set("max_age", maxAge); if (masterStatus) params.set("master_status", masterStatus); if (evidenceStatus) params.set("evidence_status", evidenceStatus); params.set("exclude_source_recheck", "true"); if (disposition === "SOURCE_RECHECK_REQUIRED") { params.delete("exclude_source_recheck"); params.set("disposition", disposition); } else if (disposition === "ALL") { params.delete("exclude_source_recheck"); params.set("disposition", "ALL"); }
    const [all, validation, operational] = await Promise.all([api("/api/admin/review-queue?status=OPEN&limit=1000"), api("/api/admin/validation-report"), api("/api/admin/review-workbench/metrics")]);
    const open = all.filter(item => item.status === "OPEN"), actionable = open.filter(item => item.disposition !== "SOURCE_RECHECK_REQUIRED"); let result = await api(`/api/admin/review-queue?${params}`);
    if(reviewWorkbench.pilotMode){const phase=reviewWorkbench.pilot?.current_phase||reviewWorkbench.pilot?.active_phase||"A",completed=new Set(reviewWorkbench.pilot?.completed_case_keys||[]);result=(reviewWorkbench.pilot?.cases||[]).filter(entry=>entry.phase===phase).map(entry=>entry.current?{...entry.current,pilot_sequence:entry.pilot_sequence,pilot_phase_sequence:entry.phase_sequence,pilot_phase:entry.phase,pilot_completed:completed.has(entry.review_id_key)}:{domain:entry.type,id:entry.review_id,title:`الحالة غير متاحة · ${entry.review_id_key}`,status:"UNAVAILABLE",disposition:"UNAVAILABLE",priority:"—",master_ids:[],pilot_sequence:entry.pilot_sequence,pilot_phase_sequence:entry.phase_sequence,pilot_phase:entry.phase,pilot_unavailable:true});}
    reviewWorkbench.queue = result; const completed=new Set(reviewWorkbench.pilot?.completed_case_keys||[]),chosen = result.find(item => reviewItemKey(item) === selectedKey) || result.find(item=>!completed.has(reviewItemKey(item))&&!item.pilot_unavailable) || (reviewWorkbench.pilotMode?undefined:result[0]);
    $("reviewOpenTotal").textContent = formatIntegerLatin(open.length); $("reviewCountOpen").textContent = formatIntegerLatin(open.length); $("reviewCountHuman").textContent = formatIntegerLatin(actionable.length); $("reviewCountRecheck").textContent = formatIntegerLatin(open.length - actionable.length);
    for (const level of ["P1", "P2", "P3", "P4"]) $(`reviewCount${level}`).textContent = formatIntegerLatin(actionable.filter(item => item.priority === level).length);
    const sourceSelect = $("reviewSource"), priorSource = sourceSelect.value, sourceOptions = [...new Map(open.filter(item => item.source).map(item => [item.source, item.source])).values()]; sourceSelect.innerHTML = '<option value="">كل المصادر</option>' + sourceOptions.map(value => `<option value="${safe(value)}">${safe(value)}</option>`).join(""); if (sourceOptions.includes(priorSource)) sourceSelect.value = priorSource;
    for(const id of ["reviewPriority","reviewDomain","reviewQueueStatus","reviewSource","reviewDisposition","reviewAgeMin","reviewAgeMax","reviewMasterStatus","reviewEvidenceStatus"])if($(id))$(id).disabled=reviewWorkbench.pilotMode;
    renderReviewQueue();
    if (chosen) await loadReviewDetail(reviewItemKey(chosen)); else { reviewWorkbench.selected = null; reviewWorkbench.detail = null; $("reviewDecisionPanel").innerHTML = reviewWorkbench.pilotMode?'<div class="review-empty-state">اكتملت حالات المرحلة الحالية أو لا تتوفر حالة متاحة. راجع النتائج قبل الانتقال.</div>':'<div class="review-empty-state">لا توجد حالات تطابق المرشحات.</div>'; $("reviewEvidencePanel").innerHTML = '<div class="review-empty-state">ستظهر الأدلة بعد اختيار حالة.</div>'; }
    const gates = validation.gates || validation.results || []; const metrics = Array.isArray(gates) ? gates : Object.entries(gates).map(([key,value]) => ({ key, ...value })); $("validationMetrics").innerHTML = metrics.slice(0, 12).map(item => `<div class="validation-metric"><span>${safe(item.gate_key || item.key || item.name || "فحص")}</span><b>${safe(item.status || "—")}</b></div>`).join("");
    $("reviewOperationalMetrics").innerHTML = [["المراجعات المحسومة خلال 30 يومًا",formatIntegerLatin(operational.resolved_last_30_days)], ["متوسط زمن المعالجة",operational.average_handling_seconds == null ? "غير متاح" : `${formatNumberLatin(operational.average_handling_seconds / 3600)} ساعة`], ["الوسيط الزمني للمعالجة",operational.median_handling_seconds == null ? "غير متاح" : `${formatNumberLatin(operational.median_handling_seconds / 3600)} ساعة`], ["معدل قبول التوصيات",operational.recommendation_acceptance_rate == null ? "لا توجد بيانات توصية" : formatPercentLatin(operational.recommendation_acceptance_rate * 100)], ["معدل تجاوز التوصية",operational.recommendation_override_rate == null ? "لا توجد بيانات توصية" : formatPercentLatin(operational.recommendation_override_rate * 100)], ["الرصيد حسب الأولوية",Object.entries(operational.backlog_by_priority || {}).map(([key,value]) => `${key}: ${formatIntegerLatin(value)}`).join(" · ")]].map(([label,value]) => `<div class="validation-metric"><span>${safe(label)}</span><b>${safe(value)}</b></div>`).join("");
    $("reviewPriority").onchange = () => loadReview(null); $("reviewSource").onchange = () => loadReview(null); $("reviewDisposition").onchange = () => loadReview(null); $("reviewAgeMin").onchange = () => loadReview(null); $("reviewAgeMax").onchange = () => loadReview(null); $("reviewDomain").onchange = () => loadReview(null); $("reviewMasterStatus").onchange = () => loadReview(null); $("reviewEvidenceStatus").onchange = () => loadReview(null); $("reviewQueueStatus").onchange = () => loadReview(null);
  } catch (error) { toast(error.message); }
}
async function loadAlerts() {
  try {
    const status = $("alertStatus").value, alerts = await api(`/api/admin/alerts?status=${encodeURIComponent(status)}`);
    $("emptyAlerts").classList.toggle("show", !alerts.length);
    const sourceNames = Object.fromEntries(state.sources.map(source => [source.id, source.name]));
    const alertNames = { INVESTOR_PENDING_APPROVAL: "مستثمر بانتظار الموافقة", OPPORTUNITY_CREATED: "فرصة جديدة", OPPORTUNITY_UPDATED: "تحديث فرصة", SOURCE_FAILED: "تعذّر تحديث مصدر", SOURCE_WARNING: "تحذير في مصدر", BACKUP_SUCCEEDED: "اكتمل النسخ الاحتياطي", BACKUP_FAILED: "تعذّر النسخ الاحتياطي", SOURCE_RECOVERED: "عاد المصدر للعمل" };
    const severityNames = { INFO: "معلومة", WARNING: "تنبيه", HIGH: "أهمية عالية", CRITICAL: "حرج" };
    $("alertsList").innerHTML = alerts.map(alert => {
      const payload = alert.payload && typeof alert.payload === "object" ? alert.payload : {}, critical = ["CRITICAL", "HIGH"].includes(String(alert.severity).toUpperCase());
      const sourceName = sourceNames[alert.source_id] || (payload.primary_source ? String(payload.primary_source) : "النظام");
      let description = payload.title || "";
      if (alert.type === "SOURCE_FAILED" || alert.type === "SOURCE_WARNING") description = `${statusLabel(payload.status)}${payload.consecutive_failures ? ` · ${Number(payload.consecutive_failures).toLocaleString("en-US-u-nu-latn")} محاولات متتالية` : ""}`;
      else if (alert.type.startsWith("BACKUP_")) description = payload.size_bytes ? `حجم النسخة ${Math.round(Number(payload.size_bytes) / 1048576 * 10) / 10} ميغابايت` : "حالة النسخ الاحتياطي";
      const facts = [payload.owner, payload.sector, payload.location, payload.deadline && `آخر موعد ${payload.deadline}`].filter(Boolean).map(safe).join(" · ");
      const link = payload.official_url ? `<a href="${safe(payload.official_url)}" target="_blank" rel="noreferrer">فتح المصدر الأصلي ↗</a>` : "";
      return `<article class="alert-card ${critical ? "critical" : ""}"><span class="alert-mark" aria-hidden="true">◇</span><div class="alert-copy"><b>${safe(alertNames[alert.type] || statusLabel(alert.type))} · ${safe(severityNames[alert.severity] || alert.severity)}</b><p>${safe(sourceName)}${description ? ` · ${safe(description)}` : ""}</p>${facts ? `<small>${facts}</small>` : ""}${link}<small class="alert-time">${date(alert.created_at)}</small></div><div class="alert-actions">${alert.status === "OPEN" ? `<button data-alert="${alert.id}" data-action="acknowledge">تم الاطلاع</button>` : ""}${alert.status !== "RESOLVED" ? `<button data-alert="${alert.id}" data-action="resolve">تمت المعالجة</button>` : ""}</div></article>`;
    }).join("");
    document.querySelectorAll("[data-alert]").forEach(button => button.onclick = async () => { try { await api(`/api/admin/alerts/${button.dataset.alert}/${button.dataset.action}`, { method: "POST" }); loadAlerts(); } catch (error) { toast(error.message); } });
  } catch (error) { toast(error.message); }
}

async function loadAdmin() {
  api("/api/staff/sources?scope=all").then(all => { const hidden = all.filter(source => source.al_ahsa_scope && !source.al_ahsa_scope.visible); $("hiddenSourcesList").innerHTML = hidden.length ? hidden.map(source => `<div class="admin-metric"><span>${safe(source.name)}</span><b>${safe(source.al_ahsa_scope.reason)} · مساهمات: ${Number(source.al_ahsa_scope.ever_masters).toLocaleString("en-US-u-nu-latn")}</b></div>`).join("") : "<div>لا توجد مصادر مخفية.</div>"; }).catch(() => {});
  try {
    const [system, schedules, users, dq] = await Promise.all([api("/api/admin/system-status"), api("/api/admin/schedules"), api("/api/admin/users"), api("/api/admin/data-quality/latest")]);
    const labels = { api: "واجهة المنصة", database: "قاعدة البيانات", redis: "قائمة المهام", workers: "العاملون", scheduler: "الجدولة", queue_depth: "مهام بالانتظار", database_size_bytes: "حجم قاعدة البيانات", raw_observations: "سجلات المصدر", sync_jobs: "عمليات المزامنة", attachments_size_bytes: "حجم المرفقات", pool: "اتصالات قاعدة البيانات", last_backup: "آخر نسخة احتياطية" };
    const serviceValue = (key, value) => {
      if (value === null || value === undefined) return "غير متاح";
      if (key === "last_backup" && typeof value === "object") return `${statusLabel(value.status)}${value.completed_at ? ` · ${date(value.completed_at)}` : ""}`;
      if (key === "pool") return "سليم";
      if (typeof value === "object") return Array.isArray(value) ? `${countedNoun(value.length, "عنصر", null, value.length.toLocaleString("en-US-u-nu-latn"))}` : "متاح";
      if (typeof value === "boolean") return value ? "نعم" : "لا";
      if (typeof value === "string" && ["ok", "ready", "healthy", "connected"].includes(value.toLowerCase())) return "سليم";
      if (key.endsWith("_bytes") && Number.isFinite(Number(value))) return `${(Number(value) / 1048576).toFixed(1)} ميغابايت`;
      return String(value);
    };
    $("systemStatus").innerHTML = Object.entries(system).map(([key, value]) => `<div class="admin-metric"><span>${safe(labels[key] || key.replaceAll("_", " "))}</span><b>${safe(serviceValue(key, value))}</b>${value && typeof value === "object" || key === "pool" ? `<details class="admin-tech"><summary>تفاصيل تقنية</summary><pre dir="ltr">${safe(typeof value === "object" ? JSON.stringify(value, null, 2) : String(value))}</pre></details>` : ""}</div>`).join("");
    const dqStatus = dq.status || (dq.counts?.fail ? "FAIL" : dq.counts?.warning ? "WARNING" : "PASS");
    const dqStatusLabel = ({ PASS: "سليم", WARNING: "تحذيرات", FAIL: "إخفاق", NOT_RUN: "لم يُشغّل" })[dqStatus] || dqStatus;
    $("dqRunMeta").textContent = dq.completed_at ? `آخر تشغيل: ${date(dq.completed_at)} · النطاق: ${safe(dq.scope || "—")}` : "لم يُسجّل فحص بعد.";
    $("dqStatusSummary").innerHTML = [["الحالة",dqStatusLabel],["ناجحة",dq.counts?.pass ?? 0],["تحذيرات",dq.counts?.warning ?? 0],["إخفاقات",dq.counts?.fail ?? 0]].map(([label,value]) => `<div class="admin-metric"><span>${safe(label)}</span><b>${safe(value)}</b></div>`).join("");
    const dqFailures = [...(dq.failed_gates || []), ...(dq.warning_gates || [])];
    $("dqFailureDetails").innerHTML = dqFailures.length ? `<details><summary>تفاصيل الحالات (${dqFailures.length.toLocaleString("en-US-u-nu-latn")})</summary>${dqFailures.map(gate => `<div class="dq-failure ${gate.status === "FAIL" ? "is-fail" : "is-warning"}"><b>${safe(gate.gate_key)}</b><span>${safe(gate.domain)} · ${safe(gate.status)}</span><small>${safe(gate.message || "")}</small>${gate.sample_ids?.length ? `<small>معرّفات: ${safe(gate.sample_ids.join("، "))}</small>` : ""}</div>`).join("")}</details>` : '<p class="dq-clear">لا توجد إخفاقات أو تحذيرات في آخر تشغيل.</p>';
    $("scheduleList").innerHTML = (schedules.sources || []).map(item => `<div class="schedule-row"><b>${safe(state.sources.find(source => source.key === item.source_key)?.name || item.source_key)}</b><span>${item.enabled ? "مفعّل" : "متوقف"}</span><span>كل ${Number(item.interval_minutes).toLocaleString("en-US-u-nu-latn")} دقيقة</span><span>آخر تشغيل: ${date(item.last_run)}</span><span>الحالة: ${safe(statusLabel(item.health))}</span></div>`).join("") || '<div class="loading">لا توجد جداول مصادر.</div>';
    $("userList").innerHTML = users.map(user => `<div class="user-row"><b>${safe(user.display_name)}</b><span>${safe(user.email)}</span><span>${roleLabel(user.role, window.roleLabels?.[user.role])} · ${user.is_active ? "نشط" : "معطّل"}</span>${user.kind === "investor" ? "" : `<button class="button button-quiet" data-rename-user="${user.id}" data-name="${safe(user.display_name)}">تعديل الاسم</button>`}${user.kind === "investor" ? `<a class="button button-quiet" href="?view=investors&tab=database">عرض في صفحة المستثمرين</a>${hasPerm("investors_approve") && user.status !== "DELETED" ? investorControlsMarkup(user) : ""}` : user.id === state.user?.id ? "<small>الحساب الحالي</small>" : `${user.is_active ? `<button class="button button-quiet" data-disable-user="${user.id}">تعطيل الحساب</button>` : `<button class="button button-quiet" data-enable-user="${user.id}">إعادة التفعيل</button>`}<button class="button button-quiet" data-delete-user="${user.id}" data-email="${safe(user.email)}">حذف نهائي</button>`}</div>`).join("") || '<div class="loading">لا يوجد مستخدمون.</div>';
    document.querySelectorAll("[data-rename-user]").forEach(button => button.onclick = async () => {
      const id = button.dataset.renameUser;
      const name = await appPrompt("اكتب الاسم الظاهر للحساب كما سيظهر في المنصة.", button.dataset.name || "", { title: "الاسم الظاهر", label: "الاسم الظاهر", confirmText: "حفظ" });
      if (name === null) return;
      if (!name.trim()) { toast("اكتب الاسم الظاهر ولا يُترك فارغاً."); return; }
      try { await api(`/api/admin/users/${id}/display-name`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ display_name: name.trim() }) }); toast("تم حفظ الاسم الظاهر"); loadAdmin(); } catch (error) { toast(error.message); }
    });
    document.querySelectorAll("[data-investor-delete]").forEach(button => button.onclick = () => investorDeletionRequest(button.dataset.investorDelete));
    document.querySelectorAll("[data-investor-cancel-deletion]").forEach(button => button.onclick = () => investorDeletionCancel(button.dataset.investorCancelDeletion));
    document.querySelectorAll("[data-investor-active]").forEach(button => button.onclick = async () => { const active = button.dataset.nextActive === "true"; if (!await appConfirm(active ? "سيُفعّل هذا الحساب الاستثماري. هل تريد المتابعة؟" : "سيُعطّل هذا الحساب الاستثماري وتُنهى جلساته. هل تريد المتابعة؟")) return; try { await api(`/api/admin/investors/${button.dataset.investorActive}/status`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ active }) }); toast(active ? "تم تفعيل الحساب" : "تم تعطيل الحساب"); loadAdmin(); } catch (error) { toast(error.message); } });
    document.querySelectorAll("[data-disable-user]").forEach(button => button.onclick = async () => { if (!await appConfirm("سيُعطّل هذا الحساب وتُنهى جلساته الحالية. يبقى في القائمة معطّلًا، ويمكن إعادة تفعيله. هل تريد المتابعة؟")) return; try { await api(`/api/admin/users/${button.dataset.disableUser}/disable?confirm=true`, { method: "POST" }); toast("تم تعطيل الحساب"); loadAdmin(); } catch (error) { toast(error.message); } });
    document.querySelectorAll("[data-enable-user]").forEach(button => button.onclick = async () => { if (!await appConfirm("سيُعاد تفعيل هذا الحساب وتستطيع الدخول من جديد. هل تريد المتابعة؟")) return; try { await api(`/api/admin/users/${button.dataset.enableUser}/enable?confirm=true`, { method: "POST" }); toast("تمت إعادة تفعيل الحساب"); loadAdmin(); } catch (error) { toast(error.message); } });
    document.querySelectorAll("[data-delete-user]").forEach(button => button.onclick = async () => {
      const id = button.dataset.deleteUser, email = button.dataset.email || "";
      if (!await appConfirm(`سيُحذف هذا الحساب نهائيًا (${email}): ينتهي كل دخول له، وتُزال بياناته الشخصية. لا يمكن التراجع عن الحذف. تبقى سجلات ما قام به من إجراءات ومراجعات، تظهر باسم «مستخدم محذوف».`, { title: "حذف نهائي للحساب", confirmText: "متابعة" })) return;
      const typed = await appPrompt(`للتأكيد، اكتب البريد الإلكتروني للحساب: ${email}`, "", { title: "تأكيد الحذف النهائي", label: "البريد الإلكتروني", confirmText: "حذف نهائي" });
      if (typed === null) return;
      if (typed.trim().toLowerCase() !== email.toLowerCase()) { toast("البريد المكتوب لا يطابق الحساب، ولم يُحذف شيء."); return; }
      try { await api(`/api/admin/users/${id}/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirm_email: typed.trim() }) }); toast("تم الحذف النهائي للحساب"); loadAdmin(); } catch (error) { toast(error.message); }
    });
  } catch (error) { toast(error.message); }
}

async function syncOne(key, button) {
  if (button) { button.disabled = true; button.textContent = "جارٍ التحديث…"; }
  toast("بدأت مزامنة المصدر؛ قد تستغرق لحظات.");
  try { const result = await api(`/api/admin/sources/${encodeURIComponent(key)}/sync`, { method: "POST" }); if (result.status === "QUEUED") { toast("أُضيفت المزامنة إلى قائمة الانتظار"); if (state.view === "activity") await loadJobs(); return; } toast(`اكتملت المزامنة · من الأحساء: ${countedNoun(result.ahsa_count ?? 0, "فرصة")} · الجديدة: ${countedNoun(result.new_count ?? 0, "فرصة")}${result.error ? " · " + result.error : ""}`); await loadDashboard(); if (state.view === "sources") await loadSources(); if (state.view === "activity") await loadJobs(); }
  catch (error) { toast(error.message); }
  finally { if (button) { button.disabled = false; button.textContent = "مزامنة الآن"; } }
}
async function syncAll() { try { const sources = state.sources.filter(source => source.enabled); for (const source of sources) await syncOne(source.key); await loadDashboard(); } catch (error) { toast(error.message); } }
async function toggleSource(button) { const enabled = button.dataset.enabled !== "true"; if (!await appConfirm(enabled ? "تأكيد تفعيل هذا المصدر؟" : "تأكيد إيقاف هذا المصدر؟")) return; try { await api(`/api/admin/sources/${button.dataset.toggle}?enabled=${enabled}&confirm=true`, { method: "PATCH" }); await loadSources(); toast(enabled ? "تم تفعيل المصدر" : "تم إيقاف المصدر"); } catch (error) { toast(error.message); } }
function date(value) { return formatDateTimeLatin(value); }
function safeExternalHref(value) {
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase().replace(/\.$/, "");
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return "";
    if (url.port && url.port !== (url.protocol === "http:" ? "80" : "443")) return "";
    if (/^(?:localhost|.*\.localhost|.*\.local|.*\.internal|.*\.test)$/.test(host)) return "";
    if (/^(?:0|10|127|169\.254|192\.168)\./.test(host)) return "";
    const ipv4 = host.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
    if (ipv4) {
      const octets = ipv4.slice(1).map(Number);
      if (octets.some(value => value > 255) || octets[0] === 0 || octets[0] === 10 || octets[0] === 127
          || (octets[0] === 169 && octets[1] === 254) || (octets[0] === 172 && octets[1] >= 16 && octets[1] <= 31)
          || (octets[0] === 192 && octets[1] === 168) || (octets[0] === 100 && octets[1] >= 64 && octets[1] <= 127)) return "";
    }
    if (/^(?:\[)?(?:::1|::|fc[0-9a-f:]*|fd[0-9a-f:]*|fe[89ab][0-9a-f:]*)\]?$/.test(host)) return "";
    const sensitiveQueryKeys = new Set(["access_token", "access-token", "accesskeyid", "api-key", "api_key", "apikey", "auth", "authorization", "client_secret", "credential", "jwt", "key",
      "oauth_token", "secret", "session", "sessionid", "signature", "sig", "token", "x-amz-credential", "x-amz-signature",
      "x-amz-security-token", "x-goog-credential", "x-goog-signature"]);
    for (const [key] of url.searchParams) if (sensitiveQueryKeys.has(key.toLowerCase())) return "";
    for (const [key] of new URLSearchParams(url.hash.slice(1))) if (sensitiveQueryKeys.has(key.toLowerCase())) return "";
    return url.href;
  }
  catch { return ""; }
}
function documentCategoryLabel(category) {
  return ({ TERMS_AND_CONDITIONS_BOOKLET: "كراسة الشروط والمواصفات", TENDER_SPECIFICATIONS: "مواصفات المنافسة", DRAFT_CONTRACT: "مسودة عقد", SITE_MAP: "خريطة الموقع", TECHNICAL_ATTACHMENT: "مرفق فني", INVESTMENT_BROCHURE: "كتيب استثماري", GENERAL_ATTACHMENT: "مرفق عام", UNKNOWN_DOCUMENT_TYPE: "نوع المستند غير محدد" })[category] || "نوع المستند غير محدد";
}
function bookletBadgeMarkup(booklet) {
  const level = booklet?.level;
  if (level === "DIRECT_DOWNLOAD") return `<span class="booklet-badge booklet-badge-direct" title="كراسة الشروط والمواصفات متاحة للتحميل من المصدر الرسمي">كراسة متاحة للتحميل</span>`;
  if (level === "PURCHASE_REQUIRED") return `<span class="booklet-badge booklet-badge-purchase" title="يلزم شراء كراسة الشروط والمواصفات من المصدر الرسمي">كراسة للشراء</span>`;
  return "";
}
// Booklet price (display attribute, derived from the source's price field). Free and paid never imply the access channel.
// The amount is shown only when the backend returned it (verified currency); otherwise the class label alone.
function bookletPriceActionLabel(price) { return price?.class === "PAID" ? "شراء الكراسة من منصة فرص" : "تنزيل الكراسة من منصة فرص"; }
// Rent per square metre (TempRental): kept apart from the booklet price; the unit is not stated on the source.
function rentMarkup(rent) {
  if (!rent) return "";
  return `<span class="booklet-badge booklet-price-rent">${safe(rent.display)}</span>`;
}
function opportunityPriceMarkup(price) {
  if (!price) return "";
  const url = safeExternalHref(price.official_page_url);
  const kind = price.class === "PAID" ? "paid" : price.class === "FREE" ? "free" : "none";
  const action = url && price.class !== "NO_BOOKLET" ? `<a class="booklet-price-action" href="${safe(url)}" target="_blank" rel="noopener noreferrer" data-price-action>${safe(bookletPriceActionLabel(price))}</a>` : "";
  return `<span class="booklet-badge booklet-price-${kind}">${safe(price.display)}</span>${action}`;
}
function bookletPriceBlock(price, rent) {
  if (!price && !rent) return "";
  const url = price && price.class !== "NO_BOOKLET" ? safeExternalHref(price.official_page_url) : null;
  const action = url ? `<a class="document-action document-action-primary" href="${safe(url)}" target="_blank" rel="noopener noreferrer">${safe(bookletPriceActionLabel(price))}</a>` : "";
  const note = price && price.note ? `<p class="document-participation" role="note">${safe(price.note)}</p>` : "";
  const booklet = price ? `<p class="document-price"><b>${safe(price.display)}</b></p>${note}${action}` : "";
  const rentLine = rent ? `<p class="document-price"><b>${safe(rent.display)}</b></p>` : "";
  return `<div class="booklet-price-block">${booklet}${rentLine}</div>`;
}
function documentFileFacts(document) {
  const type = String(document.file_content_type || "").toLowerCase();
  const label = type.includes("pdf") ? "PDF" : type.includes("officedocument") ? "Office" : type.includes("msword") ? "Word" : "";
  const bytes = Number(document.file_size_bytes);
  const size = Number.isFinite(bytes) && bytes > 0 ? (bytes >= 1048576 ? `${(bytes / 1048576).toLocaleString("en-US", { maximumFractionDigits: 1 })} MB` : `${Math.max(1, Math.round(bytes / 1024)).toLocaleString("en-US")} KB`) : "";
  return [label && `نوع الملف: <b dir="ltr">${safe(label)}</b>`, size && `الحجم: <b dir="ltr">${safe(size)}</b>`].filter(Boolean).join(" · ");
}
function bookletPriceMarkup(document) {
  const amount = document.booklet_price_amount;
  if (amount === null || amount === undefined || document.currency !== "SAR") return "";
  return `<p class="document-price"><small>سعر الكراسة:</small> <b dir="ltr">${safe(Number(amount).toLocaleString("en-US"))}</b> ريال سعودي</p>`;
}
function renderBookletDocument(document, externalLink) {
  const level = document.investor_access_level;
  const source = safe(document.source_name || "المصدر الرسمي");
  const verified = document.last_verified_at ? `آخر تحقق: ${safe(date(document.last_verified_at))}` : "آخر تحقق: غير متاح";
  const attribution = `<small class="document-source-attribution">المصدر: ${source}</small>`;
  const price = bookletPriceMarkup(document);
  const purchaseRequired = document.participation_requirement === "PURCHASE_REQUIRED_FOR_PARTICIPATION";
  let body = "", action = "", badge = "";
  if (level === "DIRECT_DOWNLOAD") {
    badge = `<span class="document-level-badge document-level-direct">تحميل مباشر</span>`;
    const facts = documentFileFacts(document);
    body = facts ? `<p class="document-file-facts">${facts}</p>` : "";
    if (purchaseRequired) {
      body += `<p class="document-participation" role="note">يلزم شراء الكراسة للتقديم على المنافسة</p>`;
    }
    body += price;
    action = externalLink(document.link_url, "تحميل الكراسة للاطلاع", "primary")
      + (purchaseRequired ? externalLink(document.official_purchase_url || document.source_opportunity_url, "صفحة الشراء لدى المصدر الرسمي", "quiet") : "");
  } else if (level === "PURCHASE_REQUIRED") {
    badge = `<span class="document-level-badge document-level-purchase">تتطلب الشراء</span>`;
    body = `<p class="document-participation" role="note">يلزم شراء الكراسة للتقديم على المنافسة</p>${price}`;
    action = externalLink(document.official_purchase_url || document.link_url, "شراء الكراسة من المصدر الرسمي", "primary");
  } else {
    badge = `<span class="document-level-badge document-level-page">صفحة رسمية</span>`;
    body = `<p class="document-access-note" role="note">رابط تحميل الكراسة غير متاح حاليًا</p>`;
    action = externalLink(document.link_url, "عرض الفرصة لدى المصدر الرسمي", "primary");
  }
  return `<article class="opportunity-document-card booklet-card" data-booklet-level="${safe(level)}"><div class="document-card-heading"><div><b>${safe(document.title || "كراسة الشروط والمواصفات")}</b><small>كراسة الشروط والمواصفات · ${source}</small></div>${badge}</div>${body}${attribution}<small class="document-verification">${verified}</small>${action ? `<div class="document-actions">${action}</div>` : ""}</article>`;
}
function renderContractDocument(document, externalLink) {
  const source = safe(document.source_name || "المصدر الرسمي");
  const verified = document.last_verified_at ? `آخر تحقق: ${safe(date(document.last_verified_at))}` : "آخر تحقق: غير متاح";
  const facts = documentFileFacts(document);
  return `<article class="opportunity-document-card contract-card" data-document-category="DRAFT_CONTRACT"><div class="document-card-heading"><div><b>مسودة العقد</b><small>نموذج العقد · ${source}</small></div><span class="document-level-badge document-level-direct">تحميل مباشر</span></div>${facts ? `<p class="document-file-facts">${facts}</p>` : ""}<small class="document-source-attribution">المصدر: ${source}</small><small class="document-verification">${verified}</small><div class="document-actions">${externalLink(document.link_url, "تحميل مسودة العقد للاطلاع", "primary")}</div></article>`;
}
function renderOpportunityDocuments(item) {
  const documents = Array.isArray(item.documents) ? item.documents : [];
  const externalLink = (url, label, kind = "quiet") => {
    const href = safeExternalHref(url);
    return href ? `<a class="document-action document-action-${kind}" href="${safe(href)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${safe(label)}</a>` : "";
  };
  const priceBlock = bookletPriceBlock(item.booklet_price, item.rent_per_m2);
  if (!documents.length) return priceBlock ? `<section class="opportunity-documents" aria-label="قيمة الكراسة">${priceBlock}</section>` : "";
  const booklets = documents.filter(document => document.document_category === "TERMS_AND_CONDITIONS_BOOKLET" && ["DIRECT_DOWNLOAD", "PURCHASE_REQUIRED", "OFFICIAL_PAGE_ONLY"].includes(document.investor_access_level));
  const contracts = documents.filter(document => document.document_category === "DRAFT_CONTRACT" && document.investor_access_level === "DIRECT_DOWNLOAD");
  const others = documents.filter(document => !booklets.includes(document) && !contracts.includes(document));
  const cards = booklets.map(document => renderBookletDocument(document, externalLink)).join("")
    + contracts.map(document => renderContractDocument(document, externalLink)).join("")
    + legacyDocumentCards(others, externalLink);
  return `<section class="opportunity-documents" aria-labelledby="opportunityDocumentsTitle">${priceBlock}<header><div><span class="section-kicker">المستندات والمصادر</span><h3 id="opportunityDocumentsTitle">مستندات الفرصة الاستثمارية</h3></div></header><div class="opportunity-document-list">${cards}</div></section>`;
}
function legacyDocumentCards(documents, externalLink) {
  if (!documents.length) return "";
  return documents.map(document => {
    const title = safe(document.title || "مستند رسمي");
    const source = safe(document.source_name || "المصدر الرسمي");
    const category = documentCategoryLabel(document.document_category);
    const price = document.booklet_price_amount !== null && document.booklet_price_amount !== undefined && document.currency
      ? `<p class="document-price"><small>سعر الكراسة</small><b dir="ltr">${safe(Number(document.booklet_price_amount).toLocaleString("en-US"))} ${safe(document.currency)}</b></p>` : "";
    const directDownloadUnavailable = document.direct_download_status === "UNAVAILABLE"
      && document.document_category === "TERMS_AND_CONDITIONS_BOOKLET"
      && document.rights_status === "SOURCE_PAGE_LINK_ONLY";
    const directDownloadNote = directDownloadUnavailable
      ? `<p class="document-access-note" role="note">رابط تحميل الكراسة غير متاح حاليًا</p>` : "";
    const participation = document.participation_requirement === "PURCHASE_REQUIRED_FOR_PARTICIPATION"
      ? `<p class="document-participation" role="note">يلزم شراء الكراسة للتقديم على المنافسة</p>`
      : document.participation_requirement === "PURCHASE_NOT_REQUIRED_CONFIRMED"
        ? `<p class="document-access-note">لا يلزم شراء الكراسة للتقديم وفق التحقق المسجل.</p>` : "";
    const actions = [];
    const link = safeExternalHref(document.link_url);
    if (link) {
      if (document.rights_status === "DIRECT_LINK_APPROVED" && document.access_status === "PUBLIC_DIRECT_DOWNLOAD" && document.link_verification_status === "VERIFIED_PUBLIC") {
        const label = document.document_category === "TERMS_AND_CONDITIONS_BOOKLET" ? "تحميل الكراسة" : "عرض المستند";
        actions.push(externalLink(link, label, "primary"));
      } else if (document.access_status === "LOGIN_REQUIRED") {
        actions.push(externalLink(link, "يلزم تسجيل الدخول لدى المصدر"));
      } else if (document.access_status === "PAYMENT_REQUIRED_FOR_DOCUMENT") {
        actions.push(externalLink(link, "الحصول على الكراسة من المصدر الرسمي"));
      } else if (document.rights_status === "SOURCE_PAGE_LINK_ONLY" && document.access_status === "PUBLIC_SOURCE_PAGE") {
        actions.push(externalLink(link, directDownloadUnavailable ? "عرض الفرصة لدى المصدر الرسمي" : "زيارة المصدر الرسمي"));
      } else {
        actions.push(externalLink(link, "زيارة المصدر الرسمي"));
      }
    }
    const purchase = document.official_purchase_url && (document.participation_requirement === "PURCHASE_REQUIRED_FOR_PARTICIPATION"
      || document.access_status === "PAYMENT_REQUIRED_FOR_DOCUMENT")
      ? externalLink(document.official_purchase_url, "شراء الكراسة عبر المصدر الرسمي", "primary") : "";
    if (purchase) actions.push(purchase);
    const lastVerified = document.last_verified_at ? `آخر تحقق: ${safe(date(document.last_verified_at))}` : "حالة التحقق: موثق في السجل";
    return `<article class="opportunity-document-card"><div class="document-card-heading"><div><b>${title}</b><small>${safe(category)} · ${source}</small></div><span class="document-verified-badge">موثق</span></div>${price}${directDownloadNote}${participation}<small class="document-verification">${lastVerified}</small>${actions.length ? `<div class="document-actions">${actions.join("")}</div>` : ""}</article>`;
  }).join("");
}
async function showDetail(id) {
  try {
    const item = await api(`/api/opportunities/${id}`);
  const documentsMarkup = renderOpportunityDocuments(item);
  $("modalBody").innerHTML = renderOpportunityDetail(item, documentsMarkup);
    $("modal").classList.add("show"); $("modal").setAttribute("aria-hidden", "false"); $("modalClose").focus();
  } catch (error) { toast(error.message); }
}

$("modalClose").onclick = () => { $("modal").classList.remove("show"); $("modal").setAttribute("aria-hidden", "true"); };
$("modal").onclick = event => { if (event.target === $("modal")) $("modalClose").click(); };
document.addEventListener("keydown", event => {
  const modal = $("modal");
  if (!modal.classList.contains("show")) return;
  if (event.key === "Escape") { $("modalClose").click(); return; }
  if (event.key !== "Tab") return;
  const focusable = [...modal.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')].filter(element => element.getClientRects().length);
  if (!focusable.length) { event.preventDefault(); $("modalClose").focus(); return; }
  const first = focusable[0], last = focusable[focusable.length - 1];
  if (event.shiftKey && (document.activeElement === first || !modal.contains(document.activeElement))) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && (document.activeElement === last || !modal.contains(document.activeElement))) { event.preventDefault(); first.focus(); }
});
$("searchInput").oninput = () => { state.opportunityPage = 0; clearTimeout(state.searchTimer); state.searchTimer = setTimeout(() => { updateOpportunityUrl(); loadOpportunities(); }, 250); };
function updateOpportunityUrl() {
  const params = new URLSearchParams(); params.set("view", "opportunities");
  for (const [key,id] of [["sector","sectorFilter"],["activity","activityFilter"],["sub_activity","subActivityFilter"],["subsector","subsectorFilter"],["status","statusFilter"],["lifecycle","lifecycleFilter"],["archive","archiveFilter"],["booklet","bookletFilter"],["price_class","priceFilter"],["owner","ownerFilter"],["source","sourceFilter"],["opportunity_type","typeFilter"],["investment_model","investmentModelFilter"],["asset_facility_type","assetFacilityTypeFilter"]]) {
    const value = $(id).value;
    if (key === "sector" && value === aggregatedOtherSectorValue) {
      const grouped = new URLSearchParams(location.search).get("sector_values"); if (grouped) params.set("sector_values", grouped);
    } else if (value) params.set(key,value);
  }
  if ($("relistedFilter").checked) params.set("relisted", "1");
  if (state.tableGeo?.enabled) for (const [key, value] of Object.entries(state.tableGeo.read())) if (value) params.set(key, value);
  if (state.sortBy) { params.set("sort_by", state.sortBy); params.set("sort_order", state.sortOrder); }
  for (const key of ["period","deadline_after","deadline_before","deadline_status","created_after","created_before","map_ids"]) { const value = new URLSearchParams(location.search).get(key); if (value) params.set(key,value); }
  if (!state.tableGeo?.enabled) for (const key of ["region_id","governorate_id","city_id","geographic_scope"]) { const value = new URLSearchParams(location.search).get(key); if (value) params.set(key,value); }
  const q = $("searchInput").value; if (q) params.set("q",q);
  history.replaceState(null,"",`${location.pathname}?${params.toString()}`);
}
["sectorFilter","activityFilter","subActivityFilter","subsectorFilter","statusFilter","lifecycleFilter","archiveFilter","kindFilter","bookletFilter","priceFilter","relistedFilter","ownerFilter","sourceFilter","typeFilter","investmentModelFilter","assetFacilityTypeFilter"].forEach(id => $(id).addEventListener("change", () => { state.opportunityPage = 0; updateOpportunityUrl(); loadOpportunities(); }));
document.querySelectorAll("#view-opportunities [data-sort-key]").forEach(button => button.addEventListener("click", () => {
  const key=button.dataset.sortKey;
  state.sortOrder=state.sortBy===key?(state.sortOrder==="asc"?"desc":"asc"):"asc";
  state.sortBy=key; state.opportunityPage=0; updateOpportunityUrl(); loadOpportunities();
  document.querySelectorAll("#view-opportunities [data-sort-key]").forEach(button=>button.removeAttribute("aria-sort"));
  button.setAttribute("aria-sort",state.sortOrder==="asc"?"ascending":"descending");
  button.setAttribute("aria-label",`${button.dataset.sortLabel} · ${state.sortOrder==="asc"?"تصاعدي":"تنازلي"}`);
  button.textContent=`${button.dataset.sortLabel} ${state.sortOrder==="asc"?"↑":"↓"}`;
}));
$("previousPage").onclick = () => { if (state.opportunityPage > 0) { state.opportunityPage--; loadOpportunities(); } };
$("nextPage").onclick = () => { state.opportunityPage++; loadOpportunities(); };
$("resetFilters").onclick = async () => { $("searchInput").value = ""; $("relistedFilter").checked = false; for (const id of ["sectorFilter","activityFilter","subActivityFilter","subsectorFilter","statusFilter","lifecycleFilter","archiveFilter","kindFilter","bookletFilter","priceFilter","ownerFilter","sourceFilter","typeFilter","investmentModelFilter","assetFacilityTypeFilter"]) $(id).value = ""; if (state.tableGeo?.enabled) await state.tableGeo.reset(); state.sortBy="";state.sortOrder="desc";document.querySelectorAll("#view-opportunities [data-sort-key]").forEach(button=>button.textContent=button.dataset.sortLabel);document.querySelectorAll("#view-opportunities [data-sort-key]").forEach(button=>button.removeAttribute("aria-sort"));state.opportunityPage = 0; state.opportunityFiltersInitialized = true; history.replaceState(null,"",`${location.pathname}?view=opportunities`); loadOpportunities(); };
$("alertStatus").onchange = loadAlerts; $("adminRefresh").onclick = loadAdmin;
$("dqRunNow").onclick = async () => { const button=$("dqRunNow");button.disabled=true;button.textContent="جارٍ الفحص…";try{await api("/api/admin/data-quality/run?scope=full",{method:"POST"});toast("اكتمل فحص جودة البيانات");await loadAdmin();}catch(error){toast(error.message);}finally{button.disabled=false;button.textContent="تشغيل فحص كامل";} };
document.querySelectorAll("[data-operation]").forEach(button => button.onclick = async () => { const action = button.dataset.operation; if (!await appConfirm(action === "pause-schedules" ? "إيقاف جداول المزامنة لجميع المصادر؟" : "استئناف جداول المزامنة لجميع المصادر؟")) return; try { await api(`/api/admin/operations/${action}`, { method: "POST" }); toast("تم تحديث حالة الجداول"); loadAdmin(); } catch (error) { toast(error.message); } });
$("userCreateForm").onsubmit = async event => { event.preventDefault(); const payload = Object.fromEntries(new FormData(event.currentTarget).entries()); try { await api("/api/admin/users", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }); event.currentTarget.reset(); toast("تم إنشاء المستخدم"); loadAdmin(); } catch (error) { toast(error.message); } };
$("refreshBtn").onclick = () => { loadDashboard(); if (state.view === "opportunities" && state.tab === "analysis") loadDataDashboard(); toast("تم تحديث لوحة المؤشرات"); };
["syncAll", "syncAll2", "syncAll3", "firstSync"].forEach(id => { if ($(id)) $(id).onclick = syncAll; });
$("alertStatus").value = "OPEN";
$("loginDialog").addEventListener("click", event => { if (event.target === $("loginDialog")) $("loginDialog").close(); });
async function changeSourceInterval(button) { const value = Number(await appPrompt("الفاصل بالدقائق", button.dataset.currentInterval)); if (!Number.isInteger(value) || value < 15 || value > 10080) return; if (!await appConfirm("تأكيد تحديث جدول هذا المصدر؟")) return; try { await api(`/api/admin/sources/${encodeURIComponent(button.dataset.interval)}?interval_minutes=${value}&confirm=true`, { method: "PATCH" }); toast("تم تحديث الجدول"); await loadSources(); } catch (error) { toast(error.message); } }
// On narrow screens the top bar shows only the status dot; the full text is the tooltip (and the screen-reader label).
function setTopbarUpdateTooltip(text) {
  const holder = document.querySelector(".topbar .updated");
  if (holder) holder.title = text;
}

// One source of truth for "آخر تحديث ناجح": the header and the sources page both show this.
async function loadLastUpdate() {
  try {
    const response = await fetch("/api/status/last-update", { credentials: "same-origin" });
    if (!response.ok) throw new Error("last-update unavailable");
    const { last_successful_sync } = await response.json();
    // Visitors see the date of the last update only; the sync status words are for staff.
    const text = state.user
      ? (last_successful_sync ? `آخر تحديث ناجح · ${date(last_successful_sync)}` : "لم تتم مزامنة ناجحة بعد")
      : (last_successful_sync ? `آخر تحديث للبيانات: ${date(last_successful_sync)}` : "لم تُحدَّث البيانات بعد");
    $("topbarUpdateLabel").textContent = text;
    setTopbarUpdateTooltip(text);
    if ($("sourcesLastUpdate")) $("sourcesLastUpdate").textContent = text;
  } catch { $("topbarUpdateLabel").textContent = "تعذر تحميل آخر تحديث"; setTopbarUpdateTooltip("تعذر تحميل آخر تحديث"); }
}
async function initialize() {
  initializePilotControls();
  await loadCurrentUser();
  setUserLabel(); applyRoleVisibility();
  if (window.initAlertSound) window.initAlertSound();
  loadLastUpdate();
  if (hasPerm("alerts_business")) api("/api/admin/alerts/summary").then(summary => { $("alertCount").textContent = Number(summary.open_high_critical || 0).toLocaleString("en-US-u-nu-latn"); }).catch(() => {});
  ["syncAll", "syncAll2", "syncAll3", "firstSync"].forEach(id => { if ($(id)) $(id).onclick = syncAll; });
  const initialView = new URLSearchParams(location.search).get("view");
  if (initialView === "executive") history.replaceState(null, "", `${location.pathname}?view=overview`);
  if (initialView && resolveRoute(initialView)) view(initialView, new URLSearchParams(location.search).get("tab") || undefined);
  else if (!initialView && state.user && state.landing && state.landing !== "overview" && resolveRoute(state.landing)) view(state.landing);
  else if (!initialView) await loadDashboard();
  // Cold load of a shared link (?view=opportunities&id=<master id>): open that opportunity's detail.
  const openId = new URLSearchParams(location.search).get("id");
  if (initialView === "opportunities" && openId && /^\d+$/.test(openId)) showDetail(openId);
}
initialize();

