/* Shared Al-Ahsa map (display only): overview hero and analysis page.
 * Canvas 2D with a small hand-written perspective projection: no WebGL library, no tiles, no CDN.
 * Only local files are requested: the governorate boundary (/static/geo/...) and the terrain still (/static/map/...).
 * Coordinates are read from the API payload and never changed; the map only places them.
 */
(function (global) {

  // Overlay colour comes from the --ui-bg-rgb token in ui-theme.css, so a theme change is token-only.
  function overlayRgb() {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--ui-bg-rgb").trim();
    return v || "15, 18, 36";
  }
  "use strict";

  const KM_PER_DEG_LAT = 110.574;
  const KM_PER_DEG_LON = 111.320;
  const PITCH = 58 * Math.PI / 180;      // camera tilt (radians): 0 = top-down
  const CAMERA_D = 1000;                 // eye distance in km units for the Al-Ahsa (oasis) framing; not a measure of the governorate outline
  const NATION_CAMERA_D = 9000;          // eye distance for the kingdom (about 2,100 km across): keeps the perspective mild
  const MIN_PX = 44;                     // collision rule: two cluster centres are at least MIN_PX apart on screen
  const CLUSTER_PX = 70;// cluster radius on screen: calm first Al-Ahsa level (10-25 pillars), finer on each click
  const LEVEL_FACTOR = 2.4;              // zoom per drill-down step
  const MAX_ZOOM_FACTOR = 60;            // deepest zoom relative to the default fit
  const FLIGHT_MS = 900;
  const PLANE_ORIGIN = { lon: 45, lat: 24 }; // one shared plane for the national outline, the pins and Al-Ahsa
  const FLIGHT_SWITCH = 0.5;             // flights switch the visible scope (national <-> Al-Ahsa) at the midpoint
  const PILLAR_BASE_PX = 16, PILLAR_PER_SQRT_PX = 9, PILLAR_MAX_PX = 96;
  const PLATE_PX = 24;                  // visible thickness of the extruded oasis
  const BEACON_PLATE_PX = 16;           // national view: the raised gold plateau of Al-Ahsa
  const BEACON_CYL_PX = 46;             // the small beacon cylinder on the plateau
  const BEACON_BEAM_PX = 190;           // the vertical light beam above the beacon
  const BEACON_HALF_PX = 84;            // half width of the beacon hit area (plateau and label)
  const GOLD = "#D4B07A";
  // Major cities that get a fan line: the 13 regional capitals plus Jeddah. Al-Ahsa has its own beacon and gets none.
  const MAJOR_CITY_IDS = ["riyadh", "jeddah", "makkah", "madinah", "dammam", "buraidah", "hail", "tabuk", "sakaka", "arar", "abha", "albaha", "jazan", "najran"];
  const MAJOR_IDS = new Set(MAJOR_CITY_IDS);
  const LABEL_PAD = 3;      // gap kept between a fan line and a label box
  // Label offsets tried in turn: horizontal (from the dot) and vertical (from the dot's centre), in px.
  const LABEL_GAPS = [{ x: 9, y: 10 }, { x: 22, y: 22 }, { x: 36, y: 36 }, { x: 56, y: 56 }, { x: 80, y: 80 }];
  const LEADER_FROM_PX = 36;  // a label placed farther than this from its dot gets a thin leader line
  const FAN_CLEAR_PX = 30;  // a fan line fades within this distance of another city
  const FAN_RGB = "129,140,248";  // --ui-indigo (#818cf8): the theme accent, distinct from the region borders
  const BORDER_RGB = "197,205,219"; // ui-muted (#c5cddb): region borders, thinner and dimmer
  // Locality names (display only, no data is changed). A tower is named from the source's own locality text when it
  // matches this fixed list; otherwise from the nearest town centre in GAZETTEER (within GAZETTEER_MAX_KM); otherwise
  // OTHER_LOCALITY. The source's location field is almost always the governorate itself, so the centres do most of the work.
  const LOCALITY_NAMES = ["الهفوف", "المبرز", "المنيزلة", "العيون", "الروضة", "العمران", "الجفر", "العقير"];
  const OTHER_LOCALITY = "مواقع أخرى";
  // Town centres, WGS84. Each source is the one that gave the figure; a centre is a town-level point (about 1 km).
  // Al Uyun (العيون), Al Oqair (العقير) and Al Jishah (الجشة) have no agreed centre in the sources checked, so they are absent.
  const GAZETTEER = [
    { name: "الهفوف", lat: 25.3647, lon: 49.5876, source: "gps-latitude-longitude.com and time-ok.com (25.3647, 49.5876)" },
    { name: "المبرز", lat: 25.4077, lon: 49.5903, source: "geodatos.net and NGA GEOnet record 797939 (25.40768, 49.59028)" },
    { name: "المنيزلة", lat: 25.3833, lon: 49.6667, source: "geodatos.net and gps-latitude-longitude.com (25.38333, 49.66667)" },
    { name: "الجفر", lat: 25.3769, lon: 49.7236, source: "latitudelongitude.org (25.37694, 49.72361)" },
    { name: "العمران", lat: 25.4218, lon: 49.7162, source: "wfy24.com geographic database (25.4218, 49.7162), single source" },
  ];
  // 12 km: the airport district ("المطار") lies about 10 to 12 km from the Hofuf centre; 6 km left 88% unnamed.
  const GAZETTEER_MAX_KM = 12;
  // District from the record's title (drill level only): the word after a district marker, up to two words.
  const DISTRICT_MARKERS = new Set(["بحي", "حي", "بلده", "ضاحيه", "مخطط", "قريه"]);
  const DISTRICT_STOP = new Set(["رقم", "موقع", "لموقع", "لنشاط", "تاجير", "تأجير", "اقامه", "مساحه", "تجمع", "مخيم", "عربه", "عربات", "دبابات", "الدبابات", "من", "نوع", "بين", "مدخل", "لأغراض", "لاغراض", "لاستخدام", "منطقه", "للنشاط", "تجاري", "سكني", "صناعي", "زراعي", "بيع", "في", "على", "تحت", "و", "الواجهات", "الشواطئ", "الساحات", "الميادين", "العربات", "المتنقلة", "كرفانات", "حناطير", "هوائية", "الاراضي", "الارض", "قطعه", "مجمع", "الخدمات", "المستودعات", "مشروع", "موقع"]);
  const PALETTE = {
    gold: "#D4B07A", goldSoft: "#E3C98A", investment: "#4A9FD8", teal: "#2FF0E2", tealDeep: "#28E0D6",
    plateTop: "#0E1C29", plateWall: "#15404A", plateDeep: "#09121B", survey: "#5FA9B4", ink: "#0B1420", text: "#EAFDFC",
  };
  const ENTITY = {
    alahsa: {
      title: "محافظة الأحساء",
      boundaryUrl: "/static/geo/alahsa-governorate.geojson",
      terrainUrl: "/static/map/terrain-2560.webp",
      attribution: "حدود إدارية مرجعية: geoBoundaries / OpenStreetMap، CC BY-SA 2.0 (2021). حدود مناطق المملكة: geoBoundaries gbOpen SAU ADM1 (OpenStreetMap contributors، ODbL 1.0، 2026-11-06)، وليست حدودًا رسمية.",
    },
  };
  // National outline (Natural Earth, Saudi point-of-view, public domain; see geo/SOURCE-saudi-arabia-national.md)
  // and the main-city pin list (display only; only active pins are clickable).
  const NATIONAL_URL = "/static/geo/saudi-arabia-national.geojson";
  const REGIONS_URL = "/static/geo/saudi-arabia-regions.geojson";   // 13 administrative regions (geoBoundaries ADM1)
  const PINS_URL = "/static/geo/city-pins.json";

  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
  const ANCHOR_TOP_PX = 14;   // distance of the title's anchor point from the top of the map
const reducedMotion = () => !!(global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches);

  // ---------- pure core: framing, projection, clustering (checked by the in-browser self-test) ----------

  // Robust bounds: the outer `trim` share on each side is ignored, so a few outliers cannot zoom the view out.
  function robustBounds(items, trim = 0.01) {
    if (!items.length) return null;
    const xs = items.map(item => item.x).sort((a, b) => a - b);
    const ys = items.map(item => item.y).sort((a, b) => a - b);
    const pick = (values, q) => values[clamp(Math.floor(q * (values.length - 1)), 0, values.length - 1)];
    let minX = pick(xs, trim), maxX = pick(xs, 1 - trim), minY = pick(ys, trim), maxY = pick(ys, 1 - trim);
    if (maxX - minX < 1) { const c = (minX + maxX) / 2; minX = c - 0.5; maxX = c + 0.5; }
    if (maxY - minY < 1) { const c = (minY + maxY) / 2; minY = c - 0.5; maxY = c + 0.5; }
    return { minX, maxX, minY, maxY };
  }

  // Scale (px per km at the target) that fits the bounds in the canvas with margins.
  function fitScale(bounds, width, height) {
    const spanX = bounds.maxX - bounds.minX;
    const spanY = (bounds.maxY - bounds.minY) * Math.cos(PITCH);
    return Math.min(width * 0.72 / spanX, height * 0.6 / Math.max(spanY, 0.5));
  }

  // Perspective projection of plane km (x east, y north) and height z (km) to screen px.
  function projector(camera, width, height) {
    const sinA = Math.sin(PITCH), cosA = Math.cos(PITCH), eye = camera.d || CAMERA_D, focal = camera.scale * eye;
    return (x, y, z = 0) => {
      const dx = x - camera.tx, dy = y - camera.ty;
      const yv = dy * cosA + z * sinA;
      const zv = -dy * sinA + z * cosA;
      const depth = eye - zv;
      const k = focal / depth;
      return { x: width / 2 + dx * k, y: height / 2 - yv * k, depth };
    };
  }

  // Height in km that renders as `px` on screen at the given scale (vertical screen offset of z is scale*sin(pitch)*z).
  const kmForPx = (px, scale) => px / (scale * Math.sin(PITCH));

  function addToCluster(cluster, item) {
    const total = cluster.count + item.count;
    cluster.x = (cluster.x * cluster.count + item.x * item.count) / total;
    cluster.y = (cluster.y * cluster.count + item.y * item.count) / total;
    cluster.count = total;
    cluster.tender += item.tender; cluster.promo += item.promo;
    cluster.ids.push(...item.ids);
    cluster.members.push(item);
    item.locations.forEach((count, name) => cluster.locations.set(name, (cluster.locations.get(name) || 0) + count));
  }

  function newCluster(item) {
    const cluster = { x: item.x, y: item.y, count: 0, tender: 0, promo: 0, ids: [], members: [], locations: new Map() };
    addToCluster(cluster, item);
    return cluster;
  }

  // Collision-aware clustering: every pair of cluster centres ends up at least `minPx` apart on screen.
  function clusterItems(items, scale, minPx = CLUSTER_PX) {
    const minDist = minPx / scale;
    const order = items.map((_, i) => i).sort((a, b) => items[b].count - items[a].count || items[a].x - items[b].x || items[a].y - items[b].y || a - b);
    const clusters = [];
    for (const index of order) {
      const item = items[index];
      let best = null, bestDist = Infinity;
      for (const cluster of clusters) {
        const dist = Math.hypot(cluster.x - item.x, cluster.y - item.y);
        if (dist < minDist && dist < bestDist) { best = cluster; bestDist = dist; }
      }
      if (best) addToCluster(best, item); else clusters.push(newCluster(item));
    }
    let changed = true, guard = 0;
    while (changed && guard++ < 50) {
      changed = false;
      search: for (let a = 0; a < clusters.length; a++) {
        for (let b = a + 1; b < clusters.length; b++) {
          if (Math.hypot(clusters[a].x - clusters[b].x, clusters[a].y - clusters[b].y) < minDist) {
            const other = clusters.splice(b, 1)[0];
            other.members.forEach(member => addToCluster(clusters[a], member));
            changed = true;
            break search;
          }
        }
      }
    }
    return clusters;
  }

  function topLocation(cluster) {
    let best = "", bestCount = -1;
    cluster.locations.forEach((count, name) => { if (count > bestCount || (count === bestCount && name < best)) { best = name; bestCount = count; } });
    return best;
  }

  function maxScale(baseScale) { return baseScale * MAX_ZOOM_FACTOR; }

  // Area centroid of a closed ring in plane km (shoelace formula). Falls back to the first vertex for degenerate rings.
  function polygonCentroid(ring) {
    let area = 0, cx = 0, cy = 0;
    for (let i = 0; i < ring.length; i++) {
      const p = ring[i], q = ring[(i + 1) % ring.length], f = p.x * q.y - q.x * p.y;
      area += f; cx += (p.x + q.x) * f; cy += (p.y + q.y) * f;
    }
    if (Math.abs(area) < 1e-9) return ring.length ? { x: ring[0].x, y: ring[0].y } : { x: 0, y: 0 };
    return { x: cx / (3 * area), y: cy / (3 * area) };
  }

  // Name a source record's locality (see LOCALITY_NAMES). Arabic letters are compared after light normalisation.
  function normalizeLocality(text) {
    return String(text || "").trim().replace(/\s+/g, " ").replace(/^ال/, "").replace(/ة$/, "ه")
      .replace(/[أإآ]/g, "ا").replace(/ى/g, "ي");
  }
  function localityOf(point) {
    const key = normalizeLocality(point.location);
    const named = LOCALITY_NAMES.find(name => normalizeLocality(name) === key);
    if (named) return { name: named, method: "source" };
    if (GAZETTEER.length && Number.isFinite(point.latitude) && Number.isFinite(point.longitude)) {
      let best = null, bestKm = Infinity;
      for (const town of GAZETTEER) {
        const km = Math.hypot((point.longitude - town.lon) * KM_PER_DEG_LON * Math.cos(point.latitude * Math.PI / 180),
          (point.latitude - town.lat) * KM_PER_DEG_LAT);
        if (km < bestKm) { best = town; bestKm = km; }
      }
      if (best && bestKm <= GAZETTEER_MAX_KM) return { name: best.name, method: "gazetteer" };
    }
    return { name: OTHER_LOCALITY, method: "other" };
  }
  // Light normalisation for titles: harakat and tatweel out, hamza forms to bare alef, ta marbuta to ha, alef maqsura to ya.
  function normalizeTitle(text) {
    return String(text || "").replace(/[ً-ٟـ]/g, "").replace(/[أإآ]/g, "ا")
      .replace(/ة/g, "ه").replace(/ى/g, "ي").replace(/[^\p{L}\p{N}_\s]/gu, " ").replace(/\s+/g, " ").trim();
  }
  // The district named in a title, or null. Two words at most after the first marker; a repeated word is skipped.
  function districtOf(title) {
    const words = normalizeTitle(title).split(" ");
    for (let i = 0; i < words.length; i++) {
      if (!DISTRICT_MARKERS.has(words[i])) continue;
      const out = [];
      for (const next of words.slice(i + 1)) {
        if (DISTRICT_STOP.has(next) || DISTRICT_MARKERS.has(next) || /^\d+$/.test(next) || out.length === 2) break;
        if (out[out.length - 1] === next) continue;
        out.push(next);
      }
      return out.length ? out.join(" ") : null;
    }
    return null;
  }

  // ---------- geometry helpers ----------
  function ringsOf(geometry) {
    if (!geometry) return [];
    const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : (geometry.coordinates || []);
    return polygons.map(poly => poly[0] || []);     // outer rings only, for the walls and the glow
  }

  function planeOfBoundary(geometry) {
    const rings = ringsOf(geometry);
    const coords = rings.flat();
    if (!coords.length) return null;
    const lon0 = PLANE_ORIGIN.lon, lat0 = PLANE_ORIGIN.lat;
    const kmx = KM_PER_DEG_LON * Math.cos(lat0 * Math.PI / 180);
    const toPlane = (lon, lat) => ({ x: (lon - lon0) * kmx, y: (lat - lat0) * KM_PER_DEG_LAT });
    const decimate = ring => {
      const out = [];
      ring.forEach((c, index) => {
        const p = toPlane(c[0], c[1]);
        const last = out[out.length - 1];
        if (!last || Math.hypot(p.x - last.x, p.y - last.y) >= 0.12 || index === ring.length - 1) out.push(p);
      });
      return out;
    };
    return { rings: rings.map(decimate), toPlane, bounds: robustBounds(coords.map(c => toPlane(c[0], c[1])), 0) };
  }


  // ---------- mount ----------
  function mount(container, options = {}) {
    const config = { ...ENTITY.alahsa, ...options };
    const reduce = reducedMotion();
    // Hero: the whole kingdom first (muted city pins, one active Al-Ahsa pin); analysis: Al-Ahsa only.
    const national = config.variant === "hero";
    const state = {
      running: false, visible: true, raf: 0, boundary: null, items: [], clusters: [], clusterScale: 0,
      camera: { tx: 0, ty: 0, scale: 1 }, base: null, stack: [], anim: null, width: 0, height: 0, dpr: 1,
      card: null, frames: 0, fps: 0, fpsWindow: { t: 0, n: 0 }, anchorRect: null, review: [], unmapped: 0,
      nationalPlane: null, nationalBase: null, pins: [], mode: national ? "national" : "alahsa", pendingMode: null,
      available: 0, hoverPin: null, beaconCentre: null, localityStats: null,
    };

    container.classList.add("gm-root");
    container.innerHTML = `
      <img class="gm-terrain" alt="" decoding="async" src="${config.terrainUrl}">
      <div class="gm-vignette" aria-hidden="true"></div>
      <canvas class="gm-canvas" aria-hidden="true"></canvas>
      <div class="gm-labels" aria-hidden="true"></div>
      <div class="gm-nodes" role="group" aria-label="${national ? "خريطة المملكة ومواقع الفرص" : "مواقع الفرص على الخريطة"}">
        ${national ? `<button type="button" class="gm-pin" hidden><span class="gm-pin-label"></span></button>` : ""}
      </div>
      <div class="gm-toolbar" role="toolbar" aria-label="أدوات الخريطة">
        <nav class="gm-trail" aria-label="مسار التكبير"></nav>
        <div class="gm-buttons">
          ${national ? `<button type="button" class="gm-btn" data-act="nation">خريطة المملكة</button>` : ""}
          <button type="button" class="gm-btn" data-act="back">رجوع</button>
          <button type="button" class="gm-btn" data-act="reset">الواحة كاملة</button>
          <button type="button" class="gm-btn gm-btn-icon" data-act="in" aria-label="تكبير">+</button>
          <button type="button" class="gm-btn gm-btn-icon" data-act="out" aria-label="تصغير">−</button>
        </div>
      </div>
      <button type="button" class="gm-inset" aria-label="الواحة كاملة: انقر لإعادة التمركز"><canvas class="gm-inset-canvas" aria-hidden="true"></canvas></button>
      <div class="gm-tip" role="status" hidden></div>
      <div class="gm-card" role="dialog" aria-modal="false" aria-label="تفاصيل الموقع" hidden></div>
      <p class="gm-empty" hidden>لا توجد مواقع معتمدة للعرض ضمن حدود المحافظة.</p>`;

    const $ = selector => container.querySelector(selector);
    const canvas = $(".gm-canvas"), mainCtx = canvas.getContext("2d");
    const staticCanvas = document.createElement("canvas"), staticCtx = staticCanvas.getContext("2d");
    let ctx = mainCtx, staticKey = "";
    const insetCanvas = $(".gm-inset-canvas"), insetCtx = insetCanvas.getContext("2d");
    const nodesLayer = $(".gm-nodes"), labelsLayer = $(".gm-labels"), tip = $(".gm-tip"), card = $(".gm-card"), empty = $(".gm-empty");
    const trail = $(".gm-trail"), insetButton = $(".gm-inset");
    const terrain = $(".gm-terrain");
    terrain.addEventListener("error", () => terrain.remove());

    // ----- sizing -----
    function resize() {
      const rect = container.getBoundingClientRect();
      state.width = Math.max(320, Math.round(rect.width)); state.height = Math.max(300, Math.round(rect.height));
      state.dpr = Math.min(2, global.devicePixelRatio || 1);
      canvas.width = Math.round(state.width * state.dpr); canvas.height = Math.round(state.height * state.dpr);
      staticCanvas.width = canvas.width; staticCanvas.height = canvas.height; staticKey = "";
      canvas.style.width = `${state.width}px`; canvas.style.height = `${state.height}px`;
      ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
      insetCanvas.width = 176 * state.dpr; insetCanvas.height = 120 * state.dpr;
      insetCanvas.style.width = "176px"; insetCanvas.style.height = "120px";
      insetCtx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
      state.anchorRect = null;
      if (state.base) state.clusterScale = 0;
    }

    // ----- camera -----
    function defaultCamera() {
      const b = state.base;
      const scale = fitScale(b, state.width, state.height);
      // Shift the look-at point toward the top edge of the oasis so the lower clusters clear the bottom of the stage.
      return { tx: (b.minX + b.maxX) / 2, ty: (b.minY + b.maxY) / 2 - (b.maxY - b.minY) * 0.06, scale, d: CAMERA_D };
    }

    function setCamera(cam) { state.camera = { ...cam }; }

    // Scale limits: from the national fit (zoomed out) to the deepest Al-Ahsa zoom.
    function minScale() {
      const low = national && state.nationalBase ? fitScale(state.nationalBase, state.width, state.height) : defaultCamera().scale;
      return Math.min(low, defaultCamera().scale) * 0.5;
    }
    function flyTo(target, duration = FLIGHT_MS, mode = null) {
      const from = { ...state.camera, d: state.camera.d || CAMERA_D };
      const to = { tx: target.tx, ty: target.ty, scale: clamp(target.scale, minScale(), maxScale(defaultCamera().scale)), d: target.d || CAMERA_D };
      if (duration <= 0 || reduce) { setCamera(to); state.anim = null; if (mode) state.mode = mode; return; }
      state.anim = { from, to, t0: performance.now(), duration, mode };
    }

    function advance(now) {
      const a = state.anim; if (!a) return;
      const u = clamp((now - a.t0) / a.duration, 0, 1);
      const e = u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
      setCamera({
        tx: a.from.tx + (a.to.tx - a.from.tx) * e,
        ty: a.from.ty + (a.to.ty - a.from.ty) * e,
        scale: Math.exp(Math.log(a.from.scale) + (Math.log(a.to.scale) - Math.log(a.from.scale)) * e),
        d: Math.exp(Math.log(a.from.d) + (Math.log(a.to.d) - Math.log(a.from.d)) * e),
      });
      if (a.mode && u >= FLIGHT_SWITCH) state.mode = a.mode;
      if (u >= 1) { state.anim = null; if (a.mode) state.mode = a.mode; }
    }

    function nationalCamera() {
      const b = state.nationalBase;
      if (!b) return defaultCamera();
      // Framed a little lower: the beacon's beam and label stay below the map toolbar (top edge).
      return { tx: (b.minX + b.maxX) / 2, ty: (b.minY + b.maxY) / 2 + (b.maxY - b.minY) * 0.10, scale: fitScale(b, state.width, state.height), d: NATION_CAMERA_D };
    }

    // The national view and the Al-Ahsa view are two flights on the same plane.
    function gotoAhsa(instant = false) {
      closeCard(); hideTip();
      const to = { ...defaultCamera() };
      if (instant) { setCamera(to); state.mode = "alahsa"; state.anim = null; } else flyTo(to, FLIGHT_MS, "alahsa");
      renderTrail();
    }
    function gotoNation() {
      closeCard(); hideTip(); state.stack = [];
      flyTo({ ...nationalCamera() }, FLIGHT_MS, "national");
      renderTrail();
    }

    function ensureClusters() {
      const scale = state.camera.scale;
      if (state.clusterScale && Math.abs(Math.log(scale / state.clusterScale)) < 0.02) return;
      state.clusters = clusterItems(state.items, scale);
      state.clusterScale = scale;
      renderTrail();
    }

    // ----- drawing -----
    // Static layers (terrain, plate, city pins) are cached in an offscreen canvas and redrawn only when the camera,
    // the mode or the size changes. Each frame then draws only the arcs and pillars (the pulse) on top.
    // light = true while a flight runs: the terrain texture, wall gradients and glow are skipped so the frame stays fast.
    function drawStaticLayers(project, cam, w, h, light) {
      const sc = cam.scale;
      const plateZ = kmForPx(PLATE_PX, sc);

      // Terrain: contour lines and dotted texture in the plane below the oasis.
      const viewHalfX = (w / 2) / sc, viewHalfY = (h / 2) / (sc * Math.cos(PITCH));
      const region = { x0: cam.tx - viewHalfX * 1.4, x1: cam.tx + viewHalfX * 1.4, y0: cam.ty - viewHalfY * 1.6, y1: cam.ty + viewHalfY * 1.6 };
      ctx.lineWidth = 1;
      ctx.strokeStyle = "rgba(95,169,180,0.16)";
      // At least 1.6 km apart, and never more than ~60 contour lines on screen (keeps the national view fast).
      const step = Math.max(1.6, (region.y1 - region.y0) / 60), waveZ = kmForPx(10, sc);
      if (!light) for (let y = Math.floor(region.y0 / step) * step; y <= region.y1; y += step) {
        ctx.beginPath();
        for (let i = 0; i <= 60; i++) {
          const x = region.x0 + (region.x1 - region.x0) * i / 60;
          const z = waveZ * (Math.sin(x * 0.22 + y * 0.07) + Math.cos(y * 0.31) * 0.6);
          const p = project(x, y, z);
          i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y);
        }
        ctx.stroke();
      }
      if (!light) {
        ctx.fillStyle = "rgba(95,169,180,0.34)";
        for (let i = 0; i < 520; i++) {
          const gx = region.x0 + ((i * 0.6180339) % 1) * (region.x1 - region.x0);
          const gy = region.y0 + ((i * 0.3819660) % 1) * (region.y1 - region.y0);
          const p = project(gx, gy, 0);
          ctx.fillRect(p.x, p.y, 1.4, 1.4);
        }
      }

      const plane = state.mode === "alahsa" ? state.boundary : state.nationalPlane;
      if (plane) {
        // Walls: each boundary edge as a quad from the ground to the plate top, far edges first.
        const walls = [];
        plane.rings.forEach(ring => {
          for (let i = 0; i < ring.length; i++) {
            const a = ring[i], b = ring[(i + 1) % ring.length];
            const pa = project(a.x, a.y, 0), pb = project(b.x, b.y, 0), ta = project(a.x, a.y, plateZ), tb = project(b.x, b.y, plateZ);
            walls.push({ pa, pb, ta, tb, depth: (pa.depth + pb.depth) / 2 });
          }
        });
        walls.sort((p, q) => q.depth - p.depth);
        if (light) ctx.fillStyle = PALETTE.plateWall;
        for (const wall of walls) {
          if (!light) {
            const grad = ctx.createLinearGradient(0, Math.min(wall.ta.y, wall.tb.y), 0, Math.max(wall.pa.y, wall.pb.y));
            grad.addColorStop(0, PALETTE.plateWall); grad.addColorStop(1, PALETTE.plateDeep);
            ctx.fillStyle = grad;
          }
          ctx.beginPath(); ctx.moveTo(wall.pa.x, wall.pa.y); ctx.lineTo(wall.pb.x, wall.pb.y); ctx.lineTo(wall.tb.x, wall.tb.y); ctx.lineTo(wall.ta.x, wall.ta.y); ctx.closePath(); ctx.fill();
        }
        // Top face.
        ctx.beginPath();
        plane.rings.forEach(ring => ring.forEach((p, i) => { const q = project(p.x, p.y, plateZ); i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y); }));
        ctx.closePath();
        ctx.fillStyle = "rgba(14,28,41,0.92)"; ctx.fill("evenodd");
        // Glowing brand-gold edge.
        ctx.save(); if (!light) { ctx.shadowColor = "rgba(212,176,122,0.75)"; ctx.shadowBlur = 14; }
        // National view: thin glowing lines for the 13 administrative regions, under the outline.
      if (state.mode === "national" && state.regionRings) {
        const strokeRegions = (width, alpha) => {
          ctx.strokeStyle = `rgba(${BORDER_RGB},${alpha})`; ctx.lineWidth = width;
          state.regionRings.forEach(ring => {
            ctx.beginPath();
            ring.forEach((p, i) => { const q = project(p.x, p.y, plateZ); i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y); });
            ctx.closePath(); ctx.stroke();
          });
        };
        strokeRegions(2.4, 0.035);
        strokeRegions(0.6, 0.24);
      }
      ctx.strokeStyle = PALETTE.goldSoft; ctx.lineWidth = 1.6;
        plane.rings.forEach(ring => { ctx.beginPath(); ring.forEach((p, i) => { const q = project(p.x, p.y, plateZ); i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y); }); ctx.closePath(); ctx.stroke(); });
        ctx.restore();
      }

      if (state.mode !== "alahsa" && national) { drawBeacon(project); }
    }

    function drawFrame(now) {
      const w = state.width, h = state.height, cam = state.camera;
      const project = projector(cam, w, h);
      const t = reduce ? 0 : now / 1000;
      const sc = cam.scale;
      const light = !!state.anim;
      const key = [state.mode, cam.tx, cam.ty, cam.scale, cam.d, w, h, state.dpr, !!state.nationalPlane, !!state.boundary, light, state.hoverPin].join("|");
      if (key !== staticKey) {
        staticKey = key;
        ctx = staticCtx; ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0); ctx.clearRect(0, 0, w, h);
        drawStaticLayers(project, cam, w, h, light);
        ctx = mainCtx;
      }
      ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      ctx.drawImage(staticCanvas, 0, 0, w, h);

      // Light arcs from the title to every cluster (hero only; they never leave the oasis).
      const anchor = config.arcAnchor && !narrowScreen() ? anchorPoint() : null;
      const tops = state.mode === "alahsa" ? state.clusters.map((c, index) => ({ c, index, p: project(c.x, c.y, kmForPx(pillarPx(c, t, index), sc)) })) : [];
      // Fan lines (national view only, never in Al-Ahsa): from the anchor to each major city pin, same origin and curves.
      // Drawn after the static layers and before the pins and labels (see drawFrame's end).
      const pinLayout = state.mode === "national" && national && state.pins && state.pins.length ? layoutNationalLabels(project) : null;
      state.labelRects = pinLayout ? pinLayout.labels.map(l => l.rect) : [];
      if (anchor && pinLayout) drawFanLines(anchor, pinLayout, t);

      // Pillars: far first. Two tones: tenders (teal, base) and promotional (gold, top).
      const pillars = tops.slice().sort((a, b) => b.p.depth - a.p.depth);
      for (const { c, index } of pillars) {
        const base = project(c.x, c.y, 0);
        const hpx = pillarPx(c, t, index);
        const top = project(c.x, c.y, kmForPx(hpx, sc));
        const share = c.count ? c.tender / c.count : 0.5;
        const split = { x: base.x + (top.x - base.x) * share, y: base.y + (top.y - base.y) * share };
        const width = clamp(2.2 + 1.6 * Math.sqrt(c.count), 2.5, 7);
        ctx.save(); ctx.lineCap = "round";
        const glow = (from, to, color) => {
          ctx.strokeStyle = color; ctx.globalAlpha = 0.22; ctx.lineWidth = width * 3.2;
          ctx.beginPath(); ctx.moveTo(from.x, from.y); ctx.lineTo(to.x, to.y); ctx.stroke();
          ctx.globalAlpha = 0.95; ctx.lineWidth = width;
          ctx.beginPath(); ctx.moveTo(from.x, from.y); ctx.lineTo(to.x, to.y); ctx.stroke();
        };
        if (c.tender > 0) glow(base, c.promo > 0 ? split : top, PALETTE.investment);
        if (c.promo > 0) glow(c.tender > 0 ? split : base, top, PALETTE.goldSoft);
        ctx.globalAlpha = 1; ctx.fillStyle = "#F6FFFD";
        ctx.beginPath(); ctx.arc(top.x, top.y, 2.6, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }
      if (pinLayout) drawPinLayer(pinLayout);
    }


    // National view: the Al-Ahsa outline (teal, on the ground) and the city pins. The active pin is a DOM button
    // (keyboard focusable, see updateOverlays); muted pins are canvas dots with their names, never clickable.
    const pinScreen = [];
    const rectsOverlap = (a, b) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;
    // Label width: the same estimate as before (no measureText), so the verifier can reproduce the layout exactly.
    const labelWidth = name => name.length * 8 + 16;

    // Exact segment/rectangle test (Liang-Barsky): true when the segment a-b touches the rectangle r.
    function segmentHitsRect(a, b, r) {
      let t0 = 0, t1 = 1;
      const dx = b.x - a.x, dy = b.y - a.y;
      const edges = [[-dx, a.x - r.x0], [dx, r.x1 - a.x], [-dy, a.y - r.y0], [dy, r.y1 - a.y]];
      for (const [p, q] of edges) {
        if (p === 0) { if (q < 0) return false; continue; }
        const t = q / p;
        if (p < 0) { if (t > t1) return false; if (t > t0) t0 = t; }
        else { if (t < t0) return false; if (t < t1) t1 = t; }
      }
      return t0 <= t1;
    }

    // Label layout (national view). Major cities are placed first, then the rest in list order. Each label tries spots
    // at three gaps (right, left, below, above at each gap) and keeps the first that overlaps no earlier label, no
    // active-pin box and no other pin dot. A pin that fits nowhere is returned in `unlabelled` (dot and name on hover).
    function layoutNationalLabels(project) {
      const screen = (state.pins || []).map(pin => ({ pin, p: project(pin.x, pin.y, 0) }));
      const blockers = screen.filter(({ pin }) => pin.active).map(({ p }) => ({ x0: p.x - 130, x1: p.x + 130, y0: p.y - 78, y1: p.y - 14 }));
      const muted = screen.filter(({ pin }) => !pin.active);
      const dots = muted.map(({ pin, p }) => ({ id: pin.id, x0: p.x - 6, x1: p.x + 6, y0: p.y - 6, y1: p.y + 6 }));
      const order = muted.slice().sort((a, b) => Number(MAJOR_IDS.has(b.pin.id)) - Number(MAJOR_IDS.has(a.pin.id)));
      const placed = [], labels = [], unlabelled = [];
      order.forEach(({ pin, p }) => {
        const w = labelWidth(pin.name_ar), h = 18;
        // Right and left first: a fan line arrives from above, so a label above its own pin would sit on that line.
        const spots = [];
        // Right and left first at each gap; a fan line arrives from above, so an upper spot is the last choice.
        LABEL_GAPS.forEach(g => spots.push({ x0: p.x + g.x, y0: p.y - 9 }, { x0: p.x - g.x - w, y0: p.y - 9 }, { x0: p.x - w / 2, y0: p.y + g.y }, { x0: p.x - w / 2, y0: p.y - g.y - h },
          { x0: p.x + g.x, y0: p.y - g.y - h }, { x0: p.x - g.x - w, y0: p.y - g.y - h }, { x0: p.x + g.x, y0: p.y + g.y }, { x0: p.x - g.x - w, y0: p.y + g.y }));
        const fit = spots.map(sp => ({ x0: sp.x0, x1: sp.x0 + w, y0: sp.y0, y1: sp.y0 + h }))
          .find(r => ![...placed, ...blockers].some(o => rectsOverlap(r, o)) && !dots.some(d => d.id !== pin.id && rectsOverlap(r, d)));
        if (fit) { placed.push(fit); labels.push({ pin, p, rect: fit }); } else unlabelled.push(pin);
      });
      return { screen, labels, unlabelled };
    }
    // Leader: from the dot to the nearest point of a far label (only where the label is placed far away).
    function leaderTo(p, r) {
      const x = clamp(p.x, r.x0, r.x1), y = clamp(p.y, r.y0, r.y1);
      return { x, y };
    }

    // Fan lines: masked where they would cross a label box (with a small pad), faded near other cities, and the moving
    // dots are skipped inside a pad. The line ends on its own city pin, which is drawn above it.
    function drawFanLines(anchor, layout, t) {
      const targets = layout.screen.filter(({ pin }) => !pin.active && MAJOR_IDS.has(pin.id));
      const pads = layout.labels.map(({ rect }) => ({ x0: rect.x0 - LABEL_PAD, x1: rect.x1 + LABEL_PAD, y0: rect.y0 - LABEL_PAD, y1: rect.y1 + LABEL_PAD }));
      const inPad = q => pads.some(r => q.x > r.x0 && q.x < r.x1 && q.y > r.y0 && q.y < r.y1);
      const crossesPad = (a, b) => pads.some(r => segmentHitsRect(a, b, r));
      const curve = (p, u) => {
        const cx = (anchor.x + p.x) / 2, cy = Math.min(anchor.y, p.y) - 70;
        return { x: (1 - u) * (1 - u) * anchor.x + 2 * u * (1 - u) * cx + u * u * p.x, y: (1 - u) * (1 - u) * anchor.y + 2 * u * (1 - u) * cy + u * u * p.y };
      };
      const fadeAt = (q, targetId) => {
        let d = Infinity;
        layout.screen.forEach(({ pin, p }) => { if (!pin.active && pin.id !== targetId) d = Math.min(d, Math.hypot(p.x - q.x, p.y - q.y)); });
        return clamp((d - 6) / (FAN_CLEAR_PX - 6), 0.4, 1);
      };
      const N = 56;
      ctx.save(); ctx.lineCap = "round";
      targets.forEach(({ pin, p }) => {
        const pts = [];
        for (let i = 0; i <= N; i++) pts.push(curve(p, i / N));
        const fade = pts.map(q => fadeAt(q, pin.id));
        for (let i = 0; i < N; i++) {
          const a = pts[i], b = pts[i + 1];
          if (crossesPad(a, b)) continue;
          const f = Math.min(fade[i], fade[i + 1]);
          ctx.strokeStyle = `rgba(${FAN_RGB},${(0.07 * f).toFixed(3)})`; ctx.lineWidth = 3;
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
          ctx.strokeStyle = `rgba(${FAN_RGB},${(0.42 * f).toFixed(3)})`; ctx.lineWidth = 0.9;
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        }
      });
      if (!reduce) targets.forEach(({ p }, i) => {
        const u = ((t * 0.12) + i * 0.137) % 1, q = curve(p, u);
        if (inPad(q)) return;
        ctx.fillStyle = `rgba(${FAN_RGB},0.85)`; ctx.beginPath(); ctx.arc(q.x, q.y, 1.6, 0, Math.PI * 2); ctx.fill();
      });
      // The glowing anchor point under the title.
      const glow = ctx.createRadialGradient(anchor.x, anchor.y, 0, anchor.x, anchor.y, 9);
      glow.addColorStop(0, "rgba(47,240,226,0.9)"); glow.addColorStop(1, "rgba(47,240,226,0)");
      ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(anchor.x, anchor.y, 9, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#c9fff9"; ctx.beginPath(); ctx.arc(anchor.x, anchor.y, 1.8, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
    }

    // Pins and labels: drawn last, so labels sit on top of the fan lines and the region borders.
    function drawPinLayer(layout) {
      pinScreen.length = 0;
      layout.screen.forEach(({ pin, p }) => pinScreen.push({ pin, p }));
      const rgb = overlayRgb();
      ctx.save(); ctx.font = "600 13px 'Segoe UI', Tahoma, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      layout.screen.forEach(({ pin, p }) => {
        if (pin.active) return;
        const hot = state.hoverPin === pin.id;
        ctx.globalAlpha = hot ? 1 : 0.6; ctx.fillStyle = hot ? PALETTE.teal : PALETTE.survey;
        ctx.beginPath(); ctx.arc(p.x, p.y, hot ? 4.6 : 3.2, 0, Math.PI * 2); ctx.fill();
      });
      // Labels: a dark backdrop and a dark halo keep the text readable over the map.
      layout.labels.forEach(({ pin, p, rect }) => {
        const hot = state.hoverPin === pin.id, cx = (rect.x0 + rect.x1) / 2, cy = rect.y0 + 9;
        const far = Math.hypot(rect.x0 + (rect.x1 - rect.x0) / 2 - p.x, rect.y0 + 9 - p.y);
        if (far > LEADER_FROM_PX) {
          const edge = leaderTo(p, rect);
          ctx.globalAlpha = 0.45; ctx.strokeStyle = "rgba(234,253,252,0.8)"; ctx.lineWidth = 0.8;
          ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(edge.x, edge.y); ctx.stroke();
        }
        ctx.globalAlpha = hot ? 0.95 : 0.78; ctx.fillStyle = `rgba(${rgb}, 0.78)`;
        ctx.fillRect(rect.x0, rect.y0, rect.x1 - rect.x0, rect.y1 - rect.y0);
        ctx.globalAlpha = 1; ctx.lineJoin = "round"; ctx.lineWidth = 3; ctx.strokeStyle = "rgba(8,12,24,0.9)";
        ctx.strokeText(pin.name_ar, cx, cy);
        ctx.fillStyle = hot ? "#FFFFFF" : "#EAFDFC"; ctx.fillText(pin.name_ar, cx, cy);
      });
      ctx.restore();
    }

    // Hover name: the first of four spots that covers no label; the tooltip never sits over a city label.
    function tipSpot(x, y) {
      const w = tip.offsetWidth || 90, h = tip.offsetHeight || 24, rects = state.labelRects || [];
      const spots = [{ x: x + 12, y: y - 30 }, { x: x + 12, y: y + 12 }, { x: x - 12 - w, y: y - 30 }, { x: x - 12 - w, y: y + 12 }];
      const clear = sp => { const r = { x0: sp.x, x1: sp.x + w, y0: sp.y, y1: sp.y + h }; return rects.every(l => !rectsOverlap(r, l)); };
      const pick = spots.find(clear) || spots[0];
      return { x: clamp(pick.x, 8, state.width - w - 8), y: clamp(pick.y, 8, state.height - h - 8) };
    }

    // National view: Al-Ahsa as a raised gold plateau with a small cylinder, two soft ground rings and a light beam.
    // It is drawn on the same plane and projection as the kingdom outline (see planeOfBoundary), so it sits on the coast.
    function beaconPoints(project) {
      const plane = state.boundary;
      if (!plane || !plane.rings.length) return null;
      if (!state.beaconCentre) state.beaconCentre = polygonCentroid(plane.rings[0]);
      const sc = state.camera.scale, plateZ = kmForPx(BEACON_PLATE_PX, sc), cylZ = kmForPx(BEACON_CYL_PX, sc);
      const c = state.beaconCentre;
      return { plateZ, ground: project(c.x, c.y, 0), base: project(c.x, c.y, plateZ), top: project(c.x, c.y, plateZ + cylZ) };
    }

    function drawBeacon(project) {
      const plane = state.boundary, pts = beaconPoints(project);
      if (!plane || !pts) return;
      const sc = state.camera.scale;
      const ringPath = (ring, z) => { ctx.beginPath(); ring.forEach((p, i) => { const q = project(p.x, p.y, z); i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y); }); ctx.closePath(); };
      ctx.save();
      // Thickness: the ground outline in a darker gold, then the raised top face with a thin warm edge.
      plane.rings.forEach(ring => { ringPath(ring, 0); ctx.fillStyle = "rgba(96,70,32,0.7)"; ctx.fill(); });
      plane.rings.forEach(ring => { ringPath(ring, pts.plateZ); ctx.fillStyle = "rgba(212,176,122,0.30)"; ctx.fill(); ctx.strokeStyle = GOLD; ctx.lineWidth = 1.3; ctx.stroke(); });
      // Two soft ground rings around the beacon.
      ctx.lineWidth = 1; ctx.strokeStyle = "rgba(212,176,122,0.35)";
      [30, 54].forEach(r => { ctx.beginPath(); ctx.ellipse(pts.base.x, pts.base.y, r, r * 0.42, 0, 0, Math.PI * 2); ctx.stroke(); });
      // The cylinder and its top.
      const half = clamp(3 + 0.05 * sc, 3, 4.5);
      const cyl = ctx.createLinearGradient(pts.base.x - half, 0, pts.base.x + half, 0);
      cyl.addColorStop(0, "#8A6A3A"); cyl.addColorStop(0.5, "#F1DDB0"); cyl.addColorStop(1, "#8A6A3A");
      ctx.fillStyle = cyl; ctx.fillRect(pts.base.x - half, pts.top.y, half * 2, pts.base.y - pts.top.y);
      ctx.fillStyle = "#F6E7C4"; ctx.beginPath(); ctx.ellipse(pts.top.x, pts.top.y, half, half * 0.5, 0, 0, Math.PI * 2); ctx.fill();
      // The light beam: a thin gradient that fades upward.
      const beamTop = pts.top.y - BEACON_BEAM_PX;
      const beam = ctx.createLinearGradient(0, pts.top.y, 0, beamTop);
      beam.addColorStop(0, "rgba(246,231,196,0.85)"); beam.addColorStop(1, "rgba(212,176,122,0)");
      ctx.fillStyle = beam; ctx.fillRect(pts.top.x - 1, beamTop, 2, pts.top.y - beamTop);
      ctx.restore();
    }

    // Hit area of the active pin: the whole beacon (beam, cylinder, plateau and the label above the beam).
    function beaconBox(project) {
      const pts = beaconPoints(project);
      if (!pts) return null;
      return { x0: pts.base.x - BEACON_HALF_PX, x1: pts.base.x + BEACON_HALF_PX, y0: pts.top.y - BEACON_BEAM_PX - 44, y1: pts.base.y + 26 };
    }

    function pillarPx(cluster, t, index) {
      const base = Math.min(PILLAR_MAX_PX, PILLAR_BASE_PX + PILLAR_PER_SQRT_PX * Math.sqrt(cluster.count));
      return reduce ? base : base * (1 + 0.035 * Math.sin(t * TAU_HALF + index * 1.7));
    }
    const TAU_HALF = Math.PI * 2 / 2.8;

    // The anchor is the point under the title, at the top centre of the map. It sits inside the clipped canvas,
    // so the converging lines are visible. The title itself stays the single <h1> above the map.
    function anchorPoint() {
      if (!state.anchorRect) {
        if (!config.arcAnchor || !container.clientWidth) return null;
        state.anchorRect = { x: container.clientWidth / 2, y: ANCHOR_TOP_PX };
      }
      return state.anchorRect;
    }
    // Lines are decoration: hidden on narrow screens (the title stays).
    const narrowScreen = () => !!(global.innerWidth && global.innerWidth < 720);

    function drawInset() {
      const plane = state.mode === "alahsa" ? state.boundary : state.nationalPlane;
      if (!plane) return;
      const w = 176, h = 120, b = plane.bounds;
      const s = Math.min((w - 14) / (b.maxX - b.minX), (h - 14) / (b.maxY - b.minY));
      const map = (x, y) => ({ x: 7 + (x - b.minX) * s, y: h - 7 - (y - b.minY) * s });
      insetCtx.clearRect(0, 0, w, h);
      insetCtx.fillStyle = `rgba(${overlayRgb()}, 0.7)`; insetCtx.fillRect(0, 0, w, h);
      insetCtx.beginPath();
      plane.rings.forEach(ring => ring.forEach((p, i) => { const q = map(p.x, p.y); i ? insetCtx.lineTo(q.x, q.y) : insetCtx.moveTo(q.x, q.y); }));
      insetCtx.closePath(); insetCtx.fillStyle = "rgba(212,176,122,0.12)"; insetCtx.fill("evenodd");
      insetCtx.strokeStyle = PALETTE.goldSoft; insetCtx.lineWidth = 1; insetCtx.stroke();
      const cam = state.camera, hx = (state.width / 2) / cam.scale, hy = (state.height / 2) / (cam.scale * Math.cos(PITCH));
      const tl = map(cam.tx - hx, cam.ty + hy), br = map(cam.tx + hx, cam.ty - hy);
      insetCtx.strokeStyle = PALETTE.teal; insetCtx.lineWidth = 1.5;
      insetCtx.strokeRect(tl.x, tl.y, br.x - tl.x, br.y - tl.y);
    }

    // ----- DOM overlays -----
    // Node and label elements are reused (keyed by the cluster's ids), so keyboard focus survives frames.
    const nodeEls = new Map(), labelEls = new Map();
    function updateOverlays(now) {
      const project = projector(state.camera, state.width, state.height);
      const t = reduce ? 0 : now / 1000;
      const sc = state.camera.scale;
      const shown = [];
      if (state.mode === "alahsa") state.clusters.forEach((c, index) => {
        const top = project(c.x, c.y, kmForPx(pillarPx(c, t, index), sc));
        if (top.x > -40 && top.x < state.width + 40 && top.y > -40 && top.y < state.height + 40) shown.push({ c, top, key: c.ids.join(",") });
      });
      // The Al-Ahsa pin: the only interactive pin in the national view.
      const pinButton = $(".gm-pin");
      if (pinButton) {
        const ahsa = state.pins.find(pin => pin.active);
        pinButton.hidden = state.mode !== "national" || !ahsa;
        if (ahsa && !pinButton.hidden) {
          // The hit area is the whole beacon (see beaconBox): plateau, cylinder, beam and label.
          const box = beaconBox(project);
          if (box) {
            pinButton.style.transform = `translate3d(${box.x0}px, ${box.y0}px, 0)`;
            pinButton.style.width = `${box.x1 - box.x0}px`; pinButton.style.height = `${box.y1 - box.y0}px`;
          }
          const label = `${ahsa.name_ar} — اضغط لاستكشاف الفرص`, html = `${escapeHtml(label)} <b>${state.available.toLocaleString("en-US-u-nu-latn")}</b>`;
          if (pinButton.dataset.html !== html) {   // write only on change (no per-frame DOM work)
            pinButton.dataset.html = html;
            pinButton.setAttribute("aria-label", `${label}، ${countedNoun(state.available, "فرصة", ["متاحة", "متاحتان", "متاحة"], state.available)}`);
            pinButton.querySelector(".gm-pin-label").innerHTML = html;
          }
        }
      }
      const liveNodes = new Set(), liveLabels = new Set();
      shown.forEach(({ c, top, key }) => {
        let btn = nodeEls.get(key);
        if (!btn) {
          btn = document.createElement("button");
          btn.type = "button"; btn.className = "gm-node";
          btn.innerHTML = `<span class="gm-count"></span>`;
          btn.addEventListener("mouseenter", () => { const live = nodeEls.get(btn.dataset.key); if (live) showTip(live.cluster, live.top); });
          btn.addEventListener("focus", () => { const live = nodeEls.get(btn.dataset.key); if (live) showTip(live.cluster, live.top); });
          btn.addEventListener("mouseleave", hideTip);
          btn.addEventListener("blur", hideTip);
          btn.addEventListener("click", () => { const live = nodeEls.get(btn.dataset.key); if (live) handleCluster(live.cluster); });
          btn.dataset.key = key;
          nodesLayer.appendChild(btn);
          nodeEls.set(key, btn);
        }
        const aria = `${c.count} ${c.count === 1 ? "فرصة" : "فرص"}، ${towerLabel(c)}`;
        if (btn.dataset.aria !== aria) { btn.dataset.aria = aria; btn.querySelector(".gm-count").textContent = String(c.count); btn.setAttribute("aria-label", aria); }
        btn.style.transform = `translate3d(${top.x - 18}px, ${top.y - 18}px, 0)`;
        btn.dataset.live = "1";
        nodeEls.get(key).cluster = c; nodeEls.get(key).top = top;
        liveNodes.add(key);
      });
      // Locality labels: only where they fit (greedy by count, no overlap).
      // Collision-aware: a label never overlaps another label or another count pill (its own pill is excluded).
      const nodeBoxes = shown.map(({ top, key }) => ({ key, x0: top.x - 16, x1: top.x + 16, y0: top.y - 16, y1: top.y + 16 }));
      const boxes = [], placed = new Set();
      shown.slice().sort((a, b) => b.c.count - a.c.count).forEach(({ c, top, key }) => {
        // Tower label: "<locality> · <count>" (never the governorate name; see towerLabel).
        const text = `${towerLabel(c)} · ${c.count.toLocaleString("en-US-u-nu-latn")}`;
        if (boxes.length >= 12) return;
        const w = text.length * 8 + 14, x0 = top.x - w / 2, y0 = top.y - 36;
        const hit = o => x0 < o.x1 && x0 + w > o.x0 && y0 < o.y1 && y0 + 20 > o.y0;
        if (boxes.some(hit) || nodeBoxes.some(o => o.key !== key && hit(o))) return;
        boxes.push({ x0, x1: x0 + w, y0, y1: y0 + 20 });
        placed.add(key);
        let el = labelEls.get(key);
        if (!el) { el = document.createElement("span"); el.className = "gm-label"; labelsLayer.appendChild(el); labelEls.set(key, el); }
        el.textContent = text;
        el.style.transform = `translate3d(${x0}px, ${y0}px, 0)`;
        liveLabels.add(key);
      });
      // One label per tower: a tower that carries its pill hides its count bubble (the button stays clickable).
      shown.forEach(({ key }) => { const node = nodeEls.get(key); if (node) node.classList.toggle("gm-node-labelled", placed.has(key)); });
      // Remove what is no longer shown.
      for (const [key, el] of nodeEls) if (!liveNodes.has(key)) { el.remove(); nodeEls.delete(key); }
      for (const [key, el] of labelEls) if (!liveLabels.has(key)) { el.remove(); labelEls.delete(key); }
      // Keep the card next to its cluster while the camera moves.
      if (state.card) {
        const c = state.card.c;
        const index = state.clusters.indexOf(c);
        if (index >= 0) placeCard(projector(state.camera, state.width, state.height)(c.x, c.y, kmForPx(pillarPx(c, t, index), sc)));
        else closeCard();
      }
      empty.hidden = state.items.length > 0;
    }

    function placeCard(top) {
      const w = card.offsetWidth || 320, h = card.offsetHeight || 200;
      let x = top.x + 22, y = top.y - h / 2;
      if (x + w > state.width - 12) x = top.x - w - 22;
      y = clamp(y, 10, Math.max(10, state.height - h - 10));
      card.style.transform = `translate3d(${clamp(x, 10, Math.max(10, state.width - w - 10))}px, ${y}px, 0)`;
    }

    // Tower name: the dominant locality of its records (see LOCALITY_NAMES). The governorate name is never a tower name.
    function towerLabel(cluster) {
      if (!cluster.label) {
        const byName = new Map();
        cluster.members.forEach(member => byName.set(member.locality, (byName.get(member.locality) || 0) + member.count));
        let best = OTHER_LOCALITY, bestCount = -1;
        byName.forEach((count, name) => { if (count > bestCount || (count === bestCount && name < best)) { best = name; bestCount = count; } });
        cluster.label = best;
      }
      // Drill level (after the first click): the dominant district named in the records' titles, else the locality above.
      if (state.stack.length) {
        const byDistrict = new Map();
        cluster.members.forEach(member => { if (member.district) byDistrict.set(member.district, (byDistrict.get(member.district) || 0) + member.count); });
        let best = null, bestCount = -1;
        byDistrict.forEach((count, name) => { if (count > bestCount || (count === bestCount && name < best)) { best = name; bestCount = count; } });
        if (best) return best;
      }
      return cluster.label;
    }

    function showTip(c, top) {
      const loc = towerLabel(c);
      const parts = [`<b>${c.count}</b> ${c.count === 1 ? "فرصة" : "فرص"}`, `منافسات ${c.tender}`, `ترويجية ${c.promo}`];
      if (loc) parts.push(loc);
      tip.innerHTML = parts.join(" · ");
      tip.hidden = false;
      tip.style.transform = `translate3d(${clamp(top.x - 80, 8, state.width - 180)}px, ${clamp(top.y - 64, 8, state.height - 40)}px, 0)`;
    }
    function hideTip() { tip.hidden = true; }

    // ----- interaction -----
    function closeCard() { card.hidden = true; card.innerHTML = ""; state.card = null; }

    function handleCluster(c) {
      closeCard();
      const atDepth = state.camera.scale >= maxScale(defaultCamera().scale) * 0.999;
      if (c.members.length === 1 && c.count === 1) return showSingle(c, c.members[0]);
      if (c.members.length === 1 || atDepth) return showList(c);
      state.stack.push({ cam: { ...state.camera }, label: towerLabel(c) || `${countedNoun(c.count, "فرصة", null, c.count)}` });
      const scale = Math.min(maxScale(defaultCamera().scale), state.camera.scale * LEVEL_FACTOR);
      // Safe padding: aim slightly north of the cluster so its pillars and labels stay inside the top edge.
      const shiftY = (state.height * 0.2) / (scale * Math.cos(PITCH));
      flyTo({ tx: c.x, ty: c.y + shiftY, scale });
      renderTrail();
    }

    function openCard(node, html) {
      card.innerHTML = html;
      card.hidden = false;
      state.card = { c: node.c };
      placeCard(node.top);
      const focusable = card.querySelector("a, button");
      if (focusable) focusable.focus({ preventScroll: true });
    }

    function singleNode(c) {
      const project = projector(state.camera, state.width, state.height);
      return { c, top: project(c.x, c.y, kmForPx(pillarPx(c, 0, 0), state.camera.scale)) };
    }

    async function showSingle(c, item) {
      const id = item.ids[0];
      const node = singleNode(c);
      const fallback = `<header><span class="gm-kind">${item.tender ? "منافسة" : "فرصة ترويجية"}</span></header><h3>${escapeHtml(item.title || "فرصة")}</h3><p class="gm-meta">${escapeHtml(item.sector || "")}</p><a class="gm-cta" href="?view=opportunities&id=${id}">عرض الفرصة</a>`;
      openCard(node, `<p class="gm-loading">جارٍ تحميل التفاصيل…</p>`);
      try {
        const response = await fetch(`/api/opportunities/${id}`, { credentials: "same-origin" });
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!state.card || state.card.c !== c) return;
        const kind = data.kind_label || (item.tender ? "منافسة" : "فرصة ترويجية");
        const deadline = data.deadline_label || "الموعد غير محدد";
        // Booklet line from the public projection only: an approved booklet document with its official link.
        const bookletDoc = (data.documents || []).find(doc => doc.document_category === "TERMS_AND_CONDITIONS_BOOKLET" && doc.publication_status === "APPROVED" && doc.link_url);
        const bookletLine = bookletDoc
          ? `<p class="gm-booklet"><span>الكراسة:</span> <a class="gm-link" href="${escapeAttr(bookletDoc.link_url)}" target="_blank" rel="noopener noreferrer">منشورة</a></p>`
          : `<p class="gm-booklet"><span>الكراسة:</span> غير منشورة</p>`;
        const priceInfo = data.booklet_price;
        const rentInfo = data.rent_per_m2;
        const rentLine = rentInfo ? `<p class="gm-booklet">${escapeHtml(rentInfo.display)}</p>` : "";
        // Area and the opportunity link follow the same rules as the list and the export: «رابط الفرصة», and
        // «صفحة المصدر» only for the publisher's page fallback; a link confirmed unavailable is marked, never dropped.
        const areaLabel = data.area ? `${Number(data.area).toLocaleString("en-US-u-nu-latn")}${data.area_unit ? " " + data.area_unit : ""}` : "غير محددة";
        const link = data.opportunity_link || {};
        const linkText = link.label === "صفحة المصدر" ? "صفحة المصدر" : "رابط الفرصة";
        const linkLine = link.url
          ? `<p class="gm-booklet"><a class="gm-link" href="${escapeAttr(link.url)}" target="_blank" rel="noopener noreferrer">${linkText}</a>${link.link_health === "UNAVAILABLE_CONFIRMED" ? " [غير متاح]" : ""}</p>`
          : `<p class="gm-booklet">${linkText}: غير متاح</p>`;
        const priceLine = priceInfo
          ? `<p class="gm-booklet">${escapeHtml(priceInfo.display)}${priceInfo.official_page_url && priceInfo.class !== "NO_BOOKLET" ? ` <a class="gm-link" href="${escapeAttr(priceInfo.official_page_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(priceInfo.class === "PAID" ? "شراء من منصة فرص" : "تنزيل من منصة فرص")}</a>` : ""}</p>`
          : "";
        openCard(node, `<header><span class="gm-kind">${escapeHtml(kind)}</span></header>
          <h3>${escapeHtml(data.title || item.title || "فرصة")}</h3>
          <dl class="gm-facts">
            <div><dt>الجهة المالكة</dt><dd>${escapeHtml(data.owner || "—")}</dd></div>
            <div><dt>القطاع</dt><dd>${escapeHtml(data.sector || item.sector || "—")}</dd></div>
            <div><dt>المساحة</dt><dd>${escapeHtml(areaLabel)}</dd></div>
            <div><dt>نوع الأصل</dt><dd>${escapeHtml(data.asset_facility_type || "—")}</dd></div>
            <div><dt>الموعد</dt><dd>${escapeHtml(deadline)}</dd></div>
          </dl>
          ${bookletLine}
          ${linkLine}
          ${priceLine}${rentLine}
          <div class="gm-actions"><a class="gm-cta" href="?view=opportunities&id=${id}">عرض الفرصة</a></div>`);
      } catch (error) {
        if (state.card && state.card.c === c) openCard(node, fallback);
      }
    }

    async function showList(c) {
      const node = singleNode(c);
      const ids = c.ids;
      openCard(node, `<p class="gm-loading">${countedNoun(ids.length, "فرصة")} في هذا الموقع · جارٍ التحميل…</p>`);
      try {
        const response = await fetch(`/api/opportunities?map_ids=${ids.join(",")}&limit=50`, { credentials: "same-origin" });
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!state.card || state.card.c !== c) return;
        const rows = (data.items || []).map(item => `<li><a href="?view=opportunities&id=${item.id}">${escapeHtml(item.title || "فرصة")}</a><small>${escapeHtml(item.kind_label || "")}</small></li>`).join("");
        openCard(node, `<h3>${countedNoun(ids.length, "فرصة")} في هذا الموقع</h3><ul class="gm-list">${rows}</ul><div class="gm-actions"><a class="gm-link" href="?view=opportunities&tab=list&map_ids=${ids.join(",")}">عرض الكل في القائمة</a></div>`);
      } catch (error) {
        if (state.card && state.card.c === c) openCard(node, `<p class="gm-loading">تعذر تحميل قائمة الفرص؛ أعد المحاولة.</p>`);
      }
    }

    function renderTrail() {
      // The hero's trail starts with "المملكة"; the analysis page starts with the oasis itself.
      const parts = national
        ? [`<button type="button" class="gm-crumb" data-level="nation">المملكة</button>`]
        : [];
      if (!national || state.mode === "alahsa") parts.push(`${national ? `<span class="gm-sep" aria-hidden="true">›</span>` : ""}<button type="button" class="gm-crumb" data-level="0">${national ? "الأحساء" : "الواحة"}</button>`);
      state.stack.forEach((entry, index) => parts.push(`<span class="gm-sep" aria-hidden="true">›</span><button type="button" class="gm-crumb" data-level="${index + 1}">${escapeHtml(entry.label)}</button>`));
      trail.innerHTML = parts.join("");
      trail.querySelectorAll(".gm-crumb").forEach(button => button.addEventListener("click", () => {
        const level = button.dataset.level;
        if (level === "nation") return gotoNation();
        if (Number(level) === 0) return resetView();
        const entry = state.stack[Number(level) - 1];
        state.stack = state.stack.slice(0, Number(level) - 1);
        closeCard(); flyTo({ tx: entry.cam.tx, ty: entry.cam.ty, scale: entry.cam.scale }); renderTrail();
      }));
    }

    // "الواحة كاملة": the whole Al-Ahsa oasis (from the national view it flies there first).
    function resetView() {
      state.stack = []; closeCard(); hideTip();
      flyTo({ ...defaultCamera() }, FLIGHT_MS, "alahsa");
      renderTrail();
    }

    function back() {
      closeCard(); hideTip();
      const entry = state.stack.pop();
      if (!entry) return resetView();
      flyTo({ tx: entry.cam.tx, ty: entry.cam.ty, scale: entry.cam.scale });
      renderTrail();
    }

    function zoomBy(factor) {
      closeCard(); hideTip();
      const cam = state.camera, scale = clamp(cam.scale * factor, defaultCamera().scale * 0.5, maxScale(defaultCamera().scale));
      flyTo({ tx: cam.tx, ty: cam.ty, scale });
    }

    container.querySelector(".gm-buttons").addEventListener("click", event => {
      const act = event.target.closest("[data-act]")?.dataset.act;
      if (act === "nation") gotoNation(); else if (act === "back") back(); else if (act === "reset") resetView();
      else if (act === "in") zoomBy(LEVEL_FACTOR); else if (act === "out") zoomBy(1 / LEVEL_FACTOR);
    });
    insetButton.addEventListener("click", resetView);
    // The Al-Ahsa pin is the only interactive pin in the national view.
    const ahsaPinButton = $(".gm-pin");
    if (ahsaPinButton) ahsaPinButton.addEventListener("click", () => gotoAhsa());
    // Muted city pins: hover highlights the nearest pin only (no click, no focus).
    const setHoverPin = id => { if (id !== state.hoverPin) { state.hoverPin = id; staticKey = ""; } };
    container.addEventListener("pointermove", event => {
      if (state.mode !== "national") return setHoverPin(null);
      const r = container.getBoundingClientRect(), x = event.clientX - r.left, y = event.clientY - r.top;
      let best = null, bestDist = 14;
      pinScreen.forEach(({ pin, p }) => { if (pin.active) return; const d = Math.hypot(p.x - x, p.y - y); if (d < bestDist) { bestDist = d; best = pin.id; } });
      setHoverPin(best);
    });
    container.addEventListener("pointerleave", () => setHoverPin(null));
    // Muted city pins: hover shows only the city name; they are not clickable or focusable.
    container.addEventListener("pointermove", event => {
      if (state.mode !== "national") return;
      const rect = container.getBoundingClientRect(), x = event.clientX - rect.left, y = event.clientY - rect.top;
      let hit = null, best = 14;
      pinScreen.forEach(({ pin, p }) => { if (pin.active) return; const d = Math.hypot(p.x - x, p.y - y); if (d < best) { best = d; hit = pin; } });
      if (hit) {
        tip.textContent = hit.name_ar; tip.hidden = false; state.hoverPin = hit;
        const spot = tipSpot(x, y);
        tip.style.transform = `translate3d(${spot.x}px, ${spot.y}px, 0)`;
      } else if (state.hoverPin) { state.hoverPin = null; tip.hidden = true; }
    });
    container.addEventListener("pointerleave", () => { state.hoverPin = null; if (state.mode === "national") tip.hidden = true; });
    container.addEventListener("keydown", event => {
      if (event.key === "Escape" && !card.hidden) { closeCard(); event.stopPropagation(); }
    });

    // ----- loop -----
    function frame(now) {
      if (!state.running) return;
      state.raf = requestAnimationFrame(frame);
      state.frames++;
      const w = state.fpsWindow;
      if (!w.t) w.t = now;
      w.n++;
      if (now - w.t >= 1000) { state.fps = Math.round(w.n * 1000 / (now - w.t)); w.t = now; w.n = 0; }
      if (state.anim) advance(now);
      ensureClusters();
      if (!state.base) return;
      drawFrame(now);
      drawInset();
      updateOverlays(now);
    }

    function start() {
      if (state.running || !state.visible) return;
      state.running = true;
      state.raf = requestAnimationFrame(frame);
    }
    function stop() { state.running = false; cancelAnimationFrame(state.raf); }

    const io = "IntersectionObserver" in global ? new IntersectionObserver(entries => {
      state.visible = entries.some(e => e.isIntersecting);
      if (state.visible) start(); else stop();
    }) : null;
    const ro = "ResizeObserver" in global ? new ResizeObserver(() => {
      resize();
      if (state.base) { state.camera = state.mode === "national" && state.nationalBase ? nationalCamera() : defaultCamera(); state.stack = []; closeCard(); }
    }) : null;

    // ----- data -----
    async function load() {
      const response = await fetch(config.boundaryUrl, { credentials: "same-origin" });
      if (!response.ok) throw new Error("boundary");
      const collection = await response.json();
      state.boundary = planeOfBoundary(collection.features[0].geometry);
      if (!national) return;
      const [natResponse, pinResponse, regionResponse] = await Promise.all([
        fetch(NATIONAL_URL, { credentials: "same-origin" }), fetch(PINS_URL, { credentials: "same-origin" }),
        fetch(REGIONS_URL, { credentials: "same-origin" }).catch(() => null)]);
      if (!natResponse.ok || !pinResponse.ok) throw new Error("national");
      const nationalPlane = planeOfBoundary((await natResponse.json()).features[0].geometry);
      const pinConfig = await pinResponse.json();
      // Regions are decoration: if they fail to load the national view still works without them.
      if (regionResponse && regionResponse.ok) {
        const regions = await regionResponse.json();
        state.regionRings = regions.features.flatMap(feature => {
          const plane = planeOfBoundary(feature.geometry);
          return plane ? plane.rings : [];
        });
      }
      state.nationalPlane = nationalPlane;
      state.nationalBase = robustBounds(nationalPlane.rings.flat(), 0);
      // Active pins first (only they are clickable); the rest keep their list order for label priority.
      state.pins = pinConfig.pins.map(pin => {
        const xy = nationalPlane.toPlane(pin.lon, pin.lat);
        return { ...pin, x: xy.x, y: xy.y };
      }).sort((a, b) => Number(b.active) - Number(a.active));
    }

    function setData(payload) {
      const points = payload.points || [];
      const plane = state.boundary;
      state.items = points.filter(p => Number.isFinite(p.latitude) && Number.isFinite(p.longitude) && plane).map(p => {
        const xy = plane.toPlane(p.longitude, p.latitude);
        const locality = localityOf(p);
        return {
          x: xy.x, y: xy.y, count: p.count, ids: p.ids.slice(), title: p.title, sector: p.sector || "",
          tender: p.tender_count || 0, promo: p.promotional_count || 0,
          locations: new Map(p.location ? [[p.location, p.count]] : []),
          locality: locality.name, localityMethod: locality.method, district: districtOf(p.title),
        };
      });
      // Records per naming method, per locality and per district (drill labels and the report read these).
      const methods = { source: 0, gazetteer: 0, other: 0 }, byName = new Map(), byDistrict = new Map(), idsByName = {};
      let withDistrict = 0;
      state.items.forEach(item => {
        methods[item.localityMethod] += item.count;
        byName.set(item.locality, (byName.get(item.locality) || 0) + item.count);
        // Master ids per town: the visitor overview links each town bar to the list filtered to these ids (map_ids).
        idsByName[item.locality] = (idsByName[item.locality] || []).concat(item.ids);
        if (item.district) { withDistrict += item.count; byDistrict.set(item.district, (byDistrict.get(item.district) || 0) + item.count); }
      });
      state.localityStats = {
        methods, idsByName, byName: [...byName.entries()].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)),
        districts: { withDistrict, distinct: byDistrict.size, byName: [...byDistrict.entries()].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)) },
      };
      // null for visitors who are not admins: the review note stays hidden for them.
      state.review = Array.isArray(payload.review_points) ? payload.review_points : null;
      state.base = robustBounds(state.items);
      state.clusterScale = 0;
      state.available = Number(payload.counts && payload.counts.total) || state.items.reduce((sum, item) => sum + item.count, 0);
      resize();
      state.stack = [];
      if (national) {
        state.mode = "national";
        state.camera = nationalCamera();
        if (config.initialMode === "alahsa" && state.base) gotoAhsa(true);
      } else if (state.base) state.camera = defaultCamera();
      renderTrail();
      if (config.onReview) config.onReview(state.review);
      start();
    }

    resize();
    if (ro) ro.observe(container);
    if (io) io.observe(container);
    if (!io) start();
    renderTrail();
    const ready = load().catch(() => { empty.hidden = false; empty.textContent = "تعذّر تحميل حدود المحافظة المحلية."; });

    const api = {
      ready,
      setData,
      reset: resetView,
      // Records per naming method and per locality name (display only; used by the right-hand card).
      localities: () => state.localityStats,
      districtOf,
      // Screen box of the active pin (the whole beacon), for the browser checks.
      beaconBox: () => beaconBox(projector(state.camera, state.width, state.height)),
      stats: () => ({ fps: state.fps, frames: state.frames, clusters: state.clusters.length, level: state.stack.length, scale: state.camera.scale, mode: state.mode, available: state.available }),
      // Screen-space bounds of the drawn national outline and of the stage (for the browser checks).
      screenBounds: () => {
        const plane = state.nationalPlane;
        if (!plane) return null;
        const project = projector(state.camera, state.width, state.height);
        const pts = plane.rings.flat().map(p => project(p.x, p.y, 0));
        const xs = pts.map(p => p.x), ys = pts.map(p => p.y);
        return { nation: [Math.round(Math.min(...xs)), Math.round(Math.min(...ys)), Math.round(Math.max(...xs)), Math.round(Math.max(...ys))], stage: [state.width, state.height], camera: state.camera, nationalBase: state.nationalBase, mode: state.mode };
      },
      // Pillar counts at the first Al-Ahsa level and after each drill-down step (for the owner's targets).
      levelCounts: (px = CLUSTER_PX) => {
        if (!state.base) return [];
        let s = fitScale(state.base, state.width, state.height);
        const out = [];
        for (let k = 0; k < 8; k++) {
          const clusters = clusterItems(state.items, s, px);
          out.push(clusters.length);
          if (clusters.every(c => c.members.length === 1)) break;
          s *= LEVEL_FACTOR;
        }
        return out;
      },
      destroy() { stop(); io && io.disconnect(); ro && ro.disconnect(); container.replaceChildren(); container.classList.remove("gm-root"); },
    };
    global.GeoMap.last = api;   // last mounted instance (used by the browser checks)
    return api;
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[ch]));
  }
  function escapeAttr(value) { return escapeHtml(value); }

  // In-browser self-test of the pure rules (no JS test runner is installed in this project).
  // Returns [{ name, pass, detail }]; run from the console with GeoMap.selfTest().
  function selfTest() {
    const results = [];
    const check = (name, pass, detail = "") => results.push({ name, pass: !!pass, detail: String(detail) });
    const rnd = (seed => () => (seed = (seed * 16807) % 2147483647) / 2147483647)(7);

    // Framing: 1% outliers at both ends must not change the bounds.
    const core = { robustBounds, fitScale, clusterItems, MIN_PX, LEVEL_FACTOR, MAX_ZOOM_FACTOR };
    const cluster = Array.from({ length: 300 }, () => ({ x: rnd() * 20, y: rnd() * 14, count: 1 + Math.floor(rnd() * 3), ids: [1], tender: 0, promo: 0, locations: new Map([["A", 1]]) }));
    const outliers = [{ x: 400, y: -300, count: 1, ids: [2], tender: 0, promo: 0, locations: new Map() }, { x: -380, y: 390, count: 1, ids: [3], tender: 0, promo: 0, locations: new Map() }, { x: 500, y: 500, count: 1, ids: [4], tender: 0, promo: 0, locations: new Map() }];
    const trimmed = robustBounds(cluster.concat(outliers));
    check("framing: outliers outside the outer 1% do not widen the view", trimmed.maxX < 25 && trimmed.minX > -5 && trimmed.maxY < 20, JSON.stringify(trimmed));
    check("framing: fit scale is finite and positive", Number.isFinite(fitScale(trimmed, 1440, 900)) && fitScale(trimmed, 1440, 900) > 0);

    // Collision rule: at any zoom, no two cluster centres closer than MIN_PX on screen.
    [1, 6, 30, 120].forEach(scale => {
      const clusters = clusterItems(cluster, scale);
      let worst = Infinity;
      for (let a = 0; a < clusters.length; a++) for (let b = a + 1; b < clusters.length; b++) worst = Math.min(worst, Math.hypot(clusters[a].x - clusters[b].x, clusters[a].y - clusters[b].y) * scale);
      check(`collision: centres >= ${MIN_PX}px apart at scale ${scale}`, worst >= MIN_PX - 1e-6 || clusters.length < 2, `min=${worst.toFixed(2)}px clusters=${clusters.length}`);
      const total = clusters.reduce((sum, c) => sum + c.count, 0), expected = cluster.reduce((s, p) => s + p.count, 0);
      check(`clusters keep every opportunity at scale ${scale}`, total === expected, `total=${total} expected=${expected}`);
    });

    // Drill-down levels: each zoom step splits clusters until only singles (or same-location groups) remain.
    let scale = fitScale(trimmed, 1440, 900), counts = [];
    for (let level = 0; level < 12; level++) {
      const clusters = clusterItems(cluster, scale);
      counts.push(clusters.length);
      if (clusters.every(c => c.members.length === 1)) break;
      scale = Math.min(scale * LEVEL_FACTOR, fitScale(trimmed, 1440, 900) * MAX_ZOOM_FACTOR);
    }
    check("drill-down: zooming in never merges clusters (count is non-decreasing)", counts.every((n, i) => i === 0 || n >= counts[i - 1]), counts.join(" -> "));
    check("drill-down: the last level is singles or same-location groups", clusterItems(cluster, scale).every(c => c.members.length === 1 || c.members.every(m => m.x === c.members[0].x && m.y === c.members[0].y)), counts.join(" -> "));

    // Projection: the target lands at the centre of the canvas.
    const project = projector({ tx: 3, ty: 4, scale: 40 }, 1000, 800);
    const centre = project(3, 4, 0);
    check("projection: target is at the canvas centre", Math.abs(centre.x - 500) < 1e-6 && Math.abs(centre.y - 400) < 1e-6, JSON.stringify(centre));
    check("projection: north recedes (smaller depth away from camera)", project(3, 9, 0).depth > project(3, 4, 0).depth);

    return results;
  }

  global.GeoMap = {
    mount,
    entity: ENTITY,
    palette: PALETTE,
    selfTest,
    // Shared with the investor map (app/static/investor-map.js): the same projection, plane and clustering rules.
    core: { robustBounds, fitScale, projector, clusterItems, topLocation, kmForPx, planeOfBoundary, MIN_PX, LEVEL_FACTOR,
      MAX_ZOOM_FACTOR, PITCH, CAMERA_D, PLANE_ORIGIN, KM_PER_DEG_LAT, KM_PER_DEG_LON },
  };
})(window);
