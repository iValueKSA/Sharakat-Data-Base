/* فرص جديدة من مصادر جديدة: review before publish (admin only) and the sources-page mode badges.
 * Endpoints: GET /api/admin/source-review-items, POST .../{id}/approve, POST .../{id}/reject,
 * POST /api/admin/source-auto-publish/{key}?enabled=bool. Nothing here is public: the section is hidden from
 * every role except admin.
 * Globals from app.js: $, api, toast, state, applyRoleVisibility.
 */
(function () {
  "use strict";
  const LIST = "/api/admin/source-review-items";
  const REVIEW_KEYS = ["zatca-elan", "umm-al-qura-watchlist"];
  const MIN_REASON = 8;
  const ui = { active: null, items: [], autoPublish: {} };
  const num = value => Number(value || 0).toLocaleString("ar-SA-u-nu-latn");
  const isAdmin = () => Boolean(state.user && state.user.role === "admin");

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
    section.hidden = !isAdmin();
    if (!isAdmin()) return;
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
      if (ui.active && ui.active.item.id === item.id) rows.push(decisionRow(ui.active));
    }
    $("newSourceReviewRows").replaceChildren(...rows);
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
    if (isAdmin()) {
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
        if (isAdmin()) card.append(el("p", { class: "nsr-probe nsr-added", "data-role": "admin",
          text: source.last_probe || "لم يُجرَ اختبار بعد." }));
      }
    }
    if (window.applyRoleVisibility) applyRoleVisibility();
  }

  function autoPublishBox(key, on) {
    const confirm = el("div", { class: "nsr-confirm nsr-added", hidden: true });
    const toggle = el("button", { type: "button", class: "button button-quiet nsr-toggle", "data-role": "admin",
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
    return el("div", { class: "nsr-mode-box nsr-added", "data-role": "admin" },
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
