/* صوت التنبيهات المهمة (admin/analyst only).
 *
 * Polls GET /api/admin/alerts/stream?since=<cursor> once a minute while the page is open and rings once for every
 * alert that BECAME open since the last poll — a new condition, or a resolved one coming back. An occurrence of an
 * alert that is already open never rings: the server leaves its became_open_at alone (app/alerts.py).
 *
 * Browsers refuse to play audio before the user asks for it, so the sound is off until the header icon (or the
 * switch in "إعدادات المنصة") is pressed. On/off, volume and tone are remembered per browser (localStorage, with a
 * fallback to the defaults when storage is unavailable). The tone is generated with the Web Audio API — no audio
 * file is downloaded or bundled. A limiter keeps the loud tones from clipping. A toast names the alert, so the
 * sound is never the only signal.
 *
 * CRITICAL alerts ring three times, any other alert that is reported once. Which severities are reported is the
 * platform setting alert_sound_severities (admin-only write, default CRITICAL + HIGH); this file only reads the
 * endpoint's answer.
 *
 * Globals from app.js: $, api, toast, state.
 */
(function () {
  "use strict";
  const STREAM = "/api/admin/alerts/stream";
  const STORAGE_KEY = "rasd.alertSound.enabled";
  const VOLUME_KEY = "rasd.alertSound.volume";
  const TONE_KEY = "rasd.alertSound.tone";
  const DEFAULT_VOLUME = 80;
  const TONES = ["bell", "sharp", "calm"];
  const TONE_LABELS = { bell: "جرس", sharp: "تنبيه حاد", calm: "نغمة هادئة" };
  const REPEATS = { CRITICAL: 3, DEFAULT: 1 };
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
  const ui = { on: false, cursor: null, timer: null, audio: null, started: false, volume: DEFAULT_VOLUME, tone: "bell" };
  // Reading the alert stream needs view_overview; saving the sound settings needs settings_manage.
  const allowed = () => Boolean(window.hasPerm && window.hasPerm("view_overview"));

  /* Pure settings logic (exposed for tests): a volume is an integer 0..100, a tone is one of TONES. */
  function clampVolume(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return DEFAULT_VOLUME;
    return Math.min(100, Math.max(0, Math.round(number)));
  }
  function normalizeTone(value) {
    return TONES.includes(value) ? value : "bell";
  }
  function repeatsFor(items) {
    if (!items || !items.length) return 0;
    return items.some(item => item.severity === "CRITICAL") ? REPEATS.CRITICAL : REPEATS.DEFAULT;
  }

  function remember(key, value) {
    try { window.localStorage.setItem(key, String(value)); } catch (error) { /* private mode: keep the session only */ }
  }
  function recall(key) {
    try { return window.localStorage.getItem(key); } catch (error) { return null; }
  }
  function remembered() {
    return recall(STORAGE_KEY) === "1";
  }
  function loadPrefs() {
    ui.volume = clampVolume(recall(VOLUME_KEY) === null ? DEFAULT_VOLUME : recall(VOLUME_KEY));
    ui.tone = normalizeTone(recall(TONE_KEY) || "bell");
  }
  function setVolume(value) {
    ui.volume = clampVolume(value);
    remember(VOLUME_KEY, ui.volume);
  }
  function setTone(value) {
    ui.tone = normalizeTone(value);
    remember(TONE_KEY, ui.tone);
  }

  /* Three tones, synthesised; each note is shaped by a gain envelope and everything goes through one limiter,
   so a loud setting does not clip. Peak gain tops out near 0.9 before the limiter. */
  const NOTES = {
    bell:  { type: "sine",     notes: [[1046.5, 0], [1318.5, 0.2], [1568, 0.4]], length: 0.55, peak: 0.9 },
    sharp: { type: "square",   notes: [[880, 0], [1108.7, 0.13], [880, 0.26], [1108.7, 0.39]], length: 0.18, peak: 0.55 },
    calm:  { type: "triangle", notes: [[523.25, 0], [659.25, 0.3], [783.99, 0.6]], length: 0.85, peak: 0.8 },
  };
  const REPEAT_GAP_SECONDS = 1.1;

  function audioContext() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!ui.audio) {
      ui.audio = new Ctx();
      const limiter = ui.audio.createDynamicsCompressor();
      limiter.threshold.value = -10; limiter.knee.value = 0; limiter.ratio.value = 20;
      limiter.attack.value = 0.002; limiter.release.value = 0.2;
      limiter.connect(ui.audio.destination);
      ui.limiter = limiter;
    }
    if (ui.audio.state === "suspended") ui.audio.resume();
    return ui.audio;
  }

  /* Plays the chosen tone `times` times at the chosen volume. The test button uses this too, so it plays even
   * when the sound is switched off. */
  function play(times) {
    try {
      if (!times || ui.volume <= 0) return;
      const context = audioContext();
      if (!context) return;
      const shape = NOTES[ui.tone] || NOTES.bell;
      const level = shape.peak * (ui.volume / 100);
      for (let repeat = 0; repeat < times; repeat += 1) {
        const start = context.currentTime + repeat * REPEAT_GAP_SECONDS;
        shape.notes.forEach(([frequency, offset]) => {
          const oscillator = context.createOscillator();
          const gain = context.createGain();
          oscillator.type = shape.type;
          oscillator.frequency.value = frequency;
          gain.gain.setValueAtTime(0.0001, start + offset);
          gain.gain.exponentialRampToValueAtTime(Math.max(level, 0.0002), start + offset + 0.015);
          gain.gain.exponentialRampToValueAtTime(0.0001, start + offset + shape.length);
          oscillator.connect(gain).connect(ui.limiter);
          oscillator.start(start + offset);
          oscillator.stop(start + offset + shape.length + 0.02);
        });
      }
    } catch (error) { /* audio unavailable: the toast still appears */ }
  }
  function ring(times) {
    play(times === undefined ? 1 : times);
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
        ring(repeatsFor(items));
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

  function setOn(value) {
    ui.on = !!value;
    remember(STORAGE_KEY, ui.on ? "1" : "0");
    setButton();
    const box = $("alertSoundEnabled");
    if (box) box.checked = ui.on;
  }

  function toggle() {
    setOn(!ui.on);
    if (ui.on) {
      ring(1);                                  // the click is the user gesture the browser waits for
      toast("صوت التنبيهات مُفعّل");
      start();
    } else {
      toast("صوت التنبيهات موقوف");
    }
  }

  /* "إعدادات المنصة" section: on/off, volume, tone, and the platform severities (admins only write them). */
  async function renderSettings() {
    const section = $("alertSoundSettings");
    if (!section || !allowed()) return;
    const canSave = Boolean(window.hasPerm && window.hasPerm("settings_manage"));
    $("alertSoundEnabled").checked = ui.on;
    $("alertSoundVolume").value = String(ui.volume);
    $("alertSoundVolumeValue").textContent = `${ui.volume}%`;
    document.querySelectorAll('input[name="alertSoundTone"]').forEach(radio => { radio.checked = radio.value === ui.tone; });
    const boxes = document.querySelectorAll('#alertSoundSeverities input[type="checkbox"]');
    try {
      const data = await api("/api/admin/alerts/sound-settings");
      const chosen = new Set(data.severities || []);
      boxes.forEach(box => { box.checked = chosen.has(box.value); box.disabled = !canSave; });
    } catch (error) {
      boxes.forEach(box => { box.disabled = true; });
    }
    const save = $("alertSoundSaveSeverities");
    if (save) save.hidden = !canSave;
    const status = $("alertSoundStatus");
    if (status) status.textContent = "";                // no message until the user saves
  }

  // Say why a save failed: permission, invalid data, server fault, or no connection.
  function saveFailureText(error) {
    const code = error && error.status;
    if (code === 401 || code === 403) return "لا تملك صلاحية تغيير مستويات التنبيه. سجّل الدخول بحساب المشرف.";
    if (code === 422) return "المستويات المرسلة غير صالحة. أعد تحميل الصفحة وحاول مرة أخرى.";
    if (code >= 500) return "تعذّر الحفظ بسبب خطأ في الخادم. حاول مرة أخرى بعد قليل.";
    if (!code) return "تعذّر الاتصال بالخادم. تحقق من الاتصال وحاول مرة أخرى.";
    return "تعذّر حفظ المستويات.";
  }

  function bindSettings() {
    const enabled = $("alertSoundEnabled");
    if (!enabled || enabled.dataset.bound) return;
    enabled.dataset.bound = "1";
    enabled.addEventListener("change", () => { setOn(enabled.checked); if (ui.on) start(); });
    $("alertSoundVolume").addEventListener("input", event => {
      setVolume(event.target.value);
      $("alertSoundVolumeValue").textContent = `${ui.volume}%`;
    });
    document.querySelectorAll('input[name="alertSoundTone"]').forEach(radio => {
      radio.addEventListener("change", () => { if (radio.checked) setTone(radio.value); });
    });
    $("alertSoundTest").addEventListener("click", () => play(1));
    const save = $("alertSoundSaveSeverities");
    if (save) save.addEventListener("click", async () => {
      const chosen = [...document.querySelectorAll('#alertSoundSeverities input[type="checkbox"]:checked')].map(box => box.value);
      const status = $("alertSoundStatus");
      try {
        await api("/api/admin/alerts/sound-settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },   // without it the server cannot read the body (422)
          body: JSON.stringify({ severities: chosen }),
        });
        if (status) status.textContent = "حُفظت مستويات التنبيه للمنصة.";
      } catch (error) {
        if (status) status.textContent = saveFailureText(error);
      }
    });
  }

  function initAlertSound() {
    loadPrefs();
    const button = $("alertSoundToggle");
    if (button && !button.dataset.bound) {
      button.addEventListener("click", toggle);
      button.dataset.bound = "1";
    }
    if (!allowed()) { stop(); ui.cursor = null; ui.started = false; return; }
    setOn(remembered());
    setButton();
    bindSettings();
    start();                                    // polling keeps the cursor fresh even while the sound is off
  }

  window.initAlertSound = initAlertSound;
  window.renderAlertSoundSettings = renderSettings;
  window.AlertSoundPrefs = { clampVolume, normalizeTone, repeatsFor, saveFailureText, TONES, TONE_LABELS, DEFAULT_VOLUME, REPEATS };
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && ui.started) poll(false);
  });
})();
