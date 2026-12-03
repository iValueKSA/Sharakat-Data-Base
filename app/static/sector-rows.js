/* Sector chart rows shared by the overview and the analysis.
 * Rules (owner decision, UI clean-up):
 *  - every sector that has data is its own bar, largest first;
 *  - the four priority sectors always appear, even at 0, and a 0 priority sector is marked "فجوة";
 *  - the unclassified, other-source and missing sectors (no data of their own) are folded into ONE last bar
 *    "قطاعات أخرى"; there is no separate "غير مصنف" bar.
 */
(function () {
  const PRIORITY = {
    "sector:tourism": "السياحة",
    "sector:agriculture": "الزراعة",
    "sector:logistics": "الخدمات اللوجستية",
    "sector:culture": "الثقافة",
  };
  const FOLDED = ["sector:unclassified", "sector:other", "sector:unspecified"];
  const OTHERS_LABEL = "قطاعات أخرى";

  function sectorChartRows(rows) {
    const byId = new Map();
    (rows || []).forEach((row) => {
      const id = row.canonical_id || row.name;
      const current = byId.get(id) || { name: row.name || PRIORITY[id] || id, canonical_id: id, count: 0, filter_value: row.filter_value ?? row.name };
      current.count += Number(row.count || 0);
      byId.set(id, current);
    });
    const priority = Object.keys(PRIORITY).map((id) => {
      const row = byId.get(id);
      const count = row ? row.count : 0;
      return { name: PRIORITY[id], canonical_id: id, count, filter_value: PRIORITY[id], gap: count === 0 };
    });
    const reserved = new Set([...Object.keys(PRIORITY), ...FOLDED]);
    const others = [...byId.values()].filter((row) => !reserved.has(row.canonical_id) && row.count > 0)
      .sort((a, b) => b.count - a.count);
    const folded = FOLDED.map((id) => byId.get(id)).filter((row) => row && row.count > 0);
    const result = [...priority, ...others];
    const foldedCount = folded.reduce((sum, row) => sum + row.count, 0);
    if (foldedCount > 0) {
      result.push({ name: OTHERS_LABEL, canonical_id: "aggregate:others", count: foldedCount, aggregate: true,
        member_values: folded.map((row) => row.canonical_id), filter_value: null });
    }
    return result;
  }

  window.AHDA_sectorChartRows = sectorChartRows;
  window.AHDA_PRIORITY_SECTOR_LABELS = Object.values(PRIORITY);
})();
