/* فرص جديدة من مصادر جديدة: review before publish (publication_control only) and the sources-page mode badges.
 * Endpoints: GET /api/admin/source-review-items, POST .../{id}/approve, POST .../{id}/reject,
 * POST /api/admin/source-auto-publish/{key}?enabled=bool. Nothing here is public: the section is hidden from
 * every user without publication_control.
 * Globals from app.js: $, api, toast, state, applyRoleVisibility.
 */
(function () {
  "use strict";
  const LIST = "/api/admin/source-review-items";
  // Every review-gated source (app/new_sources.py REVIEW_SOURCE_KEYS), including the heuristic listing sources.
  const REVIEW_KEYS = ["zatca-elan", "umm-al-qura-watchlist", "chamber-alahsa", "chamber-eastern", "sar-railways",
    "ncvc-alahsa", "nhc"];
  const MATCH_FIELD_LABELS = {
    title_similarity: "تشابه العنوان", location_similarity: "تشابه الموقع", area_similarity: "تشابه المساحة",
    owner_match: "الجهة المالكة نفسها", plot_match: "رقم القطعة نفسه", plan_match: "رقم المخطط نفسه",
    duration_match: "مدة العقد نفسها", deadline_match: "الموعد النهائي نفسه",
    same_normalized_reference: "الرقم المرجعي نفسه",
  };
  const MIN_REASON = 8;
  const ui = { active: null, items: [], autoPublish: {} };
  const num = value => Number(value || 0).toLocaleString("ar-SA-u-nu-latn");
  // The review queue and auto-publish switch are publication_control; the probe note needs sources_manage.
  const canPublish = () => Boolean(window.hasPerm && window.hasPerm("publication_control"));
  const canManageSources = () => Boolean(window.hasPerm && window.hasPerm("sources_manage"));

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value; else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value); else node.setAttribute(key, value === true ? "" : value);
    }
    node.append(...children.filter(child => child !== null && child !== undefined));
    return node;
  }
  function sourceName(key) {
    const source = (state.sources || []).find(item => item.key === key);
    return source ? source.name : key;
  }
  function setState(kind, message) {
    const box = $("newSourceReviewState");
    box.hidden = !kind; box.className = `doc-state nsr-state doc-state-${kind || "none"}`; box.textContent = message || "";
    box.setAttribute("role", kind === "error" ? "alert" : "status");
  }

  async function loadNewSourceReview() {
    const section = $("newSourceReview");
    if (!section) return;
    section.hidden = !canPublish();
    if (!canPublish()) return;
    setState("loading", "جارٍ تحميل الفرص المنتظرة…");
    try {
      const data = await api(`${LIST}?status=PENDING&limit=200`);
      ui.autoPublish = data.auto_publish || {};
      ui.items = data.items || [];
      $("newSourceReviewCount").textContent = num(ui.items.length);
      renderRows(ui.items);
      setState(ui.items.length ? null : "empty", ui.items.length ? "" : "لا توجد فرص بانتظار الاعتماد.");
    } catch (error) {
      setState("error", `تعذر تحميل الفرص: ${error.message}`);
    }
  }

  function renderRows(items) {
    const rows = [];
    for (const item of items) {
      rows.push(el("tr", { "data-review-item": item.id },
        el("td", { text: sourceName(item.source_key) }),
        el("td", { class: "nsr-title", text: item.title || "—" }),
        el("td", { text: item.owner || "—" }),
        el("td", { text: item.location || "—" }),
        el("td", { class: "nsr-date", dir: "ltr", text: item.deadline || "بدون موعد" }),
        el("td", {}, item.url ? el("a", { href: item.url, target: "_blank", rel: "noopener noreferrer", class: "nsr-link" },
          "فتح صفحة المصدر") : "—"),
        el("td", { class: "nsr-decide" },
          el("button", { type: "button", class: "button button-dark", onclick: () => openDecision(item, "approve") }, "اعتماد ونشر"),
          el("button", { type: "button", class: "button button-quiet", onclick: () => openDecision(item, "reject") }, "رفض"))));
      const evidenceRow = duplicateRow(item);
      if (evidenceRow) rows.push(evidenceRow);
      if (ui.active && ui.active.item.id === item.id) rows.push(decisionRow(ui.active));
    }
    $("newSourceReviewRows").replaceChildren(...rows);
  }

  // The possible-duplicate match recorded when the item was staged: matched master, score, matching fields.
  function duplicateRow(item) {
    const matches = item.duplicate_evidence || [];
    if (!matches.length) return null;
    const percent = value => `${Math.round(Number(value || 0) * 100)}%`;
    const blocks = matches.map(match => {
      const fields = Object.entries(match.matching_fields || {}).map(([key, value]) => {
        const label = MATCH_FIELD_LABELS[key] || key;
        return el("li", { text: typeof value === "number" ? `${label}: ${percent(value)}` : label });
      });
      return el("div", { class: "nsr-dup-match" },
        el("p", { class: "nsr-dup-head" },
          el("strong", { text: match.certain_match ? "مطابقة مؤكدة محتملة" : "تشابه محتمل" }),
          el("span", { text: ` — درجة التشابه ${percent(match.score)} مع فرصة قائمة: ` }),
          el("span", { class: "nsr-dup-master", dir: "auto",
            text: `${match.master_canonical_id || match.master_id} — ${match.master_title || ""}` }),
          match.matched_source_key ? el("span", { class: "nsr-muted", text: ` (سجل من ${sourceName(match.matched_source_key)})` }) : null),
        fields.length ? el("ul", { class: "nsr-dup-fields" }, ...fields) : null,
        (match.contradicting_evidence || []).length
          ? el("p", { class: "nsr-muted", text: `فروق: ${match.contradicting_evidence.join(" · ")}` }) : null,
        match.matched_source_url ? el("a", { href: match.matched_source_url, target: "_blank",
          rel: "noopener noreferrer", class: "nsr-link" }, "فتح سجل الفرصة القائمة") : null);
    });
    return el("tr", { class: "nsr-dup-row", "data-review-duplicates": item.id }, el("td", { colspan: "7" },
      el("div", { class: "nsr-dup", role: "note", "aria-label": "تشابه محتمل مع فرصة قائمة" },
        el("p", { class: "nsr-dup-lead", text: "قبل الاعتماد: قد تكون هذه الفرصة مكررة." }), ...blocks)));
  }

  function openDecision(item, kind) {
    ui.active = { item, kind, error: "" };
    renderRows(ui.items);
  }
  function decisionRow(active) {
    const { item, kind } = active;
    const reason = el("textarea", { id: "newSourceReviewReason", rows: "3", maxlength: "1000",
      "aria-describedby": "newSourceReviewReasonHint", placeholder: `اكتب سبب الرفض (${MIN_REASON} أحرف على الأقل)` });
    const error = el("p", { id: "newSourceReviewError", class: "nsr-error", role: "alert", hidden: !active.error,
      text: active.error || "" });
    const confirmText = kind === "approve"
      ? "تأكيد الاعتماد: ستُنشأ فرصة جديدة وتظهر في الفرص المتاحة لجميع المستخدمين، ولا يمكن التراجع عن النشر من هذه الشاشة."
      : "تأكيد الرفض: لن تُنشر هذه الفرصة، ولن تعود إلى المراجعة من هذه الشاشة.";
    const confirm = () => {
      const text = kind === "reject" ? reason.value.trim() : "";
      if (kind === "reject" && text.length < MIN_REASON) {
        error.hidden = false; error.textContent = `سبب الرفض مطلوب ويجب ألا يقل عن ${MIN_REASON} أحرف.`; reason.focus(); return;
      }
      submit(item, kind, text);
    };
    return el("tr", { class: "nsr-decision-row" }, el("td", { colspan: "7" },
      el("div", { class: "nsr-confirm", role: "group", "aria-label": kind === "approve" ? "تأكيد الاعتماد" : "تأكيد الرفض" },
        el("p", { text: confirmText }),
        kind === "reject" ? el("label", { for: "newSourceReviewReason", text: "سبب الرفض" }) : null,
        kind === "reject" ? reason : null,
        kind === "reject" ? el("p", { id: "newSourceReviewReasonHint", class: "nsr-muted", text: "السبب مطلوب ويُحفظ في سجل التدقيق." }) : null,
        error,
        el("div", { class: "nsr-actions" },
          el("button", { type: "button", class: kind === "approve" ? "button button-dark" : "button button-dark nsr-danger",
            id: "newSourceReviewConfirm", onclick: confirm }, kind === "approve" ? "تأكيد الاعتماد والنشر" : "تأكيد الرفض"),
          el("button", { type: "button", class: "button button-quiet", onclick: () => { ui.active = null; renderRows(ui.items); } }, "إلغاء")))));
  }

  async function submit(item, kind, reason) {
    const url = `${LIST}/${item.id}/${kind === "approve" ? "approve" : "reject"}`;
    try {
      const body = kind === "approve" ? {} : { reason };
      const result = await api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      ui.active = null;
      toast(kind === "approve" ? (result.master_id ? "تم الاعتماد والنشر" : "تم حفظ الاعتماد") : "تم رفض الفرصة");
      await loadNewSourceReview();
      if (window.decorateSourceCards) await window.decorateSourceCards();
    } catch (error) {
      if (ui.active) ui.active.error = `لم يُحفظ القرار: ${error.message}`;
      renderRows(ui.items);
    }
  }

  // ---------------------------------------------------------------- sources page: mode badges and probe status

  async function decorateSourceCards() {
    const cards = [...document.querySelectorAll(".source-card")];
    let autoPublish = null;
    if (canPublish()) {
      try { autoPublish = (await api(`${LIST}?status=PENDING&limit=1`)).auto_publish || {}; } catch { autoPublish = null; }
    }
    for (const card of cards) {
      const key = card.querySelector("[data-source-opportunities]")?.dataset.sourceOpportunities;
      const source = (state.sources || []).find(item => item.key === key);
      if (!key || !source) continue;
      card.querySelectorAll(".nsr-added").forEach(node => node.remove());
      const head = card.querySelector(".source-card-head");
      if (REVIEW_KEYS.includes(key) && autoPublish) {
        const on = Boolean(autoPublish[key]);
        head?.append(el("span", { class: `nsr-badge nsr-added ${on ? "nsr-auto" : "nsr-review"}`, text: on ? "نشر تلقائي" : "مراجعة قبل النشر" }));
        card.append(autoPublishBox(key, on));
      } else if (source.coverage_status === "NEEDS_SETUP") {
        head?.append(el("span", { class: "nsr-badge nsr-added nsr-setup", text: "بحاجة لإعداد" }));
        if (canManageSources()) card.append(el("p", { class: "nsr-probe nsr-added",
          text: source.last_probe || "لم يُجرَ اختبار بعد." }));
      }
    }
    if (window.applyRoleVisibility) applyRoleVisibility();
  }

  function autoPublishBox(key, on) {
    const confirm = el("div", { class: "nsr-confirm nsr-added", hidden: true });
    const toggle = el("button", { type: "button", class: "button button-quiet nsr-toggle",
      onclick: () => {
        confirm.hidden = false;
        confirm.replaceChildren(
          el("p", { text: on
            ? "إيقاف النشر التلقائي يعيد الفرص الجديدة من هذا المصدر إلى المراجعة قبل النشر."
            : "تشغيل النشر التلقائي يعني أن الفرص الجديدة من هذا المصدر تُنشر مباشرة دون مراجعة. هل تريد التشغيل؟" }),
          el("div", { class: "nsr-actions" },
            el("button", { type: "button", class: "button button-dark", onclick: () => setAutoPublish(key, !on) },
              on ? "تأكيد الإيقاف" : "تأكيد التشغيل"),
            el("button", { type: "button", class: "button button-quiet", onclick: () => { confirm.hidden = true; } }, "إلغاء")));
      } }, on ? "إيقاف النشر التلقائي" : "تشغيل النشر التلقائي");
    return el("div", { class: "nsr-mode-box nsr-added" },
      el("p", { class: "nsr-muted", text: on ? "الفرص الجديدة تُنشر مباشرة." : "الفرص الجديدة تنتظر الاعتماد قبل النشر." }),
      toggle, confirm);
  }

  async function setAutoPublish(key, enabled) {
    try {
      await api(`/api/admin/source-auto-publish/${encodeURIComponent(key)}?enabled=${enabled ? "true" : "false"}`, { method: "POST" });
      toast(enabled ? "تم تشغيل النشر التلقائي" : "تم إيقاف النشر التلقائي");
      if (window.loadSources) await window.loadSources();
      await loadNewSourceReview();
    } catch (error) {
      toast(`تعذر تغيير وضع النشر: ${error.message}`);
    }
  }

  window.loadNewSourceReview = loadNewSourceReview;
  window.decorateSourceCards = decorateSourceCards;
})();
