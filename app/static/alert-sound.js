/* صوت التنبيهات المهمة (admin/analyst only).
 *
 * Polls GET /api/admin/alerts/stream?since=<cursor> once a minute while the page is open and rings once for every
 * alert that BECAME open since the last poll — a new condition, or a resolved one coming back. An occurrence of an
 * alert that is already open never rings: the server leaves its became_open_at alone (app/alerts.py).
 *
 * Browsers refuse to play audio before the user asks for it, so the sound is off until the toggle in the header is
 * pressed; the choice is remembered per browser. The tone is generated with the Web Audio API — no audio file is
 * downloaded or bundled. A toast names the alert, so the sound is never the only signal.
 *
 * Which severities ring is an admin setting (SystemSetting alert_sound_severities, default CRITICAL + HIGH); this
 * file only reads what the endpoint reports.
 *
 * Globals from app.js: $, api, toast, state.
 */
(function () {
  "use strict";
  const STREAM = "/api/admin/alerts/stream";
  const STORAGE_KEY = "rasd.alertSound.enabled";
  const POLL_MS = 60000;
  const SEVERITY_LABELS = { CRITICAL: "حرج", HIGH: "مرتفع", WARNING: "تحذير", INFO: "معلومة" };
  const TYPE_LABELS = {
    SOURCE_FAILED: "تعذّر جلب بيانات المصدر",
    SOURCE_WARNING: "تحذير من المصدر",
    PARSER_BROKEN: "تحليل صفحة المصدر توقف",
    COLLECTION_INCOMPLETE: "جمع غير مكتمل",
    WORKER_OFFLINE: "عامل المزامنة متوقف",
    DATA_QUALITY_FAILURE: "فحص جودة البيانات أخفق",
    BACKUP_FAILED: "النسخة الاحتياطية أخفقت",
    DEADLINE_APPROACHING: "موعد نهائي يقترب",
  };
  const ui = { on: false, cursor: null, timer: null, audio: null, started: false };
  const allowed = () => ["admin", "analyst"].includes(state.user && state.user.role);

  function remember(value) {
    try { window.localStorage.setItem(STORAGE_KEY, value ? "1" : "0"); } catch (error) { /* private mode: keep the session only */ }
  }
  function remembered() {
    try { return window.localStorage.getItem(STORAGE_KEY) === "1"; } catch (error) { return false; }
  }

  /* A short two-note chime, synthesised. No asset, no network, nothing to bundle. */
  function ring() {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      ui.audio = ui.audio || new Ctx();
      if (ui.audio.state === "suspended") ui.audio.resume();
      const start = ui.audio.currentTime;
      [[880, 0], [1245, 0.16]].forEach(([frequency, offset]) => {
        const oscillator = ui.audio.createOscillator();
        const gain = ui.audio.createGain();
        oscillator.type = "sine";
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.0001, start + offset);
        gain.gain.exponentialRampToValueAtTime(0.18, start + offset + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + offset + 0.15);
        oscillator.connect(gain).connect(ui.audio.destination);
        oscillator.start(start + offset);
        oscillator.stop(start + offset + 0.18);
      });
    } catch (error) { /* audio unavailable: the toast still appears */ }
  }

  function describe(item) {
    const what = TYPE_LABELS[item.type] || item.type;
    const where = item.source_name || item.source_key;
    const level = SEVERITY_LABELS[item.severity] || item.severity;
    return `تنبيه ${level}: ${what}${where ? ` — ${where}` : ""}`;
  }

  function setButton() {
    const button = $("alertSoundToggle");
    if (!button) return;
    const label = ui.on ? "إيقاف صوت التنبيهات" : "تفعيل صوت التنبيهات";
    button.setAttribute("aria-pressed", ui.on ? "true" : "false");
    button.title = label;
    button.setAttribute("aria-label", label);
    button.classList.toggle("is-on", ui.on);
    const glyph = button.querySelector(".alert-sound-glyph");
    if (glyph) glyph.textContent = ui.on ? "🔔" : "🔕";
  }

  async function poll(firstRun) {
    if (!allowed()) return;
    try {
      const query = ui.cursor ? `?since=${encodeURIComponent(ui.cursor)}` : "";
      const data = await api(`${STREAM}${query}`);
      const items = data.items || [];
      // The first poll only sets the cursor: alerts that were already open are not news.
      if (!firstRun && ui.on) {
        for (const item of items.slice(0, 3)) toast(describe(item));
        if (items.length) ring();
        if (items.length > 3) toast(`و${items.length - 3} تنبيهات أخرى`);
      }
      ui.cursor = data.now || ui.cursor;
    } catch (error) { /* a failed poll is not worth a toast: the next one is a minute away */ }
  }

  function start() {
    if (ui.timer || !allowed()) return;
    ui.started = true;
    poll(true);
    ui.timer = window.setInterval(() => poll(false), POLL_MS);
  }
  function stop() {
    if (ui.timer) window.clearInterval(ui.timer);
    ui.timer = null;
  }

  function toggle() {
    ui.on = !ui.on;
    remember(ui.on);
    setButton();
    if (ui.on) {
      ring();                                   // the click is the user gesture the browser waits for
      toast("صوت التنبيهات مُفعّل");
      start();
    } else {
      toast("صوت التنبيهات موقوف");
    }
  }

  function initAlertSound() {
    const button = $("alertSoundToggle");
    if (!button) return;
    if (!button.dataset.bound) {
      button.addEventListener("click", toggle);
      button.dataset.bound = "1";
    }
    if (!allowed()) { stop(); ui.cursor = null; ui.started = false; return; }
    ui.on = remembered();
    setButton();
    start();                                    // polling keeps the cursor fresh even while the sound is off
  }

  window.initAlertSound = initAlertSound;
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && ui.started) poll(false);
  });
})();
