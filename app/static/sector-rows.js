/* Sector chart rows shared by the overview and the analysis.
 * Rules (owner decision A1): the four priority sectors are always shown, even at 0;
 * "متعدد القطاعات" and "غير مصنف" are their own rows when they are above 0; the next
 * largest sectors follow; everything else is folded into the "other sectors" bucket (labelled in Arabic, never with the bare word for other).
 */
(function () {
  const PRIORITY = {
    "sector:tourism": "السياحة",
    "sector:agriculture": "الزراعة",
    "sector:logistics": "الخدمات اللوجستية",
    "sector:culture": "الثقافة",
  };
  const MULTI = "sector:multi_sector";
  const UNCLASSIFIED = "sector:unclassified";
  const FOLDED_ALWAYS = ["sector:other", "sector:unspecified"];
  const OTHERS_LABEL = "قطاعات أخرى";

  function sectorChartRows(rows, options) {
    const maxOthers = (options && options.maxOthers) || 4;
    const byId = new Map();
    (rows || []).forEach((row) => {
      const id = row.canonical_id || row.name;
      const current = byId.get(id) || { name: row.name || PRIORITY[id] || id, canonical_id: id, count: 0, filter_value: row.filter_value ?? row.name };
      current.count += Number(row.count || 0);
      byId.set(id, current);
    });
    const priority = Object.keys(PRIORITY).map((id) => byId.get(id) || { name: PRIORITY[id], canonical_id: id, count: 0, filter_value: PRIORITY[id] });
    const specials = [MULTI, UNCLASSIFIED].map((id) => byId.get(id)).filter((row) => row && row.count > 0);
    const reserved = new Set([...Object.keys(PRIORITY), MULTI, UNCLASSIFIED, ...FOLDED_ALWAYS]);
    const others = [...byId.values()].filter((row) => !reserved.has(row.canonical_id) && row.count > 0)
      .sort((a, b) => b.count - a.count);
    const shown = others.slice(0, maxOthers);
    const folded = [...others.slice(maxOthers), ...FOLDED_ALWAYS.map((id) => byId.get(id)).filter(Boolean)].filter((row) => row.count > 0);
    const foldedCount = folded.reduce((sum, row) => sum + row.count, 0);
    const result = [...priority, ...specials, ...shown];
    if (foldedCount > 0) {
      result.push({ name: OTHERS_LABEL, canonical_id: "aggregate:others", count: foldedCount, aggregate: true,
        member_values: folded.map((row) => row.canonical_id), filter_value: null });
    }
    return result;
  }

  window.AHDA_sectorChartRows = sectorChartRows;
  window.AHDA_PRIORITY_SECTOR_LABELS = Object.values(PRIORITY);
})();
