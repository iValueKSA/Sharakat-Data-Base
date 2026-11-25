/* مراجعة الوثائق: document candidates review page.
 * Uses the existing /api/admin/document-collection/* endpoints. Links only: the official files and
 * pages open in a new tab; nothing is embedded, proxied or downloaded here.
 * Globals from app.js: $, api, toast, state, showDetail.
 */
(function () {
  "use strict";
  const BASE = "/api/admin/document-collection";
  const LEVELS = { DIRECT_DOWNLOAD: "تحميل مباشر", PURCHASE_REQUIRED: "يتطلب الشراء", OFFICIAL_PAGE_ONLY: "الصفحة الرسمية فقط" };
  const TYPES = { TERMS_AND_CONDITIONS_BOOKLET: "كراسة الشروط والمواصفات", DRAFT_CONTRACT: "مسودة العقد",
    INVESTMENT_BROCHURE: "دليل المستثمر", GENERAL_ATTACHMENT: "مرفق رسمي", SITE_MAP: "مخطط الموقع",
    TECHNICAL_ATTACHMENT: "مرفق فني", UNKNOWN_DOCUMENT_TYPE: "نوع غير مؤكد" };
  const REVIEW = { PENDING: "بانتظار المراجعة", APPROVED: "معتمدة", REJECTED: "مرفوضة" };
  const VERIFICATION = { READY_FOR_APPROVAL: "جاهزة للاعتماد", NEEDS_REVIEW: "تحتاج مراجعة",
    TEMPORARILY_UNREACHABLE: "تعذر الوصول مؤقتًا", IDENTITY_VERIFIED: "تم التحقق من الهوية",
    ACCESS_VERIFIED: "تم التحقق من الوصول", RESTRICTED: "مقيّدة", CHANGED: "تغيّرت", WITHDRAWAL_PROPOSED: "مقترح سحبها" };
  const ACCESS = { PUBLIC_DIRECT_DOWNLOAD: "ملف عام", PUBLIC_SOURCE_PAGE: "صفحة رسمية", LOGIN_REQUIRED: "يتطلب تسجيل الدخول",
    PAYMENT_REQUIRED_FOR_DOCUMENT: "يتطلب الدفع للاطلاع", RESTRICTED: "مقيّد", UNKNOWN: "غير متحقق" };
  const ds = { items: [], selected: null, pendingAction: null, loaded: false };
  const num = value => Number(value).toLocaleString("ar-SA-u-nu-latn");
  const date = value => value ? new Date(value).toLocaleDateString("ar-SA-u-nu-latn", { year: "numeric", month: "short", day: "numeric" }) : "—";
  const canDecide = () => ["admin", "analyst"].includes(state.user && state.user.role);

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value; else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value); else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat()) if (child !== null && child !== undefined) node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    return node;
  }
  function externalLink(url, label) {
    // Official URLs only, opened by the browser; never fetched, embedded or proxied by the platform.
    if (!url || !/^https:\/\//i.test(url)) return el("span", { class: "doc-muted", text: "غير متاح" });
    return el("a", { href: url, target: "_blank", rel: "noopener noreferrer", class: "doc-external" }, label, el("span", { class: "doc-external-mark", "aria-hidden": "true", text: "↗" }));
  }
  function priceCell(item) {
    const verified = item.verified_amount !== null && item.verified_currency && item.publicly_displayable_price !== false;
    if (verified) return el("span", { class: "doc-price doc-price-ok" }, `${num(item.verified_amount)} ر.س`, el("small", { text: "سعر مُتحقق" }));
    if (item.raw_amount !== null && item.raw_amount !== undefined) {
      // An unverified amount is never shown as a price.
      return el("span", { class: "doc-price doc-price-raw" }, el("small", { text: "قيمة خام غير مُتحققة" }), `${num(item.raw_amount)}`);
    }
    return el("span", { class: "doc-muted", text: "لا يوجد" });
  }
  function purchaseCell(item) {
    if (item.participation_requirement === "PURCHASE_REQUIRED_FOR_PARTICIPATION") return el("span", { class: "doc-chip doc-chip-warn", text: "مطلوب للمشاركة" });
    if (item.participation_requirement === "PURCHASE_NOT_REQUIRED_CONFIRMED") return el("span", { class: "doc-chip", text: "غير مطلوب" });
    return el("span", { class: "doc-muted", text: "غير مؤكد" });
  }
  function levelCell(item) {
    return item.investor_access_level ? el("span", { class: "doc-chip doc-chip-level", text: LEVELS[item.investor_access_level] })
      : el("span", { class: "doc-chip doc-chip-muted", text: "غير متحقق" });
  }
  function statusCell(item) {
    return el("span", { class: `doc-chip doc-review-${(item.review_status || "").toLowerCase()}` }, REVIEW[item.review_status] || item.review_status || "—");
  }

  function setState(kind, message) {
    const box = $("docReviewState");
    box.hidden = !kind; box.className = `doc-state doc-state-${kind || "none"}`; box.textContent = message || "";
    box.setAttribute("role", kind === "error" ? "alert" : "status");
  }

  async function loadDocumentReview() {
    $("docReviewDecisionNote").hidden = canDecide();
    const params = new URLSearchParams({ limit: "200" });
    for (const [id, key] of [["docReviewSource", "source_key"], ["docReviewStatus", "review_status"], ["docReviewLevel", "access_level"]]) {
      const value = $(id).value; if (value) params.set(key, value);
    }
    $("docReviewRows").replaceChildren(); setState("loading", "جارٍ تحميل الوثائق…");
    try {
      const data = await api(`${BASE}/candidates?${params.toString()}`);
      ds.items = data.items || []; ds.loaded = true;
      $("docReviewTotal").textContent = num(data.total || 0);
      fillSources(ds.items);
      renderRows();
      setState(ds.items.length ? null : "empty", ds.items.length ? "" : "لا توجد وثائق تطابق عوامل التصفية الحالية.");
    } catch (error) {
      setState("error", `تعذر تحميل الوثائق: ${error.message}`);
    }
  }
  function fillSources(items) {
    const select = $("docReviewSource"); const current = select.value;
    const known = new Set([...select.options].map(option => option.value));
    for (const item of items) if (item.source_key && !known.has(item.source_key)) {
      select.append(el("option", { value: item.source_key, text: item.source_name || item.source_key })); known.add(item.source_key);
    }
    select.value = current;
  }
  function renderRows() {
    const rows = ds.items.map(item => el("tr", { "data-candidate": item.id, class: ds.selected === item.id ? "is-selected" : null },
      el("td", {}, el("button", { type: "button", class: "doc-link-button", onclick: () => item.opportunity_id && showDetail(item.opportunity_id),
        title: "فتح تفاصيل الفرصة" }, item.master_title || item.title || `فرصة ${item.opportunity_id}`)),
      el("td", { text: item.source_name || item.source_key || "—" }),
      el("td", { text: TYPES[item.document_category] || item.document_category || "—" }),
      el("td", {}, levelCell(item)), el("td", {}, purchaseCell(item)), el("td", {}, priceCell(item)),
      el("td", {}, statusCell(item)), el("td", { text: date(item.created_at) }),
      el("td", {}, el("button", { type: "button", class: "button button-quiet doc-open", onclick: () => openCandidate(item.id),
        "aria-label": `عرض تفاصيل الوثيقة ${item.id}` }, "التفاصيل"))));
    $("docReviewRows").replaceChildren(...rows);
  }

  async function openCandidate(id) {
    const item = ds.items.find(candidate => candidate.id === id); if (!item) return;
    ds.selected = id; ds.pendingAction = null; renderRows();
    const panel = $("docReviewDetail"); panel.hidden = false;
    const evidence = item.evidence || {}; const direct = evidence.direct_link || {}; const price = evidence.price || {};
    const facts = [
      ["نوع الوثيقة", TYPES[item.document_category] || item.document_category],
      ["مستوى الوصول للمستثمر", item.investor_access_level ? LEVELS[item.investor_access_level] : "غير متحقق"],
      ["حالة الوصول", ACCESS[item.access_status] || item.access_status],
      ["الشراء للمشاركة", item.participation_requirement === "PURCHASE_REQUIRED_FOR_PARTICIPATION" ? "مطلوب (يُذكر للمستثمر صراحة)" : "غير مؤكد"],
      ["حالة التحقق", VERIFICATION[item.verification_status] || item.verification_status],
      ["نطاق الرابط", direct.route_scope === "SAME_PROVIDER_OPPORTUNITY_ATTACHMENT" ? "مرتبط بهذه الفرصة فقط" : (direct.route_scope ? "غير مرتبط حصريًا" : "—")],
      ["توقيع الملف", direct.signature ? `${direct.signature} · ${direct.content_type || ""}` : "—"],
      ["فحص الصفحة الأولى", (direct.first_page_check || {}).status === "PHRASE_FOUND" ? "العبارة المعتمدة موجودة" : ((direct.first_page_check || {}).status || "—")],
      ["تحقق السعر", price.verification === "FIELD_MATCHED_TO_BOOKLET_PRICE_LABEL" ? "مُتحقق (القيمة والعملة)" : `غير مُتحقق (${price.verification || "لا يوجد"})`],
    ];
    const missing = (item.missing_evidence || []).filter(Boolean);
    $("docReviewDetailTitle").textContent = item.master_title || item.title || `وثيقة ${id}`;
    $("docReviewDetailBody").replaceChildren(
      el("div", { class: "doc-links" }, externalLink(item.url, "فتح الوثيقة الرسمية"), externalLink(item.source_opportunity_url, "فتح صفحة الإعلان الرسمية")),
      el("dl", { class: "doc-facts" }, facts.map(([label, value]) => [el("dt", { text: label }), el("dd", { text: value || "—" })])),
      missing.length ? el("p", { class: "doc-muted", text: `أدلة ناقصة: ${missing.join("، ")}` }) : null,
      (item.review_reason_codes || []).length ? el("p", { class: "doc-muted", text: `أسباب الإحالة للمراجعة: ${item.review_reason_codes.join("، ")}` }) : null,
      el("h3", { class: "doc-subtitle", text: "السجل" }), el("ol", { class: "doc-history", id: "docReviewHistory" }, el("li", { class: "doc-muted", text: "جارٍ تحميل السجل…" })));
    renderActions(item);
    try {
      const history = await api(`${BASE}/candidates/${id}/history`);
      const events = history.events || history.items || history || [];
      $("docReviewHistory").replaceChildren(...(events.length ? events.map(event => el("li", {},
        el("b", { text: event.event_type || event.type || "حدث" }), " · ", event.outcome || "", " · ", date(event.created_at || event.occurred_at)))
        : [el("li", { class: "doc-muted", text: "لا يوجد سجل بعد." })]));
    } catch (error) {
      $("docReviewHistory").replaceChildren(el("li", { class: "doc-state-error", role: "alert", text: `تعذر تحميل السجل: ${error.message}` }));
    }
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function renderActions(item) {
    const box = $("docReviewActions");
    if (!canDecide()) { box.replaceChildren(el("p", { class: "doc-muted", text: "عرض فقط: الاعتماد والرفض متاحان للمسؤول والمحلل." })); return; }
    if (item.review_status !== "PENDING") { box.replaceChildren(el("p", { class: "doc-muted", text: `تمت مراجعة هذه الوثيقة (${REVIEW[item.review_status] || item.review_status}).` })); return; }
    const reason = el("textarea", { id: "docReviewReason", rows: "3", maxlength: "1000", "aria-describedby": "docReviewReasonHint",
      placeholder: "اكتب سبب القرار (8 أحرف على الأقل)" });
    const hint = el("p", { id: "docReviewReasonHint", class: "doc-muted", text: "السبب مطلوب ويُحفظ في سجل التدقيق." });
    const error = el("p", { id: "docReviewActionError", class: "doc-state-error", role: "alert", hidden: true });
    const confirmBox = el("div", { id: "docReviewConfirm", class: "doc-confirm", hidden: true });
    const decide = kind => {
      const text = reason.value.trim();
      if (text.length < 8) { error.hidden = false; error.textContent = "السبب مطلوب ويجب ألا يقل عن 8 أحرف."; reason.focus(); return; }
      error.hidden = true; ds.pendingAction = kind;
      confirmBox.hidden = false;
      confirmBox.replaceChildren(
        el("p", { text: kind === "approve"
          ? "تأكيد الاعتماد: ستُنشر الوثيقة للمستثمرين إذا اجتازت جميع فحوص النشر الصارمة."
          : "تأكيد الرفض: لن تُنشر هذه الوثيقة." }),
        el("div", { class: "doc-action-row" },
          el("button", { type: "button", class: "button button-dark", id: "docReviewConfirmButton", onclick: () => submit(item, kind, text) },
            kind === "approve" ? "تأكيد الاعتماد" : "تأكيد الرفض"),
          el("button", { type: "button", class: "button button-quiet", onclick: () => { confirmBox.hidden = true; ds.pendingAction = null; } }, "إلغاء")));
      confirmBox.querySelector("#docReviewConfirmButton").focus();
    };
    box.replaceChildren(el("label", { for: "docReviewReason", text: "سبب القرار" }), reason, hint, error,
      el("div", { class: "doc-action-row" },
        el("button", { type: "button", class: "button button-dark", id: "docReviewApprove", onclick: () => decide("approve") }, "اعتماد"),
        el("button", { type: "button", class: "button button-quiet", id: "docReviewReject", onclick: () => decide("reject") }, "رفض")),
      confirmBox, el("div", { id: "docReviewResult", "aria-live": "polite" }));
  }

  async function submit(item, kind, reason) {
    const button = $("docReviewConfirmButton"); button.disabled = true; button.textContent = "جارٍ الحفظ…";
    try {
      const result = await api(`${BASE}/candidates/${item.id}/${kind}`, { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason }) });
      $("docReviewConfirm").hidden = true;
      const published = result.document_publication === "PUBLISHED";
      $("docReviewResult").replaceChildren(el("div", { class: `doc-state ${published ? "doc-state-ok" : "doc-state-empty"}`, role: "status" },
        kind === "approve"
          ? (published ? `تم الاعتماد والنشر. رقم الوثيقة المنشورة: ${result.document_id} · مستوى الوصول: ${LEVELS[result.investor_access_level] || "—"}`
                       : "تم حفظ الاعتماد دون نشر.")
          : "تم رفض الوثيقة."));
      toast(kind === "approve" ? "تم حفظ قرار الاعتماد" : "تم حفظ قرار الرفض");
      await loadDocumentReview();
    } catch (error) {
      button.disabled = false; button.textContent = kind === "approve" ? "تأكيد الاعتماد" : "تأكيد الرفض";
      $("docReviewResult").replaceChildren(el("div", { class: "doc-state doc-state-error", role: "alert", text: `لم يُحفظ القرار: ${error.message}` }));
    }
  }

  window.loadDocumentReview = loadDocumentReview;
  document.addEventListener("DOMContentLoaded", () => {
    for (const id of ["docReviewSource", "docReviewStatus", "docReviewLevel"]) $(id)?.addEventListener("change", loadDocumentReview);
    $("docReviewRefresh")?.addEventListener("click", loadDocumentReview);
    $("docReviewClose")?.addEventListener("click", () => { $("docReviewDetail").hidden = true; ds.selected = null; renderRows(); });
  });
})();
