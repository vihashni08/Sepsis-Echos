// Small SVG charts, written by hand so the dashboard has no outside libraries and works offline.

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function niceTicks(lo, hi, n = 4) {
  if (hi === lo) { hi = lo + 1; }
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(6));
  return out;
}

// Line chart. series: [{name, color, points: [[x, y], ...]}]; opts: {height, yFormat, xLabel, yLabel, refLines: [{y, label, color}], band: [lo, hi], yMin, yMax}
export function lineChart(series, opts = {}) {
  const W = opts.width || 640, H = opts.height || 220, L = 52, R = 16, T = 14, B = 30;
  const pts = series.flatMap((s) => s.points).filter((p) => p[1] != null && !Number.isNaN(p[1]));
  if (pts.length < 2) return `<div class="empty">${esc(opts.empty || "Not enough data yet.")}</div>`;
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]).concat((opts.refLines || []).map((r) => r.y));
  if (opts.band) ys.push(...opts.band);
  let x0 = Math.min(...xs), x1 = Math.max(...xs);
  if (x0 === x1) x1 = x0 + 1;
  let y0 = opts.yMin ?? Math.min(...ys), y1 = opts.yMax ?? Math.max(...ys);
  const pad = (y1 - y0) * 0.08 || 1; if (opts.yMin == null) y0 -= pad; y1 += pad;
  const X = (x) => L + ((x - x0) / (x1 - x0)) * (W - L - R), Y = (y) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  const f = opts.yFormat || ((v) => v), fx = opts.xFormat || ((v) => v);
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || "chart")}">`;
  if (opts.band) svg += `<rect x="${L}" y="${Y(opts.band[1])}" width="${W - L - R}" height="${Math.max(0, Y(opts.band[0]) - Y(opts.band[1]))}" class="band"/>`;
  for (const t of niceTicks(y0, y1)) svg += `<line class="grid" x1="${L}" x2="${W - R}" y1="${Y(t)}" y2="${Y(t)}"/><text class="tick" x="${L - 6}" y="${Y(t) + 4}" text-anchor="end">${esc(f(t))}</text>`;
  for (const t of niceTicks(x0, x1, 6)) svg += `<text class="tick" x="${X(t)}" y="${H - B + 16}" text-anchor="middle">${esc(fx(t))}</text>`;
  svg += `<line class="axis" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/>`;
  for (const r of opts.refLines || []) svg += `<line x1="${L}" x2="${W - R}" y1="${Y(r.y)}" y2="${Y(r.y)}" stroke="${r.color || "#c62828"}" stroke-dasharray="5 4"/><text class="tick" x="${W - R}" y="${Y(r.y) - 4}" text-anchor="end" fill="${r.color || "#c62828"}">${esc(r.label || "")}</text>`;
  for (const s of series) {
    const p = s.points.filter((q) => q[1] != null && !Number.isNaN(q[1]));
    if (p.length < 2) continue;
    svg += `<path d="${p.map((q, i) => `${i ? "L" : "M"}${X(q[0]).toFixed(1)},${Y(q[1]).toFixed(1)}`).join("")}" fill="none" stroke="${s.color || "#1f5fbf"}" stroke-width="${s.width || 2}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ""}/>`;
    if (s.dots) for (const q of p) svg += `<circle cx="${X(q[0])}" cy="${Y(q[1])}" r="3" fill="${s.color || "#1f5fbf"}"/>`;
  }
  if (opts.xLabel) svg += `<text class="tick" x="${(L + W - R) / 2}" y="${H - 2}" text-anchor="middle">${esc(opts.xLabel)}</text>`;
  if (opts.yLabel) svg += `<text class="tick" x="12" y="${(T + H - B) / 2}" transform="rotate(-90 12 ${(T + H - B) / 2})" text-anchor="middle">${esc(opts.yLabel)}</text>`;
  svg += "</svg>";
  if (series.length > 1 && !opts.noLegend) svg += `<div class="legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>`;
  return svg;
}

// Horizontal bars around zero (for SHAP). rows: [{label, value}]
export function divergingBars(rows, opts = {}) {
  if (!rows.length) return `<div class="empty">${esc(opts.empty || "No strong factors.")}</div>`;
  const W = 640, rowH = 26, L = 250, H = rows.length * rowH + 10, mid = L + (W - L) / 2;
  const m = Math.max(...rows.map((r) => Math.abs(r.value)), 1e-6), half = (W - L) / 2 - 52;
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || "bars")}"><line class="axis" x1="${mid}" x2="${mid}" y1="0" y2="${H}"/>`;
  rows.forEach((r, i) => {
    const y = 5 + i * rowH, w = (Math.abs(r.value) / m) * half, up = r.value > 0;
    svg += `<text class="lbl" x="${L - 10}" y="${y + 16}" text-anchor="end">${esc(r.label)}</text>
      <rect x="${up ? mid : mid - w}" y="${y + 4}" width="${w}" height="16" rx="3" class="${up ? "bar-up" : "bar-down"}"/>
      <text class="tick" x="${up ? mid + w + 4 : mid - w - 4}" y="${y + 16}" text-anchor="${up ? "start" : "end"}">${up ? "raises" : "lowers"}</text>`;
  });
  return svg + "</svg>";
}

// Simple horizontal bar chart. rows: [{label, value}]
export function bars(rows, opts = {}) {
  const W = 640, rowH = 24, L = 250, H = rows.length * rowH + 8, m = Math.max(...rows.map((r) => r.value), 1e-9);
  const f = opts.format || ((v) => v.toFixed(2));
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || "bars")}">`;
  rows.forEach((r, i) => {
    const y = 4 + i * rowH, w = (r.value / m) * (W - L - 70);
    svg += `<text class="lbl" x="${L - 10}" y="${y + 15}" text-anchor="end">${esc(r.label)}</text><rect x="${L}" y="${y + 3}" width="${w}" height="16" rx="3" fill="${r.color || "#1f5fbf"}"/><text class="tick" x="${L + w + 6}" y="${y + 15}">${esc(f(r.value))}</text>`;
  });
  return svg + "</svg>";
}

export function sparkline(values, opts = {}) {
  const W = 160, H = 34, v = values.filter((x) => x != null);
  if (v.length < 2) return `<svg class="spark" viewBox="0 0 ${W} ${H}"></svg>`;
  const lo = Math.min(...v), hi = Math.max(...v), n = values.length - 1;
  const d = values.map((y, i) => (y == null ? null : `${(i / n) * W},${H - 3 - ((y - lo) / (hi - lo || 1)) * (H - 6)}`)).filter(Boolean);
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><path d="M${d.join("L")}" fill="none" stroke="${opts.color || "#1f5fbf"}" stroke-width="1.5"/></svg>`;
}

export { esc };
