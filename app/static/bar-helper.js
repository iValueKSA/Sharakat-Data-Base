/* One bar rule for every proportional bar on the platform (staff dashboard, overview, sources).
 * A bar is its value as a share of the largest value in its group, so the longest bar is 100% of its track.
 * Zero, missing and negative values give 0%. The track is RTL, so the fill grows from the start edge.
 */
(function (global) {
  "use strict";
  function percent(value, max) {
    const v = Number(value), m = Number(max);
    if (!Number.isFinite(v) || !Number.isFinite(m) || v <= 0 || m <= 0) return 0;
    return Math.round(Math.min(100, (v / m) * 100) * 100) / 100;
  }
  global.RasdBar = { percent: percent };
})(typeof window !== "undefined" ? window : globalThis);
