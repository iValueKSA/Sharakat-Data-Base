/* Sector chart rows shared by the overview and the analysis.
 * Rules (owner decision, 2026-12-05):
 *  - a sector is its own bar when it holds at least 2% of the total (SECTOR_MIN_SHARE), largest first;
 *  - the four priority sectors always appear, even at 0, and a 0 priority sector is marked "فجوة";
 *  - the unclassified, other-source and missing sectors, and every sector below 2%, fold into ONE last bar
 *    "قطاعات أخرى" (the folded share is kept under 10% of the total on the 2026-12-05 data).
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
  const SECTOR_MIN_SHARE = 0.02;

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
    const total = [...byId.values()].reduce((sum, row) => sum + row.count, 0);
    const candidates = [...byId.values()].filter((row) => !reserved.has(row.canonical_id) && row.count > 0);
    const others = candidates.filter((row) => total && row.count / total >= SECTOR_MIN_SHARE).sort((a, b) => b.count - a.count);
    const belowShare = candidates.filter((row) => !others.includes(row));
    const folded = [...FOLDED.map((id) => byId.get(id)).filter((row) => row && row.count > 0), ...belowShare];
    const result = [...priority, ...others].sort((a, b) => b.count - a.count);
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
