// «الاستراتيجية»: the two strategy houses behind tabs («الأحساء» first, then «هيئة تطوير الأحساء»), counts per pillar,
// objective and enabler, and the editor (strategy_manage). Every number comes from /api/strategy, which enforces
// strategy_view on the server. Text is set with textContent; the SVG markup below is fixed here, never from data.
const ST_TAB_KEYS = ["alahsa", "ahda"];
const ST_ICON_PATHS = {
  eye: '<circle cx="12" cy="12" r="3"/><path d="M2 12s3.6-6 10-6 10 6 10 6-3.6 6-10 6S2 12 2 12z"/>',
  flag: '<path d="M5 21V4"/><path d="M5 4h12l-2 4 2 4H5"/>',
  gem: '<path d="M6 4h12l4 6-10 11L2 10z"/><path d="M2 10h20"/>',
  wave: '<circle cx="12" cy="9" r="4"/><path d="M3 19c3-2 6-2 9 0s6 2 9 0"/>',
  leaf: '<path d="M5 19c0-9 6-14 14-14 0 8-5 14-14 14z"/><path d="M5 19l8-8"/>',
  landmark: '<path d="M3 21h18M5 10h14M7 10v9M12 10v9M17 10v9M4 10l8-6 8 6"/>',
  city: '<path d="M4 21V9l5-3v15M9 21V5l6-3v19M15 21v-9h5v9"/>',
  briefcase: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V4h6v3"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
  network: '<circle cx="5" cy="6" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="12" cy="18" r="2"/><path d="M7 6h10M6 8l5 8M18 8l-5 8"/>',
  recycle: '<circle cx="12" cy="12" r="9"/><path d="M12 7c-3 3-3 7 0 10 3-3 3-7 0-10z"/>',
  spark: '<path d="M12 3v18M3 12h18"/>',
};
const ST_PILLAR_ICON = { tourism: "wave", agriculture: "leaf", culture: "landmark", "oasis-city": "city", business: "briefcase", governance: "shield", infrastructure: "network", sustainability: "recycle" };
const ST_CYCLE_ICONS = ["network", "shield", "briefcase", "flag", "gem", "spark"];
const ST_PEDIMENT = '<svg class="st-pediment" viewBox="0 0 600 160" preserveAspectRatio="none" aria-hidden="true" focusable="false"><polygon points="300,4 596,156 4,156" fill="#171A30" stroke="currentColor" stroke-width="2"/><polygon points="300,22 574,144 26,144" fill="none" stroke="currentColor" stroke-opacity="0.35" stroke-width="1"/></svg>';

function stEl(tag, cls, text) { const el = document.createElement(tag); if (cls) el.className = cls; if (text !== undefined) el.textContent = text; return el; }
function stIcon(name, cls) {
  const span = stEl("span", cls || "st-icon");
  span.setAttribute("aria-hidden", "true");
  span.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" focusable="false">${ST_ICON_PATHS[name] || ST_ICON_PATHS.spark}</svg>`;
  return span;
}
function stShare(count, total) { return total ? (count / total) * 100 : 0; }
function stClamp(value) { return Math.max(0, Math.min(100, value)); }
function stPct(count, total) { return total ? `${stShare(count, total).toLocaleString("en-US-u-nu-latn", { maximumFractionDigits: 1 })}%` : "—"; }
// Opens the opportunities list filtered to exactly these sector ids (the same filter the counts use).
function stListHref(sectorIds) { return `?view=opportunities&tab=list&sector_values=${encodeURIComponent(JSON.stringify(sectorIds))}`; }
function stSectorIds(mapping, field, ids) { return mapping.rows.filter(row => ids.includes(row[field])).map(row => row.sector_id); }
function stNames(sectorIds, names) { return sectorIds.map(id => names[id] || id).join("، "); }
function stShareBar(share) {
  const track = stEl("div", "st-share rtl-bar");
  track.setAttribute("aria-hidden", "true");
  const fill = stEl("span", "st-share-fill rtl-bar-fill");
  fill.style.width = `${stClamp(share)}%`;
  track.append(fill);
  return track;
}
// A mapped item with no opportunities says so, with no count, no share bar and no link.
const ST_EMPTY_TEXT = "لا توجد فرص مطروحة حالياً";
function stChip(count, total) {
  if (!count) return stEl("p", "st-chip st-chip-empty", ST_EMPTY_TEXT);
  return stEl("p", "st-chip", `${voInt(count)} فرصة · ${stPct(count, total)}`);
}
function stObjective(objective, count, total, sectorIds) {
  const card = stEl("div", "st-obj");
  card.append(stEl("span", "st-code", objective.id), stEl("p", "st-obj-text", objective.text));
  if (sectorIds.length) card.append(stChip(count, total));
  return card;
}
function stLiveObjectives(list) { return (list || []).filter(objective => objective.text && objective.text.trim()); }
function stPalmGroup(transform) {
  return `<g fill="currentColor" transform="${transform}"><path d="M40 240 Q48 150 56 70 L62 70 Q54 150 48 240Z"/><path d="M59 72 C40 48 18 48 4 62 C24 58 40 66 59 78Z"/><path d="M59 72 C64 44 84 36 102 46 C84 50 70 60 59 78Z"/><path d="M59 72 C56 40 66 20 84 12 C72 30 66 50 62 78Z"/></g>`;
}
// Faint decoration behind each house (aria-hidden; opacity is set in CSS, never above 0.07).
function stMotif(key) {
  const wrap = stEl("div", "st-motif");
  wrap.setAttribute("aria-hidden", "true");
  if (key === "alahsa") {
    wrap.innerHTML = `<svg viewBox="0 0 400 240" preserveAspectRatio="xMidYMax slice" focusable="false">${stPalmGroup("translate(0 0)")}${stPalmGroup("translate(400 0) scale(-1 1)")}</svg>`;
  } else {
    const points = [];
    for (let i = 0; i < 16; i += 1) {
      const radius = i % 2 === 0 ? 150 : 58;
      const angle = (Math.PI / 8) * i - Math.PI / 2;
      points.push(`${(200 + radius * Math.cos(angle)).toFixed(1)},${(200 + radius * Math.sin(angle)).toFixed(1)}`);
    }
    wrap.innerHTML = `<svg viewBox="0 0 400 400" preserveAspectRatio="xMidYMid meet" focusable="false"><polygon points="${points.join(" ")}" fill="currentColor"/></svg>`;
  }
  return wrap;
}
function stBox(iconName, label, text, extra) {
  const box = stEl("section", `st-box ${extra || ""}`.trim());
  const head = stEl("div", "st-box-head");
  // The title comes first, so it is the rightmost item of the row (RTL); the icon follows it.
  head.append(stEl("h3", "st-label", label), stIcon(iconName, "st-box-icon"));
  box.append(head);
  if (text) box.append(stEl("p", "st-box-text", text));
  return box;
}
function stValues(values) {
  const box = stBox("gem", "القيم", "");
  const list = stEl("ul", "st-pills");
  values.forEach(value => list.append(stEl("li", "st-pill", value)));
  box.append(list);
  return box;
}
// Pillar or enabler inside a house: the capital, the shaft (name, count, objectives or description, sectors) and the base.
function stColumn(spec) {
  const col = stEl("section", "st-col");
  const cap = stEl("div", "st-capital");
  cap.setAttribute("aria-hidden", "true");
  cap.append(stEl("span", "st-cap-main"), stEl("span", "st-cap-thin"));
  const shaft = stEl("div", "st-shaft");
  const head = stEl("header", "st-col-head");
  head.append(stIcon(spec.icon));
  if (spec.code) head.append(stEl("span", "st-col-code", spec.code));
  head.append(stEl("h3", "st-col-title", spec.title));
  shaft.append(head);
  const mapped = spec.sectorIds.length > 0;
  if (mapped && spec.count > 0) {
    const kpi = stEl("div", "st-kpi-block");
    kpi.append(stEl("b", "st-kpi-num", voInt(spec.count)), stEl("p", "st-kpi-text", `فرصة مطروحة تغطي الركيزة · ${stPct(spec.count, spec.total)}`), stShareBar(stShare(spec.count, spec.total)));
    shaft.append(kpi);
    const link = stEl("a", "st-btn", "عرض الفرص ←");
    link.href = stListHref(spec.sectorIds);
    shaft.append(link);
  } else if (mapped) {
    shaft.append(stEl("p", "st-unmapped", ST_EMPTY_TEXT));
  } else {
    shaft.append(stEl("p", "st-unmapped", "لا ترتبط بقطاعات الفرص حالياً"));
  }
  shaft.append(stEl("div", "st-divider"));
  const objectives = stLiveObjectives(spec.objectives);
  if (objectives.length) {
    shaft.append(stEl("h4", "st-sub", "الأهداف الاستراتيجية"));
    objectives.forEach(objective => shaft.append(stObjective(objective, objective.count, spec.total, objective.sectorIds)));
  } else if (spec.description) {
    shaft.append(stEl("h4", "st-sub", "وصف الركيزة"), stEl("p", "st-desc", spec.description));
  }
  if (mapped) shaft.append(stEl("p", "st-sectors", `القطاعات: ${stNames(spec.sectorIds, spec.names)}`));
  const base = stEl("div", "st-base");
  base.setAttribute("aria-hidden", "true");
  base.append(stEl("span", "st-base-a"), stEl("span", "st-base-b"));
  col.append(cap, shaft, base);
  return col;
}
// Enabler block in the foundation band: name, objectives or description, and a count line only when mapped.
function stEnabler(spec) {
  const block = stEl("article", "st-enabler");
  block.append(stEl("h4", "st-enabler-title", spec.title));
  const objectives = stLiveObjectives(spec.objectives);
  if (objectives.length) objectives.forEach(objective => block.append(stObjective(objective, objective.count, spec.total, objective.sectorIds)));
  else if (spec.description) block.append(stEl("p", "st-desc", spec.description));
  if (spec.sectorIds.length) {
    if (spec.count > 0) block.append(stEl("p", "st-enabler-count", `${voInt(spec.count)} فرصة · ${stPct(spec.count, spec.total)}`), stShareBar(stShare(spec.count, spec.total)));
    else block.append(stEl("p", "st-unmapped", ST_EMPTY_TEXT));
    block.append(stEl("p", "st-sectors", `القطاعات: ${stNames(spec.sectorIds, spec.names)}`));
  } else {
    block.append(stEl("p", "st-unmapped", "غير مربوط بقطاعات الفرص"));
  }
  return block;
}
function stRemainderLine(label, count, sectorIds, names) {
  const line = stEl("p", "st-rem");
  line.append(stEl("b", "", `${label}: ${voInt(count)}`));
  if (sectorIds.length) line.append(stEl("span", "", ` · ${stNames(sectorIds, names)}`));
  return line;
}
function stHouse(key, house, counts, mapping, names) {
  const isAhda = key === "ahda";
  const total = counts.available_total;
  const article = stEl("article", `st-house st-house-${key}`);
  article.setAttribute("aria-labelledby", `stHouseName-${key}`);
  article.append(stMotif(key));
  const title = stEl("h2", "st-house-name", house.name);
  title.id = `stHouseName-${key}`;
  article.append(title);
  // a. roof: the vision, under a pediment, with the 4px beam below
  const roof = stEl("section", "st-roof");
  roof.innerHTML = ST_PEDIMENT;
  const roofBody = stEl("div", "st-roof-body");
  roofBody.append(stIcon("eye", "st-round-icon"), stEl("h3", "st-label", "الرؤية"), stEl("p", "st-vision", house.vision));
  roof.append(roofBody);
  article.append(roof);
  // b, c. mission and values: each rendered only when it has text
  const values = (house.values || []).filter(value => value && value.trim());
  if (house.mission && house.mission.trim()) article.append(stBox("flag", "الرسالة", house.mission, "st-mission"));
  if (values.length) article.append(stValues(values));
  // d. no mission and no values: the total band instead
  if (!(house.mission && house.mission.trim()) && !values.length) {
    const band = stEl("section", "st-band");
    const pillarCount = house.pillars.length, enablerCount = house.enablers.length;
    band.append(stEl("b", "st-band-number", voInt(total)), stEl("p", "st-band-text", `فرصة استثمارية متاحة · ${voInt(pillarCount)} ركائز استراتيجية · ${voInt(enablerCount)} ممكّنات`));
    article.append(band);
  }
  // e. pillar columns, first pillar on the right (the page is RTL)
  const columns = stEl("div", "st-columns");
  columns.style.setProperty("--cols", String(house.pillars.length));
  house.pillars.forEach((pillar, index) => {
    let sectorIds, count, objectives;
    if (isAhda) {
      objectives = pillar.objectives.map(objective => {
        const ids = stSectorIds(mapping, "ahda_objective", [objective.id]);
        return { id: objective.id, text: objective.text, count: counts.ahda.objectives[objective.id] || 0, sectorIds: ids };
      });
      sectorIds = [...new Set(objectives.flatMap(objective => objective.sectorIds))];
      count = objectives.reduce((sum, objective) => sum + objective.count, 0);
    } else {
      objectives = (pillar.objectives || []).map(objective => ({ id: objective.id, text: objective.text, count: 0, sectorIds: [] }));
      sectorIds = stSectorIds(mapping, "alahsa_item", [pillar.id]);
      count = counts.alahsa.items[pillar.id] || 0;
    }
    columns.append(stColumn({ icon: isAhda ? ST_CYCLE_ICONS[index % ST_CYCLE_ICONS.length] : (ST_PILLAR_ICON[pillar.id] || "spark"),
      code: isAhda && /^\d+$/.test(pillar.id) ? `الركيزة ${pillar.id}` : "", title: pillar.title,
      objectives, description: pillar.description || "", sectorIds, count, total, names }));
  });
  article.append(columns);
  // f. foundation: enablers, then two stepped base bars
  const foundation = stEl("section", "st-foundation");
  foundation.append(stEl("h3", "st-label", isAhda ? "الركائز التمكينية" : "الممكّنات"));
  const enablers = stEl("div", "st-enablers");
  house.enablers.forEach((entry, index) => {
    let sectorIds, count, objectives;
    if (isAhda) {
      objectives = entry.objectives.map(objective => ({ id: objective.id, text: objective.text, count: counts.ahda.objectives[objective.id] || 0, sectorIds: stSectorIds(mapping, "ahda_objective", [objective.id]) }));
      sectorIds = [...new Set(objectives.flatMap(objective => objective.sectorIds))];
      count = objectives.reduce((sum, objective) => sum + objective.count, 0);
    } else {
      objectives = [];
      sectorIds = stSectorIds(mapping, "alahsa_item", [entry.id]);
      count = counts.alahsa.items[entry.id] || 0;
    }
    enablers.append(stEnabler({ title: entry.title, description: entry.description || "", objectives, sectorIds, count, total, names }));
  });
  foundation.append(enablers);
  foundation.append(stEl("div", "st-step st-step-1"), stEl("div", "st-step st-step-2"));
  article.append(foundation);
  // g. remainders and the sum (sum equals the available total)
  const rowById = Object.fromEntries(mapping.rows.map(row => [row.sector_id, row]));
  const noDirect = counts.sectors.filter(s => rowById[s.sector_id] && !(isAhda ? rowById[s.sector_id].ahda_objective : rowById[s.sector_id].alahsa_item)).map(s => s.sector_id);
  const unlinked = counts.sectors.filter(s => !rowById[s.sector_id]).map(s => s.sector_id);
  const remainders = stEl("div", "st-remainders");
  const direct = isAhda ? counts.ahda : counts.alahsa;
  remainders.append(stRemainderLine(isAhda ? "لا هدف مباشر" : "لا ركيزة مباشرة", direct.no_direct, noDirect, names));
  remainders.append(stRemainderLine("غير مرتبط", direct.unlinked, unlinked, names));
  remainders.append(stEl("p", "st-sum", `المجموع ${voInt(direct.sum)} = إجمالي الفرص المتاحة`));
  article.append(remainders);
  return article;
}

// Editor (strategy_manage): mapping rows, approval, and the content form.
function stEditorRows(state) {
  const body = $("strategyEditorMapping");
  body.replaceChildren();
  const items = [...state.content.alahsa.pillars, ...state.content.alahsa.enablers];
  const objectives = [...state.content.ahda.pillars, ...state.content.ahda.enablers].flatMap(p => p.objectives);
  const names = state.sector_names || {};
  state.mapping.rows.forEach((row, index) => {
    const tr = stEl("tr");
    // Every sector name is the canonical label of its id, never a stored label.
    tr.append(stEl("td", "", names[row.sector_id] || row.sector_id), stEl("td", "", row.sector_id));
    const alahsaCell = stEl("td"), ahdaCell = stEl("td");
    const alahsa = stEl("select"); alahsa.dataset.index = index; alahsa.dataset.field = "alahsa_item";
    alahsa.append(new Option("غير مرتبط", ""));
    items.forEach(item => alahsa.append(new Option(item.title, item.id)));
    alahsa.value = row.alahsa_item || "";
    const ahda = stEl("select"); ahda.dataset.index = index; ahda.dataset.field = "ahda_objective";
    ahda.append(new Option("غير مرتبط", ""));
    objectives.forEach(objective => ahda.append(new Option(`${objective.id} ${objective.text.slice(0, 50)}`, objective.id)));
    ahda.value = row.ahda_objective || "";
    alahsaCell.append(alahsa); ahdaCell.append(ahda);
    tr.append(alahsaCell, ahdaCell);
    body.append(tr);
  });
}
let stCurrentContent = null;
let stEditedPaths = new Set();  // fields an admin changed (the server's admin-edit record); only these get the restore action
function stField(label, value, path, multiline, limit) {
  const field = stFieldBase(label, value, path, multiline, limit);
  if (!stEditedPaths.has(path)) return field;
  const box = stEl("div", "st-field-box");
  box.append(field);
  const restore = stEl("button", "st-btn st-restore", "استرجاع النص الافتراضي");
  restore.type = "button";
  restore.dataset.restore = path;
  box.append(restore);
  return box;
}
function stFieldBase(label, value, path, multiline, limit) {
  const wrap = stEl("label", "st-field");
  wrap.append(stEl("span", "st-field-label", label));
  const input = multiline ? stEl("textarea", "st-field-input") : stEl("input", "st-field-input");
  if (!multiline) input.type = "text";
  input.value = value || "";
  input.dataset.path = path;
  input.maxLength = limit;
  wrap.append(input);
  return wrap;
}
function stBlockFields(fieldset, house, spec) {
  const optional = house === "alahsa" ? " (اختياري)" : "";
  ["pillars", "enablers"].forEach(block => spec[block].forEach((item, i) => {
    fieldset.append(stEl("h4", "st-form-title", `${block === "pillars" ? "الركيزة" : "الممكّن"} ${i + 1}`));
    fieldset.append(stField(`الاسم${optional}`, item.title, `${house}.${block}.${i}.title`, false, 200));
    if ("description" in item) fieldset.append(stField(`الوصف${optional}`, item.description, `${house}.${block}.${i}.description`, true, 300));
    (item.objectives || []).forEach((objective, j) => fieldset.append(stField(`الهدف ${objective.id}${optional}`, objective.text, `${house}.${block}.${i}.objectives.${j}.text`, true, 400)));
  }));
}
function stBuildContentForm(content) {
  const root = stEl("div", "st-form");
  const ahda = stEl("fieldset", "st-form-house");
  ahda.append(stEl("legend", "", content.ahda.name));
  ahda.append(stField("الرؤية", content.ahda.vision, "ahda.vision", true, 300));
  ahda.append(stField("الرسالة", content.ahda.mission, "ahda.mission", true, 600));
  content.ahda.values.forEach((value, i) => ahda.append(stField(`قيمة ${i + 1}`, value, `ahda.values.${i}`, false, 60)));
  stBlockFields(ahda, "ahda", content.ahda);
  root.append(ahda);
  const alahsa = stEl("fieldset", "st-form-house");
  alahsa.append(stEl("legend", "", content.alahsa.name));
  alahsa.append(stField("الرؤية", content.alahsa.vision, "alahsa.vision", true, 300));
  alahsa.append(stField("الرسالة (اختيارية)", content.alahsa.mission, "alahsa.mission", true, 600));
  (content.alahsa.values || []).forEach((value, i) => alahsa.append(stField(`قيمة ${i + 1} (اختيارية)`, value, `alahsa.values.${i}`, false, 60)));
  stBlockFields(alahsa, "alahsa", content.alahsa);
  root.append(alahsa);
  return root;
}
// Writes the form values back into a copy of the current content, by data-path. The server validates the result.
function stReadContentForm(base) {
  const copy = JSON.parse(JSON.stringify(base));
  document.querySelectorAll("#strategyContentForm [data-path]").forEach(input => {
    const keys = input.dataset.path.split(".");
    let node = copy;
    keys.slice(0, -1).forEach(key => { node = node[/^\d+$/.test(key) ? Number(key) : key]; });
    const last = keys[keys.length - 1];
    node[/^\d+$/.test(last) ? Number(last) : last] = input.value;
  });
  return copy;
}

function stActiveTab() {
  const tab = new URLSearchParams(location.search).get("tab");
  return ST_TAB_KEYS.includes(tab) ? tab : "alahsa";
}
async function loadStrategyPage() {
  let state;
  try { state = await api("/api/strategy"); } catch (error) { $("strategyStatus").textContent = error.message; return; }
  const status = $("strategyStatus");
  status.replaceChildren();
  if (!state.seeded) { status.textContent = state.message; return; }
  status.append(stEl("span", state.approved ? "st-badge st-badge-ok" : "st-badge st-badge-wait", state.approved ? "معتمد" : "بانتظار اعتماد الهيئة"));
  const body = $("strategyBody");
  body.replaceChildren();
  const active = stActiveTab();
  ST_TAB_KEYS.forEach(key => {
    const panel = stEl("section", "st-panel");
    panel.id = `stPanel-${key}`;
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", `stTab-${key}`);
    panel.dataset.tabGroup = "strategy";
    panel.dataset.tabName = key;
    panel.hidden = key !== active;
    panel.append(stHouse(key, state.content[key], state.counts, state.mapping, state.sector_names || {}));
    body.append(panel);
  });
  $("strategyEditor").hidden = !state.can_manage;
  if (state.can_manage) {
    $("strategyApproved").checked = state.approved;
    stCurrentContent = state.content;
    stEditedPaths = new Set(state.edited_paths || []);
    $("strategyContentForm").replaceChildren(stBuildContentForm(state.content));
    stEditorRows(state);
  }
}
// Tabs: arrow keys, Home and End move between the two houses (RTL: ArrowLeft moves visually left).
document.querySelector(".st-tabs")?.addEventListener("keydown", event => {
  const tabs = [...document.querySelectorAll(".st-tabs [role='tab']")];
  const index = tabs.indexOf(document.activeElement);
  if (index < 0) return;
  let next = null;
  if (event.key === "ArrowLeft") next = tabs[(index + 1) % tabs.length];
  else if (event.key === "ArrowRight") next = tabs[(index - 1 + tabs.length) % tabs.length];
  else if (event.key === "Home") next = tabs[0];
  else if (event.key === "End") next = tabs[tabs.length - 1];
  if (!next) return;
  event.preventDefault();
  next.focus();
  next.click();
});
$("strategyApprovalSave")?.addEventListener("click", async () => {
  try {
    await api("/api/strategy/approval", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ approved: $("strategyApproved").checked }) });
    toast("تم حفظ حالة الاعتماد"); loadStrategyPage();
  } catch (error) { toast(error.message); }
});
$("strategyMappingSave")?.addEventListener("click", async () => {
  const state = await api("/api/strategy");
  const rows = state.mapping.rows.map((row, index) => ({ sector_label: row.sector_label, sector_id: row.sector_id,
    alahsa_item: document.querySelector(`select[data-index="${index}"][data-field="alahsa_item"]`).value || null,
    ahda_objective: document.querySelector(`select[data-index="${index}"][data-field="ahda_objective"]`).value || null }));
  try {
    await api("/api/strategy/mapping", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rows, version: state.mapping_version }) });
    toast("تم حفظ الربط"); loadStrategyPage();
  } catch (error) { toast(error.message); }
});
$("strategyContentSave")?.addEventListener("click", async () => {
  if (!stCurrentContent) return;
  const content = stReadContentForm(stCurrentContent);
  try {
    await api("/api/strategy/content", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content }) });
    toast("تم حفظ المحتوى"); loadStrategyPage();
  } catch (error) { toast(error.message); }
});

// Restores one edited field to its seed value (strategy_manage; the server refuses anyone else).
async function stRestoreField(path) {
  if (!await appConfirm("سيتم استبدال النص الحالي بالنص الافتراضي")) return;
  try {
    await api("/api/strategy/content/restore", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) });
    toast("تم استرجاع النص الافتراضي"); loadStrategyPage();
  } catch (error) { toast(error.message || "تعذر استرجاع النص"); }
}
document.getElementById("strategyContentForm")?.addEventListener("click", event => {
  const button = event.target.closest("button[data-restore]");
  if (button) stRestoreField(button.dataset.restore);
});
