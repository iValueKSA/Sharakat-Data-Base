/* Entity map for the overview hero (display only). One configuration object per entity; adding another entity
 * later means adding one object here, not new code. Data: the local boundary file and the exact points from
 * /api/data-dashboard/geography (points are only drawn when their coordinates fall inside the boundary).
 * No tiles and no external requests: the boundary, the points and the labels are all local.
 */
const ENTITY_MAPS = {
  alahsa: {
    title: "محافظة الأحساء",
    boundaryUrl: "/static/geo/alahsa-governorate.geojson",
    attribution: "حدود إدارية مرجعية: geoBoundaries / OpenStreetMap، CC BY-SA 2.0 (2021)، وليست حدودًا رسمية.",
    // Context outside the entity is a plain graticule only: no other provinces, no lines to other cities.
    context: "graticule",
    maxLabels: 5,
  },
};

// Projection: equirectangular with the cosine of the mid-latitude, fitted to the boundary.
function entityProjector(geometry, width = 1000, height = 760, pad = 0.06) {
  const coords = [];
  const walk = value => (typeof value[0] === "number" ? coords.push(value) : value.forEach(walk));
  walk(geometry.coordinates);
  const lons = coords.map(c => c[0]), lats = coords.map(c => c[1]);
  const minLon = Math.min(...lons), maxLon = Math.max(...lons), minLat = Math.min(...lats), maxLat = Math.max(...lats);
  const midLat = (minLat + maxLat) / 2, kx = Math.cos(midLat * Math.PI / 180);
  const spanX = (maxLon - minLon) * kx, spanY = maxLat - minLat;
  const scale = Math.min(width * (1 - 2 * pad) / spanX, height * (1 - 2 * pad) / spanY);
  const offX = (width - spanX * scale) / 2, offY = (height - spanY * scale) / 2;
  return {
    x: lon => offX + (lon - minLon) * kx * scale,
    y: lat => offY + (maxLat - lat) * scale,
    width, height, bounds: { minLon, maxLon, minLat, maxLat },
  };
}

function entityPathData(geometry, project) {
  const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
  return polygons.map(rings => rings.map(ring => ring.map((c, i) => `${i ? "L" : "M"}${project.x(c[0]).toFixed(1)},${project.y(c[1]).toFixed(1)}`).join("") + "Z").join("")).join("");
}

// Grid clustering in map units: points closer than one cell become one cluster (no overlap when dense).
function clusterPoints(points, project, cell = 22) {
  const buckets = new Map();
  points.forEach(point => {
    const x = project.x(point.longitude), y = project.y(point.latitude);
    const key = `${Math.floor(x / cell)}:${Math.floor(y / cell)}`;
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push({ ...point, x, y });
  });
  return [...buckets.values()].map(group => {
    const ids = group.flatMap(point => point.ids);
    const kinds = [...new Set(group.flatMap(point => point.kinds || []))];
    const x = group.reduce((sum, p) => sum + p.x, 0) / group.length, y = group.reduce((sum, p) => sum + p.y, 0) / group.length;
    return { x, y, ids, count: ids.length, kinds, locations: group.map(p => p.location).filter(Boolean) };
  });
}

function entityLocalityLabels(clusters, max) {
  // Labels only for the main localities present in the data (most opportunities first).
  const tally = new Map();
  clusters.forEach(cluster => cluster.locations.forEach(name => tally.set(name, (tally.get(name) || 0) + 1)));
  const top = [...tally.entries()].sort((a, b) => b[1] - a[1]).slice(0, max).map(([name]) => name);
  const placed = [];
  top.forEach(name => {
    const members = clusters.filter(cluster => cluster.locations.includes(name));
    const x = members.reduce((s, c) => s + c.x, 0) / members.length, y = members.reduce((s, c) => s + c.y, 0) / members.length - 16;
    // Skip a label that would sit on another one (no overlapping text).
    if (placed.some(other => Math.abs(other.x - x) < 90 && Math.abs(other.y - y) < 22)) return;
    placed.push({ name, x, y });
  });
  return placed;
}

async function renderEntityMap(mount, entityKey, pointsPayload) {
  const config = ENTITY_MAPS[entityKey];
  if (!config || !mount) return;
  const response = await fetch(config.boundaryUrl, { credentials: "same-origin" });
  const boundary = await response.json();
  const geometry = boundary.features[0].geometry;
  const project = entityProjector(geometry);
  const ns = "http://www.w3.org/2000/svg";
  const el = (tag, attrs = {}, text) => { const node = document.createElementNS(ns, tag); Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v)); if (text !== undefined) node.textContent = text; return node; };
  const svg = el("svg", { viewBox: `0 0 ${project.width} ${project.height}`, class: "em-svg", role: "group", "aria-label": config.title });
  const defs = el("defs");
  defs.innerHTML = `<filter id="emGlow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>`;
  svg.appendChild(defs);
  // Context: graticule only (dimmed), so the entity is framed without any neighbouring province.
  const grat = el("g", { class: "em-graticule" });
  for (let lon = Math.ceil(project.bounds.minLon * 2) / 2; lon <= project.bounds.maxLon + 0.01; lon += 0.5) grat.appendChild(el("line", { x1: project.x(lon), x2: project.x(lon), y1: 0, y2: project.height }));
  for (let lat = Math.ceil(project.bounds.minLat * 2) / 2; lat <= project.bounds.maxLat + 0.01; lat += 0.5) grat.appendChild(el("line", { x1: 0, x2: project.width, y1: project.y(lat), y2: project.y(lat) }));
  svg.appendChild(grat);
  svg.appendChild(el("path", { d: entityPathData(geometry, project), class: "em-area" }));
  svg.appendChild(el("path", { d: entityPathData(geometry, project), class: "em-outline", filter: "url(#emGlow)" }));
  const clusters = clusterPoints(pointsPayload.points || [], project);
  const dots = el("g", { class: "em-points" });
  clusters.forEach(cluster => {
    const kindClass = cluster.count > 1 ? "em-cluster" : cluster.kinds.includes("open") && !cluster.kinds.includes("tender") ? "em-open" : cluster.kinds.includes("tender") && !cluster.kinds.includes("open") ? "em-tender" : "em-mixed";
    const group = el("g", { class: `em-point ${kindClass}`, tabindex: "0", role: "link", "data-ids": cluster.ids.join(","), "aria-label": `${cluster.count} فرصة` });
    group.appendChild(el("circle", { cx: cluster.x, cy: cluster.y, r: cluster.count > 1 ? 10 + Math.min(10, cluster.count) * 0.6 : 6 }));
    if (cluster.count > 1) group.appendChild(el("text", { x: cluster.x, y: cluster.y + 4, "text-anchor": "middle", class: "em-count" }, String(cluster.count)));
    dots.appendChild(group);
  });
  svg.appendChild(dots);
  entityLocalityLabels(clusters, config.maxLabels).forEach(label => svg.appendChild(el("text", { x: label.x, y: label.y, "text-anchor": "middle", class: "em-label" }, label.name)));
  mount.replaceChildren(svg);
  mount.querySelectorAll(".em-point").forEach(group => {
    const ids = (group.dataset.ids || "").split(",").filter(Boolean);
    const go = () => (ids.length === 1 ? showDetail(ids[0]) : (window.location.href = `?view=opportunities&tab=list&map_ids=${ids.join(",")}`));
    group.addEventListener("click", go);
    group.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); go(); } });
  });
  return { clusters: clusters.length, points: (pointsPayload.points || []).length };
}

window.ENTITY_MAPS = ENTITY_MAPS;
window.renderEntityMap = renderEntityMap;
