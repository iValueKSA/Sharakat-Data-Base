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
const ST_ICON_LABEL = { eye: "عين", flag: "علم", gem: "جوهرة", wave: "موج", leaf: "ورقة", landmark: "مبنى تاريخي", city: "مدينة", briefcase: "حقيبة", shield: "درع", network: "شبكة", recycle: "تدوير", spark: "شرارة" };
const ST_LIMITS = { pillars: [1, 6], enablers: [0, 6], objectives: [0, 6], values: [0, 8] };
const ST_WORD = { pillars: "الركيزة", enablers: "الممكّن" };
// Numbers from the order, the same rule as the server (strategy_structure.codes): pillars 01…, objectives 1.1…,
// the foundation enablers continue after the pillars (04…) in هيئة التطوير, and Al-Ahsa enablers have no number.
// Whether each house shows its numbers: set from /api/strategy (numbering). Off means no code anywhere for that house.
let stNumbering = { alahsa: false, ahda: true };
function stCodes(house, data) {
  const out = { pillars: {}, enablers: {}, objectives: {} };
  if (!stNumbering[house]) return out;
  data.pillars.forEach((pillar, i) => {
    const n = i + 1;
    out.pillars[pillar.id] = String(n).padStart(2, "0");
    (pillar.objectives || []).forEach((objective, k) => { out.objectives[objective.id] = `${n}.${k + 1}`; });
  });
  if (house === "ahda") {
    const base = data.pillars.length;
    data.enablers.forEach((enabler, i) => {
      const n = base + i + 1;
      out.enablers[enabler.id] = String(n).padStart(2, "0");
      (enabler.objectives || []).forEach((objective, k) => { out.objectives[objective.id] = `${n}.${k + 1}`; });
    });
  }
  return out;
}
function stHasObjectives(house, block) { return house === "ahda" || (house === "alahsa" && block === "pillars"); }
function stPillarIcon(house, pillar, index) {
  if (pillar.icon) return pillar.icon;
  return house === "ahda" ? ST_CYCLE_ICONS[index % ST_CYCLE_ICONS.length] : (ST_PILLAR_ICON[pillar.id] || "spark");
}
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
  return stEl("p", "st-chip", `${countedNoun(count, "فرصة", null, voInt(count))} · ${stPct(count, total)}`);
}
function stObjective(objective, count, total, sectorIds) {
  const card = stEl("div", "st-obj");
  if (objective.code) card.append(stEl("span", "st-code", objective.code));
  card.append(stEl("p", "st-obj-text", objective.text));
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
  list.style.setProperty("--n", String(values.length));
  values.forEach(value => list.append(stEl("li", "st-pill", value)));
  box.append(list);
  return box;
}
// Pillar or enabler inside a house. Six rows, in order: capital, head, metric, body, sectors, base. On wide screens the
// column spans the six shared rows of its parent grid (subgrid), so every capital and every base sits on the same line.
function stColumn(spec) {
  const col = stEl("section", "st-col");
  const cap = stEl("div", "st-capital");
  cap.setAttribute("aria-hidden", "true");
  cap.append(stEl("span", "st-cap-main"), stEl("span", "st-cap-thin"));
  const head = stEl("header", "st-col-head");
  head.append(stIcon(spec.icon));
  if (spec.code) head.append(stEl("span", "st-col-code", spec.code));
  head.append(stEl("h3", "st-col-title", spec.title));
  const mapped = spec.sectorIds.length > 0;
  // Row b: always present, same height. Count and share, bar and link; or one plain centred message.
  const metric = stEl("div", "st-metric");
  if (mapped && spec.count > 0) {
    const kpi = stEl("div", "st-kpi-block");
    kpi.append(stEl("b", "st-kpi-num", voInt(spec.count)), stEl("p", "st-kpi-text", `فرصة مطروحة تغطي الركيزة · ${stPct(spec.count, spec.total)}`), stShareBar(stShare(spec.count, spec.total)));
    const link = stEl("a", "st-btn", "عرض الفرص ←");
    link.href = stListHref(spec.sectorIds);
    metric.append(kpi, link);
  } else if (mapped) {
    metric.append(stEl("p", "st-unmapped", ST_EMPTY_TEXT));
  } else {
    metric.append(stEl("p", "st-unmapped", "لا ترتبط بقطاعات الفرص حالياً"));
  }
  // Row c: objectives (or the description), top-aligned.
  const body = stEl("div", "st-body");
  const objectives = stLiveObjectives(spec.objectives);
  if (objectives.length) {
    body.append(stEl("h4", "st-sub", "الأهداف الاستراتيجية"));
    objectives.forEach(objective => body.append(stObjective(objective, objective.count, spec.total, objective.sectorIds)));
  } else if (spec.description) {
    body.append(stEl("h4", "st-sub", "وصف الركيزة"), stEl("p", "st-desc", spec.description));
  }
  // Row d: sectors as small chips with their canonical labels.
  const sectors = stEl("ul", "st-sector-list");
  sectors.setAttribute("aria-label", "القطاعات المرتبطة");
  if (mapped) spec.sectorIds.forEach(id => sectors.append(stEl("li", "st-sector-chip", spec.names[id] || id)));
  const base = stEl("div", "st-base");
  base.setAttribute("aria-hidden", "true");
  base.append(stEl("span", "st-base-a"), stEl("span", "st-base-b"));
  col.append(cap, head, metric, body, sectors, base);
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
    if (spec.count > 0) block.append(stEl("p", "st-enabler-count", `${countedNoun(spec.count, "فرصة", null, voInt(spec.count))} · ${stPct(spec.count, spec.total)}`), stShareBar(stShare(spec.count, spec.total)));
    else block.append(stEl("p", "st-unmapped", ST_EMPTY_TEXT));
    block.append(stEl("p", "st-sectors", `القطاعات: ${stNames(spec.sectorIds, spec.names)}`));
  } else {
    block.append(stEl("p", "st-unmapped", "غير مربوط بقطاعات الفرص"));
  }
  return block;
}
function stRemainderLine(label, count, sectorIds, names) {
  const line = stEl("p", "st-rem");
  // Label on the right, count on the left, each in its own element. The sector names follow after a separator.
  line.append(stEl("span", "st-rem-label", label), stEl("b", "st-rem-value", voInt(count)));
  if (sectorIds.length) {
    const sep = stEl("span", "st-rem-sep", "·");
    sep.setAttribute("aria-hidden", "true");
    line.append(sep, stEl("span", "st-rem-sectors", stNames(sectorIds, names)));
  }
  return line;
}
function stHouse(key, house, counts, mapping, names, approved) {
  const isAhda = key === "ahda";
  const codes = stCodes(key, house);
  const total = counts.available_total;
  const article = stEl("article", `st-house st-house-${key}`);
  article.setAttribute("aria-labelledby", `stHouseName-${key}`);
  article.append(stMotif(key));
  const headBand = stEl("header", "st-house-head");
  const title = stEl("h2", "st-house-name", house.name);
  title.id = `stHouseName-${key}`;
  // Each house shows its own approval badge.
  const badge = stEl("span", approved ? "st-badge st-badge-ok" : "st-badge st-badge-wait", approved ? "معتمد" : "بانتظار اعتماد الهيئة");
  headBand.append(title, badge);
  article.append(headBand);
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
    band.append(stEl("b", "st-band-number", voInt(total)), stEl("p", "st-band-text", `فرصة استثمارية متاحة · ${countedNoun(pillarCount, "ركيزة", ["استراتيجية", "استراتيجيتان", "استراتيجية"], voInt(pillarCount))} · ${countedNoun(enablerCount, "ممكّن", null, voInt(enablerCount))}`));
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
        return { id: objective.id, code: codes.objectives[objective.id], text: objective.text, count: counts.ahda.objectives[objective.id] || 0, sectorIds: ids };
      });
      sectorIds = [...new Set(objectives.flatMap(objective => objective.sectorIds))];
      count = objectives.reduce((sum, objective) => sum + objective.count, 0);
    } else {
      objectives = (pillar.objectives || []).map(objective => ({ id: objective.id, code: codes.objectives[objective.id], text: objective.text, count: 0, sectorIds: [] }));
      sectorIds = stSectorIds(mapping, "alahsa_item", [pillar.id]);
      count = counts.alahsa.items[pillar.id] || 0;
    }
    const pillarCode = codes.pillars[pillar.id];
    columns.append(stColumn({ icon: stPillarIcon(key, pillar, index),
      code: pillarCode ? `الركيزة ${pillarCode}` : "", title: pillar.title,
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
      objectives = entry.objectives.map(objective => ({ id: objective.id, code: codes.objectives[objective.id], text: objective.text, count: counts.ahda.objectives[objective.id] || 0, sectorIds: stSectorIds(mapping, "ahda_objective", [objective.id]) }));
      sectorIds = [...new Set(objectives.flatMap(objective => objective.sectorIds))];
      count = objectives.reduce((sum, objective) => sum + objective.count, 0);
    } else {
      objectives = [];
      sectorIds = stSectorIds(mapping, "alahsa_item", [entry.id]);
      count = counts.alahsa.items[entry.id] || 0;
    }
    enablers.append(stEnabler({ title: `${codes.enablers[entry.id] ? codes.enablers[entry.id] + " " : ""}${entry.title}`, description: entry.description || "", objectives, sectorIds, count, total, names }));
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
function stEditorRows(state, house) {
  const head = $("strategyMappingHead");
  head.replaceChildren();
  const headRow = stEl("tr");
  headRow.append(stEl("th", "", "القطاع"), stEl("th", "", house === "ahda" ? "هدف البيت الاستراتيجي" : "ركيزة الأحساء"));
  head.append(headRow);
  const body = $("strategyEditorMapping");
  body.replaceChildren();
  const field = house === "ahda" ? "ahda_objective" : "alahsa_item";
  const codes = stCodes(house, state.content[house]);
  // Objective choices show their number (only when the house shows numbers), never the internal id.
  const items = house === "ahda"
    ? [...state.content.ahda.pillars, ...state.content.ahda.enablers].flatMap(p => p.objectives).map(o => ({ id: o.id, title: [codes.objectives[o.id], o.text.slice(0, 50)].filter(Boolean).join(" ") }))
    : [...state.content.alahsa.pillars, ...state.content.alahsa.enablers].map(item => ({ id: item.id, title: item.title }));
  const names = state.sector_names || {};
  state.mapping.rows.forEach((row, index) => {
    const tr = stEl("tr");
    // Every sector name is the canonical label of its id, never a stored label. No internal ids are shown.
    tr.append(stEl("td", "", names[row.sector_id] || row.sector_id));
    const cell = stEl("td");
    const select = stEl("select");
    select.dataset.index = index;
    select.dataset.field = field;
    select.setAttribute("aria-label", `ربط ${names[row.sector_id] || row.sector_id}`);
    select.append(new Option("غير مرتبط", ""));
    items.forEach(item => select.append(new Option(item.title, item.id)));
    select.value = row[field] || "";
    cell.append(select);
    tr.append(cell);
    body.append(tr);
  });
}
let stCurrentContent = null;
let stEditedPaths = new Set();  // fields an admin changed (the server's admin-edit record); only these get the restore action
let stEditorHouse = "alahsa";   // the house the drawer edits: always the active tab
let stDirty = false;            // unsaved changes in the drawer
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
// ---- structure controls (strategy_manage). Each button sends one change; the server checks the limits and the ids.
let stLastState = null;
function stAction(label, onClick, disabled, reason) {
  const button = stEl("button", "button button-quiet st-action", label);
  button.type = "button";
  button.disabled = !!disabled;
  if (reason) button.title = reason;
  button.addEventListener("click", onClick);
  return button;
}
function stRowActions(index, count, moveBody, deleteBody, word) {
  const wrap = stEl("div", "st-actions");
  const up = stAction("↑", () => stChange({ ...moveBody, direction: "up" }), index === 0, "نقل إلى الأعلى");
  up.setAttribute("aria-label", `نقل ${word} إلى الأعلى`);
  const down = stAction("↓", () => stChange({ ...moveBody, direction: "down" }), index === count - 1, "نقل إلى الأسفل");
  down.setAttribute("aria-label", `نقل ${word} إلى الأسفل`);
  const remove = stAction("حذف", () => stChange(deleteBody));
  remove.setAttribute("aria-label", `حذف ${word}`);
  wrap.append(up, down, remove);
  return wrap;
}
function stAddButton(label, count, max, limitText, onClick) {
  const wrap = stEl("div", "st-add");
  const full = count >= max;
  wrap.append(stAction(label, onClick, full, full ? `وصلت إلى الحد الأقصى (${max}) ${limitText}` : ""));
  if (full) wrap.append(stEl("p", "st-note", `وصلت إلى الحد الأقصى (${max}) ${limitText}`));
  return wrap;
}
function stIconPicker(house, pillar, index) {
  const wrap = stEl("label", "st-field");
  wrap.append(stEl("span", "st-field-label", "الأيقونة"));
  const select = stEl("select", "st-field-input st-icon-select");
  Object.entries(ST_ICON_LABEL).forEach(([key, label]) => select.append(new Option(label, key)));
  select.value = stPillarIcon(house, pillar, index);
  select.addEventListener("change", () => stChange({ op: "set_icon", pillar_id: pillar.id, icon: select.value }));
  wrap.append(select);
  return wrap;
}
function stBlockFields(fieldset, house, spec) {
  const optional = house === "alahsa" ? " (اختياري)" : "";
  const codes = stCodes(house, spec);
  ["pillars", "enablers"].forEach(block => spec[block].forEach((item, i) => {
    const head = stEl("div", "st-item-head");
    head.append(stEl("h4", "st-form-title", [ST_WORD[block], codes[block][item.id]].filter(Boolean).join(" ")));
    head.append(stRowActions(i, spec[block].length, { op: "move", block, id: item.id }, { op: "delete", block, id: item.id }, ST_WORD[block]));
    fieldset.append(head);
    if (block === "pillars") fieldset.append(stIconPicker(house, item, i));
    fieldset.append(stField(`الاسم${optional}`, item.title, `${house}.${block}.${i}.title`, false, 200));
    if ("description" in item) fieldset.append(stField(`الوصف${optional}`, item.description, `${house}.${block}.${i}.description`, true, 300));
    if (stHasObjectives(house, block)) {
      const objectives = item.objectives || [];
      objectives.forEach((objective, j) => {
        const row = stEl("div", "st-item-head st-item-head-sub");
        row.append(stEl("span", "st-field-label", `الهدف ${codes.objectives[objective.id] || ""}`.trim()));
        row.append(stRowActions(j, objectives.length, { op: "move_objective", pillar_id: item.id, id: objective.id }, { op: "delete_objective", pillar_id: item.id, id: objective.id }, "الهدف"));
        fieldset.append(row);
        fieldset.append(stField(`نص الهدف ${codes.objectives[objective.id] || ""}${optional}`.trim(), objective.text, `${house}.${block}.${i}.objectives.${j}.text`, true, 400));
      });
      fieldset.append(stAddButton("إضافة هدف", objectives.length, ST_LIMITS.objectives[1], "من الأهداف لهذه الركيزة", () => stAskAdd("objective", item.id)));
    }
  }));
}
// The content form of ONE house (the active tab).
function stHouseFieldset(house, data) {
  const fieldset = stEl("fieldset", "st-form-house");
  fieldset.append(stEl("legend", "", data.name));
  const optional = house === "alahsa" ? " (اختياري)" : "";
  if (house === "ahda") {
    fieldset.append(stField("الرؤية", data.vision, "ahda.vision", true, 300));
    fieldset.append(stField("الرسالة", data.mission, "ahda.mission", true, 600));
  } else {
    fieldset.append(stField("الرؤية", data.vision, "alahsa.vision", true, 300));
    fieldset.append(stField("الرسالة (اختيارية)", data.mission, "alahsa.mission", true, 600));
  }
  const values = data.values || [];
  values.forEach((value, i) => {
    const head = stEl("div", "st-item-head st-item-head-sub");
    head.append(stEl("span", "st-field-label", `القيمة ${i + 1}`));
    head.append(stRowActions(i, values.length, { op: "move_value", index: i }, { op: "delete_value", index: i }, "القيمة"));
    fieldset.append(head);
    fieldset.append(stField(`نص القيمة ${i + 1}${optional}`, value, `${house}.values.${i}`, false, 60));
  });
  stBlockFields(fieldset, house, data);
  const add = stEl("div", "st-add-row");
  add.append(stAddButton("إضافة ركيزة", data.pillars.length, ST_LIMITS.pillars[1], "من الركائز", () => stAskAdd("pillar")));
  add.append(stAddButton("إضافة ممكّن", data.enablers.length, ST_LIMITS.enablers[1], "من الممكّنات", () => stAskAdd("enabler")));
  add.append(stAddButton("إضافة قيمة", values.length, ST_LIMITS.values[1], "من القيم", () => stAskAdd("value")));
  fieldset.append(add);
  return fieldset;
}
// Plain-language prompts for the add buttons. The item gets its id and its number from the server.
async function stAskAdd(kind, pillarId) {
  const asks = {
    pillar: ["اكتب اسم الركيزة الجديدة", "إضافة ركيزة", "اسم الركيزة", { op: "add", block: "pillars" }],
    enabler: ["اكتب اسم الممكّن الجديد", "إضافة ممكّن", "اسم الممكّن", { op: "add", block: "enablers" }],
    value: ["اكتب نص القيمة الجديدة", "إضافة قيمة", "نص القيمة", { op: "add_value" }],
    objective: ["اكتب نص الهدف الجديد", "إضافة هدف", "نص الهدف", { op: "add_objective", pillar_id: pillarId }],
  };
  const [message, title, label, base] = asks[kind];
  const value = await appPrompt(message, "", { title, label, confirmText: "إضافة" });
  if (!value || !value.trim()) return;
  const field = base.op === "add_value" || base.op === "add_objective" ? "text" : "title";
  stChange({ ...base, [field]: value.trim() });
}
function stBuildContentForm(content, house) {
  const root = stEl("div", "st-form");
  root.append(stHouseFieldset(house, content[house]));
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
  stNumbering = state.numbering || stNumbering;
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
    panel.append(stHouse(key, state.content[key], state.counts, state.mapping, state.sector_names || {}, state.approved[key]));
    body.append(panel);
  });
  $("strategyEditor").hidden = !state.can_manage;
  if (state.can_manage) {
    // The drawer edits the house of the active tab only, and its title says which house.
    stEditorHouse = active;
    $("strategyEditorTitle").textContent = active === "ahda" ? "تحرير البيت الاستراتيجي لهيئة تطوير الأحساء" : "تحرير البيت الاستراتيجي للأحساء";
    $("strategyApproved").checked = !!state.approved[active];
    $("strategyNumbering").checked = !!state.numbering[active];
    stCurrentContent = state.content;
    stEditedPaths = new Set(state.edited_paths || []);
    $("strategyContentForm").replaceChildren(stBuildContentForm(state.content, active));
    stEditorRows(state, active);
    stDirty = false;
    stLastState = state;
    loadStrategyVersions(active);
  }
}
// One structural change. A 409 answer is either a choice (mapped sectors) or a confirmation (an approved strategy).
async function stCall(url, body) {
  const response = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Sharakat-Client": "editor" }, credentials: "same-origin", body: JSON.stringify(body) });
  let data = {};
  try { data = await response.json(); } catch (error) { data = {}; }
  return { ok: response.ok, status: response.status, data };
}
function stMessage(data, fallback) { return typeof data.detail === "string" && data.detail ? data.detail : fallback; }
async function stChange(body, { askDirty = true } = {}) {
  if (askDirty && stDirty && !await appConfirm("لديك تغييرات في النصوص لم تُحفظ. إذا أضفت أو حذفت أو رتّبت الآن ستضيع. هل تريد المتابعة؟")) return;
  const payload = { ...body, house: stEditorHouse };
  let result = await stCall("/api/strategy/structure", payload);
  if (result.status === 409 && result.data.needs_confirm) {
    if (!await appConfirm("سيعود البيت إلى حالة بانتظار اعتماد الهيئة. متابعة؟")) return;
    result = await stCall("/api/strategy/structure", { ...payload, confirm_reset: true });
  }
  if (result.status === 409 && result.data.needs_choice) { stShowChoice(body, result.data.needs_choice); return; }
  if (!result.ok) { toast(stMessage(result.data, "تعذر حفظ التغيير")); return; }
  stDirty = false;
  toast("تم حفظ التغيير");
  loadStrategyPage();
}
function stOpportunityCount(sectorIds) {
  const counts = (stLastState && stLastState.counts && stLastState.counts.sectors) || [];
  return counts.filter(row => sectorIds.includes(row.sector_id)).reduce((sum, row) => sum + row.count, 0);
}
// Deleting a mapped item: the user chooses where its sectors go, or leaves them unlinked. Nothing is deleted silently.
function stShowChoice(body, choice) {
  const panel = $("strategyChoice");
  panel.replaceChildren();
  panel.hidden = false;
  panel.append(stEl("h3", "st-choice-title", "هذا البند مرتبط بقطاعات"));
  panel.append(stEl("p", "st-note", `الفرص المرتبطة بهذا الاختيار: ${countedNoun(stOpportunityCount(choice.sector_ids || []), "فرصة", ["متاحة", "متاحتان", "متاحة"], voInt(stOpportunityCount(choice.sector_ids || [])))} (القطاعات: ${choice.sectors.join("، ")})`));
  const name = "stChoiceMode";
  const radio = (value, text) => {
    const label = stEl("label", "st-check");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = name;
    input.value = value;
    label.append(input, ` ${text}`);
    return { label, input };
  };
  const move = radio("move", "نقل القطاعات إلى");
  const unlink = radio("unlink", "تركها غير مرتبطة");
  const select = stEl("select", "st-field-input");
  select.setAttribute("aria-label", "البند الجديد للقطاعات");
  choice.targets.forEach(target => select.append(new Option(target.label, target.id)));
  if (choice.targets.length) move.input.checked = true;
  else { unlink.input.checked = true; move.input.disabled = true; }
  const confirm = stAction("تأكيد الحذف", () => {
    const mode = panel.querySelector(`input[name='${name}']:checked`)?.value;
    const resolution = mode === "move" ? { mode, target: select.value } : { mode: "unlink" };
    panel.hidden = true;
    stChange({ ...body, resolution }, { askDirty: false });
  });
  const cancel = stAction("إلغاء", () => { panel.hidden = true; panel.replaceChildren(); });
  panel.append(move.label, select, unlink.label, stEl("div", "st-actions"));
  panel.lastChild.append(confirm, cancel);
}

// Versions: every save of a house is a version. Restoring one replaces the whole house and is saved as a new version.
async function loadStrategyVersions(house) {
  const list = $("strategyVersions");
  if (!list) return;
  list.replaceChildren();
  let data;
  try { data = await api(`/api/strategy/versions?house=${encodeURIComponent(house)}`); } catch (error) { list.append(stEl("li", "st-note", error.message)); return; }
  if (!data.versions.length) { list.append(stEl("li", "st-note", "لا توجد نسخ سابقة لهذا البيت بعد. تظهر هنا كل نسخة بعد أول حفظ.")); return; }
  data.versions.forEach(version => {
    const item = stEl("li", "st-version");
    const when = new Date(version.at).toLocaleString("ar-SA-u-nu-latn", { timeZone: "Asia/Riyadh", dateStyle: "medium", timeStyle: "short" });
    item.append(stEl("span", "st-version-text", `${when} · ${version.by} · ${version.summary}`));
    const restore = stEl("button", "button button-quiet st-action", "استرجاع هذه النسخة");
    restore.type = "button";
    restore.dataset.version = String(version.id);
    item.append(restore);
    list.append(item);
  });
}
async function stRestoreVersion(id) {
  if (stDirty && !await appConfirm("لديك تغييرات في النصوص لم تُحفظ. إذا استرجعت نسخة الآن ستضيع. هل تريد المتابعة؟")) return;
  if (!await appConfirm("سيتم استبدال محتوى هذا البيت بالنسخة المختارة، وتُحفظ الاستعادة كنسخة جديدة. متابعة؟")) return;
  const body = { event_id: Number(id) };
  let result = await stCall("/api/strategy/versions/restore", body);
  if (result.status === 409 && result.data.needs_confirm) {
    if (!await appConfirm("سيعود البيت إلى حالة بانتظار اعتماد الهيئة. متابعة؟")) return;
    result = await stCall("/api/strategy/versions/restore", { ...body, confirm_reset: true });
  }
  if (!result.ok) { toast(stMessage(result.data, "تعذر استرجاع النسخة")); return; }
  stDirty = false;
  toast("تم استرجاع النسخة وحفظها كنسخة جديدة");
  loadStrategyPage();
}
$("strategyVersions")?.addEventListener("click", event => {
  const button = event.target.closest("button[data-version]");
  if (button) stRestoreVersion(button.dataset.version);
});

// A house tab clicked while the drawer is open closes the drawer first. Unsaved changes ask first, in plain words.
// Capture phase: this runs before the page's own tab handler, which is then called only when the drawer may close.
document.addEventListener("click", async event => {
  const tab = event.target && event.target.closest ? event.target.closest(".st-tabs [data-tab-link]") : null;
  if (!tab) return;
  if (tab.dataset.tabName === stActiveTab()) { event.stopImmediatePropagation(); event.preventDefault(); return; }
  const editor = $("strategyEditor");
  if (!editor || !editor.open) return;
  event.stopImmediatePropagation();
  event.preventDefault();
  if (stDirty && !await appConfirm("لديك تغييرات في المحرر لم تُحفظ. إذا انتقلت إلى البيت الآخر ستضيع التغييرات. هل تريد المتابعة؟")) return;
  stDirty = false;
  editor.open = false;
  view("strategy", tab.dataset.tabName);
}, true);
// Approval and numbering controls save on their own button; they are not text edits.
$("strategyEditor")?.addEventListener("input", event => { if (!event.target.closest("[data-nodirty]")) stDirty = true; });
$("strategyEditor")?.addEventListener("change", event => { if (!event.target.closest("[data-nodirty]")) stDirty = true; });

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
// Approval and numbering are per house: each save changes only the house of the drawer. Unsaved text asks first.
$("strategyApprovalSave")?.addEventListener("click", async () => {
  if (stDirty && !await appConfirm("لديك تغييرات في النصوص لم تُحفظ. إذا حفظت الآن ستضيع. هل تريد المتابعة؟")) return;
  try {
    await api("/api/strategy/approval", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ house: stEditorHouse, approved: $("strategyApproved").checked }) });
    toast("تم حفظ حالة الاعتماد"); loadStrategyPage();
  } catch (error) { toast(error.message); }
});
$("strategyNumberingSave")?.addEventListener("click", async () => {
  if (stDirty && !await appConfirm("لديك تغييرات في النصوص لم تُحفظ. إذا حفظت الآن ستضيع. هل تريد المتابعة؟")) return;
  try {
    await api("/api/strategy/numbering", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ house: stEditorHouse, shown: $("strategyNumbering").checked }) });
    toast("تم حفظ إعداد الترقيم"); loadStrategyPage();
  } catch (error) { toast(error.message); }
});
$("strategyMappingSave")?.addEventListener("click", async () => {
  const state = await api("/api/strategy");
  // Only the drawer's house column is read from the form; the other column keeps its stored value.
  const rows = state.mapping.rows.map((row, index) => {
    const select = document.querySelector(`select[data-index="${index}"][data-field="${stEditorHouse === "ahda" ? "ahda_objective" : "alahsa_item"}"]`);
    return { sector_label: row.sector_label, sector_id: row.sector_id,
      alahsa_item: stEditorHouse === "ahda" ? (row.alahsa_item || null) : (select.value || null),
      ahda_objective: stEditorHouse === "ahda" ? (select.value || null) : (row.ahda_objective || null) };
  });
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
