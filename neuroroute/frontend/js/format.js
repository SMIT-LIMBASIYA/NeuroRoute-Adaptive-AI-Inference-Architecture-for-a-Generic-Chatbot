// Small DOM + number helpers. All text goes in through textContent (labels are untrusted data).
import { icon } from "./icons.js";

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "style") node.setAttribute("style", v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.appendChild(typeof c === "string" || typeof c === "number" ? document.createTextNode(String(c)) : c);
  }
  return node;
}

export const fmt = {
  ms: (v) => (v === null || v === undefined ? "-" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : v >= 10 ? `${Math.round(v)} ms` : `${Number(v).toFixed(1)} ms`),
  usd: (v) => {
    if (v === null || v === undefined) return "-";
    if (v === 0) return "$0";
    if (v < 0.01) return `$${Number(v).toFixed(6)}`;
    return `$${Number(v).toFixed(v < 10 ? 4 : 2)}`;
  },
  pct: (v, digits = 0) => (v === null || v === undefined ? "-" : `${(v * 100).toFixed(digits)}%`),
  num: (v, digits = 2) => (v === null || v === undefined ? "-" : Number(v).toFixed(digits)),
  int: (v) => (v === null || v === undefined ? "-" : Math.round(v).toLocaleString()),
  compact: (v) => {
    if (v === null || v === undefined) return "-";
    const a = Math.abs(v);
    if (a >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
    if (a >= 1e4) return `${(v / 1e3).toFixed(1)}K`;
    return Math.round(v).toLocaleString();
  },
  date: (ts) => new Date(ts * 1000).toLocaleString(),
};

// Status → icon + label (status colors never stand alone).
export const STATUS = {
  ok: { icon: "✓", label: "passed" },
  hit: { icon: "●", label: "hit" },
  skip: { icon: "–", label: "skipped" },
  warn: { icon: "!", label: "warning" },
  fail: { icon: "✕", label: "failed" },
  blocked: { icon: "✕", label: "blocked" },
};

export function statusDot(status) {
  const s = STATUS[status] || STATUS.ok;
  return el("span", { class: `status ${status}`, title: s.label, "aria-label": s.label, text: s.icon });
}

const tooltip = () => document.getElementById("tooltip");

export function showTip(evt, title, rows) {
  const tip = tooltip();
  tip.replaceChildren();
  if (title) tip.appendChild(el("div", { class: "t-title", text: title }));
  for (const r of rows) {
    const row = el("div", { class: "t-row" });
    if (r.color) row.appendChild(el("span", { class: "t-key", style: `background:${r.color}` }));
    row.appendChild(el("b", { text: r.value }));
    if (r.label) row.appendChild(el("span", { class: "muted", text: r.label }));
    tip.appendChild(row);
  }
  tip.style.display = "block";
  moveTip(evt);
}

export function moveTip(evt) {
  const tip = tooltip();
  const pad = 14;
  let x = evt.clientX + pad, y = evt.clientY + pad;
  const r = tip.getBoundingClientRect();
  if (x + r.width > window.innerWidth - 8) x = evt.clientX - r.width - pad;
  if (y + r.height > window.innerHeight - 8) y = evt.clientY - r.height - pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}

export function hideTip() { tooltip().style.display = "none"; }

// Shared states for pages: error (what went wrong and what to do), empty, and loading.
export function errorBox(message) {
  return el("div", { class: "error-box", role: "alert" }, icon("alert"), el("div", { class: "grow", text: message }));
}

export function emptyBox(title, text, iconName = "info") {
  return el("div", { class: "empty-box" }, icon(iconName), el("b", { text: title }), el("span", { text }));
}

export function skeleton({ tiles = 8, cards = 2 } = {}) {
  return el("div", { style: "display:flex;flex-direction:column;gap:16px", "aria-busy": "true", "aria-label": "Loading" },
    el("div", { class: "tiles" }, Array.from({ length: tiles }, () => el("div", { class: "skel skel-tile" }))),
    el("div", { class: "grid-2" }, Array.from({ length: cards }, () => el("div", { class: "skel skel-card" }))));
}

/** The message for a failed admin-only request. */
export function adminError(err) {
  if (err.status === 403) {
    return /NEUROROUTE_ADMIN_TOKEN/.test(err.message)
      ? "This server has no admin token set. Add NEUROROUTE_ADMIN_TOKEN to .env and restart it."
      : "This page needs the admin token. Enter it at the top right and press Save.";
  }
  return `The server did not answer: ${err.message}`;
}

// A short confirmation at the bottom of the screen ("Answer copied").
let toastTimer = null;
export function toast(text, iconNode = null) {
  const node = document.getElementById("toast");
  node.replaceChildren(...(iconNode ? [iconNode] : []), document.createTextNode(text));
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), 1800);
}

/** Copy text to the clipboard. Falls back to a hidden textarea where the async clipboard API
 *  is missing or blocked (plain http on another host, some embedded browsers). */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return;
  } catch (_) { /* fall back below */ }
  const area = el("textarea", { readonly: true, "aria-hidden": "true", style: "position:fixed;top:0;left:-9999px;opacity:0" });
  area.value = text;
  document.body.appendChild(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  if (!ok) throw new Error("copy blocked");
}

export function bindTip(node, title, rows) {
  node.addEventListener("mouseenter", (e) => showTip(e, title, typeof rows === "function" ? rows() : rows));
  node.addEventListener("mousemove", moveTip);
  node.addEventListener("mouseleave", hideTip);
}
