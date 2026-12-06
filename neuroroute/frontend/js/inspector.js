// The inspector panel next to the chat: for one answer it shows the documents it used (with the
// vector and rerank score of every retrieved chunk), the route it took, and the checks it passed.
// Everything shown comes from that answer's /chat/stream response; nothing is estimated.
import { el, fmt } from "./format.js";
import { icon } from "./icons.js";
import { flowCard } from "./flow.js";
import { renderAttempts, renderChecks, renderTimeline } from "./trace.js";

const $ = (id) => document.getElementById(id);
const WIDE = window.matchMedia("(min-width: 1281px)");
const PREF_KEY = "nr-inspector";

let current = null; // { resp, question }
let view = "sources";

/** Retrieved chunks grouped by source document, in rank order (best first). */
export function sourceGroups(resp) {
  const groups = new Map();
  (resp.retrieved || []).forEach((c, rank) => {
    const key = c.source || c.id.split("#")[0];
    if (!groups.has(key)) groups.set(key, { source: key, category: c.category, chunks: [] });
    groups.get(key).chunks.push({ ...c, rank: rank + 1 });
  });
  const list = [...groups.values()];
  // Sources the answer names but that are not among the retrieved chunks (e.g. a cached answer's).
  const extra = (resp.sources || []).filter((s) => !groups.has(s) && !list.some((g) => g.chunks.some((c) => c.id === s)));
  // Rows read from the user's own records (SQL route), as reported by the "sql" step.
  const sql = (resp.trace || []).find((s) => s.step === "sql" || s.step.startsWith("sql:"));
  const records = sql && sql.detail && sql.status !== "skip"
    ? { rows: sql.detail.rows ?? 0, intents: sql.detail.intents || [] } : null;
  return { docs: list, extra, records };
}

function pane() { return $("pane-chat"); }
export function isOpen() { return pane().dataset.inspector === "open"; }

function setOpen(open, { remember = true, draw = true } = {}) {
  pane().dataset.inspector = open ? "open" : "closed";
  $("toggle-inspector").setAttribute("aria-expanded", String(open));
  if (remember) { try { localStorage.setItem(PREF_KEY, open ? "open" : "closed"); } catch (_) { /* ignore */ } }
  if (open && draw) render();
  if (!open && pane().contains(document.activeElement) && $("inspector").contains(document.activeElement)) {
    $("toggle-inspector").focus();
  }
}

/** After a new answer: open on wide screens unless the user closed the panel before. */
export function maybeAutoOpen() {
  let pref = null;
  try { pref = localStorage.getItem(PREF_KEY); } catch (_) { /* ignore */ }
  if (WIDE.matches && pref !== "closed" && !isOpen()) setOpen(true, { remember: false });
}

/** Show an answer in the panel. show: which view; focus: a source document to highlight;
 *  open: also open the panel (the user asked for it). */
export function inspect(entry, { show = null, focus = null, open = false } = {}) {
  current = entry;
  if (show) view = show;
  if (open && !isOpen()) setOpen(true, { draw: false });
  if (isOpen()) render(focus);
}

export function resetInspector() {
  current = null;
  render();
}

function setView(next) {
  view = next;
  render();
}

function render(focus = null) {
  document.querySelectorAll(".insp-tab").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.view === view)));
  const body = $("insp-body");
  const q = $("insp-q");
  if (!current) {
    $("insp-count").textContent = "0";
    q.replaceChildren();
    body.replaceChildren(el("div", { class: "insp-empty" }, icon("layers"),
      el("b", { text: "Nothing to inspect yet" }),
      el("span", { text: "Ask a question. The documents behind the answer, the route it took and its checks appear here." })));
    return;
  }
  const r = current.resp;
  const { docs, extra, records } = sourceGroups(r);
  $("insp-count").textContent = String(docs.length + extra.length + (records ? 1 : 0));
  q.replaceChildren("Question: ", el("b", { text: r.standalone_query || current.question }));
  const content = view === "route" ? routeView(r) : view === "checks" ? checksView(r) : sourcesView(r, focus);
  body.replaceChildren(...content);
  body.scrollTop = 0;
  if (focus) {
    const target = body.querySelector(`[data-source="${CSS.escape(focus)}"]`);
    if (target) {
      target.querySelector(".src-head")?.click();
      target.scrollIntoView({ block: "nearest" });
      target.classList.add("flash");
      setTimeout(() => target.classList.remove("flash"), 1300);
    }
  }
}

// ---------- sources ----------

function scale(values) {
  // Scores are drawn as bars on 0..1. A reranker that scores outside that range is rescaled.
  const nums = values.filter((v) => v !== null && v !== undefined);
  const lo = Math.min(0, ...nums), hi = Math.max(1, ...nums);
  return (v) => (v === null || v === undefined ? 0 : (v - lo) / (hi - lo || 1));
}

function scoreRow(label, value, toShare, cls = "") {
  return el("div", { class: "score" },
    el("span", { text: label }),
    el("div", { class: "score-track" }, el("div", { class: `score-fill ${cls}`, style: `width:${Math.max(2, toShare(value) * 100)}%` })),
    el("b", { text: value === null || value === undefined ? "-" : fmt.num(value, 3) }));
}

function docCard(doc, n, vecShare, rerankShare) {
  const best = doc.chunks[0];
  const chunkRows = doc.chunks.flatMap((c) => [
    el("dt", { text: `Chunk ${c.id}` }),
    el("dd", { text: `rank ${c.rank}, similarity ${fmt.num(c.score, 3)}${c.rerank_score === null || c.rerank_score === undefined ? "" : `, rerank ${fmt.num(c.rerank_score, 3)}`}` }),
  ]);
  const detail = el("dl", { class: "src-detail", hidden: true },
    el("dt", { text: "Document" }), el("dd", { text: doc.source }),
    el("dt", { text: "Category" }), el("dd", { text: doc.category }),
    el("dt", { text: "Chunks used" }), el("dd", { text: String(doc.chunks.length) }),
    ...chunkRows);
  const head = el("button", { type: "button", class: "src-head", "aria-expanded": "false" },
    el("span", { class: "src-rank", text: String(n) }),
    el("span", { class: "src-name" }, doc.source,
      el("small", { text: `${doc.chunks.length} chunk${doc.chunks.length > 1 ? "s" : ""}, best at rank ${best.rank}` })),
    el("span", { class: "badge cat", text: doc.category }),
    icon("chevronDown", "chev"));
  head.addEventListener("click", () => {
    const open = head.getAttribute("aria-expanded") !== "true";
    head.setAttribute("aria-expanded", String(open));
    detail.hidden = !open;
  });
  return el("div", { class: "src", "data-source": doc.source },
    head,
    el("div", { class: "src-scores" },
      scoreRow("Similarity", best.score, vecShare),
      best.rerank_score === null || best.rerank_score === undefined ? null : scoreRow("Rerank", best.rerank_score, rerankShare, "rerank")),
    detail);
}

function step(r, name) { return (r.trace || []).find((s) => s.step === name || s.step.startsWith(`${name}:`)); }

function sourcesView(r) {
  const { docs, extra } = sourceGroups(r);
  const out = [];
  if (docs.length) {
    const chunks = r.retrieved || [];
    const vecShare = scale(chunks.map((c) => c.score));
    const rerankShare = scale(chunks.map((c) => c.rerank_score));
    out.push(...docs.map((d, i) => docCard(d, i + 1, vecShare, rerankShare)));
    out.push(el("p", { class: "insp-note", text: "Documents are in rank order after reranking. Bars show the best chunk of each document; open one for every chunk. The API returns chunk ids and scores, not the chunk text." }));
  }
  const { records } = sourceGroups(r);
  if (records) {
    out.unshift(el("div", { class: "src" },
      el("div", { class: "src-head" },
        el("span", { class: "src-rank" }, icon("database")),
        el("span", { class: "src-name" }, "Your account records",
          el("small", { text: `${records.rows} row${records.rows === 1 ? "" : "s"}${records.intents.length ? ` for ${records.intents.join(", ")}` : ""}` })))),
      el("p", { class: "insp-note", text: "Read with a fixed SQL template limited to your own user id. The rows themselves stay on the server." }));
  }
  if (extra.length) {
    out.push(el("div", { class: "section-label", text: r.cache_hit ? "Sources of the cached answer" : "Other sources" }),
      el("div", { class: "rec-list" }, extra.map((s) => el("span", { class: "chip" }, icon("fileText"), s))));
  }
  if (!out.length) {
    const why = r.blocked ? ["shieldAlert", "Blocked before any search", "The input guardrail stopped this question, so nothing was looked up."]
      : r.cache_hit ? ["zap", "Answered from the cache", "A stored answer to a similar question was reused, so no documents were searched."]
        : ["info", "No documents used", "This answer did not need the knowledge base."];
    out.push(el("div", { class: "insp-empty" }, icon(why[0]), el("b", { text: why[1] }), el("span", { text: why[2] })));
  }
  return out;
}

// ---------- route ----------

function routeView(r) {
  const tiers = r.tier_path && r.tier_path.length ? r.tier_path.join(" → ") : "none";
  return [
    el("dl", { class: "kv" },
      el("dt", { text: "Route" }), el("dd", { text: r.cache_hit ? "cache" : r.route }),
      el("dt", { text: "Category" }), el("dd", { text: r.category || "-" }),
      el("dt", { text: "Models tried" }), el("dd", { text: tiers }),
      el("dt", { text: "Confidence" }), el("dd", { text: r.confidence === null ? "-" : fmt.num(r.confidence) }),
      el("dt", { text: "Total time" }), el("dd", { text: fmt.ms(r.latency_ms) }),
      el("dt", { text: "Cost" }), el("dd", { text: fmt.usd(r.cost_usd) }),
      el("dt", { text: "Request id" }), el("dd", {}, el("code", { text: r.request_id }))),
    flowCard(r),
    renderAttempts(r.validation),
    el("div", { class: "section-label", text: "Timeline (bars that overlap ran in parallel)" }),
    renderTimeline(r.trace),
  ];
}

// ---------- checks ----------

function checksView(r) {
  const out = [];
  if (r.is_followup && r.standalone_query) {
    out.push(el("div", { class: "understood" }, "Follow-up understood as", el("b", { text: r.standalone_query })));
  }
  out.push(renderChecks(r));
  if (r.reasons && r.reasons.length) {
    out.push(el("div", { class: "section-label", text: "Decisions logged for this answer" }),
      el("div", { class: "rec-list" }, r.reasons.map((x) => el("span", { class: "chip", text: x }))));
  }
  return out;
}

export function initInspector() {
  document.querySelectorAll(".insp-tab").forEach((t) => t.addEventListener("click", () => setView(t.dataset.view)));
  document.querySelector('[data-close="inspector"]').addEventListener("click", () => setOpen(false));
  $("toggle-inspector").addEventListener("click", () => setOpen(!isOpen()));
  let pref = null;
  try { pref = localStorage.getItem(PREF_KEY); } catch (_) { /* ignore */ }
  setOpen(WIDE.matches && pref === "open", { remember: false });
  render();
}

export function closeInspector() { if (isOpen()) setOpen(false); }
