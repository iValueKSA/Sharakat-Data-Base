// المستثمرون page: قاعدة بيانات المستثمرين، طلب المستثمرين، الأسئلة، إعدادات المطابقة وسياسة الخصوصية.
// Each tab shows when the user holds its permission: database, pending, questions and settings are personal or admin screens; طلب المستثمرين is aggregate only. Visitors and investors never reach this page.
(function () {
  "use strict";

  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  // Each investor screen is gated by its own permission (the server checks the same permission per request).
  const can = permission => Boolean(window.hasPerm && window.hasPerm(permission));
  const PAGE = 50;
  const state = { offset: 0, total: 0, sectors: [], editor: null, sectorsLoaded: false };

  async function call(url, options = {}) {
    const headers = options.body !== undefined ? { "Content-Type": "application/json" } : {};
    const response = await fetch(url, { credentials: "same-origin", method: options.method || "GET", headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined });
    let data = null;
    try { data = await response.json(); } catch { data = null; }
    if (!response.ok) {
      const detail = data && data.detail;
      const text = typeof detail === "string" ? detail
        : Array.isArray(detail) ? detail.map(item => item.msg || "").filter(Boolean).join(" · ")
        : "تعذر إكمال الطلب. حاول لاحقاً.";
      const error = new Error(text || "تعذر إكمال الطلب. حاول لاحقاً.");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  const fmtDate = value => value ? new Date(value).toLocaleString("ar-SA-u-nu-latn", { dateStyle: "medium", timeStyle: "short" }) : "—";
  const fmtDay = value => value ? String(value).slice(0, 10) : "—";
  const flash = (text, isError) => {
    const box = $("investorNotice");
    if (!box) { appAlert(text); return; }
    box.textContent = text; box.hidden = false; box.classList.toggle("is-error", !!isError);
    clearTimeout(flash.timer); flash.timer = setTimeout(() => { box.hidden = true; }, 6000);
  };

  window.loadInvestorsPage = function (tab) {
    if (can("investors_approve")) loadPendingBadge();
    if (tab === "pending" && can("investors_approve")) loadPending();
    if (tab === "database" && can("investors_personal")) loadList();
    if (tab === "demand" && can("investors_aggregate")) loadDemand();
    if (tab === "questions" && can("investors_config")) loadEditor();
    if (tab === "settings" && can("investors_config")) loadSettings();
  };

  const STATUS_LABELS = { ACTIVE: "نشط", PENDING_VERIFICATION: "بانتظار التأكيد", PENDING_APPROVAL: "بانتظار الموافقة",
    REJECTED: "مرفوض", DELETION_REQUESTED: "طلب حذف", DELETED: "محذوف", DISABLED: "معطل" };

  // ================= بانتظار الموافقة =================
  async function loadPendingBadge() {
    try {
      const data = await call("/api/admin/investors/pending?limit=1");
      const badge = $("invPendingBadge");
      if (badge) { badge.textContent = String(data.count); badge.hidden = !data.count; }
    } catch { /* the badge stays hidden when the count cannot be read */ }
  }

  async function loadPending() {
    $("invPendingList").textContent = "جارٍ التحميل…";
    try {
      const data = await call("/api/admin/investors/pending?limit=200");
      $("invPendingCount").textContent = `بانتظار القرار: ${data.count}` + (data.count > data.items.length ? ` · تُعرض أول ${data.items.length}` : "");
      if (!data.items.length) { $("invPendingList").innerHTML = '<p class="investor-status">لا توجد حسابات بانتظار الموافقة.</p>'; return; }
      $("invPendingList").innerHTML = `<table class="investor-table inv-table"><thead><tr><th><input type="checkbox" id="invPendAll" aria-label="تحديد الكل"></th><th>الاسم</th><th>البريد</th><th>الجوال</th><th>الجهة</th><th>التسجيل</th><th>نوع المستثمر</th><th>الإجابات</th><th></th></tr></thead><tbody>` +
        data.items.map(item => `<tr data-pend-row="${esc(item.id)}"><td><input type="checkbox" data-pend-check="${esc(item.id)}" aria-label="تحديد ${esc(item.name)}"></td><td>${esc(item.name)}</td><td>${esc(item.email)}${item.email_verified ? "" : ' <span class="inv-unverified">البريد غير مؤكد</span>'}</td><td>${esc(item.mobile)}</td><td>${esc(item.organization || "—")}</td><td>${esc(fmtDay(item.registered_at))}</td><td>${esc(item.investor_type)}</td><td>${pendingAnswersHTML(item)}</td><td class="inv-pend-actions"><button class="button button-gold" type="button" data-pend-approve="${esc(item.id)}">قبول</button> <button class="button button-quiet" type="button" data-pend-reject="${esc(item.id)}">رفض</button></td></tr>`).join("") + "</tbody></table>";
      $("invPendAll").addEventListener("change", event => $("invPendingList").querySelectorAll("[data-pend-check]").forEach(box => { box.checked = event.target.checked; }));
      $("invPendingList").querySelectorAll("[data-pend-approve]").forEach(b => b.addEventListener("click", () => decidePending(Number(b.dataset.pendApprove), true)));
      $("invPendingList").querySelectorAll("[data-pend-reject]").forEach(b => b.addEventListener("click", () => openRejectRow(Number(b.dataset.pendReject))));
    } catch (error) { $("invPendingList").textContent = error.message; }
  }

  function pendingAnswersHTML(item) {
    const progress = item.answers_complete ? "<b>مكتمل</b>"
      : item.answers_partial ? `<span class="inv-unverified">جزئي: ${esc(item.answers_answered)} من ${esc(item.answers_required)}</span>`
      : "لم يُجب بعد";
    const rows = (item.answers_summary || []).map(r => `<div><span class="investor-status">${esc(r.question)}:</span> ${esc(r.answer)}</div>`).join("");
    return `<div>${progress}</div>${rows}`;
  }

  function openRejectRow(id) {
    const row = $("invPendingList").querySelector(`[data-pend-row="${id}"]`);
    if (!row || row.nextElementSibling && row.nextElementSibling.classList.contains("inv-reject-row")) return;
    const tr = document.createElement("tr");
    tr.className = "inv-reject-row";
    tr.innerHTML = `<td colspan="9"><label>سبب الرفض (اختياري، يراه المستثمر عند الدخول)<input maxlength="500" data-pend-reason></label> <button class="button button-quiet" type="button" data-pend-confirm>تأكيد الرفض</button></td>`;
    row.after(tr);
    tr.querySelector("[data-pend-confirm]").addEventListener("click", () => decidePending(id, false, tr.querySelector("[data-pend-reason]").value.trim()));
  }

  async function decidePending(id, approve, reason = "") {
    const question = approve ? "قبول هذا الحساب؟ سيستطيع المستثمر الدخول وإجابة الاستبيان." : "رفض هذا الطلب؟";
    if (!await appConfirm(question)) return;
    try {
      await call(`/api/admin/investors/${id}/${approve ? "approve" : "reject"}`, { method: "POST", body: approve ? {} : { reason } });
      flash(approve ? "تم قبول الحساب" : "تم رفض الطلب");
      afterDecision();
    } catch (error) { flash(error.message, true); }
  }

  async function rejectSelected() {
    const ids = [...$("invPendingList").querySelectorAll("[data-pend-check]:checked")].map(box => Number(box.dataset.pendCheck));
    if (!ids.length) { flash("لم تُحدَّد أي طلبات.", true); return; }
    if (!await appConfirm(`رفض ${ids.length} طلب؟ لا يمكن التراجع عن الرفض من هذه الشاشة.`)) return;
    try {
      const result = await call("/api/admin/investors/reject-bulk", { method: "POST", body: { ids, reason: $("invBulkReason").value.trim() } });
      flash(`تم رفض ${result.rejected.length} طلب${result.skipped.length ? ` · تخطّي ${result.skipped.length} لم يعد بانتظار القرار` : ""}`);
      $("invBulkReason").value = "";
      afterDecision();
    } catch (error) { flash(error.message, true); }
  }

  function afterDecision() { loadPending(); loadPendingBadge(); }

  // ================= قاعدة بيانات المستثمرين =================
  async function loadSectorOptions() {
    if (state.sectorsLoaded) return;
    try {
      const data = await call("/api/admin/questionnaire");
      const sectors = data.current ? data.current.questions.find(q => q.key === "sectors") : null;
      const select = $("invSector");
      (sectors ? sectors.options : []).filter(o => o.active !== false).forEach(o => {
        const option = document.createElement("option"); option.value = o.label; option.textContent = o.label; select.appendChild(option);
      });
      state.sectorsLoaded = true;
    } catch { /* the filter stays on "all" */ }
  }

  function listParams() {
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(state.offset) });
    const pairs = [["q", "invQ"], ["status", "invStatus"], ["budget", "invBudget"], ["investor_type", "invType"], ["sector", "invSector"], ["date_from", "invFrom"], ["date_to", "invTo"]];
    pairs.forEach(([key, id]) => { const value = $(id).value.trim(); if (value) params.set(key, value); });
    return params;
  }

  async function loadList() {
    await loadSectorOptions();
    $("invList").textContent = "جارٍ التحميل…";
    try {
      const data = await call(`/api/admin/investors?${listParams()}`);
      state.total = data.total;
      $("invCount").textContent = `عدد النتائج: ${data.total}`;
      $("invPage").textContent = `${Math.floor(state.offset / PAGE) + 1} / ${Math.max(1, Math.ceil(data.total / PAGE))}`;
      $("invPrev").disabled = state.offset === 0;
      $("invNext").disabled = state.offset + PAGE >= data.total;
      if (!data.items.length) { $("invList").innerHTML = '<p class="investor-status">لا يوجد مستثمرون يطابقون البحث.</p>'; return; }
      $("invList").innerHTML = `<table class="investor-table inv-table"><thead><tr><th>الاسم</th><th>البريد</th><th>الجوال</th><th>الحالة</th><th>التسجيل</th><th>الميزانية</th><th>النوع</th><th></th></tr></thead><tbody>` +
        data.items.map(item => `<tr><td>${esc(item.name)}</td><td>${esc(item.email)}${item.email_verified ? "" : ' <span class="inv-unverified">البريد غير مؤكد</span>'}</td><td>${esc(item.mobile)}</td><td>${esc(STATUS_LABELS[item.status] || item.status)}</td><td>${esc(fmtDay(item.registered_at))}</td><td>${esc(item.budget || "—")}</td><td>${esc(item.investor_type || "—")}</td><td><button class="button button-quiet" type="button" data-inv-open="${esc(item.id)}">عرض</button></td></tr>`).join("") + "</tbody></table>";
      $("invList").querySelectorAll("[data-inv-open]").forEach(b => b.addEventListener("click", () => openProfile(Number(b.dataset.invOpen))));
    } catch (error) { $("invList").textContent = error.message; }
  }

  async function openProfile(id) {
    const panel = $("invProfile");
    panel.hidden = false; panel.innerHTML = "جارٍ التحميل…";
    try {
      const p = await call(`/api/admin/investors/${id}`);
      const answers = p.answers.length
        ? `<table class="investor-table"><thead><tr><th>السؤال</th><th>الإجابة</th><th>نسخة الاستبيان</th></tr></thead><tbody>${p.answers.map(a => `<tr><td>${esc(a.question_label || a.question)}</td><td>${esc(a.label || a.option)}</td><td>${esc(a.version_no)}</td></tr>`).join("")}</tbody></table>`
        : '<p class="investor-status">لم يجب على الاستبيان بعد.</p>';
      const matches = p.matches && p.matches.complete && p.matches.items.length
        ? p.matches.items.slice(0, 10).map(m => `<article class="investor-match"><h3>${esc(m.title)}</h3><p class="investor-meta">${esc(m.sector || "")} · ${esc(m.city || "")} · ${esc(m.opportunity_type || "نوع غير محدد")}</p><p class="investor-why"><b>ليش؟</b> ${esc(m.why)}</p></article>`).join("")
        : `<p class="investor-status">${esc((p.matches && p.matches.message) || "لا توجد فرص مطابقة حالياً.")}</p>`;
      const consents = p.consents.map(c => `<li>${esc(c.type === "PRIVACY" ? "إشعار الخصوصية" : "الإشعارات")}: ${c.granted ? "موافق" : "غير موافق"} · ${esc(fmtDate(c.recorded_at))}</li>`).join("") || "<li>لا توجد سجلات</li>";
      const decided = p.status === "PENDING_APPROVAL" || p.status === "REJECTED";
      const action = decided ? "" : p.is_active
        ? `<button class="button button-quiet" type="button" data-inv-status="false">تعطيل الحساب</button>`
        : `<button class="button button-gold" type="button" data-inv-status="true">تفعيل الحساب</button>`;
      panel.innerHTML = `
        <div class="inv-profile-head"><div><div class="eyebrow">ملف المستثمر</div><h2>${esc(p.name)}</h2><p class="investor-status">${esc(p.email)} · ${esc(p.mobile)}${p.organization ? " · " + esc(p.organization) : ""}</p></div>${action}</div>
        <div class="inv-facts"><span>الحالة: <b>${esc(STATUS_LABELS[p.status] || p.status)}</b></span><span>التسجيل: ${esc(fmtDate(p.created_at))}</span><span>التأكيد: ${esc(fmtDate(p.email_verified_at))}</span><span>آخر دخول: ${esc(fmtDate(p.last_login_at))}</span><span>نسخة الإجابات: ${esc(p.answers_version ?? "—")}</span></div>
        <h3>الإجابات</h3>${answers}
        <h3>الفرص المناسبة (استرشادي)</h3><p class="investor-disclaimer">التطابق استرشادي ولا يمثل قيمة استثمارية رسمية.</p>${matches}
        <h3>الموافقات</h3><ul class="inv-consents">${consents}</ul>
        <div class="investor-actions"><button class="button button-quiet" type="button" data-inv-close>إغلاق الملف</button></div>`;
      panel.querySelector("[data-inv-close]").addEventListener("click", () => { panel.hidden = true; });
      panel.querySelector("[data-inv-status]").addEventListener("click", () => toggleStatus(p, panel.querySelector("[data-inv-status]").dataset.invStatus === "true"));
      panel.scrollIntoView({ block: "start", behavior: "smooth" });
    } catch (error) { panel.textContent = error.message; }
  }

  async function toggleStatus(p, active) {
    const question = active ? `تفعيل حساب ${p.name}؟` : `تعطيل حساب ${p.name}؟ ستُنهى جلساته الحالية ولن يستطيع الدخول حتى يُفعَّل.`;
    if (!await appConfirm(question)) return;
    try {
      await call(`/api/admin/investors/${p.id}/status`, { method: "POST", body: { active } });
      flash(active ? "تم تفعيل الحساب" : "تم تعطيل الحساب");
      openProfile(p.id); loadList();
    } catch (error) { flash(error.message, true); }
  }

  function exportList() {
    const params = new URLSearchParams();
    ["status", "budget", "investor_type", "sector"].forEach(key => {
      const id = { status: "invStatus", budget: "invBudget", investor_type: "invType", sector: "invSector" }[key];
      const value = $(id).value; if (value) params.set(key, value);
    });
    window.location.href = `/api/admin/investors/export.xlsx?${params.toString()}`;
  }

  // ================= طلب المستثمرين =================
  async function loadDemand() {
    const host = $("invDemand");
    host.innerHTML = "جارٍ التحميل…";
    try {
      const d = await call("/api/admin/investors/demand");
      const table = (title, list, key, cols) => `<h3>${esc(title)}</h3><table class="investor-table"><thead><tr><th>${esc(cols[0])}</th><th>${esc(cols[1])}</th>${cols[2] ? `<th>${esc(cols[2])}</th>` : ""}</tr></thead><tbody>${(list || []).map(r => `<tr><td>${esc(r[key])}</td><td>${esc(r.investors)}</td>${cols[2] ? `<td>${esc(r.available ?? "")}</td>` : ""}</tr>`).join("")}</tbody></table>`;
      host.innerHTML = `<p class="investor-status">${esc(d.note || "")}</p>
        <p>المستثمرون: <b>${esc(d.investors_total)}</b> · اكتملت إجاباتهم: <b>${esc(d.investors_with_profile)}</b></p>
        ${table("الطلب حسب القطاع", d.by_sector, "sector", ["القطاع", "مستثمرون مهتمون", "فرص متاحة"])}
        ${table("الطلب حسب الميزانية", d.by_budget, "budget", ["الميزانية", "مستثمرون"])}
        ${table("الطلب حسب نوع الفرصة", d.by_kind, "kind", ["نوع الفرصة", "مستثمرون"])}
        ${table("الطلب حسب المدينة", d.by_city, "city", ["المدينة", "مستثمرون", "فرص متاحة"])}
        <h3>اهتمامات بلا فرص</h3>
        <p class="investor-status">كل قطاع مع نوع الفرصة والميزانية التي اختارها المستثمرون، وعدد الفرص المتاحة التي تطابقها. الخانات المميزة بلون تحتاج متابعة.</p>
        <table class="investor-table"><thead><tr><th>القطاع</th><th>نوع الفرصة</th><th>الميزانية</th><th>مستثمرون</th><th>فرص متاحة</th><th>الملاحظة</th></tr></thead><tbody>${(d.interest_gaps || []).map(r => `<tr class="${r.flag ? "gap-flag" : ""}"><td>${esc(r.sector)}</td><td>${esc(r.kind)}</td><td>${esc(r.budget)}</td><td>${esc(r.investors)}</td><td>${esc(r.available)}</td><td>${esc(r.flag || "")}</td></tr>`).join("") || '<tr><td colspan="6">لا توجد اهتمامات مسجلة بعد.</td></tr>'}</tbody></table>`;
    } catch (error) { host.textContent = error.message; }
  }

  // ================= الأسئلة (المحرر) =================
  // Maps a matching question to the rule table that validates its new options (server: ALLOWED_MAPS).
  const DIMENSION_FOR = { budget: "budget", sectors: "sectors", opportunity_kind: "opportunity_kind", location: "location", timeline: "timeline" };
  const TYPE_LABEL = { text: "نص حر", single: "اختيار واحد", multi: "اختيار متعدد" };

  function toDraft(current) {
    return current.questions.map(q => ({
      key: q.key, label: q.label, kind: q.kind, multi: !!q.multi, active: q.active !== false, required: !!q.required,
      locked: !!q.locked, answerType: questionType(q),
      options: q.options.map(o => ({ key: o.key, label: o.label, maps_to: o.maps_to ?? null, active: o.active !== false, isNew: false })),
    }));
  }

  async function loadEditor() {
    const host = $("invEditor");
    host.innerHTML = "جارٍ التحميل…";
    try {
      const data = await call("/api/admin/questionnaire");
      state.editor = { current: data.current, versions: data.versions, allowed: data.allowed_maps || {}, draft: data.current ? toDraft(data.current) : [], preview: false };
      renderEditor();
    } catch (error) { host.textContent = error.message; }
  }

  function badge(q) {
    return q.kind === "MATCHING"
      ? '<span class="q-badge q-badge-match">مرتبط بالمطابقة</span>'
      : '<span class="q-badge q-badge-info">معلومات فقط</span>';
  }

  function questionType(q) {
    if (q.kind === "MATCHING") return q.multi ? "multi" : "single";
    if (!q.options.length) return "text";
    return q.multi ? "multi" : "single";
  }

  function renderEditor() {
    const ed = state.editor, host = $("invEditor");
    if (!ed.current) { host.innerHTML = '<p class="investor-status">لا يوجد استبيان منشور.</p>'; return; }
    const matchingDraftKeys = ed.draft.filter(q => q.kind === "MATCHING").map(q => q.key);
    host.innerHTML = `
      <section class="panel inv-panel">
        <div class="q-toolbar"><div><b>الإصدار الحالي: ${esc(ed.current.version_no)}</b><span class="investor-status"> · تحفظ التعديلات كنسخة جديدة؛ إجابات المستثمرين تبقى مع النسخة التي أجابوا عليها.</span></div>
          <div class="q-toolbar-actions"><button class="button button-quiet" type="button" id="qPreviewToggle">${ed.preview ? "العودة إلى التحرير" : "معاينة كما يراها المستثمر"}</button><button class="button button-quiet" type="button" id="qReset">تجاهل التعديلات</button></div></div>
        ${ed.preview ? renderPreview() : `
        <ol class="q-list">${ed.draft.map((q, i) => renderQuestion(q, i, ed.draft.length)).join("")}</ol>
        <div class="q-add"><h3>إضافة سؤال معلومات</h3><p class="investor-status">سؤال معلومات يُحفظ ويُعرض للمستثمر، ولا يدخل في المطابقة. لا يمكن إضافة سؤال مطابقة جديد.</p>
          <div class="inv-form-grid"><label>معرّف السؤال (بالإنجليزية)<input id="qNewKey" maxlength="60" placeholder="source_of_interest"></label><label>نص السؤال<input id="qNewLabel" maxlength="500"></label><label>نوع الإجابة<select id="qNewType"><option value="text">نص حر</option><option value="single">اختيار واحد</option><option value="multi">اختيار متعدد</option></select></label><label class="investor-consent"><input id="qNewRequired" type="checkbox"> إجابة إلزامية</label></div>
          <div class="investor-actions"><button class="button button-quiet" type="button" id="qAddInfo">إضافة السؤال إلى المسودة</button></div></div>`}
        <div class="q-save"><label>ملاحظة على هذا الإصدار<input id="qNote" maxlength="300" placeholder="مثلاً: إضافة قطاع الزراعة الذكية"></label><button class="button button-gold" type="button" id="qSave">حفظ كنسخة جديدة</button><p class="investor-status" id="qStatus" role="status"></p></div>
      </section>
      <section class="panel inv-panel"><h3>سجل الإصدارات</h3>
        <table class="investor-table"><thead><tr><th>الإصدار</th><th>التاريخ</th><th>حفظه</th><th>ملاحظة</th></tr></thead><tbody>${ed.versions.map(v => `<tr><td>${esc(v.version_no)}</td><td>${esc(fmtDate(v.published_at))}</td><td>${esc(v.saved_by)}</td><td>${esc(v.note || "")}</td></tr>`).join("")}</tbody></table>
      </section>`;
    bindEditor(matchingDraftKeys);
  }

  function renderQuestion(q, i, n) {
    const type = q.kind === "MATCHING" ? (q.multi ? "multi" : "single") : (q.answerType || questionType(q));
    const typeControl = q.kind === "MATCHING"
      ? `<span class="q-fixed">${TYPE_LABEL[type]} (ثابت)</span>`
      : `<select data-q-type="${i}" aria-label="نوع الإجابة">${["text", "single", "multi"].map(t => `<option value="${t}" ${t === type ? "selected" : ""}>${TYPE_LABEL[t]}</option>`).join("")}</select>`;
    const required = q.kind === "MATCHING"
      ? '<span class="q-fixed">إلزامي دائماً</span>'
      : `<label class="investor-consent"><input type="checkbox" data-q-required="${i}" ${q.required ? "checked" : ""}> إلزامي</label>`;
    const visible = q.kind === "MATCHING"
      ? '<span class="q-fixed">ظاهر دائماً</span>'
      : `<label class="investor-consent"><input type="checkbox" data-q-active="${i}" ${q.active ? "checked" : ""}> ظاهر للمستثمر</label>`;
    const options = type === "text" ? '<p class="investor-status">سؤال نص حر: لا خيارات له.</p>' :
      `<ul class="q-options">${q.options.map((o, j) => renderOption(q, o, i, j)).join("")}</ul>`;
    const addOption = type === "text" ? "" : `<div class="q-add-option">
        <input data-q-new-okey="${i}" maxlength="60" placeholder="معرّف الخيار (بالإنجليزية)" aria-label="معرّف الخيار الجديد">
        <input data-q-new-olabel="${i}" maxlength="300" placeholder="نص الخيار" aria-label="نص الخيار الجديد">
        ${q.kind === "MATCHING" ? `<select data-q-new-omap="${i}" aria-label="القيمة الرسمية">${mapChoices(q.key, "")}</select>` : ""}
        <button class="button button-quiet" type="button" data-q-add-option="${i}">إضافة خيار</button></div>`;
    return `<li class="q-card ${q.active ? "" : "is-hidden"}">
      <div class="q-head">
        <div class="q-move"><button class="button button-quiet" type="button" data-q-up="${i}" ${i === 0 ? "disabled" : ""} aria-label="تحريك السؤال لأعلى">↑</button><button class="button button-quiet" type="button" data-q-down="${i}" ${i === n - 1 ? "disabled" : ""} aria-label="تحريك السؤال لأسفل">↓</button></div>
        <div class="q-title"><input class="q-label" data-q-label="${i}" value="${esc(q.label)}" maxlength="500" aria-label="نص السؤال">
          <div class="q-meta">${badge(q)} <code>${esc(q.key)}</code>${q.kind === "MATCHING" ? ` <span class="q-reason">يُستخدم في المطابقة (${esc(q.key)})؛ لا يمكن حذفه أو إخفاؤه.</span>` : ""}</div></div>
        <div class="q-controls">${typeControl}${required}${visible}</div>
      </div>
      ${options}${addOption}
    </li>`;
  }

  function renderOption(q, o, i, j) {
    const locked = q.kind === "MATCHING" && !o.isNew;
    const mapCell = q.kind === "MATCHING"
      ? `<select data-o-map="${i}:${j}" ${o.isNew ? "" : "disabled"} aria-label="القيمة الرسمية">${mapChoices(q.key, o.maps_to)}</select>`
      : "";
    const activeCell = q.kind === "MATCHING" ? "" : `<label class="investor-consent"><input type="checkbox" data-o-active="${i}:${j}" ${o.active ? "checked" : ""}> ظاهر</label>`;
    const del = locked
      ? `<button class="button button-quiet" type="button" disabled title="لا يمكن حذف هذا الخيار: المطابقة تعتمد عليه">لا يمكن الحذف</button>`
      : o.isNew ? `<button class="button button-quiet" type="button" data-o-remove="${i}:${j}">إلغاء الخيار الجديد</button>` : "";
    return `<li class="q-option ${o.active ? "" : "is-hidden"}">
      <div class="q-move"><button class="button button-quiet" type="button" data-o-up="${i}:${j}" ${j === 0 ? "disabled" : ""} aria-label="تحريك الخيار لأعلى">↑</button><button class="button button-quiet" type="button" data-o-down="${i}:${j}" ${j === q.options.length - 1 ? "disabled" : ""} aria-label="تحريك الخيار لأسفل">↓</button></div>
      <input data-o-label="${i}:${j}" value="${esc(o.label)}" maxlength="300" aria-label="نص الخيار">
      <code class="q-okey">${esc(o.key)}</code>${mapCell}${activeCell}${del}
    </li>`;
  }

  function mapChoices(questionKey, current) {
    const dim = DIMENSION_FOR[questionKey];
    const list = dim && state.editor ? (state.editor.allowed[dim] || []) : [];
    return `<option value="">اختر القيمة الرسمية</option>` + list.map(v => `<option value="${esc(v)}" ${v === current ? "selected" : ""}>${esc(v)}</option>`).join("");
  }

  function renderPreview() {
    const ed = state.editor;
    return `<div class="q-preview"><p class="investor-status">هكذا يظهر الاستبيان للمستثمر (الأسئلة الظاهرة فقط):</p>
      ${ed.draft.filter(q => q.active).map(q => `<fieldset class="investor-question"><legend>${esc(q.label)}${q.required ? " *" : ""}${q.multi ? " <small>(يمكن اختيار أكثر من خيار)</small>" : ""}</legend>
        ${q.options.length ? q.options.filter(o => o.active).map(o => `<label class="investor-option"><input type="${q.multi ? "checkbox" : "radio"}" disabled> ${esc(o.label)}</label>`).join("") : `<input type="text" disabled class="q-preview-text" placeholder="نص حر">`}
      </fieldset>`).join("")}</div>`;
  }

  function bindEditor() {
    const ed = state.editor, draft = ed.draft;
    const on = (sel, fn) => document.querySelectorAll(sel).forEach(el => el.addEventListener("change", () => fn(el)));
    $("qPreviewToggle").addEventListener("click", () => { ed.preview = !ed.preview; renderEditor(); });
    $("qReset").addEventListener("click", () => { ed.draft = toDraft(ed.current); renderEditor(); });
    document.querySelectorAll("[data-q-label]").forEach(el => el.addEventListener("input", () => { draft[+el.dataset.qLabel].label = el.value; }));
    on("[data-q-type]", el => { const q = draft[+el.dataset.qType]; q.multi = el.value === "multi"; q.answerType = el.value; if (el.value === "text" && q.options.some(o => !o.isNew)) { appAlert("لا يمكن تحويل سؤال له خيارات محفوظة إلى نص حر. أخفِ الخيارات بدلاً من ذلك."); renderEditor(); return; } if (el.value === "text") q.options = []; renderEditor(); });
    on("[data-q-required]", el => { draft[+el.dataset.qRequired].required = el.checked; });
    on("[data-q-active]", el => { draft[+el.dataset.qActive].active = el.checked; renderEditor(); });
    on("[data-o-active]", el => { const [i, j] = el.dataset.oActive.split(":").map(Number); draft[i].options[j].active = el.checked; renderEditor(); });
    on("[data-o-map]", el => { const [i, j] = el.dataset.oMap.split(":").map(Number); draft[i].options[j].maps_to = el.value; });
    document.querySelectorAll("[data-o-label]").forEach(el => el.addEventListener("input", () => { const [i, j] = el.dataset.oLabel.split(":").map(Number); draft[i].options[j].label = el.value; }));
    const move = (list, from, to) => { if (to < 0 || to >= list.length) return; const [item] = list.splice(from, 1); list.splice(to, 0, item); };
    document.querySelectorAll("[data-q-up]").forEach(b => b.addEventListener("click", () => { const i = +b.dataset.qUp; move(draft, i, i - 1); renderEditor(); }));
    document.querySelectorAll("[data-q-down]").forEach(b => b.addEventListener("click", () => { const i = +b.dataset.qDown; move(draft, i, i + 1); renderEditor(); }));
    document.querySelectorAll("[data-o-up]").forEach(b => b.addEventListener("click", () => { const [i, j] = b.dataset.oUp.split(":").map(Number); move(draft[i].options, j, j - 1); renderEditor(); }));
    document.querySelectorAll("[data-o-down]").forEach(b => b.addEventListener("click", () => { const [i, j] = b.dataset.oDown.split(":").map(Number); move(draft[i].options, j, j + 1); renderEditor(); }));
    document.querySelectorAll("[data-o-remove]").forEach(b => b.addEventListener("click", () => { const [i, j] = b.dataset.oRemove.split(":").map(Number); draft[i].options.splice(j, 1); renderEditor(); }));
    document.querySelectorAll("[data-q-add-option]").forEach(b => b.addEventListener("click", () => {
      const i = +b.dataset.qAddOption, q = draft[i];
      const key = document.querySelector(`[data-q-new-okey="${i}"]`).value.trim();
      const label = document.querySelector(`[data-q-new-olabel="${i}"]`).value.trim();
      const mapEl = document.querySelector(`[data-q-new-omap="${i}"]`);
      if (!/^[a-z0-9][a-z0-9_]{0,59}$/.test(key) || !label) { flash("أدخل معرّفاً بالإنجليزية (حروف وأرقام وشرطة سفلية) ونصاً للخيار.", true); return; }
      if (q.options.some(o => o.key === key)) { flash("هذا المعرّف مستخدم في هذا السؤال.", true); return; }
      const maps_to = q.kind === "MATCHING" ? (mapEl ? mapEl.value : "") : null;
      if (q.kind === "MATCHING" && !maps_to) { flash("اختر القيمة الرسمية التي يطابقها الخيار الجديد.", true); return; }
      q.options.push({ key, label, maps_to, active: true, isNew: true }); renderEditor();
    }));
    const addInfo = $("qAddInfo");
    if (addInfo) addInfo.addEventListener("click", () => {
      const key = $("qNewKey").value.trim(), label = $("qNewLabel").value.trim(), type = $("qNewType").value;
      if (!/^[a-z0-9][a-z0-9_]{0,59}$/.test(key) || !label) { flash("أدخل معرّف السؤال (بالإنجليزية) ونصه.", true); return; }
      if (draft.some(q => q.key === key)) { flash("هذا المعرّف مستخدم بالفعل.", true); return; }
      draft.push({ key, label, kind: "INFO", multi: type === "multi", answerType: type, active: true, required: $("qNewRequired").checked, locked: false, options: [] });
      renderEditor();
    });
    $("qSave").addEventListener("click", saveDraft);
  }

  async function saveDraft() {
    const ed = state.editor;
    const payload = { note: $("qNote").value.trim(), questions: ed.draft.map(q => ({
      key: q.key, label: q.label.trim(), kind: q.kind, multi: q.multi, active: q.active, required: q.required,
      options: q.options.map(o => ({ key: o.key, label: o.label.trim(), maps_to: o.maps_to || null, active: o.active })),
    })) };
    if (!payload.questions.length) { flash("الاستبيان لا يمكن أن يكون فارغاً.", true); return; }
    const choiceWithoutOptions = ed.draft.find(q => q.kind === "INFO" && q.answerType !== "text" && !q.options.some(o => o.active));
    if (choiceWithoutOptions) { flash(`أضف خياراً ظاهراً واحداً على الأقل إلى: ${choiceWithoutOptions.label}`, true); return; }
    $("qStatus").textContent = "جارٍ الحفظ…";
    try {
      const result = await call("/api/admin/questionnaire/draft", { method: "PUT", body: payload });
      flash(`تم حفظ الاستبيان كنسخة جديدة (الإصدار ${result.version_no}).`);
      await loadEditor();
    } catch (error) {
      $("qStatus").textContent = error.message;
      flash(error.message, true);
    }
  }

  // ================= إعدادات المطابقة وسياسة الخصوصية =================
  async function loadSettings() {
    const host = $("invSettings");
    host.innerHTML = "جارٍ التحميل…";
    try {
      const [tiers, radius, notice] = await Promise.all([call("/api/admin/investor-settings/tiers"), call("/api/admin/investor-settings/location-radius"), call("/api/admin/privacy-notice")]);
      host.innerHTML = `
        <section class="panel inv-panel"><h2>حدود شرائح الحجم</h2>
          <p class="investor-status">تُستخدم هذه الحدود لتصنيف الفرص إلى صغيرة ومتوسطة وكبيرة في المطابقة. القيم بالمتر المربع. التطابق استرشادي.</p>
          <div class="inv-form-grid">
            <label>الاستثمار: صغيرة إذا كانت المساحة أقل من<input id="tInvSmall" type="number" min="1" value="${esc(tiers.investment.small_below)}"></label>
            <label>الاستثمار: كبيرة إذا كانت المساحة من<input id="tInvLarge" type="number" min="1" value="${esc(tiers.investment.large_from)}"></label>
            <label>التأجير المؤقت: صغيرة إذا كانت المساحة حتى<input id="tRentSmall" type="number" min="1" value="${esc(tiers.rental.small_max)}"></label>
            <label>التأجير المؤقت: كبيرة إذا كانت المساحة أكبر من<input id="tRentLarge" type="number" min="1" value="${esc(tiers.rental.large_above)}"></label>
          </div>
          <div class="investor-actions"><button class="button button-gold" type="button" id="tSave">حفظ الحدود</button></div></section>
        <section class="panel inv-panel"><h2>نطاق المطابقة الجغرافية</h2>
          <p class="investor-status">تُعتبر الفرصة مطابقة للموقع إذا كانت على بعد هذه المسافة أو أقل من إحدى المدن التي اختارها المستثمر. الفرص بدون إحداثيات لا تحصل على نقاط الموقع.</p>
          <div class="inv-form-grid"><label>المسافة بالكيلومتر (أكبر من صفر وحتى 100)<input id="radiusKm" type="number" min="0.1" max="100" step="0.1" value="${esc(radius.km)}"></label></div>
          <div class="investor-actions"><button class="button button-gold" type="button" id="radiusSave">حفظ المسافة</button></div></section>
        <section class="panel inv-panel"><h2>إشعار الخصوصية</h2>
          ${notice.is_placeholder ? '<p class="investor-disclaimer">هذا النص مسودة — بانتظار اعتماد الهيئة. لا تُنشر نسخة نهائية قبل اعتمادها.</p>' : `<p class="investor-status">النسخة الحالية: ${esc(notice.version_no)}</p>`}
          <label>نص إشعار الخصوصية (40 حرفاً على الأقل)<textarea id="noticeBody" rows="10">${esc(notice.body)}</textarea></label>
          <div class="investor-actions"><button class="button button-gold" type="button" id="noticeSave">نشر نسخة جديدة</button></div>
          <p class="investor-status">كل نشر يُنشئ نسخة جديدة. موافقات المستثمرين تُسجَّل على النسخة التي وافقوا عليها.</p></section>`;
      $("tSave").addEventListener("click", saveTiers);
      $("radiusSave").addEventListener("click", saveRadius);
      $("noticeSave").addEventListener("click", publishNotice);
    } catch (error) { host.textContent = error.message; }
  }

  async function saveTiers() {
    const body = {
      investment: { small_below: Number($("tInvSmall").value), large_from: Number($("tInvLarge").value) },
      rental: { small_max: Number($("tRentSmall").value), large_above: Number($("tRentLarge").value) },
    };
    try { await call("/api/admin/investor-settings/tiers", { method: "PUT", body }); flash("تم حفظ حدود الشرائح."); }
    catch (error) { flash(error.message, true); }
  }

  async function saveRadius() {
    try { await call("/api/admin/investor-settings/location-radius", { method: "PUT", body: { km: Number($("radiusKm").value) } }); flash("تم حفظ المسافة."); }
    catch (error) { flash(error.message, true); }
  }

  async function publishNotice() {
    const body = $("noticeBody").value.trim();
    if (!await appConfirm("سيُنشر نص الإشعار كنسخة جديدة. هل تريد المتابعة؟")) return;
    try {
      const result = await call("/api/admin/privacy-notice", { method: "POST", body: { body, is_placeholder: false } });
      flash(`تم نشر إشعار الخصوصية (النسخة ${result.version_no}).`);
      loadSettings();
    } catch (error) { flash(error.message, true); }
  }

  function wire() {
    $("invApply").addEventListener("click", () => { state.offset = 0; loadList(); });
    $("invQ").addEventListener("keydown", event => { if (event.key === "Enter") { state.offset = 0; loadList(); } });
    $("invExport").addEventListener("click", exportList);
    $("invPrev").addEventListener("click", () => { state.offset = Math.max(0, state.offset - PAGE); loadList(); });
    $("invNext").addEventListener("click", () => { state.offset += PAGE; loadList(); });
    $("invBulkReject").addEventListener("click", rejectSelected);
    // The count badge on the tab stays current while an admin is on the page.
    setInterval(() => { if (can("investors_approve")) loadPendingBadge(); }, 60000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();
})();
