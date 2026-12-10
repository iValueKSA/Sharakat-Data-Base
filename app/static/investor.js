// Investor accounts: registration, verification, questionnaire, matches ("فرص مناسبة لك") and the admin investor views.
// Investor requests use the investor cookie only; staff requests keep using the staff session. Nothing here reads the
// investor cookie from the staff code path, and the staff code never calls these endpoints except through the
// admin investor panel.
(function () {
  "use strict";

  const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  const $ = id => document.getElementById(id);
  const state = { enabled: false, investor: null, definition: null, answers: {} };

  async function call(url, options = {}) {
    const headers = options.body !== undefined ? { "Content-Type": "application/json" } : {};
    const response = await fetch(url, { credentials: "same-origin", headers, ...options,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined });
    let payload = null;
    try { payload = await response.json(); } catch { payload = null; }
    if (!response.ok) {
      const detail = payload && (payload.detail || payload.message);
      const error = new Error(typeof detail === "string" ? detail : "تعذر إكمال الطلب. حاول لاحقاً.");
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function openDialog(id) { const d = $(id); if (d && !d.open) d.showModal(); }
  function closeDialog(id) { const d = $(id); if (d && d.open) d.close(); }

  // ---------- header and dialogs ----------
  function ensureHeaderButton() {
    if (!state.enabled || $("investorRegisterBtn")) return;
    const host = document.querySelector(".top-actions");
    if (!host) return;
    const button = document.createElement("button");
    button.type = "button"; button.id = "investorRegisterBtn"; button.className = "button button-quiet investor-header-button";
    button.textContent = "إنشاء حساب مستثمر";
    button.addEventListener("click", () => openRegister());
    host.insertBefore(button, host.firstChild);
  }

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
      notify(result.message || "أُرسل رابط التأكيد إلى بريدك الإلكتروني.");
    } catch (error) {
      $("investorRegisterError").textContent = error.message;
    }
  }

  function notify(text) {
    const box = $("investorNotice");
    if (!box) { window.alert(text); return; }
    box.textContent = text; box.hidden = false;
    setTimeout(() => { box.hidden = true; }, 9000);
  }

  async function handleVerifyLink() {
    const token = new URLSearchParams(window.location.search).get("verify_investor");
    if (!token) return;
    try {
      await call("/api/investor/verify", { method: "POST", body: { token } });
      notify("تم تأكيد بريدك الإلكتروني. يمكنك الآن تسجيل الدخول.");
    } catch (error) {
      notify(error.message);
    }
    const url = new URL(window.location.href);
    url.searchParams.delete("verify_investor");
    window.history.replaceState({}, "", url.pathname + url.search + url.hash);
  }

  // ---------- investor area ----------
  async function openInvestorArea() {
    try {
      const me = await call("/api/investor/me");
      state.investor = me;
      renderInvestorHeader();
      openDialog("investorAreaDialog");
      await showTab("questionnaire");
    } catch (error) {
      notify(error.status === 401 ? "سجّل الدخول أولاً." : error.message);
    }
  }

  function renderInvestorHeader() {
    const me = state.investor || {};
    $("investorAreaName").textContent = me.name || "";
    $("investorAreaEmail").textContent = me.email || "";
    $("investorNotifications").checked = !!me.notifications_consent;
  }

  async function showTab(tab) {
    document.querySelectorAll("[data-investor-tab]").forEach(b => b.classList.toggle("is-active", b.dataset.investorTab === tab));
    document.querySelectorAll("[data-investor-panel]").forEach(p => { p.hidden = p.dataset.investorPanel !== tab; });
    if (tab === "questionnaire") await renderQuestionnaire();
    if (tab === "matches") await renderMatches();
    if (tab === "account") renderInvestorHeader();
  }

  async function renderQuestionnaire() {
    const host = $("investorQuestionnaire");
    host.textContent = "جارٍ التحميل…";
    try {
      const data = await call("/api/investor/questionnaire");
      state.definition = data.definition; state.answers = data.answers || {};
      host.innerHTML = "";
      const form = document.createElement("form");
      form.id = "investorAnswersForm";
      for (const question of data.definition.questions) {
        const fieldset = document.createElement("fieldset");
        fieldset.className = "investor-question";
        const multi = question.multi_select;
        fieldset.innerHTML = `<legend>${esc(question.label)}${multi ? " <small>(يمكن اختيار أكثر من خيار)</small>" : ""}</legend>`;
        for (const option of question.options) {
          const checked = (state.answers[question.key] || []).includes(option.key);
          const label = document.createElement("label");
          label.className = "investor-option";
          label.innerHTML = `<input type="${multi ? "checkbox" : "radio"}" name="${esc(question.key)}" value="${esc(option.key)}" ${checked ? "checked" : ""}> ${esc(option.label)}`;
          fieldset.appendChild(label);
        }
        form.appendChild(fieldset);
      }
      const save = document.createElement("button");
      save.type = "submit"; save.className = "button button-gold"; save.textContent = "حفظ الإجابات وعرض الفرص";
      form.appendChild(save);
      const status = document.createElement("p"); status.id = "investorAnswersStatus"; status.className = "investor-status";
      form.appendChild(status);
      form.addEventListener("submit", submitAnswers);
      host.appendChild(form);
    } catch (error) {
      host.textContent = error.message;
    }
  }

  async function submitAnswers(event) {
    event.preventDefault();
    const answers = {};
    for (const question of state.definition.questions) {
      const picked = [...document.querySelectorAll(`#investorAnswersForm input[name="${CSS.escape(question.key)}"]:checked`)].map(i => i.value);
      if (picked.length) answers[question.key] = question.multi_select ? picked : picked[0];
    }
    const status = $("investorAnswersStatus");
    try {
      await call("/api/investor/answers", { method: "PUT", body: { answers } });
      status.textContent = "تم الحفظ. الفرص المناسبة لك جاهزة في تبويب «فرص مناسبة لك».";
      await showTab("matches");
    } catch (error) {
      status.textContent = error.message;
    }
  }

  async function renderMatches() {
    const host = $("investorMatches");
    host.textContent = "جارٍ التحميل…";
    try {
      const data = await call("/api/investor/matches");
      if (!data.complete) { host.innerHTML = `<p class="investor-status">${esc(data.message || "أكمل الاستبيان لعرض الفرص.")}</p>`; return; }
      const disclaimer = `<p class="investor-disclaimer">${esc(data.disclaimer)}</p>`;
      if (!data.items.length) { host.innerHTML = disclaimer + "<p>لا توجد فرص متاحة تطابق إجاباتك حالياً.</p>"; return; }
      host.innerHTML = disclaimer + data.items.map(item => `
        <article class="investor-match">
          <h3>${esc(item.title)}</h3>
          <p class="investor-meta">${esc(item.sector || "")} · ${esc(item.city || "")} · ${esc(item.opportunity_type || "نوع غير محدد")}${item.size_tier ? " · " + esc(item.size_tier) : ""}</p>
          <p class="investor-why"><b>ليش؟</b> ${esc(item.why)}</p>
          ${item.deadline ? `<p class="investor-meta">آخر موعد: ${esc(item.deadline)}</p>` : ""}
        </article>`).join("");
    } catch (error) {
      host.textContent = error.message;
    }
  }

  async function saveNotifications(event) {
    const granted = event.target.checked;
    try { await call("/api/investor/notifications", { method: "POST", body: { granted } }); }
    catch (error) { event.target.checked = !granted; notify(error.message); }
  }

  async function requestDeletion() {
    if (!window.confirm("هل تريد طلب حذف حسابك وبياناتك؟ سيتم تنفيذ الحذف بعد 30 يوماً، ولن تتمكن من الدخول خلال هذه المدة.")) return;
    try {
      await call("/api/investor/deletion-request", { method: "POST", body: { confirm: true } });
      closeDialog("investorAreaDialog");
      notify("تم تسجيل طلب الحذف. سيُنفّذ بعد 30 يوماً.");
    } catch (error) { notify(error.message); }
  }

  async function logout() {
    try { await call("/api/investor/logout", { method: "POST" }); } catch { /* ignore */ }
    state.investor = null;
    closeDialog("investorAreaDialog");
    notify("تم تسجيل الخروج.");
  }

  // Called by the shared login form when the account is an investor.
  window.investorSignedIn = function (user) {
    state.investor = user;
    openInvestorArea();
  };

  function wire() {
    $("investorRegisterForm").addEventListener("submit", submitRegister);
    $("investorNotifications").addEventListener("change", saveNotifications);
    $("investorDeleteBtn").addEventListener("click", requestDeletion);
    $("investorLogoutBtn").addEventListener("click", logout);
    document.querySelectorAll("[data-investor-tab]").forEach(b => b.addEventListener("click", () => showTab(b.dataset.investorTab)));
  }

  async function init() {
    wire();
    try {
      const status = await call("/api/investor/status");
      state.enabled = !!status.enabled;
    } catch { state.enabled = false; }
    ensureHeaderButton();
    await handleVerifyLink();
  }

  window.investorUi = { openRegister, openInvestorArea };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
