// «الاستراتيجية» page: the two strategy houses, counts per pillar and objective, and the editor (strategy_manage).
// Every number comes from /api/strategy (server-side permission). Text is set with textContent only.
const STRATEGY_SECTOR_COLOR = "#378AA4";
function stEl(tag, cls, text) { const el = document.createElement(tag); if (cls) el.className = cls; if (text !== undefined) el.textContent = text; return el; }
function stShare(count, total) { return total ? (count / total) * 100 : 0; }
function stPct(count, total) { return total ? `${(stShare(count, total)).toLocaleString("en-US-u-nu-latn", { maximumFractionDigits: 1 })}%` : "—"; }
// Opens the opportunities list filtered to the sectors mapped to this pillar or objective (same definition as the count).
function stListHref(sectorIds) {
  return `?view=opportunities&tab=list&sector_values=${encodeURIComponent(JSON.stringify(sectorIds))}`;
}
function stBar(count, total, sectorIds) {
  const row = stEl("a", "st-bar-row");
  row.href = stListHref(sectorIds);
  row.setAttribute("aria-label", `${voInt(count)} فرصة`);
  const track = stEl("span", "st-bar-track");
  const fill = stEl("span", "st-bar-fill");
  fill.style.width = `${Math.max(0, Math.min(100, stShare(count, total)))}%`;
  track.append(fill);
  row.append(track, stEl("b", "st-bar-count", voInt(count)), stEl("span", "st-bar-share", stPct(count, total)));
  return row;
}
function stSectorsFor(mapping, field, id) { return mapping.rows.filter(row => row[field] === id).map(row => row.sector_id); }
function stRoof(text) {
  const wrap = stEl("div", "st-roof");
  wrap.innerHTML = '<svg viewBox="0 0 200 60" preserveAspectRatio="none" aria-hidden="true" focusable="false"><polygon points="100,2 198,58 2,58" fill="#171A30" stroke="#D4B07A" stroke-width="1.5"/></svg>';
  wrap.append(stEl("p", "st-vision", text));
  return wrap;
}
function stPillar(title, description, count, total, sectorIds, id) {
  const col = stEl("section", "st-pillar");
  const head = stEl("header", "st-pillar-head");
  if (id) head.append(stEl("span", "st-pillar-id", id));
  head.append(stEl("h3", "", title));
  col.append(head);
  if (description) col.append(stEl("p", "st-pillar-desc", description));
  col.append(stBar(count, total, sectorIds));
  return col;
}
function stHouseAhda(house, counts, mapping) {
  const total = counts.available_total;
  const wrap = stEl("article", "st-house st-house-ahda");
  wrap.append(stEl("h2", "st-house-name", house.name));
  wrap.append(stRoof(house.vision));
  const mission = stEl("div", "st-mission");
  mission.append(stEl("h3", "", "الرسالة"), stEl("p", "", house.mission));
  const values = stEl("ul", "st-values");
  house.values.forEach(value => values.append(stEl("li", "", value)));
  mission.append(values);
  wrap.append(mission);
  const pillars = stEl("div", "st-columns");
  house.pillars.forEach(pillar => {
    const col = stEl("section", "st-pillar");
    const head = stEl("header", "st-pillar-head");
    head.append(stEl("span", "st-pillar-id", pillar.id), stEl("h3", "", pillar.title));
    col.append(head);
    pillar.objectives.forEach(objective => {
      const item = stEl("div", "st-objective");
      item.append(stEl("p", "st-objective-text", `${objective.id} ${objective.text}`));
      item.append(stBar(counts.ahda.objectives[objective.id] || 0, total, stSectorsFor(mapping, "ahda_objective", objective.id)));
      col.append(item);
    });
    pillars.append(col);
  });
  wrap.append(pillars);
  wrap.append(stEnablers(house.enablers, counts.ahda.objectives, total, mapping, "ahda_objective", true));
  wrap.append(stRemainder("لا هدف مباشر", counts.ahda.no_direct, total), stRemainder("غير مرتبط", counts.ahda.unlinked, total));
  return wrap;
}
function stEnablers(list, valueMap, total, mapping, field, objectiveMode) {
  const foundation = stEl("div", "st-foundation");
  foundation.append(stEl("h3", "", "الممكّنات"));
  const row = stEl("div", "st-columns");
  list.forEach(entry => {
    const col = stEl("section", "st-pillar");
    col.append(stEl("header", "st-pillar-head"), stEl("h4", "", entry.title));
    const head = col.querySelector(".st-pillar-head");
    if (objectiveMode) head.append(stEl("span", "st-pillar-id", entry.id));
    if (objectiveMode) {
      entry.objectives.forEach(objective => {
        const item = stEl("div", "st-objective");
        item.append(stEl("p", "st-objective-text", `${objective.id} ${objective.text}`));
        item.append(stBar(valueMap[objective.id] || 0, total, stSectorsFor(mapping, field, objective.id)));
        col.append(item);
      });
    } else {
      if (entry.description) col.append(stEl("p", "st-pillar-desc", entry.description));
      col.append(stBar(valueMap[entry.id] || 0, total, stSectorsFor(mapping, field, entry.id)));
    }
    row.append(col);
  });
  foundation.append(row);
  return foundation;
}
// Remainders: «لا ركيزة مباشرة» / «لا هدف مباشر» = a mapping row with no target on purpose;
// «غير مرتبط» = a sector with no mapping row at all. Together with the counts they sum to the available total.
function stRemainder(label, count, total) {
  return stEl("p", "st-unlinked", `${label}: ${voInt(count)} فرصة (${stPct(count, total)})`);
}
function stHouseAlahsa(house, counts, mapping) {
  const total = counts.available_total;
  const wrap = stEl("article", "st-house st-house-alahsa");
  wrap.append(stEl("h2", "st-house-name", house.name));
  wrap.append(stRoof(house.vision));
  const pillars = stEl("div", "st-columns");
  house.pillars.forEach(pillar => pillars.append(stPillar(pillar.title, pillar.description, counts.alahsa.items[pillar.id] || 0, total, stSectorsFor(mapping, "alahsa_item", pillar.id))));
  wrap.append(pillars);
  wrap.append(stEnablers(house.enablers, counts.alahsa.items, total, mapping, "alahsa_item", false));
  wrap.append(stRemainder("لا ركيزة مباشرة", counts.alahsa.no_direct, total), stRemainder("غير مرتبط", counts.alahsa.unlinked, total));
  return wrap;
}
function stEditorRows(state) {
  const body = $("strategyEditorMapping");
  body.replaceChildren();
  const items = [...state.content.alahsa.pillars, ...state.content.alahsa.enablers];
  const objectives = [...state.content.ahda.pillars, ...state.content.ahda.enablers].flatMap(p => p.objectives);
  state.mapping.rows.forEach((row, index) => {
    const tr = stEl("tr");
    tr.append(stEl("td", "", row.sector_label), stEl("td", "", row.sector_id));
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
async function loadStrategyPage() {
  let state;
  try { state = await api("/api/strategy"); } catch (error) { $("strategyStatus").textContent = error.message; return; }
  $("strategyStatus").textContent = state.seeded ? (state.approved ? "معتمد من الهيئة" : "بانتظار اعتماد الهيئة") : state.message;
  const body = $("strategyBody");
  body.replaceChildren();
  if (!state.seeded) return;
  const kpi = stEl("p", "st-total");
  kpi.append(stEl("b", "st-total-number", voInt(state.counts.available_total)), stEl("span", "", " فرصة متاحة، موزعة على البيتين كما يلي"));
  body.append(kpi);
  body.append(stHouseAhda(state.content.ahda, state.counts, state.mapping));
  body.append(stHouseAlahsa(state.content.alahsa, state.counts, state.mapping));
  $("strategyEditor").hidden = !state.can_manage;
  if (state.can_manage) {
    $("strategyApproved").checked = state.approved;
    stCurrentContent = state.content;
    $("strategyContentForm").replaceChildren(stBuildContentForm(state.content));
    stEditorRows(state);
  }
}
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
// Content editor: form fields only. Ids and structure are fixed by the server; the form cannot add or remove items.
let stCurrentContent = null;
function stField(label, value, path, multiline, limit) {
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
function stBuildContentForm(content) {
  const root = stEl("div", "st-form");
  const house = (key, title) => {
    const block = stEl("fieldset", "st-form-house");
    block.append(stEl("legend", "", title));
    return block;
  };
  const ahda = house("ahda", content.ahda.name);
  ahda.append(stField("الرؤية", content.ahda.vision, "ahda.vision", true, 300));
  ahda.append(stField("الرسالة", content.ahda.mission, "ahda.mission", true, 600));
  content.ahda.values.forEach((value, i) => ahda.append(stField(`قيمة ${i + 1}`, value, `ahda.values.${i}`, false, 60)));
  [...content.ahda.pillars, ...content.ahda.enablers].forEach((pillar, index) => {
    const isPillar = index < content.ahda.pillars.length;
    const i = isPillar ? index : index - content.ahda.pillars.length;
    const base = `ahda.${isPillar ? "pillars" : "enablers"}.${i}`;
    ahda.append(stEl("h4", "st-form-title", `${pillar.id} ${isPillar ? "ركيزة استراتيجية" : "ركيزة تمكينية"}`));
    ahda.append(stField("عنوان الركيزة", pillar.title, `${base}.title`, false, 200));
    pillar.objectives.forEach((objective, j) => ahda.append(stField(`الهدف ${objective.id}`, objective.text, `${base}.objectives.${j}.text`, true, 400)));
  });
  root.append(ahda);
  const alahsa = house("alahsa", content.alahsa.name);
  alahsa.append(stField("الرؤية", content.alahsa.vision, "alahsa.vision", true, 300));
  [["pillars", "ركيزة"], ["enablers", "ممكّن"]].forEach(([block, kind]) => {
    content.alahsa[block].forEach((item, i) => {
      alahsa.append(stEl("h4", "st-form-title", `${kind} ${i + 1}`));
      alahsa.append(stField("الاسم", item.title, `alahsa.${block}.${i}.title`, false, 200));
      alahsa.append(stField("الوصف", item.description, `alahsa.${block}.${i}.description`, true, 300));
    });
  });
  root.append(alahsa);
  return root;
}
// Writes the form values back into a copy of the current content, by data-path.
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
$("strategyContentSave")?.addEventListener("click", async () => {
  if (!stCurrentContent) return;
  const content = stReadContentForm(stCurrentContent);
  try {
    await api("/api/strategy/content", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content }) });
    toast("تم حفظ المحتوى"); loadStrategyPage();
  } catch (error) { toast(error.message); }
});
