// Minimal SVG charts: column, horizontal bar, grouped columns, two-series line, tall segmented bar.
// Specs: bars <= 24px with a 4px rounded data end and a square baseline, 2px lines, >= 8px markers
// with a 2px surface ring, hairline grid, hover tooltip on every mark, legend for >= 2 series.
import { el, bindTip, showTip, moveTip, hideTip } from "./format.js";

export const SERIES = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)"];
const NS = "http://www.w3.org/2000/svg";

function s(tag, attrs = {}) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) node.setAttribute(k, v);
  return node;
}

function niceMax(v) {
  if (!v || v <= 0) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  const f = v / exp;
  const nice = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return nice * exp;
}

// Column whose data end (top) is rounded and whose baseline end is square.
function columnPath(x, y, w, h) {
  const r = Math.min(4, w / 2, h);
  if (h <= 0) return "";
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

// Horizontal bar rounded at the right (data) end.
function barPath(x, y, w, h) {
  const r = Math.min(4, h / 2, w);
  if (w <= 0) return "";
  return `M${x},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h - r} Q${x + w},${y + h} ${x + w - r},${y + h} H${x} Z`;
}

// Draw at the container's real width (so 11px text stays 11px) and redraw when it resizes.
function responsive(draw, legendNode = null) {
  const box = el("div", { class: "chart" });
  if (legendNode) box.appendChild(legendNode);
  const holder = el("div");
  box.appendChild(holder);
  let lastW = 0;
  const render = () => {
    const w = Math.max(280, Math.round(holder.clientWidth || 560));
    if (Math.abs(w - lastW) < 8) return;
    lastW = w;
    holder.replaceChildren(draw(w));
  };
  requestAnimationFrame(render);
  if (window.ResizeObserver) new ResizeObserver(() => render()).observe(holder);
  return box;
}

export function legend(items) {
  return el("div", { class: "legend" }, items.map((it) =>
    el("span", {}, el("span", { class: "key", style: `background:${it.color}` }), it.label)));
}

/** Single-series column chart. data: [{label, value}] */
export function columnChart(data, opts = {}) {
  return responsive((W) => drawColumns(W, data, opts));
}

function drawColumns(W, data, { format = String, height = 180, title = "" } = {}) {
  const H = height, padL = 64, padR = 8, padT = 16, padB = 26;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": title });
  const max = niceMax(Math.max(...data.map((d) => d.value), 0));
  const plotW = W - padL - padR, plotH = H - padT - padB;
  for (let i = 0; i <= 4; i++) {
    const y = padT + plotH - (plotH * i) / 4;
    svg.appendChild(s("line", { x1: padL, x2: W - padR, y1: y, y2: y, class: i === 0 ? "baseline" : "gridline" }));
    const t = s("text", { x: padL - 6, y: y + 4, "text-anchor": "end" });
    t.textContent = format((max * i) / 4);
    svg.appendChild(t);
  }
  const band = plotW / Math.max(1, data.length);
  const bw = Math.min(24, band * 0.6);
  const labelEvery = Math.ceil(data.length / 10);
  data.forEach((d, i) => {
    const h = (plotH * d.value) / max;
    const x = padL + band * i + (band - bw) / 2;
    const y = padT + plotH - h;
    svg.appendChild(s("path", { d: columnPath(x, y, bw, h), fill: SERIES[0] }));
    const hit = s("rect", { x: padL + band * i, y: padT, width: band, height: plotH, class: "hit" });
    hit.addEventListener("mouseenter", (e) => showTip(e, d.label, [{ value: format(d.value), color: SERIES[0] }]));
    hit.addEventListener("mousemove", moveTip);
    hit.addEventListener("mouseleave", hideTip);
    svg.appendChild(hit);
    if (i % labelEvery === 0) {
      const t = s("text", { x: padL + band * i + band / 2, y: H - 8, "text-anchor": "middle" });
      t.textContent = d.label;
      svg.appendChild(t);
    }
  });
  return svg;
}

/** Single-series horizontal bars, value at the tip. data: [{label, value}] */
export function hbarChart(data, opts = {}) {
  return responsive((W) => drawHbars(W, data, opts));
}

function drawHbars(W, data, { format = String, labelWidth = 190, color = SERIES[0], title = "" } = {}) {
  const row = 22, padR = 70;
  const H = Math.max(row, data.length * row) + 4;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": title });
  const max = Math.max(...data.map((d) => d.value), 0) || 1;
  const plotW = W - labelWidth - padR;
  svg.appendChild(s("line", { x1: labelWidth, x2: labelWidth, y1: 0, y2: H, class: "baseline" }));
  data.forEach((d, i) => {
    const y = i * row + 5;
    const w = Math.max(1, (plotW * d.value) / max);
    const lab = s("text", { x: labelWidth - 8, y: y + 10, "text-anchor": "end" });
    lab.textContent = d.label.length > 30 ? d.label.slice(0, 29) + "…" : d.label;
    svg.appendChild(lab);
    svg.appendChild(s("path", { d: barPath(labelWidth, y, w, 12), fill: d.color || color }));
    const val = s("text", { x: labelWidth + w + 6, y: y + 10, class: "value" });
    val.textContent = format(d.value);
    svg.appendChild(val);
    const hit = s("rect", { x: 0, y: i * row, width: W, height: row, class: "hit" });
    hit.addEventListener("mouseenter", (e) => showTip(e, d.label, [{ value: format(d.value), color: d.color || color, label: d.note || "" }]));
    hit.addEventListener("mousemove", moveTip);
    hit.addEventListener("mouseleave", hideTip);
    svg.appendChild(hit);
  });
  return svg;
}

/** Grouped columns. categories: [..]; series: [{name, values, color}] */
export function groupedColumns(categories, series, opts = {}) {
  return responsive((W) => drawGrouped(W, categories, series, opts),
    legend(series.map((x) => ({ label: x.name, color: x.color }))));
}

function drawGrouped(W, categories, series, { format = String, height = 190, max = null, title = "" } = {}) {
  const H = height, padL = 44, padR = 8, padT = 18, padB = 26;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": title });
  const top = max ?? niceMax(Math.max(...series.flatMap((x) => x.values.map((v) => v ?? 0)), 0));
  const plotW = W - padL - padR, plotH = H - padT - padB;
  for (let i = 0; i <= 4; i++) {
    const y = padT + plotH - (plotH * i) / 4;
    svg.appendChild(s("line", { x1: padL, x2: W - padR, y1: y, y2: y, class: i === 0 ? "baseline" : "gridline" }));
    const t = s("text", { x: padL - 6, y: y + 4, "text-anchor": "end" });
    t.textContent = format((top * i) / 4);
    svg.appendChild(t);
  }
  const band = plotW / categories.length;
  const bw = Math.min(24, (band * 0.7) / series.length);
  categories.forEach((cat, ci) => {
    const groupW = bw * series.length + 2 * (series.length - 1);
    const x0 = padL + band * ci + (band - groupW) / 2;
    series.forEach((ser, si) => {
      const v = ser.values[ci] ?? 0;
      const h = (plotH * v) / top;
      const x = x0 + si * (bw + 2);
      svg.appendChild(s("path", { d: columnPath(x, padT + plotH - h, bw, h), fill: ser.color }));
      const val = s("text", { x: x + bw / 2, y: padT + plotH - h - 4, "text-anchor": "middle", class: "value" });
      val.textContent = format(v);
      svg.appendChild(val);
    });
    const hit = s("rect", { x: padL + band * ci, y: padT, width: band, height: plotH, class: "hit" });
    hit.addEventListener("mouseenter", (e) => showTip(e, cat, series.map((ser) => ({ value: format(ser.values[ci]), label: ser.name, color: ser.color }))));
    hit.addEventListener("mousemove", moveTip);
    hit.addEventListener("mouseleave", hideTip);
    svg.appendChild(hit);
    const t = s("text", { x: padL + band * ci + band / 2, y: H - 8, "text-anchor": "middle" });
    t.textContent = cat;
    svg.appendChild(t);
  });
  return svg;
}

/** Line chart, shared y axis (same unit). labels: [..]; series: [{name, values, color}] */
export function lineChart(labels, series, opts = {}) {
  return responsive((W) => drawLines(W, labels, series, opts),
    legend(series.map((x) => ({ label: x.name, color: x.color }))));
}

function drawLines(W, labels, series, { format = String, height = 180, max = null, title = "" } = {}) {
  const H = height, padL = 44, padR = 60, padT = 14, padB = 26;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": title });
  const top = max ?? niceMax(Math.max(...series.flatMap((x) => x.values), 0));
  const plotW = W - padL - padR, plotH = H - padT - padB;
  for (let i = 0; i <= 4; i++) {
    const y = padT + plotH - (plotH * i) / 4;
    svg.appendChild(s("line", { x1: padL, x2: W - padR, y1: y, y2: y, class: i === 0 ? "baseline" : "gridline" }));
    const t = s("text", { x: padL - 6, y: y + 4, "text-anchor": "end" });
    t.textContent = format((top * i) / 4);
    svg.appendChild(t);
  }
  const n = labels.length;
  const xAt = (i) => padL + (n === 1 ? plotW / 2 : (plotW * i) / (n - 1));
  const yAt = (v) => padT + plotH - (plotH * (v ?? 0)) / top;
  series.forEach((ser) => {
    if (n > 1) {
      const d = ser.values.map((v, i) => `${i ? "L" : "M"}${xAt(i)},${yAt(v)}`).join(" ");
      svg.appendChild(s("path", { d, fill: "none", stroke: ser.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    }
    const last = n - 1;
    svg.appendChild(s("circle", { cx: xAt(last), cy: yAt(ser.values[last]), r: 4, fill: ser.color, stroke: "var(--surface)", "stroke-width": 2 }));
    const end = s("text", { x: xAt(last) + 8, y: yAt(ser.values[last]) + 4, class: "value" });
    end.textContent = format(ser.values[last]);
    svg.appendChild(end);
  });
  const labelEvery = Math.ceil(n / 8);
  labels.forEach((lab, i) => {
    if (i % labelEvery === 0) {
      const t = s("text", { x: xAt(i), y: H - 8, "text-anchor": "middle" });
      t.textContent = lab;
      svg.appendChild(t);
    }
  });
  const cross = s("line", { y1: padT, y2: padT + plotH, class: "baseline", visibility: "hidden" });
  svg.appendChild(cross);
  const hit = s("rect", { x: padL, y: padT, width: plotW, height: plotH, class: "hit" });
  hit.addEventListener("mousemove", (e) => {
    const box = svg.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    const i = n === 1 ? 0 : Math.max(0, Math.min(n - 1, Math.round(((px - padL) / plotW) * (n - 1))));
    cross.setAttribute("x1", xAt(i)); cross.setAttribute("x2", xAt(i)); cross.setAttribute("visibility", "visible");
    showTip(e, labels[i], series.map((ser) => ({ value: format(ser.values[i]), label: ser.name, color: ser.color })));
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
  svg.appendChild(hit);
  return svg;
}

/** One whole split into parts (tall segmented bar). parts: [{label, value, color}] */
export function segmentedBar(parts, { format = String } = {}) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  const bar = el("div", { class: "segbar", role: "img", "aria-label": parts.map((p) => `${p.label} ${p.value}`).join(", ") });
  const shown = parts.filter((p) => p.value > 0);
  shown.forEach((p) => {
    const share = total ? p.value / total : 0;
    const seg = el("div", { class: "seg", style: `flex:${p.value} 1 0;background:${p.color}` });
    if (share >= 0.08) seg.textContent = `${Math.round(share * 100)}%`;
    bindTip(seg, p.label, [{ value: format(p.value), label: `${(share * 100).toFixed(1)}% of total`, color: p.color }]);
    bar.appendChild(seg);
  });
  if (!shown.length) bar.appendChild(el("div", { class: "muted small", text: "No data yet" }));
  return el("div", {}, bar, el("div", { style: "height:8px" }), legend(parts.map((p) => ({ label: `${p.label} (${format(p.value)})`, color: p.color }))));
}

/** Meter row: label · track · value. level: "" | "warning" | "critical" */
export function meter(label, value, { max = 1, format = (v) => v, level = "" } = {}) {
  const share = Math.max(0, Math.min(1, (value ?? 0) / max));
  return el("div", { class: "meter" },
    el("span", { class: "muted", text: label }),
    el("div", { class: "meter-track" }, el("div", { class: `meter-fill ${level}`, style: `width:${share * 100}%` })),
    el("span", { class: "tl-num", text: value === null || value === undefined ? "-" : format(value) }));
}
